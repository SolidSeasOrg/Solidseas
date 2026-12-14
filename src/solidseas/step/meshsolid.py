"""Solids of planar faces made from a mesh file's triangles, for the STEP export
(provisional; ``docs/ARCHITECTURE.md`` section 5).

An STL, 3MF, OBJ, PLY, OFF, glTF or AMF file holds triangles, not faces: the surfaces the
triangles were cut from are not in the file. What can be written exactly is the mesh
itself, as a B-rep whose every face is flat. :func:`mesh_bodies` turns each placed object
of the file's scene into Parasolid transmits in memory
(:class:`~solidseas.formats.step.builder.BrepBuilder`), which the STEP export then maps and
checks as it does any other body:

* Corners of equal coordinates are made one; a triangle that loses a corner or its area,
  and a triangle given twice, is left out.
* The triangles joined to one another by their sides are one shell, and a shell's
  triangles are turned to agree with one another across every side. A side shared by
  three or more triangles is not a manifold edge, and a shell that cannot be turned to
  agree (a Moebius strip) has no inside: such a shell is not written (``non_manifold``).
* A shell each side of which joins two triangles is closed. A closed shell inside
  another closed shell is a void of the solid that holds it, its faces turned into the
  void; any other closed shell is a solid of its own, its faces turned outward. A shell
  with open sides is a sheet (surface) body.
* Neighbouring triangles whose corners lie within the merge tolerance of one plane are
  one planar face, bounded by loops of the sides its triangles do not share.
* Along a boundary where only two faces meet, points in line with their neighbours are
  dropped, so the side of a box is one edge however many triangles meet it. A point
  where three or more faces meet is always kept, so a face never has an edge that its
  neighbour lacks.

A corner off its face's plane by more than Parasolid's resolution is given that distance
as its tolerance, and so are the edges that end at it. Pure Python, standard library only;
the work is bounded by the scene's triangle limit, the face limit and the export's clock.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from ..formats.step.builder import BrepBuilder, GeometryRefused

Vec = tuple[float, float, float]

RESOLUTION_M = 1e-8  # Parasolid's linear resolution: nearer than this a corner is on its plane
F32_RELATIVE = 2.0**-22  # four float32 steps of a coordinate: an STL's own rounding, doubled
MAX_RAY_TRIES = 3  # rays cast before a point-in-shell test gives up on a grazing hit


@dataclass
class MeshPiece:
    """One body made of an object's triangles (``transmit`` set), or a shell that is not
    written (``transmit`` None, with ``reason`` and ``message``): its ``name``, ``kind``
    (``solid`` or ``sheet``), the faces and triangles it holds, its enclosed volume
    (``volume_m3``, solids) and area (``area_m2``)."""

    name: str
    kind: str
    transmit: Any = field(default=None, repr=False)
    faces: int = 0
    triangles: int = 0
    shells: int = 0
    volume_m3: float = 0.0
    area_m2: float = 0.0
    reason: str | None = None
    message: str = ""


@dataclass
class MeshBodies:
    """What :func:`mesh_bodies` made: the pieces in the scene's order, and the triangles read."""

    pieces: list[MeshPiece]
    triangles: int = 0
    warnings: list[str] = field(default_factory=list)

    @property
    def written(self) -> list[MeshPiece]:
        return [p for p in self.pieces if p.transmit is not None]

    @property
    def left(self) -> list[MeshPiece]:
        return [p for p in self.pieces if p.transmit is None]


class FaceLimit(Exception):
    """More faces than the export's ``max_faces``."""

    def __init__(self, faces: int) -> None:
        super().__init__(faces)
        self.faces = faces


# --------------------------------------------------------------------------- vectors
def _sub(a: Vec, b: Vec) -> Vec:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: Vec, b: Vec) -> Vec:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a: Vec, b: Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm(a: Vec) -> float:
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


# --------------------------------------------------------------------------- the scene
def mesh_bodies(
    doc,
    *,
    tolerance_m: float,
    clock,
    max_faces: int,
    max_seconds: float,
    max_deviation_m: float = 1e-6,
) -> MeshBodies:
    """The bodies of the mesh file ``doc``: each placed object of its scene (in metres,
    its placement applied) made into solids, one per closed shell that no other holds
    (with the voids it holds), and one sheet body of its open shells. Faces merge
    triangles whose corners lie within ``tolerance_m`` of one plane (raised to the
    rounding of the coordinates' float32 values, at most half ``max_deviation_m``).
    Raises :class:`FaceLimit` past ``max_faces`` faces in all, ``TimeUp`` from ``clock``."""
    from ..formats.base import IDENTITY

    scene = doc.scene(prefer="bodies", max_seconds=max(max_seconds, 1e-3))
    out = MeshBodies([], scene.counts.get("triangles") or 0)
    out.warnings.extend(str(w) for w in scene.warnings)
    if scene.truncated:
        out.warnings.append("the file holds more triangles than were read; only those read are written")
    taken: set[str] = set()
    faces = 0
    for k, item in enumerate(scene.items, 1):
        clock.check()
        obj = scene.objects[item.object]
        if not obj.n_triangles:
            continue
        name = (obj.name or "").strip() or f"Body{k}"
        name = _unique(name, taken)
        placement = None if item.placement == IDENTITY else item.placement
        P, T = _weld(obj.positions, obj.triangles, placement, clock)
        if not T:
            continue
        scale = max((abs(c) for p in P for c in p), default=0.0)
        tol = min(max(tolerance_m, F32_RELATIVE * scale), 0.5 * max_deviation_m)
        for piece in _object_pieces(name, P, T, tol, clock, taken):
            if piece.transmit is not None:
                faces += piece.faces
                if faces > max_faces:
                    raise FaceLimit(faces)
            out.pieces.append(piece)
    return out


def _unique(name: str, taken: set[str]) -> str:
    if name not in taken:
        taken.add(name)
        return name
    n = 2
    while f"{name} ({n})" in taken:
        n += 1
    name = f"{name} ({n})"
    taken.add(name)
    return name


def _weld(positions, triangles, placement, clock) -> tuple[list[Vec], list[list[int]]]:
    """Corners of equal coordinates made one (an STL repeats each at every triangle), and
    the triangles that lose a corner, lose their area or come twice left out."""
    raw = [(positions[i], positions[i + 1], positions[i + 2]) for i in range(0, len(positions) - 2, 3)]
    if placement is not None:
        raw = [placement.apply(p) for p in raw]
    if not raw:
        return [], []
    lo = [min(p[i] for p in raw) for i in range(3)]
    hi = [max(p[i] for p in raw) for i in range(3)]
    quantum = max(math.dist(lo, hi) * 1e-9, 1e-15)
    index: dict[tuple[int, int, int], int] = {}
    P: list[Vec] = []
    remap = []
    for p in raw:
        clock.tick()
        key = (round(p[0] / quantum), round(p[1] / quantum), round(p[2] / quantum))
        k = index.get(key)
        if k is None:
            k = index[key] = len(P)
            P.append(p)
        remap.append(k)
    T: list[list[int]] = []
    seen: set[tuple[int, int, int]] = set()
    n = len(remap)
    for k in range(0, len(triangles) - 2, 3):
        clock.tick()
        ia, ib, ic = triangles[k], triangles[k + 1], triangles[k + 2]
        if ia >= n or ib >= n or ic >= n:
            continue
        a, b, c = remap[ia], remap[ib], remap[ic]
        if a == b or b == c or a == c:
            continue
        key3 = (a, b, c) if a < b and a < c else ((b, c, a) if b < c else (c, a, b))
        if key3 in seen:
            continue
        seen.add(key3)
        if _norm(_cross(_sub(P[b], P[a]), _sub(P[c], P[a]))) <= 0.0:
            continue
        T.append([a, b, c])
    return P, T


# --------------------------------------------------------------------------- shells
class _Shell:
    """One edge-connected set of triangles (indices into the object's), turned to agree."""

    def __init__(self, tris: list[int]) -> None:
        self.tris = tris
        self.closed = False
        self.problem: tuple[str, str] | None = None
        self.volume = 0.0
        self.area = 0.0
        self.lo: Vec = (0.0, 0.0, 0.0)
        self.hi: Vec = (0.0, 0.0, 0.0)
        self.depth = 0
        self.parent: _Shell | None = None


def _directed(tri: list[int], a: int, b: int) -> bool:
    """Whether ``tri`` runs from corner ``a`` to corner ``b`` (it holds the side a-b)."""
    x, y, z = tri
    return (x, y) == (a, b) or (y, z) == (a, b) or (z, x) == (a, b)


def _side_map(T: list[list[int]], clock) -> dict[tuple[int, int], list[int]]:
    sides: dict[tuple[int, int], list[int]] = {}
    for t, (a, b, c) in enumerate(T):
        clock.tick()
        for u, v in ((a, b), (b, c), (c, a)):
            sides.setdefault((u, v) if u < v else (v, u), []).append(t)
    return sides


def _shells(T: list[list[int]], sides, clock) -> list[_Shell]:
    """The triangles split into edge-connected shells, each turned to agree with itself
    (its triangles turned in place in ``T``)."""
    n = len(T)
    of = [-1] * n
    shells: list[_Shell] = []
    for start in range(n):
        if of[start] >= 0:
            continue
        sid = len(shells)
        flip = {start: False}
        of[start] = sid
        stack = [start]
        tris = []
        problem = None
        while stack:
            t = stack.pop()
            tris.append(t)
            clock.tick()
            a, b, c = T[t]
            for u, v in ((a, b), (b, c), (c, a)):
                key = (u, v) if u < v else (v, u)
                users = sides[key]
                if len(users) > 2:
                    problem = problem or ("non_manifold", "a side is shared by more than two triangles")
                for w in users:
                    if w == t:
                        continue
                    if len(users) != 2:
                        if of[w] < 0:
                            of[w] = sid
                            flip[w] = False
                            stack.append(w)
                        continue
                    # t, as turned, runs u to v exactly when flip[t] keeps its own order
                    t_uv = _directed(T[t], u, v) != flip[t]
                    want = _directed(T[w], u, v) == t_uv  # w must run v to u: turn it if not
                    if of[w] < 0:
                        of[w] = sid
                        flip[w] = want
                        stack.append(w)
                    elif w in flip and flip[w] != want and problem is None:
                        problem = ("non_manifold", "its triangles cannot all face one way (it has no inside)")
        sh = _Shell(tris)
        sh.problem = problem
        if problem is None:
            # most triangles keep the way they face in the file: what an open shell has
            # to go by (a closed one is turned by its volume afterwards)
            turned = sum(1 for t in tris if flip[t])
            keep = 2 * turned <= len(tris)
            for t in tris:
                if flip[t] == keep:
                    T[t].reverse()
        shells.append(sh)
    return shells


def _measure(sh: _Shell, P: list[Vec], T: list[list[int]], sides) -> None:
    """The shell's closedness, signed volume (outward positive), area and box."""
    ref = P[T[sh.tris[0]][0]]
    vol = 0.0
    area = 0.0
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    closed = True
    for t in sh.tris:
        a, b, c = T[t]
        pa, pb, pc = _sub(P[a], ref), _sub(P[b], ref), _sub(P[c], ref)
        cr = _cross(_sub(pb, pa), _sub(pc, pa))
        area += 0.5 * _norm(cr)
        vol += _dot(pa, _cross(pb, pc)) / 6.0
        for v in (a, b, c):
            p = P[v]
            for i in range(3):
                lo[i] = min(lo[i], p[i])
                hi[i] = max(hi[i], p[i])
        if closed:
            for u, v in ((a, b), (b, c), (c, a)):
                if len(sides[(u, v) if u < v else (v, u)]) != 2:
                    closed = False
                    break
    sh.volume, sh.area, sh.closed = vol, area, closed
    sh.lo, sh.hi = (lo[0], lo[1], lo[2]), (hi[0], hi[1], hi[2])


def _inside(point: Vec, sh: _Shell, P: list[Vec], T: list[list[int]], clock) -> bool:
    """Whether ``point`` lies inside the closed shell ``sh``, by the parity of the
    triangles a ray from it crosses (another ray when one grazes a side or a corner)."""
    rays = ((0.5431, 0.7130, 0.4433), (-0.3189, 0.2617, 0.9109), (0.8017, -0.5331, 0.2704))
    for d in rays[:MAX_RAY_TRIES]:
        n = _norm(d)
        d = (d[0] / n, d[1] / n, d[2] / n)
        hits = 0
        grazed = False
        for t in sh.tris:
            clock.tick()
            a, b, c = T[t]
            p0, p1, p2 = P[a], P[b], P[c]
            e1, e2 = _sub(p1, p0), _sub(p2, p0)
            h = _cross(d, e2)
            det = _dot(e1, h)
            if abs(det) < 1e-30:
                continue
            f = 1.0 / det
            s = _sub(point, p0)
            u = f * _dot(s, h)
            if u < -1e-12 or u > 1.0 + 1e-12:
                continue
            q = _cross(s, e1)
            v = f * _dot(d, q)
            if v < -1e-12 or u + v > 1.0 + 1e-12:
                continue
            if f * _dot(e2, q) <= 0.0:
                continue
            if u < 1e-9 or v < 1e-9 or u + v > 1.0 - 1e-9:
                grazed = True
                break
            hits += 1
        if not grazed:
            return hits % 2 == 1
    return False


def _nest(closed: list[_Shell], P: list[Vec], T: list[list[int]], clock) -> None:
    """Each closed shell's depth (how many closed shells hold it) and parent (the
    smallest that does): an odd depth is a void of its parent, an even one a solid."""

    def size(t: int) -> float:
        a, b, c = T[t]
        return _norm(_cross(_sub(P[b], P[a]), _sub(P[c], P[a])))

    order = sorted(closed, key=lambda s: -abs(s.volume))
    for i, sh in enumerate(order):
        a, b, c = T[max(sh.tris, key=size)]
        probe = tuple((P[a][k] + P[b][k] + P[c][k]) / 3.0 for k in range(3))
        holders = []
        for other in order[:i]:
            if abs(other.volume) <= abs(sh.volume):
                continue
            if any(sh.lo[k] < other.lo[k] or sh.hi[k] > other.hi[k] for k in range(3)):
                continue
            if _inside(probe, other, P, T, clock):  # type: ignore[arg-type]
                holders.append(other)
        sh.depth = len(holders)
        sh.parent = min(holders, key=lambda s: abs(s.volume)) if holders else None


def _turn(sh: _Shell, T: list[list[int]], outward: bool) -> None:
    """Turn every triangle of the shell when its volume's sign is not the one wanted."""
    if (sh.volume > 0.0) != outward:
        for t in sh.tris:
            T[t].reverse()
        sh.volume = -sh.volume


def _object_pieces(name: str, P, T, tol: float, clock, taken: set[str]) -> list[MeshPiece]:
    """The pieces of one object: a solid per outer closed shell, then one sheet body of
    its open shells, then the shells that cannot be written."""
    sides = _side_map(T, clock)
    shells = _shells(T, sides, clock)
    good = [s for s in shells if s.problem is None]
    for s in good:
        _measure(s, P, T, sides)
    closed = [s for s in good if s.closed]
    open_ = [s for s in good if not s.closed]
    _nest(closed, P, T, clock)
    solids = [s for s in closed if s.depth % 2 == 0]
    voids = [s for s in closed if s.depth % 2 == 1]
    for s in solids:
        _turn(s, T, True)
    for s in voids:
        _turn(s, T, False)
    pieces: list[MeshPiece] = []
    lumps = sorted(solids, key=lambda s: -abs(s.volume))
    for i, s in enumerate(lumps):
        held = [v for v in voids if v.parent is s]
        label = name if i == 0 else _unique(name, taken)
        shells_of = [s, *held]
        piece = _body(label, "solid", shells_of, P, T, sides, tol, clock)
        piece.volume_m3 = s.volume + sum(v.volume for v in held)
        pieces.append(piece)
    if open_:
        label = name if not lumps else _unique(name, taken)
        pieces.append(_body(label, "sheet", open_, P, T, sides, tol, clock))
    for s in shells:
        if s.problem is not None:
            label = name if not pieces else _unique(name, taken)
            reason, why = s.problem
            pieces.append(MeshPiece(label, "solid", None, 0, len(s.tris), reason=reason, message=why))
    return pieces


# --------------------------------------------------------------------------- faces
def _body(name: str, kind: str, shells: list[_Shell], P, T, sides, tol: float, clock) -> MeshPiece:
    """One body of the given shells (the first a solid's outer shell, the rest its voids;
    or a sheet's shells): planar faces, their loops, edges and vertices."""
    face_of: dict[int, int] = {}
    faces: list[tuple[Vec, Vec, list[int]]] = []  # (normal, origin, triangles) of each face
    shell_faces: list[list[int]] = []
    for sh in shells:
        mine = []
        normals = {}
        for t in sh.tris:
            a, b, c = T[t]
            normals[t] = _cross(_sub(P[b], P[a]), _sub(P[c], P[a]))
        order = sorted(sh.tris, key=lambda t: -_norm(normals[t]))
        for seed in order:
            if seed in face_of:
                continue
            clock.tick()
            ns = normals[seed]
            n = _norm(ns)
            normal = (ns[0] / n, ns[1] / n, ns[2] / n)
            a, b, c = T[seed]
            origin = tuple((P[a][k] + P[b][k] + P[c][k]) / 3.0 for k in range(3))
            fid = len(faces)
            face_of[seed] = fid
            members = [seed]
            stack = [seed]
            while stack:
                t = stack.pop()
                x, y, z = T[t]
                for u, v in ((x, y), (y, z), (z, x)):
                    users = sides[(u, v) if u < v else (v, u)]
                    if len(users) != 2:
                        continue
                    w = users[0] if users[1] == t else users[1]
                    if w in face_of:
                        continue
                    clock.tick()
                    if _dot(normals[w], normal) <= 0.0:
                        continue
                    if any(abs(_dot(_sub(P[q], origin), normal)) > tol for q in T[w]):
                        continue
                    face_of[w] = fid
                    members.append(w)
                    stack.append(w)
            faces.append((normal, origin, members))  # type: ignore[arg-type]
            mine.append(fid)
        shell_faces.append(mine)

    # the sides faces do not share, the boundary graph's degree at each corner, and the
    # sides each face runs along (in its triangles' direction, the face on their left)
    boundary: dict[tuple[int, int], int] = {}
    runs: list[list[tuple[int, int]]] = [[] for _ in faces]
    for fid, (_n, _o, members) in enumerate(faces):
        for t in members:
            x, y, z = T[t]
            for u, v in ((x, y), (y, z), (z, x)):
                key = (u, v) if u < v else (v, u)
                users = sides[key]
                if len(users) == 2 and face_of.get(users[0]) == face_of.get(users[1]):
                    continue
                runs[fid].append((u, v))
                boundary[key] = boundary.get(key, 0) + 1
    near: dict[int, list[int]] = {}
    for u, v in boundary:
        near.setdefault(u, []).append(v)
        near.setdefault(v, []).append(u)

    corners, edges, along = _edges(near, P, tol, clock)

    loops_of: list[list[list[tuple[int, int]]]] = []
    for fid, (normal, _o, _m) in enumerate(faces):
        loops = _loops(runs[fid], normal, P, clock)
        fins_loops = []
        for loop in loops:
            fins_loops.append(_fins(loop, corners, edges, along))
        loops_of.append(fins_loops)

    # each corner's distance from the planes of the faces whose loops hold it
    off: dict[int, float] = {}
    for fid, (normal, origin, _m) in enumerate(faces):
        for loop in loops_of[fid]:
            for e, _s in loop:
                for v in (edges[e][0], edges[e][-1]):
                    d = abs(_dot(_sub(P[v], origin), normal))
                    if d > off.get(v, 0.0):
                        off[v] = d

    b = BrepBuilder(clock=clock)
    body = b.body(kind)
    region = b.region(body, solid=kind == "solid")
    vertex_node: dict[int, int] = {}
    vtol: dict[int, float | None] = {}
    for v in corners:
        d = off.get(v, 0.0)
        t = d * 1.25 if d > RESOLUTION_M else None
        vtol[v] = t
        vertex_node[v] = b.vertex(P[v], t)
    edge_node: list[int] = []
    for path in edges:
        v0, v1 = path[0], path[-1]
        p0, p1 = P[v0], P[v1]
        tols = [x for x in (vtol[v0], vtol[v1]) if x is not None]
        line = b.line(p0, _sub(p1, p0))
        edge_node.append(b.edge(line, vertex_node[v0], vertex_node[v1], "+", max(tols) if tols else None))
    n_faces = 0
    for sh_faces in shell_faces:
        sh = b.shell(region)
        for fid in sh_faces:
            normal, origin, _m = faces[fid]
            surface = b.plane(origin, normal)
            f = b.face(sh, surface, "+")
            n_faces += 1
            for loop in loops_of[fid]:
                b.loop(f, [(edge_node[e], s) for e, s in loop])
    piece = MeshPiece(name, kind, b.transmit(), n_faces, sum(len(s.tris) for s in shells), len(shells))
    piece.area_m2 = sum(s.area for s in shells)
    return piece


def _edges(near: dict[int, list[int]], P: list[Vec], tol: float, clock):
    """The B-rep edges along the boundary graph ``near``: every chain between corners
    where other than two boundary sides meet, cut at the points that are not in line
    with their kept neighbours. Returns the kept corners, each edge's path of mesh
    points (first and last kept), and each boundary side's edge and whether the edge
    runs from its first to its second point."""
    kept = {v for v, ns in near.items() if len(ns) != 2}
    done: set[tuple[int, int]] = set()
    edges: list[list[int]] = []
    along: dict[tuple[int, int], tuple[int, bool]] = {}

    def walk(start: int, nxt: int) -> list[int]:
        path = [start, nxt]
        prev, cur = start, nxt
        while cur not in kept and cur != start:
            clock.tick()
            a, b = near[cur]
            step = b if a == prev else a
            prev, cur = cur, step
            path.append(cur)
        return path

    def add(path: list[int]) -> None:
        for piece in _split(path, P, tol):
            k = len(edges)
            edges.append(piece)
            for a, b in zip(piece, piece[1:], strict=False):
                along[(a, b)] = (k, True)
                along[(b, a)] = (k, False)
                done.add((a, b) if a < b else (b, a))
            kept.add(piece[0])
            kept.add(piece[-1])

    for v in sorted(kept):
        for w in near[v]:
            key = (v, w) if v < w else (w, v)
            if key in done:
                continue
            add(walk(v, w))
    for v in sorted(near):  # rings of points where only two faces meet: start anywhere
        for w in near[v]:
            key = (v, w) if v < w else (w, v)
            if key in done:
                continue
            kept.add(v)
            path = walk(v, w)
            add(path)
    return kept, edges, along


def _split(path: list[int], P: list[Vec], tol: float) -> list[list[int]]:
    """``path`` (its ends kept) cut where a point is not within ``tol`` of the straight
    line between the last kept point and the next candidate; a closed path keeps at
    least two points besides its start, so no edge is a closed line."""
    ring = path[0] == path[-1]
    out: list[list[int]] = []
    anchor = 0
    i = 1
    n = len(path)
    while i < n - 1:
        j = i + 1
        a, b = P[path[anchor]], P[path[j]]
        if not all(_within(P[path[k]], a, b, tol) for k in range(anchor + 1, j)):
            out.append(path[anchor : i + 1])
            anchor = i
        i += 1
    out.append(path[anchor:])
    if ring and len(out) < 3:
        out = _thirds(path)
    return out


def _thirds(path: list[int]) -> list[list[int]]:
    """A closed path cut in three by its points, as evenly as its points allow."""
    n = len(path) - 1
    i, j = max(1, n // 3), max(2, (2 * n) // 3)
    return [path[: i + 1], path[i : j + 1], path[j:]]


def _within(p: Vec, a: Vec, b: Vec, tol: float) -> bool:
    ab = _sub(b, a)
    L2 = _dot(ab, ab)
    if L2 <= 0.0:
        return False
    s = _dot(_sub(p, a), ab) / L2
    if s <= 0.0 or s >= 1.0:
        return False
    foot = (a[0] + s * ab[0], a[1] + s * ab[1], a[2] + s * ab[2])
    return math.dist(p, foot) <= tol


def _loops(runs: list[tuple[int, int]], normal: Vec, P: list[Vec], clock) -> list[list[int]]:
    """The face's boundary sides joined into loops of mesh points, the face on the left of
    each. Where a loop meets itself at a point, the way on is the side that turns least
    to the right, which keeps each loop from crossing itself."""
    out: dict[int, list[int]] = {}
    for u, v in runs:
        out.setdefault(u, []).append(v)
    x_axis = _cross(normal, (1.0, 0.0, 0.0))
    if _norm(x_axis) < 0.5:
        x_axis = _cross(normal, (0.0, 1.0, 0.0))
    nx = _norm(x_axis)
    x_axis = (x_axis[0] / nx, x_axis[1] / nx, x_axis[2] / nx)
    y_axis = _cross(normal, x_axis)

    def angle(d: Vec) -> float:
        return math.atan2(_dot(d, y_axis), _dot(d, x_axis))

    def turn(prev: int, cur: int, nxt: int) -> float:  # clockwise from the way back, (0, 2 pi]
        a = (angle(_sub(P[prev], P[cur])) - angle(_sub(P[nxt], P[cur]))) % (2.0 * math.pi)
        return a or 2.0 * math.pi

    loops = []
    left = len(runs)
    while left:
        start = next(u for u, vs in out.items() if vs)
        loop = [start]
        prev, cur = start, out[start].pop()
        left -= 1
        while cur != start:
            clock.tick()
            nexts = out.get(cur)
            if not nexts or left <= 0:
                raise GeometryRefused("a face's boundary does not close")
            loop.append(cur)
            if len(nexts) == 1:
                nxt = nexts.pop()
            else:
                best = min(range(len(nexts)), key=lambda k, p=prev, c=cur, ns=nexts: turn(p, c, ns[k]))
                nxt = nexts.pop(best)
            left -= 1
            prev, cur = cur, nxt
        loops.append(loop)
    return loops


def _fins(loop: list[int], corners: set[int], edges: list[list[int]], along) -> list[tuple[int, str]]:
    """A loop of mesh points as fins: ``(edge, sense)`` round the loop, sense ``+`` where
    the fin runs the way its edge does."""
    n = len(loop)
    start = next((i for i, v in enumerate(loop) if v in corners), None)
    if start is None:
        raise GeometryRefused("a face's loop has no corner")
    pts = loop[start:] + loop[:start]
    fins: list[tuple[int, str]] = []
    i = 0
    while i < n:
        a, b = pts[i], pts[(i + 1) % n]
        found = along.get((a, b))
        if found is None:
            raise GeometryRefused("a face's side has no edge")
        e, forward = found
        path = edges[e] if forward else edges[e][::-1]
        if any(pts[(i + k) % n] != path[k] for k in range(len(path) - 1)) or i + len(path) - 1 > n:
            raise GeometryRefused("a face's loop leaves its edge")
        fins.append((e, "+" if forward else "-"))
        i += len(path) - 1
    return fins


__all__ = ["FaceLimit", "MeshBodies", "MeshPiece", "mesh_bodies"]
