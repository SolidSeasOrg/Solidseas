"""A part read from triangles, as the drawing reads it (``docs/drawings/meshes.md``).

An STL, 3MF, OBJ, PLY, OFF, glTF or AMF file holds triangles, not faces, and a
drawing is made from faces and edges (:class:`~.facegraph.BrepModel`). The faces
are found in the triangles:

1. The triangles are welded at their corners. An edge whose two triangles turn
   by more than :data:`CREASE_DEGREES` is a crease, the mesh's sharp edge, and
   the creases split the mesh into smooth areas.
2. Triangles that lie in one plane and join edge to edge are a planar piece.
3. A smooth area of several pieces is fitted whole as one cylinder, cone, sphere or
   torus when its corners lie on one, as most of a CAD part's do (a hole, a boss,
   an O-ring groove). Otherwise each piece in turn seeds a cylinder, a cone, a
   sphere and a torus, each grown over the free pieces next to it whose corners lie
   on it, and the largest is kept. A fit is kept only with evidence
   (:meth:`_Fitter._accept`): enough corners for its degrees of freedom, corners
   that step evenly round its axis and, for a cylinder, stand in rulings along it or
   in rings round it; a torus's corners stand at four points of its cross section
   or more. CAD programs write each corner on the exact surface, so a hole's
   diameter is read from its corners about as closely as the file's numbers allow.
   A torus's axis is the line its pieces' normals all meet
   (:func:`_revolution_axis`), or one found already (a fillet at a shaft's
   shoulder shares the shaft's), refined on the corners when an uneven
   tessellation gives it only roughly (:func:`_refine_torus`).
4. What is left of a smooth area is a plane beside a fitted face or of four
   coplanar triangles, else a face of triangles alone
   (:class:`~.facegraph.OtherSurface` ``MESH``). A face of triangles is drawn by
   its silhouette and is never dimensioned. An area that fits nothing for
   :data:`GIVE_UP` seeds in a row is left as triangles, as a sculpted one is.

Plane normals and axes within :data:`SNAP_RADIANS` of a frame axis are put on it,
and coaxial cylinders, cones and tori share one axis, so a counterbore and its bore
are recognised as one hole and a shaft's fillets as part of its turned profile.

The edges are the chains of triangle sides between two faces, from where three
faces meet to the next: a line between two planes; a circle where a plane, a
cylinder, a cone, a sphere or a torus meets another face round its axis, or where
the chain's points lie on one; else the chain of points. A chain along a crease is
convex or concave as the triangles turn; a chain between two smooth faces is
tangent when their normals agree within :data:`TANGENT_DEGREES` (a face of
triangles always is).

Every number is the file's: nothing here makes the part more exact than its
triangles, which is why such a drawing is for reference only.
"""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from dataclasses import dataclass, field

from ..errors import InvalidArgumentError
from .facegraph import (
    Body,
    BrepModel,
    Cone,
    Curve,
    Cylinder,
    Edge,
    Face,
    OtherSurface,
    Plane,
    Sphere,
    Torus,
    Vertex,
    _axis_groups,
    _edge_signature,
    _face_signature,
    _vkey,
    merge,
)
from .limits import DEFAULT_LIMITS, DrawingLimits

Vec3 = tuple[float, float, float]

CREASE_DEGREES = 40.0  # triangles turning by more meet at a sharp edge
TANGENT_DEGREES = 1.0  # two fitted faces meet tangent when their normals agree within this
FIT_FRACTION = 1e-5  # of the larger of the diagonal and the furthest corner: a corner "on" a surface
SNAP_RADIANS = 1e-5  # a direction this close to a frame axis is put on it
COAXIAL_RADIANS = 1e-4  # revolved faces whose axes agree this closely share one
PLANE_SHARE = 5e-4  # of the body's area: a plane left in a smooth area stays a plane
MIN_PIECES = 3  # planar pieces a cylinder, cone or sphere needs, so a fit is evidence
MIN_TURN = 20.0  # degrees a fitted face's normals turn through, unless it is its whole area
GIVE_UP = 300  # seeds in a row that fit nothing before the rest of an area is left as triangles
# corners a fit needs: three more than the surface has degrees of freedom, since a
# cylinder (five) passes through any five points and a cone (six) through any six
EVIDENCE = {"cylinder": 8, "cone": 9, "sphere": 7, "torus": 10}
SQUARE = 0.05  # |cos| of a piece's normal to a trial axis: square to it, for a cylinder
# points a torus's cross section is seen at, one more than a circle needs: a cylinder and a
# little of the fillet beside it lie on some large circle through three of them
SECTIONS = 4
MAX_RADIUS = 20.0  # diagonals: a fit larger than this is a flat face, not a curved one
MESH = "MESH"


# --------------------------------------------------------------------------- vectors


def _sub(a, b) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, k) -> Vec3:
    return (a[0] * k, a[1] * k, a[2] * k)


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a) -> float:
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def _unit(a) -> Vec3:
    n = _norm(a)
    return (a[0] / n, a[1] / n, a[2] / n) if n else (0.0, 0.0, 0.0)


def _snap(v: Vec3) -> Vec3:
    """``v`` (a unit vector) on the frame axis it lies within :data:`SNAP_RADIANS` of."""
    k = max(range(3), key=lambda i: abs(v[i]))
    off = math.sqrt(sum(v[i] * v[i] for i in range(3) if i != k))
    if off <= SNAP_RADIANS:
        out = [0.0, 0.0, 0.0]
        out[k] = 1.0 if v[k] > 0 else -1.0
        return (out[0], out[1], out[2])
    return v


def _across(axis: Vec3) -> tuple[Vec3, Vec3]:
    """Two unit vectors square to ``axis`` and to each other: ``x`` from the frame axis
    least along it, ``y`` = axis x ``x``."""
    k = min(range(3), key=lambda i: abs(axis[i]))
    e = [0.0, 0.0, 0.0]
    e[k] = 1.0
    x = _unit(_cross(_cross(axis, (e[0], e[1], e[2])), axis))
    return x, _cross(axis, x)


def _solve(rows: list[list[float]], rhs: list[float]) -> list[float] | None:
    """The solution of a small square system by elimination with pivoting, or None
    when it is singular."""
    n = len(rhs)
    m = [list(r) + [b] for r, b in zip(rows, rhs, strict=True)]
    scale = max((abs(v) for r in rows for v in r), default=0.0) or 1.0
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        if abs(m[p][c]) <= 1e-13 * scale:
            return None
        m[c], m[p] = m[p], m[c]
        for r in range(c + 1, n):
            f = m[r][c] / m[c][c]
            if f:
                for k in range(c, n + 1):
                    m[r][k] -= f * m[c][k]
    out = [0.0] * n
    for r in range(n - 1, -1, -1):
        out[r] = (m[r][n] - sum(m[r][k] * out[k] for k in range(r + 1, n))) / m[r][r]
    return out


def _least_squares(design: list[list[float]], values: list[float]) -> list[float] | None:
    """The least-squares solution of ``design @ x = values`` by the normal equations."""
    n = len(design[0])
    ata = [[0.0] * n for _ in range(n)]
    atb = [0.0] * n
    for row, v in zip(design, values, strict=True):
        for i in range(n):
            ri = row[i]
            atb[i] += ri * v
            for j in range(i, n):
                ata[i][j] += ri * row[j]
    for i in range(n):
        for j in range(i):
            ata[i][j] = ata[j][i]
    return _solve(ata, atb)


def _circle(points: Sequence[tuple[float, float]]) -> tuple[float, float, float] | None:
    """The circle (centre x, centre y, radius) through 2D points by least squares, the
    points taken about their mean so the fit keeps its digits; None for fewer than
    three or points on a line."""
    if len(points) < 3:
        return None
    mx = sum(p[0] for p in points) / len(points)
    my = sum(p[1] for p in points) / len(points)
    design = [[p[0] - mx, p[1] - my, 1.0] for p in points]
    values = [(p[0] - mx) ** 2 + (p[1] - my) ** 2 for p in points]
    s = _least_squares(design, values)
    if s is None:
        return None
    cx, cy = s[0] / 2.0, s[1] / 2.0
    r2 = s[2] + cx * cx + cy * cy
    if not r2 > 0.0:
        return None
    return cx + mx, cy + my, math.sqrt(r2)


def _null_direction(normals: Sequence[tuple[Vec3, float]]) -> Vec3 | None:
    """The direction square to every normal (weighted): the null vector of their
    scatter, as the cross product of its two most independent rows."""
    m = [[0.0] * 3 for _ in range(3)]
    for n, w in normals:
        for i in range(3):
            for j in range(3):
                m[i][j] += w * n[i] * n[j]
    rows = [(m[0][0], m[0][1], m[0][2]), (m[1][0], m[1][1], m[1][2]), (m[2][0], m[2][1], m[2][2])]
    best = max((_cross(rows[i], rows[j]) for i, j in ((0, 1), (0, 2), (1, 2))), key=_norm)
    return _unit(best) if _norm(best) > 0.0 else None


def _eigen3(m: Sequence[Sequence[float]]) -> list[tuple[float, Vec3]]:
    """The eigenvalues and unit eigenvectors of a symmetric 3 by 3 matrix, smallest
    first, by Jacobi rotations."""
    a = [list(row) for row in m]
    v = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    for _sweep in range(60):
        off = a[0][1] ** 2 + a[0][2] ** 2 + a[1][2] ** 2
        if off <= 1e-32 * (a[0][0] ** 2 + a[1][1] ** 2 + a[2][2] ** 2) or off == 0.0:
            break
        for p, q in ((0, 1), (0, 2), (1, 2)):
            if a[p][q] == 0.0:
                continue
            theta = (a[q][q] - a[p][p]) / (2.0 * a[p][q])
            t = (1.0 if theta >= 0.0 else -1.0) / (abs(theta) + math.sqrt(theta * theta + 1.0))
            c = 1.0 / math.sqrt(t * t + 1.0)
            s = t * c
            for k in range(3):
                a[k][p], a[k][q] = c * a[k][p] - s * a[k][q], s * a[k][p] + c * a[k][q]
            for k in range(3):
                a[p][k], a[q][k] = c * a[p][k] - s * a[q][k], s * a[p][k] + c * a[q][k]
            for k in range(3):
                v[k][p], v[k][q] = c * v[k][p] - s * v[k][q], s * v[k][p] + c * v[k][q]
    pairs = [(a[i][i], _unit((v[0][i], v[1][i], v[2][i]))) for i in range(3)]
    return sorted(pairs, key=lambda e: e[0])


def _inverse3(m: Sequence[Sequence[float]]) -> list[list[float]] | None:
    """The inverse of a 3 by 3 matrix, or None when it is all but singular."""
    (a, b, c), (d, e, f), (g, h, i) = m
    co = [e * i - f * h, -(d * i - f * g), d * h - e * g]
    det = a * co[0] + b * co[1] + c * co[2]
    scale = max(abs(x) for row in m for x in row) or 1.0
    if abs(det) <= 1e-12 * scale**3:
        return None
    return [
        [co[0] / det, -(b * i - c * h) / det, (b * f - c * e) / det],
        [co[1] / det, (a * i - c * g) / det, -(a * f - c * d) / det],
        [co[2] / det, -(a * h - b * g) / det, (a * e - b * d) / det],
    ]


def _refine_torus(
    axis: Vec3, centre: Vec3, major: float, minor: float, pts: Sequence[Vec3], delta: float
) -> tuple[Vec3, Vec3, float, float] | None:
    """A torus near the one given that every point lies within ``delta`` of, by
    Gauss-Newton steps on the points' distances from it: the axis tilted and moved
    square to itself, the centre moved along it and both radii changed. ``(axis,
    centre, major, minor)``, or None when the steps do not bring every point on."""
    a, c, big, small = _unit(axis), centre, major, minor
    for _step in range(12):
        u, v = _across(a)
        rows: list[list[float]] = []
        res: list[float] = []
        worst = 0.0
        for q in pts:
            rel = _sub(q, c)
            h = _dot(rel, a)
            w = _sub(rel, _mul(a, h))
            rho = _norm(w)
            if rho <= 0.0:
                return None
            e = _mul(w, 1.0 / rho)
            dr, dh = rho - big, h
            d = math.hypot(dr, dh)
            if d <= 0.0:
                return None
            f = d - small
            worst = max(worst, abs(f))
            gr, gh = dr / d, dh / d
            eu, ev, ru, rv = _dot(e, u), _dot(e, v), _dot(rel, u), _dot(rel, v)
            # tilt by u and v, move by u and v, move along the axis, major, minor
            rows.append([gr * -h * eu + gh * ru, gr * -h * ev + gh * rv, -gr * eu, -gr * ev, -gh, -gr, -1.0])
            res.append(-f)
        if worst <= delta:
            return a, c, big, small
        step = _least_squares(rows, res)
        if step is None:
            return None
        ta, tb, mu, mv, mh, dbig, dsmall = step
        a = _unit(_add(a, _add(_mul(u, ta), _mul(v, tb))))
        c = _add(_add(c, _add(_mul(u, mu), _mul(v, mv))), _mul(a, mh))
        big += dbig
        small += dsmall
    return None


def _revolution_axis(lines: Sequence[tuple[Vec3, Vec3]]) -> tuple[Vec3, Vec3] | None:
    """The axis that the lines ``(point, unit direction)`` all meet, by least squares:
    every normal of a surface of revolution meets its axis, so the normals of the
    pieces of a torus give it (and those of coaxial cylinders, cones and the planes
    square to the axis agree). In Pluecker coordinates the axis ``(a, m)`` meets a line
    ``(d, c x d)`` when ``a.(c x d) + d.m = 0``; ``m`` is solved for in terms of ``a``
    and ``a`` is the least eigenvector of what remains. ``(point, direction)``, or None
    when the lines do not fix one: their directions lie in one plane (a cylinder's), or
    a second line meets them about as well (they pass through one point, as a sphere's
    do, or lie in one plane)."""
    if len(lines) < 5:
        return None
    n = len(lines)
    m0 = (
        sum(c[0] for c, _d in lines) / n,
        sum(c[1] for c, _d in lines) / n,
        sum(c[2] for c, _d in lines) / n,
    )
    size = max(_norm(_sub(c, m0)) for c, _d in lines) or 1.0
    A = [[0.0] * 3 for _ in range(3)]
    B = [[0.0] * 3 for _ in range(3)]
    C = [[0.0] * 3 for _ in range(3)]
    for c, d in lines:
        mo = _cross(_mul(_sub(c, m0), 1.0 / size), d)
        for i in range(3):
            for j in range(3):
                A[i][j] += mo[i] * mo[j]
                B[i][j] += mo[i] * d[j]
                C[i][j] += d[i] * d[j]
    if _eigen3(C)[0][0] <= 1e-6 * n:
        return None  # the directions lie in a plane: a cylinder, or flat
    Ci = _inverse3(C)
    if Ci is None:
        return None
    # what remains for a: A - B C^-1 B^T
    BCi = [[sum(B[i][k] * Ci[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    S = [[A[i][j] - sum(BCi[i][k] * B[j][k] for k in range(3)) for j in range(3)] for i in range(3)]
    (l0, a), (l1, _a1), _rest = _eigen3(S)
    if not l1 > 1e-9 * n or l0 > 0.02 * l1:
        return None  # a second line meets them about as well
    m = [-sum(Ci[i][k] * sum(B[j][k] * a[j] for j in range(3)) for k in range(3)) for i in range(3)]
    foot = _cross(a, (m[0], m[1], m[2]))  # the axis's point nearest the lines' mean
    return _add(m0, _mul(foot, size)), a


# --------------------------------------------------------------------------- the mesh


@dataclass
class _Mesh:
    """A welded mesh and what the faces are found from."""

    P: list[Vec3]
    T: list[tuple[int, int, int]]
    N: list[Vec3]  # each triangle's unit normal, by its winding
    A: list[float]  # each triangle's area
    edges: dict[tuple[int, int], list[int]]  # each side (sorted corners) and its triangles
    crease: set[tuple[int, int]]
    thin: list[bool]  # a sliver no taller than the fit tolerance, whose normal means nothing
    delta: float
    diagonal: float
    closed: bool


def _weld(positions: Sequence[float], triangles: Sequence[int], placement=None) -> tuple[list, list]:
    """Corners of equal coordinates made one (an STL repeats each at every triangle),
    and triangles that lose a corner or their area left out."""
    raw = [(positions[i], positions[i + 1], positions[i + 2]) for i in range(0, len(positions) - 2, 3)]
    if placement is not None:
        raw = [placement.apply(p) for p in raw]
    if not raw:
        return [], []
    lo = [min(p[i] for p in raw) for i in range(3)]
    hi = [max(p[i] for p in raw) for i in range(3)]
    quantum = max(math.dist(lo, hi) * 1e-9, 1e-15)
    index: dict[tuple[int, int, int], int] = {}
    P: list[Vec3] = []
    remap = []
    for p in raw:
        key = (round(p[0] / quantum), round(p[1] / quantum), round(p[2] / quantum))
        k = index.get(key)
        if k is None:
            k = index[key] = len(P)
            P.append(p)
        remap.append(k)
    T = []
    seen: set[tuple[int, int, int]] = set()
    n = len(remap)
    for k in range(0, len(triangles) - 2, 3):
        ia, ib, ic = triangles[k], triangles[k + 1], triangles[k + 2]
        if ia >= n or ib >= n or ic >= n:
            continue
        a, b, c = remap[ia], remap[ib], remap[ic]
        if a == b or b == c or a == c:
            continue
        key3 = (a, b, c) if a < b and a < c else ((b, c, a) if b < c else (c, a, b))
        if key3 in seen:
            continue  # the same triangle twice
        seen.add(key3)
        if _norm(_cross(_sub(P[b], P[a]), _sub(P[c], P[a]))) <= 0.0:
            continue
        T.append((a, b, c))
    return P, T


def _mesh(P: list[Vec3], T: list[tuple[int, int, int]]) -> _Mesh:
    N, A = [], []
    for a, b, c in T:
        cr = _cross(_sub(P[b], P[a]), _sub(P[c], P[a]))
        n = _norm(cr)
        N.append(_mul(cr, 1.0 / n))
        A.append(0.5 * n)
    edges: dict[tuple[int, int], list[int]] = {}
    forward: dict[tuple[int, int], int] = {}
    for t, (a, b, c) in enumerate(T):
        for u, v in ((a, b), (b, c), (c, a)):
            key = (u, v) if u < v else (v, u)
            edges.setdefault(key, []).append(t)
            forward[(u, v)] = forward.get((u, v), 0) + 1
    used = {v for t in T for v in t}
    pts = [P[v] for v in used] or [(0.0, 0.0, 0.0)]
    lo = [min(p[i] for p in pts) for i in range(3)]
    hi = [max(p[i] for p in pts) for i in range(3)]
    diagonal = math.dist(lo, hi)
    reach = max(max(abs(v) for v in lo), max(abs(v) for v in hi))
    delta = max(diagonal, reach) * FIT_FRACTION or 1e-12
    thin = []
    for (a, b, c), area in zip(T, A, strict=True):
        longest = max(math.dist(P[a], P[b]), math.dist(P[b], P[c]), math.dist(P[c], P[a]))
        thin.append(2.0 * area <= delta * longest)
    closed = bool(T)
    cos_crease = math.cos(math.radians(CREASE_DEGREES))
    crease = set()
    for key, tris in edges.items():
        if len(tris) != 2:
            crease.add(key)
            closed = False
            continue
        if forward.get(key, 0) != 1 or forward.get((key[1], key[0]), 0) != 1:
            closed = False  # two triangles that wind the same way along it
        t0, t1 = tris
        if not thin[t0] and not thin[t1] and _dot(N[t0], N[t1]) < cos_crease:
            crease.add(key)
    return _Mesh(P, T, N, A, edges, crease, thin, delta, diagonal, closed)


def _sides(t: tuple[int, int, int]):
    a, b, c = t
    for u, v, w in ((a, b, c), (b, c, a), (c, a, b)):
        yield ((u, v) if u < v else (v, u)), w


def _other(mesh: _Mesh, key, t: int) -> int | None:
    tris = mesh.edges[key]
    if len(tris) != 2:
        return None
    return tris[1] if tris[0] == t else tris[0]


# --------------------------------------------------------------------------- pieces and areas


def _pieces(mesh: _Mesh) -> list[list[int]]:
    """The planar pieces: triangles joined edge to edge whose corners all lie within
    the fit tolerance of the plane of the largest of them, largest first."""
    P, T, N = mesh.P, mesh.T, mesh.N
    of = [-1] * len(T)
    out: list[list[int]] = []
    for seed in sorted(range(len(T)), key=lambda t: -mesh.A[t]):
        if of[seed] >= 0:
            continue
        k = len(out)
        n = N[seed]
        d = _dot(n, P[T[seed][0]])
        of[seed] = k
        members = [seed]
        stack = [seed]
        while stack:
            t = stack.pop()
            for key, _w in _sides(T[t]):
                if key in mesh.crease:
                    continue
                o = _other(mesh, key, t)
                if o is None or of[o] >= 0 or (_dot(N[o], n) <= 0.0 and not mesh.thin[o]):
                    continue
                w = next(v for v in T[o] if v != key[0] and v != key[1])
                if abs(_dot(n, P[w]) - d) > mesh.delta:
                    continue
                of[o] = k
                members.append(o)
                stack.append(o)
        out.append(members)
    return out


def _areas(mesh: _Mesh, piece_of: list[int], n_pieces: int) -> list[int]:
    """Each piece's smooth area: pieces joined across sides that are not creases."""
    parent = list(range(n_pieces))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for key, tris in mesh.edges.items():
        if key in mesh.crease or len(tris) != 2:
            continue
        a, b = find(piece_of[tris[0]]), find(piece_of[tris[1]])
        if a != b:
            parent[max(a, b)] = min(a, b)
    return [find(i) for i in range(n_pieces)]


# --------------------------------------------------------------------------- fitting


@dataclass
class _Fit:
    kind: str  # plane, cylinder, cone, sphere or other
    pieces: list[int]
    # plane: normal, offset; cylinder: axis, point, radius; cone: axis, point, radius,
    # slope (radius grows by it along the axis); sphere: centre, radius; torus: axis,
    # centre, radius (the major), minor
    axis: Vec3 = (0.0, 0.0, 1.0)
    point: Vec3 = (0.0, 0.0, 0.0)
    radius: float = 0.0
    slope: float = 0.0
    minor: float = 0.0
    offset: float = 0.0
    concave: bool = False
    surface: object = None


def _on(surf: tuple, p: Vec3, delta: float) -> bool:
    """Whether ``p`` lies within ``delta`` of a fitted surface ``(kind, axis, point,
    radius, slope)``: a cylinder (slope 0) or cone round its axis through ``point``,
    whose radius there is ``radius``; a sphere about ``point``; a torus about its centre
    ``point``, whose fifth item is its minor radius."""
    kind, axis, point, radius, slope = surf
    rel = _sub(p, point)
    if kind == "sphere":
        return abs(_norm(rel) - radius) <= delta
    h = _dot(rel, axis)
    rho = _norm(_sub(rel, _mul(axis, h)))
    if kind == "torus":
        return abs(math.hypot(rho - radius, h) - slope) <= delta
    return abs(rho - (radius + slope * h)) <= delta


def _fit_of(surf: tuple, members: list[int]) -> _Fit:
    kind, axis, point, radius, slope = surf
    if kind == "torus":
        return _Fit(kind, list(members), axis, point, radius, minor=slope)
    return _Fit(kind, list(members), axis, point, radius, slope)


class _Fitter:
    """The cylinders, cones and spheres of the smooth areas, grown piece by piece. From
    each seed every kind is grown as far as the corners allow and the largest kept, so
    a cone is not taken for the short cylinders that fit stretches of it; a fit is
    kept only with evidence (:meth:`_accept`)."""

    def __init__(self, mesh: _Mesh, pieces: list[list[int]], deadline: float) -> None:
        self.mesh = mesh
        self.pieces = pieces
        self.deadline = deadline
        self.adjacent: dict[int, set[int]] = {}
        self.axes: list[tuple[Vec3, Vec3]] = []  # (point, direction) of each revolved face found
        self.verts = [sorted({v for t in p for v in mesh.T[t]}) for p in pieces]
        self.normal = []
        self.area = []
        for p in pieces:
            s = (0.0, 0.0, 0.0)
            area = 0.0
            for t in p:
                s = _add(s, _mul(mesh.N[t], mesh.A[t]))
                area += mesh.A[t]
            self.normal.append(_unit(s))
            self.area.append(area)
        self._centres: dict[int, Vec3] = {}
        self.tried = 0
        self.stopped = False  # the deadline passed while faces were looked for

    def centre(self, r: int) -> Vec3:
        """Piece ``r``'s centre of area, found when first asked for."""
        got = self._centres.get(r)
        if got is None:
            mesh = self.mesh
            c = (0.0, 0.0, 0.0)
            for t in self.pieces[r]:
                a, b, d = mesh.T[t]
                c = _add(c, _mul(_add(_add(mesh.P[a], mesh.P[b]), mesh.P[d]), mesh.A[t] / 3.0))
            area = self.area[r]
            first = mesh.P[mesh.T[self.pieces[r][0]][0]]
            got = self._centres[r] = _mul(c, 1.0 / area) if area > 0.0 else first
        return got

    def late(self) -> bool:
        self.tried += 1
        if not self.tried % 64 and time.perf_counter() > self.deadline:
            self.stopped = True
        return self.stopped

    def _points(self, members: list[int]) -> list[Vec3]:
        P = self.mesh.P
        return list({v: P[v] for r in members for v in self.verts[r]}.values())

    def _normals(self, members: list[int]) -> list[tuple[Vec3, float]]:
        return [(self.mesh.N[t], self.mesh.A[t]) for r in members for t in self.pieces[r]]

    def _rings(self, axis: Vec3, pts: Sequence[Vec3]) -> int:
        """How many distinct heights along ``axis`` the points stand at."""
        heights = sorted(_dot(p, axis) for p in pts)
        rings = 1 if heights else 0
        for a, b in zip(heights, heights[1:], strict=False):
            if b - a > self.mesh.delta:
                rings += 1
        return rings

    # the surface through a set of pieces' corners --------------------------------
    def cylinder(self, axis: Vec3 | None, members: list[int]) -> tuple | None:
        """The cylinder through the members' corners about their own axis (the direction
        square to their normals) or else ``axis``, or None."""
        for a in (_null_direction(self._normals(members)), axis):
            if a is None:
                continue
            x, y = _across(a)
            flat = [(_dot(p, x), _dot(p, y)) for p in self._points(members)]
            c = _circle(flat)
            if c is None or c[2] > MAX_RADIUS * self.mesh.diagonal:
                continue
            cx, cy, radius = c
            delta = self.mesh.delta
            if any(abs(math.hypot(px - cx, py - cy) - radius) > delta for px, py in flat):
                continue
            distinct: list[tuple[float, float]] = []
            for q in flat:
                if all(math.hypot(q[0] - o[0], q[1] - o[1]) > delta for o in distinct):
                    distinct.append(q)
                    if len(distinct) >= 4:
                        break
            if len(distinct) < 4:
                continue  # three points lie on some circle: no evidence
            return ("cylinder", a, _add(_mul(x, cx), _mul(y, cy)), radius, 0.0)
        return None

    def cone(self, axis: Vec3 | None, members: list[int]) -> tuple | None:
        """The cone through the members' corners about their own axis (their normals
        lie on a cone round it) or else ``axis``, or None."""
        weighted = self._normals(members)
        total = sum(w for _n, w in weighted) or 1.0
        mean = (
            sum(n[0] * w for n, w in weighted) / total,
            sum(n[1] * w for n, w in weighted) / total,
            sum(n[2] * w for n, w in weighted) / total,
        )
        own = _null_direction([(_sub(n, mean), w) for n, w in weighted])
        for a in (own, axis):
            if a is not None:
                got = self._cone_about(a, members)
                if got is not None:
                    return got
        return None

    def _cone_about(self, axis: Vec3, members: list[int]) -> tuple | None:
        x, y = _across(axis)
        flat = [(_dot(p, x), _dot(p, y), _dot(p, axis)) for p in self._points(members)]
        if len(flat) < 5:  # four on a circle and an apex is the least that shows a cone
            return None
        delta = self.mesh.delta
        h0 = sum(p[2] for p in flat) / len(flat)
        heights = sorted(p[2] - h0 for p in flat)
        rings: list[list[float]] = []
        for h in heights:
            if rings and h - rings[-1][-1] <= delta:
                rings[-1].append(h)
            else:
                rings.append([h])
        if len(rings) < 2:
            return None
        if len(rings) == 2:
            fits = []
            for ring in rings:
                lo, hi = ring[0] - delta / 2, ring[-1] + delta / 2
                level = [p for p in flat if lo <= p[2] - h0 <= hi]
                mx = sum(p[0] for p in level) / len(level)
                my = sum(p[1] for p in level) / len(level)
                if all(math.hypot(p[0] - mx, p[1] - my) <= delta for p in level):
                    c = (mx, my, 0.0)  # the apex
                else:
                    c = _circle([(p[0], p[1]) for p in level]) if len(level) >= 3 else None
                if c is None:
                    return None
                fits.append((c, sum(p[2] - h0 for p in level) / len(level)))
            (c0, h_a), (c1, h_b) = fits
            if math.hypot(c0[0] - c1[0], c0[1] - c1[1]) > delta or abs(h_b - h_a) <= delta:
                return None
            cx, cy = (c0[0] + c1[0]) / 2.0, (c0[1] + c1[1]) / 2.0
            slope = (c1[2] - c0[2]) / (h_b - h_a)
            r0 = c0[2] - slope * h_a
        else:
            design = [[p[0], p[1], 1.0, p[2] - h0, (p[2] - h0) ** 2] for p in flat]
            values = [p[0] * p[0] + p[1] * p[1] for p in flat]
            s = _least_squares(design, values)
            if s is None or s[4] < 0.0:
                return None
            cx, cy = s[0] / 2.0, s[1] / 2.0
            r0sq = cx * cx + cy * cy + s[2]
            if not r0sq > 0.0:
                return None
            r0 = math.sqrt(r0sq)
            slope = s[3] / (2.0 * r0)
        if abs(slope) < 1e-3 or abs(slope) > 1e3 or r0 > MAX_RADIUS * self.mesh.diagonal:
            return None
        for px, py, ph in flat:
            if abs(math.hypot(px - cx, py - cy) - (r0 + slope * (ph - h0))) > delta:
                return None
        return ("cone", axis, _add(_add(_mul(x, cx), _mul(y, cy)), _mul(axis, h0)), r0, slope)

    def sphere(self, _axis, members: list[int]) -> tuple | None:
        pts = self._points(members)
        if len(pts) < 6:
            return None
        m = tuple(sum(p[i] for p in pts) / len(pts) for i in range(3))
        rel = [_sub(p, m) for p in pts]
        s = _least_squares([[q[0], q[1], q[2], 1.0] for q in rel], [_dot(q, q) for q in rel])
        if s is None:
            return None
        c = (s[0] / 2.0, s[1] / 2.0, s[2] / 2.0)
        r2 = s[3] + _dot(c, c)
        if not r2 > 0.0:
            return None
        radius = math.sqrt(r2)
        if radius > MAX_RADIUS * self.mesh.diagonal:
            return None
        if any(abs(_norm(_sub(q, c)) - radius) > self.mesh.delta for q in rel):
            return None
        return ("sphere", (0.0, 0.0, 1.0), _add(c, m), radius, 0.0)

    def _lines(self, members: list[int]) -> list[tuple[Vec3, Vec3]]:
        """Each member's normal line, through its centre of area."""
        return [(self.centre(r), self.normal[r]) for r in members]

    def _half(self, axis: Vec3, point: Vec3, pts: Sequence[Vec3]) -> list[tuple[float, float]]:
        """The points in the half plane through the axis: (distance from it, height)."""
        out = []
        for q in pts:
            rel = _sub(q, point)
            h = _dot(rel, axis)
            out.append((_norm(_sub(rel, _mul(axis, h))), h))
        return out

    def _distinct(self, half: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
        """The points of ``half`` more than the fit tolerance from each other, found in a
        grid of that size."""
        delta = self.mesh.delta
        cells: dict[tuple[int, int], list[tuple[float, float]]] = {}
        out: list[tuple[float, float]] = []
        for q in half:
            i, j = math.floor(q[0] / delta), math.floor(q[1] / delta)
            near = (o for a in (i - 1, i, i + 1) for b in (j - 1, j, j + 1) for o in cells.get((a, b), ()))
            if all(math.hypot(q[0] - o[0], q[1] - o[1]) > delta for o in near):
                out.append(q)
                cells.setdefault((i, j), []).append(q)
        return out

    def torus(self, axis: Vec3 | None, members: list[int], point: Vec3 | None = None) -> tuple | None:
        """The torus through the members' corners about the line ``axis`` through
        ``point`` (a torus grown so far), else about the axis their normals meet, or None.
        In the half plane through its axis a torus is a circle off the axis: the distance
        of its centre from the axis is the major radius and its own radius the minor."""
        pts = self._points(members)
        if len(pts) < EVIDENCE["torus"]:
            return None
        if axis is not None and point is not None:
            got = self._torus_about(axis, point, pts)
            if got is not None:
                return got
        own = _revolution_axis(self._lines(members)) if len(members) >= 5 else None
        return self._torus_about(own[1], own[0], pts) if own is not None else None

    def _torus_about(self, axis: Vec3, point: Vec3, pts: Sequence[Vec3]) -> tuple | None:
        """The torus about the line through ``point`` along ``axis`` that every one of the
        points lies on, or None."""
        axis = _unit(axis)
        half = self._half(axis, point, pts)
        if len(self._distinct(half)) < SECTIONS:
            return None  # three circles round one axis lie on some torus
        c = _circle(half)
        if c is None:
            return None
        major, height, minor = c
        delta, reach = self.mesh.delta, MAX_RADIUS * self.mesh.diagonal
        if major <= delta or minor <= delta or major > reach or minor > reach:
            return None  # on the axis it is a sphere; flat beyond reach
        worst = max(abs(math.hypot(rho - major, h - height) - minor) for rho, h in half)
        if worst > delta:
            if worst > 0.05 * minor:
                return None
            # the axis came from normals, which an uneven tessellation gives only roughly
            got = _refine_torus(axis, _add(point, _mul(axis, height)), major, minor, pts, delta)
            if got is None:
                return None
            axis, centre, major, minor = got
            if major <= delta or minor <= delta or major > reach or minor > reach:
                return None
            return ("torus", axis, centre, major, minor)
        return ("torus", axis, _add(point, _mul(axis, height)), major, minor)

    def _torus_from(self, r: int, pool: list[int], axis: Vec3, point: Vec3) -> tuple | None:
        """A torus about the given axis line through piece ``r`` and those of ``pool``
        that lie on it with it. A piece of a tessellated torus holds two circles of its
        cross section, so the third comes from a neighbour across it; the circle through
        the three that the most of the pool lies on is taken, and refitted to all of it."""
        axis = _unit(axis)
        delta = self.mesh.delta
        P = self.mesh.P
        own = {q: self._distinct(self._half(axis, point, [P[v] for v in self.verts[q]])) for q in pool}
        base = self._distinct(self._half(axis, point, [P[v] for v in self.verts[r]]))
        if len(base) >= 3:
            trials = [_circle(base)]
        elif len(base) == 2:
            extra = self._distinct([q for k in pool if k != r for q in own[k]])
            trials = [_circle([*base, q]) for q in extra if all(math.dist(q, b) > delta for b in base)]
        else:
            return None
        best = None
        for c in trials:
            if c is None:
                continue
            cr, ch, cm = c
            if cr <= delta or cm <= delta:
                continue
            trial = ("torus", axis, _add(point, _mul(axis, ch)), cr, cm)
            on = [
                k
                for k in pool
                if all(abs(math.hypot(x - cr, y - ch) - cm) <= delta for x, y in own[k])
                and self._facing(trial, k)
            ]
            if r not in on:
                continue
            score = sum(self.area[k] for k in on)
            if best is None or score > best[0]:
                best = (score, on)
        if best is None or len(best[1]) < MIN_PIECES:
            return None
        members = best[1]
        surf = self._torus_about(axis, point, self._points(members))
        return (surf, members) if surf is not None else None

    # growing -------------------------------------------------------------------------
    def _facing(self, surf: tuple, q: int) -> bool:
        """A quick look at piece ``q``'s normal before its corners are tested."""
        kind, axis, point, radius, slope = surf
        if kind in ("sphere", "torus"):
            # a face whose corners all lie on the ring where it meets the surface (a fan
            # across a disc) lies on it by its corners alone: its middle and its normal do not
            rel = _sub(self.centre(q), point)
            if kind == "sphere":
                out, size = rel, radius
            else:
                h = _dot(rel, axis)
                w = _sub(rel, _mul(axis, h))
                rho = _norm(w)
                if rho <= self.mesh.delta:
                    return False
                out, size = _sub(rel, _mul(w, radius / rho)), slope
            far = _norm(out)
            if far <= 0.0 or abs(far - size) > 0.25 * size:
                return False
            return abs(_dot(self.normal[q], _mul(out, 1.0 / far))) >= 0.9
        along = abs(_dot(self.normal[q], axis))
        if kind == "cylinder":
            return along < 0.3
        return abs(along - abs(slope) / math.sqrt(1.0 + slope * slope)) < 0.3

    def grow(self, surf: tuple, members: list[int], free) -> tuple[tuple, list[int]]:
        """``surf`` grown from ``members`` over every free piece next to it whose new
        corners lie on it, fitted again each time its corners double and at the end."""

        def refit(s: tuple, members: list[int]) -> tuple | None:
            if s[0] == "torus":
                return self.torus(s[1], members, s[2])
            return getattr(self, s[0])(s[1], members)

        members = list(members)
        inside = set(members)
        verts = {v for r in members for v in self.verts[r]}
        mark = len(verts)
        P, delta = self.mesh.P, self.mesh.delta
        for _pass in range(2):  # again with the last fit, for pieces an early fit refused
            frontier = list(members)
            tested = set(inside)
            while frontier:
                r = frontier.pop()
                for q in self.adjacent[r]:
                    if q in tested or not free(q):
                        continue
                    tested.add(q)
                    if not self._facing(surf, q):
                        continue
                    new = [v for v in self.verts[q] if v not in verts]
                    if not all(_on(surf, P[v], delta) for v in new):
                        continue
                    members.append(q)
                    inside.add(q)
                    verts.update(new)
                    frontier.append(q)
                    if len(verts) >= 2 * mark:
                        surf = refit(surf, members) or surf
                        mark = len(verts)
            surf = refit(surf, members) or surf
        return surf, members

    def _turn(self, members: list[int]) -> float:
        """How far the members' normals turn, in degrees: from the one furthest from
        their mean to the one furthest from that."""
        ns = [self.normal[r] for r in members]
        total = (sum(n[0] for n in ns), sum(n[1] for n in ns), sum(n[2] for n in ns))
        mean = _unit(total)
        a = min(ns, key=lambda n: _dot(n, mean))
        b = min(ns, key=lambda n: _dot(n, a))
        return math.degrees(math.acos(max(-1.0, min(1.0, _dot(a, b)))))

    def _accept(self, surf: tuple, members: list[int]) -> bool:
        """Whether a grown fit is evidence of its surface: enough pieces, and either the
        whole of its smooth area or turning far enough, a cone standing on three heights
        (any two circles on one axis lie on some cone) and a sphere on three about the
        axis through its patch (any two lie on some sphere)."""
        if len(members) < MIN_PIECES:
            return False
        kind, axis, point, radius, _slope = surf
        pts = self._points(members)
        if len(pts) < EVIDENCE[kind]:
            return False
        if kind == "sphere":
            m = tuple(sum(p[i] for p in pts) / len(pts) for i in range(3))
            pole = _sub(m, point)
            # the axis through its patch, or for a band about its middle (a cylinder's two
            # rings lie on the sphere centred between them) the band's own axis
            band = _unit(pole) if _norm(pole) > 1e-3 * radius else _null_direction(self._normals(members))
            if band is not None and self._rings(band, pts) < 3:
                return False  # two circles on one axis, which lie on some sphere
        elif kind == "torus":
            # an uneven tessellation steps unevenly round the axis; seven degrees of
            # freedom against many corners on the surface are evidence enough
            if not self._round(surf, pts) or (len(pts) < 4 * EVIDENCE[kind] and not self._even(surf, pts)):
                return False
        elif not self._even(surf, pts) or (
            kind == "cylinder" and not (self._ruled(surf, pts) or self._ringed(surf, pts))
        ):
            return False
        inside = set(members)
        if all(q in inside for r in members for q in self.adjacent[r]):
            return True  # its whole smooth area
        if self._turn(members) < MIN_TURN:
            return False
        return kind != "cone" or self._rings(axis, pts) >= 3

    def _even(self, surf: tuple, pts: Sequence[Vec3]) -> bool:
        """Whether the corners step round the axis as a tessellated arc does: the widest
        step (leaving out the gap of an arc that is not whole) is not the only one of its
        size. Any isosceles trapezoid lies on a circle, so a wall with a thin strip on
        either side fits some large cylinder; its one wide step gives it away."""
        _kind, axis, point, _radius, _slope = surf
        x, y = _across(axis)
        angles = []
        for p in pts:
            rel = _sub(p, point)
            u, v = _dot(rel, x), _dot(rel, y)
            if math.hypot(u, v) > self.mesh.delta:  # not a cone's apex
                angles.append(math.atan2(v, u))
        angles.sort()
        if len(angles) < 3:
            return False
        steps = [b - a for a, b in zip(angles, angles[1:], strict=False)]
        steps.append(2.0 * math.pi - angles[-1] + angles[0])
        steps.remove(max(steps))  # the open side, or one step of a whole ring
        widest = max(steps)
        return sum(1 for d in steps if d >= widest / 2.0) >= 2

    def _round(self, surf: tuple, pts: Sequence[Vec3]) -> bool:
        """Whether a torus's corners stand at :data:`SECTIONS` points of its cross section
        or more, stepping round it as a tessellated arc does (as :meth:`_even` asks round
        the axis)."""
        _kind, axis, centre, major, _minor = surf
        sections = self._distinct(self._half(axis, centre, pts))
        if len(sections) < SECTIONS:
            return False
        angles = sorted(math.atan2(h, rho - major) for rho, h in sections)
        steps = [b - a for a, b in zip(angles, angles[1:], strict=False)]
        steps.append(2.0 * math.pi - angles[-1] + angles[0])
        steps.remove(max(steps))  # the open side of the arc, or one step of a whole tube
        widest = max(steps)
        return sum(1 for d in steps if d >= widest / 2.0) >= 2

    def _ringed(self, surf: tuple, pts: Sequence[Vec3]) -> bool:
        """Whether most of the corners stand in rings round the axis, four or more at one
        height: a cylinder between rings of different counts (beside a finely divided
        fillet) is a fan of triangles whose corners do not line up along it."""
        axis = surf[1]
        heights = sorted(_dot(p, axis) for p in pts)
        delta = self.mesh.delta
        rings: list[int] = []
        for i, h in enumerate(heights):
            if i and h - heights[i - 1] <= delta:
                rings[-1] += 1
            else:
                rings.append(1)
        return 4 * sum(n for n in rings if n >= 4) >= 3 * len(heights)

    def _ruled(self, surf: tuple, pts: Sequence[Vec3]) -> bool:
        """Whether most of the corners seen along the axis stand on another at a second
        height, as a tessellated cylinder's do along its rulings. A mirrored sculpted mesh
        has half the freedom its corners suggest, and fits a cylinder lying in its mirror
        plane; its corners do not line up along the axis."""
        _kind, axis, _point, _radius, _slope = surf
        x, y = _across(axis)
        delta = self.mesh.delta
        cells: dict[tuple[int, int], list[tuple[float, float, float]]] = {}
        for p in pts:
            u, v, h = _dot(p, x), _dot(p, y), _dot(p, axis)
            cells.setdefault((round(u / delta), round(v / delta)), []).append((u, v, h))
        seen: set[tuple[int, int]] = set()
        groups = ruled = 0
        for key in cells:
            if key in seen:
                continue
            # the cell and its neighbours, a profile point split across cells by rounding
            near = [
                (key[0] + i, key[1] + j)
                for i in (-1, 0, 1)
                for j in (-1, 0, 1)
                if (key[0] + i, key[1] + j) in cells and (key[0] + i, key[1] + j) not in seen
            ]
            seen.update(near)
            heights = [q[2] for k in near for q in cells[k]]
            groups += 1
            if max(heights) - min(heights) > delta:
                ruled += 1
        return 2 * ruled >= groups

    def candidates(self, r: int, free) -> list[tuple[tuple, list[int]]]:
        """A cylinder, a cone and a sphere grown from piece ``r`` and its free
        neighbours, those that fit at all."""
        near = sorted((q for q in self.adjacent[r] if free(q)), key=lambda q: -self.area[q])[:4]
        out = []
        for q in near:
            a = _cross(self.normal[r], self.normal[q])
            if _norm(a) < 1e-4:
                continue
            a = _unit(a)
            thirds = [
                w
                for w in self.adjacent[r] | self.adjacent[q]
                if w != r and w != q and free(w) and abs(_dot(self.normal[w], a)) < SQUARE
            ]
            got = None
            for w in thirds[:2]:
                surf = self.cylinder(a, [r, q, w])
                if surf is not None:
                    got = self.grow(surf, [r, q, w], free)
                    break
            if got is not None:
                out.append(got)
                break
        # a cone from three pieces' normals, fitted to their corners or, when they hold
        # too few on a circle (a fan of triangles), to the pieces round them
        around = list(dict.fromkeys([r, *near, *(w for q in near for w in self.adjacent[q] if free(w))]))
        tries = 0
        got = None
        for i, q in enumerate(near):
            others = near[i + 1 :] + [w for w in self.adjacent[q] if free(w) and w != r and w not in near]
            for q2 in others:
                tries += 1
                if tries > 6:
                    break
                n1, n2, n3 = self.normal[r], self.normal[q], self.normal[q2]
                a = _cross(_sub(n1, n2), _sub(n2, n3))
                if _norm(a) < 1e-6:
                    continue
                a = _unit(a)
                s = _dot(n1, a)
                if not 0.01 <= abs(s) <= 0.995:
                    continue  # a cylinder, or all but flat
                fourth = [w for w in self.adjacent[q2] if free(w) and w not in (r, q)]
                if fourth and min(abs(_dot(self.normal[w], a) - s) for w in fourth) > SQUARE:
                    continue  # the next piece round does not stand at the same angle
                for seed in ([r, q, q2], around[:10]):
                    surf = self.cone(a, seed)
                    if surf is not None:
                        got = self.grow(surf, seed, free)
                        break
                if got is not None:
                    break
            if got is not None or tries > 6:
                break
        if got is None:  # round an axis found already: a countersink shares its bore's
            for point, a in self._axes_near(around):
                surf = self._cone_about(a, around[:10])
                if surf is not None and self._near_axis(surf, point, a):
                    got = self.grow(surf, around[:10], free)
                    break
        if got is not None:
            out.append(got)
        seed = [r, *near[:2]]
        surf = self.sphere(None, seed) if len(seed) >= 2 else None
        if surf is not None:
            out.append(self.grow(surf, seed, free))
        # a torus round the axis the pieces' normals meet (the planes and cylinders of a
        # turned part agree with it), else round one found already: a fillet at a shoulder
        pool = around[:12]
        lines = []
        own = _revolution_axis(self._lines(pool)) if len(pool) >= 5 else None
        if own is not None:
            lines.append(own)
        lines.extend(self._axes_near(pool, 2))
        for point, a in lines:
            got = self._torus_from(r, pool, a, point)
            if got is not None:
                out.append(self.grow(got[0], got[1], free))
                break
        return out

    def _axes_near(self, members: list[int], count: int = 4) -> list[tuple[Vec3, Vec3]]:
        """The axes found so far nearest the members' corners, ``count`` at most."""
        if not self.axes:
            return []
        pts = self._points(members)
        m = tuple(sum(p[i] for p in pts) / len(pts) for i in range(3))

        def off(item) -> float:
            point, a = item
            rel = _sub(m, point)
            return _norm(_sub(rel, _mul(a, _dot(rel, a))))

        return sorted(self.axes, key=off)[:count]

    def _near_axis(self, surf: tuple, point: Vec3, a: Vec3) -> bool:
        """Whether a surface fitted about direction ``a`` lies on that axis line."""
        rel = _sub(surf[2], point)
        return _norm(_sub(rel, _mul(a, _dot(rel, a)))) <= 10.0 * self.mesh.delta

    def whole(self, members: list[int]) -> tuple | None:
        """The one cylinder, cone or sphere a whole smooth area lies on, if any: most of
        a CAD part's smooth areas are one face bounded by sharp edges (a hole, a
        countersink, a boss), and over the whole face its normals give its axis well."""
        for kind in ("cylinder", "cone", "sphere", "torus"):
            surf = getattr(self, kind)(None, members)
            if surf is None and kind == "cone":
                for point, a in self._axes_near(members):
                    got = self._cone_about(a, members)
                    if got is not None and self._near_axis(got, point, a):
                        surf = got
                        break
            if surf is None and kind == "torus":
                pts = self._points(members)
                for point, a in self._axes_near(members, 2):
                    surf = self._torus_about(a, point, pts)
                    if surf is not None:
                        break
            if surf is not None and self._accept(surf, members):
                return surf
        return None

    # one area ---------------------------------------------------------------------
    def fit_area(self, members: list[int], body_area: float) -> list[_Fit]:
        """The faces of one smooth area of several pieces."""
        owner: dict[int, int] = {}
        fits: list[_Fit] = []

        def free(r: int) -> bool:
            return r not in owner

        def take(fit: _Fit) -> None:
            for r in fit.pieces:
                owner[r] = len(fits)
            fits.append(fit)
            if fit.kind in ("cylinder", "cone", "torus"):
                self.axes.append((fit.point, fit.axis))

        surf = self.whole(members) if len(members) >= MIN_PIECES else None
        if surf is not None:
            take(_fit_of(surf, members))
            return fits
        misses = 0
        for r in sorted(members, key=lambda r: -self.area[r]):
            if not free(r):
                continue
            if self.late() or misses >= GIVE_UP:
                break  # no surface after this many seeds: the rest is sculpted, triangles alone
            best = None
            for surf, got in self.candidates(r, free):
                if not self._accept(surf, got):
                    continue
                area = sum(self.area[x] for x in got)
                if best is None or area > best[0] * (1.0 + 1e-9):
                    best = (area, surf, got)
            if best is None:
                misses += 1
                continue
            misses = 0
            take(_fit_of(best[1], best[2]))
        # what is left: large planes stay planes, the rest joins into faces of triangles
        small = set()
        for r in members:
            if not free(r):
                continue
            # a wall between fillets stays a plane; on a sculpted surface two triangles
            # can be coplanar by its symmetry alone, so a plane there needs more
            beside = any(q in owner and fits[owner[q]].kind != "plane" for q in self.adjacent[r])
            if self.area[r] >= PLANE_SHARE * body_area and len(self.pieces[r]) >= (2 if beside else 4):
                take(_Fit("plane", [r]))
            else:
                small.add(r)
        while small:
            start = small.pop()
            group, stack = [start], [start]
            while stack:
                r = stack.pop()
                for q in self.adjacent[r]:
                    if q in small:
                        small.discard(q)
                        group.append(q)
                        stack.append(q)
            if len(group) == 1 and len(self.pieces[group[0]]) > 1:
                take(_Fit("plane", group))
            else:
                take(_Fit("other", group))
        return fits


# --------------------------------------------------------------------------- surfaces


def _finish(fit: _Fit, fitter: _Fitter) -> None:
    """The fitted face's surface (snapped), and whether it is concave."""
    mesh = fitter.mesh
    tris = [t for r in fit.pieces for t in fitter.pieces[r]]
    if fit.kind == "plane":
        s = (0.0, 0.0, 0.0)
        for t in tris:
            s = _add(s, _mul(mesh.N[t], mesh.A[t]))
        n = _snap(_unit(s))
        verts = {v for t in tris for v in mesh.T[t]}
        fit.axis = n
        fit.offset = sum(_dot(n, mesh.P[v]) for v in verts) / len(verts)
        return
    if fit.kind == "other":
        return
    if fit.kind in ("cylinder", "cone", "torus"):
        fit.axis = _snap(fit.axis)
    votes = 0.0
    for t in tris:
        a, b, c = mesh.T[t]
        centre = _mul(_add(_add(mesh.P[a], mesh.P[b]), mesh.P[c]), 1.0 / 3.0)
        out = _radial(fit, centre)
        votes += mesh.A[t] * _dot(out, mesh.N[t])
    fit.concave = votes < 0.0


def _radial(fit: _Fit, p: Vec3) -> Vec3:
    """The unit normal of a fitted revolved face at ``p`` pointing away from its axis
    (from its centre for a sphere), ignoring which side the material is on."""
    if fit.kind == "sphere":
        return _unit(_sub(p, fit.point))
    rel = _sub(p, fit.point)
    radial = _unit(_sub(rel, _mul(fit.axis, _dot(rel, fit.axis))))
    if fit.kind == "torus":  # from the circle through the middle of its tube
        return _unit(_sub(p, _add(fit.point, _mul(radial, fit.radius))))
    if fit.kind == "cone":
        return _unit(_sub(radial, _mul(fit.axis, fit.slope)))
    return radial


def _normal(fit: _Fit, p: Vec3) -> Vec3:
    if fit.kind == "plane":
        return fit.axis
    n = _radial(fit, p)
    return _mul(n, -1.0) if fit.concave else n


def _coaxial(fits: list[_Fit], delta: float) -> None:
    """Coaxial cylinders, cones and tori share the axis of the largest of them."""
    revolved = [f for f in fits if f.kind in ("cylinder", "cone", "torus")]
    revolved.sort(key=lambda f: -len(f.pieces))
    leaders: list[_Fit] = []
    for f in revolved:
        for lead in leaders:
            if abs(abs(_dot(f.axis, lead.axis)) - 1.0) > COAXIAL_RADIANS**2 / 2.0:
                continue
            rel = _sub(f.point, lead.point)
            off = _sub(rel, _mul(lead.axis, _dot(rel, lead.axis)))
            if _norm(off) > 10.0 * delta:
                continue
            sign = 1.0 if _dot(f.axis, lead.axis) > 0 else -1.0
            f.point = _add(lead.point, _mul(lead.axis, _dot(rel, lead.axis)))
            f.axis = _mul(lead.axis, sign)
            break
        else:
            leaders.append(f)


def _surface(fit: _Fit, verts: Sequence[Vec3]):
    """``(surface, kind)`` of a finished fit, its revolved axis placed at the lowest of
    its corners along the axis."""
    if fit.kind == "plane":
        n = fit.axis
        origin = _mul(n, fit.offset)
        x, y = _across(n)
        return Plane(n, fit.offset, origin, x, y), "plane"
    if fit.kind == "other":
        return OtherSurface(MESH), "other"
    if fit.kind == "sphere":
        return Sphere(fit.point, fit.radius, (0.0, 0.0, 1.0), fit.concave), "sphere"
    if fit.kind == "torus":
        return Torus(fit.point, fit.axis, fit.radius, fit.minor, fit.concave), "torus"
    a = fit.axis
    low = min(_dot(_sub(p, fit.point), a) for p in verts) if verts else 0.0
    point = _add(fit.point, _mul(a, low))
    x, y = _across(a)
    if fit.kind == "cylinder":
        return Cylinder(point, a, fit.radius, x, y, fit.concave), "cylinder"
    radius = fit.radius + fit.slope * low
    apex = _sub(point, _mul(a, radius / fit.slope))
    return Cone(point, a, radius, math.atan(fit.slope), x, y, fit.concave, apex), "cone"


def _gap(fit: _Fit, p: Vec3) -> float:
    """How far ``p`` lies from a fitted cylinder, cone or torus."""
    rel = _sub(p, fit.point)
    h = _dot(rel, fit.axis)
    rho = _norm(_sub(rel, _mul(fit.axis, h)))
    if fit.kind == "torus":
        return abs(math.hypot(rho - fit.radius, h) - fit.minor)
    return abs(rho - (fit.radius + fit.slope * h))


def _uv(surface, p: Vec3) -> tuple[float, float]:
    if isinstance(surface, Plane):
        rel = _sub(p, surface.origin)
        return _dot(rel, surface.x), _dot(rel, surface.y)
    if isinstance(surface, (Cylinder, Cone)):
        rel = _sub(p, surface.point)
        return math.atan2(_dot(rel, surface.y), _dot(rel, surface.x)), _dot(rel, surface.axis)
    if isinstance(surface, Sphere):
        rel = _sub(p, surface.centre)
        r = _norm(rel) or 1.0
        return math.atan2(rel[1], rel[0]), math.asin(max(-1.0, min(1.0, rel[2] / r)))
    if isinstance(surface, Torus):  # round the axis, and round the tube
        x, y = _across(surface.axis)
        rel = _sub(p, surface.centre)
        h = _dot(rel, surface.axis)
        rho = _norm(_sub(rel, _mul(surface.axis, h)))
        return math.atan2(_dot(rel, y), _dot(rel, x)), math.atan2(h, rho - surface.major)
    return 0.0, 0.0


# --------------------------------------------------------------------------- edges


def _line_through(points: Sequence[Vec3], delta: float) -> Curve | None:
    a, b = points[0], points[-1]
    d = _sub(b, a)
    if _norm(d) <= delta:
        return None
    u = _unit(d)
    for p in points[1:-1]:
        rel = _sub(p, a)
        if _norm(_sub(rel, _mul(u, _dot(rel, u)))) > delta:
            return None
    return Curve("line", a, _snap(u))


def _circle_on(points: Sequence[Vec3], axis: Vec3, centre_on: Vec3, delta: float) -> Curve | None:
    """The circle round the axis through ``centre_on`` that the points lie on, or None."""
    hs = [_dot(_sub(p, centre_on), axis) for p in points]
    h = sum(hs) / len(hs)
    if any(abs(v - h) > delta for v in hs):
        return None
    centre = _add(centre_on, _mul(axis, h))
    radii = [_norm(_sub(p, centre)) for p in points]
    r = sum(radii) / len(radii)
    if r <= delta or any(abs(v - r) > delta for v in radii):
        return None
    x = _unit(_sub(points[0], centre))
    return Curve("circle", centre, axis, r, r, x)


def _circle_through(points: Sequence[Vec3], delta: float) -> Curve | None:
    """The circle the points lie on, found from the points alone, or None."""
    if len(points) < 4:
        return None
    m = tuple(sum(p[i] for p in points) / len(points) for i in range(3))
    normal = (0.0, 0.0, 0.0)
    for i in range(len(points) - 1):
        normal = _add(normal, _cross(_sub(points[i], m), _sub(points[i + 1], m)))
    if _norm(normal) <= 0.0:
        return None
    n = _snap(_unit(normal))
    x, y = _across(n)
    c = _circle([(_dot(p, x), _dot(p, y)) for p in points])
    if c is None or c[2] > MAX_RADIUS * delta / FIT_FRACTION:
        return None
    h = _dot(m, n)
    centre = _add(_add(_mul(x, c[0]), _mul(y, c[1])), _mul(n, h))
    return _circle_on(points, n, centre, delta)


def _curve(points: Sequence[Vec3], fa: _Fit | None, fb: _Fit | None, delta: float) -> Curve:
    """The curve of a chain of points between two fitted faces."""
    for f in (fa, fb):
        if f is not None and f.kind in ("cylinder", "cone", "torus"):
            c = _circle_on(points, f.axis, f.point, delta)
            if c is not None:
                return c
    for f in (fa, fb):
        if f is not None and f.kind == "sphere":
            other = fb if f is fa else fa
            if other is not None and other.kind == "plane":
                c = _circle_on(points, other.axis, f.point, delta)
                if c is not None:
                    return c
    line = _line_through(points, delta)
    if line is not None and fa is not None and fb is not None and fa.kind == fb.kind == "plane":
        d = _cross(fa.axis, fb.axis)
        if _norm(d) > 0.0:
            u = _unit(d)
            return Curve("line", points[0], _snap(u if _dot(u, line.direction) > 0 else _mul(u, -1.0)))
    if line is not None:
        return line
    circle = _circle_through(points, delta)
    return circle if circle is not None else Curve("other")


def _params(curve: Curve, points: Sequence[Vec3]) -> tuple[float, ...]:
    if curve.kind == "line":
        return tuple(_dot(_sub(p, curve.point), curve.direction) for p in points)
    if curve.kind == "circle":
        x = curve.x
        y = _cross(curve.direction, x)
        out = []
        for p in points:
            rel = _sub(p, curve.point)
            a = math.atan2(_dot(rel, y), _dot(rel, x))
            while out and a - out[-1] < -math.pi:
                a += 2.0 * math.pi
            while out and a - out[-1] > math.pi:
                a -= 2.0 * math.pi
            out.append(a)
        return tuple(out)
    out = [0.0]
    for i in range(1, len(points)):
        out.append(out[-1] + math.dist(points[i - 1], points[i]))
    return tuple(out)


# --------------------------------------------------------------------------- the model


@dataclass(frozen=True)
class MeshBody:
    """One body of a mesh file for a drawing: its name and the model found in its
    triangles (:func:`model_of_mesh`), body 0 of its own."""

    name: str
    model: BrepModel = field(repr=False, compare=False)
    body_type: str = "solid"


def model_of_mesh(
    positions: Sequence[float],
    triangles: Sequence[int],
    *,
    name: str = "",
    placement=None,
    limits: DrawingLimits = DEFAULT_LIMITS,
    deadline: float | None = None,
) -> BrepModel:
    """The model of one mesh: ``positions`` (x, y, z in metres, flat) and ``triangles``
    (corner indices, flat), placed by ``placement`` when it is given. The triangles
    are counted against ``limits.triangles`` before any work; the faces and edges found
    against theirs. ``deadline`` (a ``time.perf_counter`` value) stops the fitting of
    curved faces when it passes, leaving what is left as faces of triangles."""
    t0 = time.perf_counter()
    n_tri = len(triangles) // 3
    if n_tri > limits.triangles:
        raise limits.too_many("triangles", n_tri)
    P, T = _weld(positions, triangles, placement)
    if not T:
        raise InvalidArgumentError("the mesh has no triangle to draw", detail={"parameter": "bodies"})
    mesh = _mesh(P, T)
    if deadline is None:
        deadline = t0 + limits.seconds_source
    pieces = _pieces(mesh)
    piece_of = [0] * len(T)
    for k, p in enumerate(pieces):
        for t in p:
            piece_of[t] = k
    area_of = _areas(mesh, piece_of, len(pieces))
    adjacent: dict[int, set[int]] = {k: set() for k in range(len(pieces))}
    for key, tris in mesh.edges.items():
        if key in mesh.crease or len(tris) != 2:
            continue
        a, b = piece_of[tris[0]], piece_of[tris[1]]
        if a != b:
            adjacent[a].add(b)
            adjacent[b].add(a)
    fitter = _Fitter(mesh, pieces, deadline)
    fitter.adjacent = adjacent
    by_area: dict[int, list[int]] = {}
    for k, root in enumerate(area_of):
        by_area.setdefault(root, []).append(k)
    body_area = sum(mesh.A)
    fits: list[_Fit] = []
    for members in sorted(by_area.values(), key=len):  # small areas first, before any deadline
        if len(members) == 1:
            fits.append(_Fit("plane", members))
            continue
        fits.extend(fitter.fit_area(members, body_area))
    for f in fits:
        _finish(f, fitter)
    _coaxial(fits, mesh.delta)
    if len(fits) > limits.faces:
        raise limits.too_many("faces", len(fits))
    model = _build(mesh, fitter, fits, name)
    if len(model.edges) > limits.edges:
        raise limits.too_many("edges", len(model.edges))
    took = {"tessellation": 0.0, "model": time.perf_counter() - t0}
    warnings = model.warnings
    if fitter.stopped:
        warnings += (
            "the time bound for reading the part passed while curved faces were looked for: "
            "the rest are drawn as triangles, without their sizes",
        )
    return BrepModel(**{**model.__dict__, "seconds": took, "warnings": warnings})


def _build(mesh: _Mesh, fitter: _Fitter, fits: list[_Fit], name: str) -> BrepModel:
    P, T = mesh.P, mesh.T
    face_of = [0] * len(T)
    for k, f in enumerate(fits):
        for r in f.pieces:
            for t in fitter.pieces[r]:
                face_of[t] = k
    tris_of: list[list[int]] = [[] for _ in fits]
    for t, k in enumerate(face_of):
        tris_of[k].append(t)

    # each face's surface, corners (a revolved face's corners twice across its seam),
    # normals and (u, v)
    points: list[Vec3] = []
    normals: list[Vec3] = []
    triangles: list[tuple[int, int, int]] = []
    tri_face: list[int] = []
    face_uv: list[tuple[float, ...]] = []
    pre = []
    vertex_normals: dict[int, dict[int, Vec3]] = {}
    sag = 0.0
    for k, f in enumerate(fits):
        tris = tris_of[k]
        corners = sorted({v for t in tris for v in T[t]})
        surface, kind = _surface(f, [P[v] for v in corners])
        v0, t_lo = len(points), len(triangles)
        local: dict[int, int] = {}
        uv: list[float] = []
        mesh_normal: dict[int, Vec3] = {}
        if kind == "other":
            for t in tris:
                for v in T[t]:
                    mesh_normal[v] = _add(mesh_normal.get(v, (0.0, 0.0, 0.0)), _mul(mesh.N[t], mesh.A[t]))
            for v, n in mesh_normal.items():
                mesh_normal[v] = _unit(n)
            vertex_normals[k] = mesh_normal
        for v in corners:
            local[v] = len(points)
            p = P[v]
            points.append(p)
            normals.append(mesh_normal[v] if kind == "other" else _normal(f, p))
            u, w = _uv(surface, p)
            uv.extend((u, w))
        seam: dict[int, int] = {}
        revolved = kind in ("cylinder", "cone", "torus")
        for t in tris:
            corner = [local[v] for v in T[t]]
            if revolved:
                us = [uv[2 * (c - v0)] for c in corner]
                if max(us) - min(us) > math.pi:
                    for i, c in enumerate(corner):
                        if us[i] < 0.0:
                            twin = seam.get(c)
                            if twin is None:
                                twin = seam[c] = len(points)
                                points.append(points[c])
                                normals.append(normals[c])
                                uv.extend((uv[2 * (c - v0)] + 2.0 * math.pi, uv[2 * (c - v0) + 1]))
                            corner[i] = twin
                a, b, c = T[t]
                sag = max(sag, _gap(f, _mul(_add(_add(P[a], P[b]), P[c]), 1.0 / 3.0)))
            triangles.append((corner[0], corner[1], corner[2]))
            tri_face.append(k)
        face_uv.append(tuple(uv))
        area = sum(mesh.A[t] for t in tris)
        ps = points[v0:]
        box = (
            (min(p[0] for p in ps), min(p[1] for p in ps), min(p[2] for p in ps)),
            (max(p[0] for p in ps), max(p[1] for p in ps), max(p[2] for p in ps)),
        )
        pre.append((k, kind, surface, area, box, (v0, len(points)), (t_lo, len(triangles))))

    lo = tuple(min(p[i] for p in points) for i in range(3))
    hi = tuple(max(p[i] for p in points) for i in range(3))
    diagonal = math.dist(lo, hi)
    tol = max(diagonal * 1e-6, 1e-9)

    # the sides between faces, as chains from where three faces meet
    def group_of(key) -> tuple:
        return tuple(sorted({face_of[t] for t in mesh.edges[key]}))

    border: dict[tuple[int, int], tuple] = {}
    for key, tris in mesh.edges.items():
        if len(tris) == 2 and face_of[tris[0]] == face_of[tris[1]]:
            continue
        border[key] = group_of(key)
    at: dict[int, list[tuple[int, int]]] = {}
    for key in border:
        at.setdefault(key[0], []).append(key)
        at.setdefault(key[1], []).append(key)
    corner_at = set()
    for v, keys_here in at.items():
        if len(keys_here) != 2 or border[keys_here[0]] != border[keys_here[1]]:
            corner_at.add(v)
    used: set[tuple[int, int]] = set()
    chains: list[tuple[list[int], tuple, bool]] = []

    def walk(start: int, key) -> list[int]:
        chain = [start]
        v = start
        group = border[key]
        while True:
            used.add(key)
            v = key[1] if key[0] == v else key[0]
            chain.append(v)
            if v in corner_at or v == start:
                return chain
            nxt = next((k for k in at[v] if k not in used and border[k] == group), None)
            if nxt is None:
                return chain
            key = nxt

    for v in sorted(corner_at):
        for key in at[v]:
            if key not in used:
                chain = walk(v, key)
                chains.append((chain, border[key], False))
    for key in border:
        if key not in used:
            chain = walk(key[0], key)
            chains.append((chain, border[key], chain[0] == chain[-1]))

    edges: dict[tuple[int, int], Edge] = {}
    edge_of_side: dict[tuple[int, int, int], tuple[int, int]] = {}
    neighbours: dict[int, set[int]] = {k: set() for k in range(len(fits))}
    at_vertex: dict[tuple[int, int, int], tuple[Vec3, set[int], list]] = {}
    cos_tangent = math.cos(math.radians(TANGENT_DEGREES))
    for n, (chain, fs, ring) in enumerate(chains, 1):
        key = (0, n)
        sides_of_chain = [
            (chain[i], chain[i + 1]) if chain[i] < chain[i + 1] else (chain[i + 1], chain[i])
            for i in range(len(chain) - 1)
        ]
        sharp = any(side in mesh.crease for side in sides_of_chain)
        pts = tuple(P[v] for v in chain)
        sides = fs if len(fs) <= 2 else fs[:2]
        fa = fits[sides[0]]
        fb = fits[sides[1]] if len(sides) == 2 else None
        curve = _curve(pts, fa, fb, mesh.delta)
        side_normals = []
        for s in sides:
            f = fits[s]
            if f.kind == "other":
                at_corner = vertex_normals[s]
                side_normals.append(tuple(at_corner.get(v, (math.nan, math.nan, math.nan)) for v in chain))
            else:
                side_normals.append(tuple(_normal(f, p) for p in pts))
        kind = _edge_kind(mesh, chain, sides, sharp, fits, side_normals, face_of, cos_tangent)
        length = sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
        ends = None if ring else (pts[0], pts[-1])
        edges[key] = Edge(
            key,
            0,
            n,
            curve,
            pts,
            _params(curve, pts),
            tuple(sides),
            tuple(side_normals),
            length,
            kind,
            _edge_signature(curve, pts, length, tol),
            ends,
        )
        for i in range(len(chain) - 1):
            u, v = chain[i], chain[i + 1]
            side = (u, v) if u < v else (v, u)
            for s in fs:
                edge_of_side.setdefault((side[0], side[1], s), key)
        for s in sides:
            for o in sides:
                if o != s:
                    neighbours[s].add(o)
        if ends is not None:
            for p in ends:
                entry = at_vertex.setdefault(_vkey(p), (p, set(), []))
                entry[1].update(sides)
                entry[2].append(key)
    vertices = tuple(Vertex(p, tuple(sorted(fs)), tuple(ks)) for p, fs, ks in at_vertex.values())

    faces = []
    for k, kind, surface, area, box, vrange, trange in pre:
        loops = _loops(mesh, tris_of[k], k, face_of, edge_of_side)
        faces.append(
            Face(
                k,
                0,
                k + 1,
                kind,
                surface,
                1,
                area,
                box,
                loops,
                vrange,
                trange,
                _face_signature(kind, surface, box, area, tol),
                tuple(sorted(neighbours[k])),
            )
        )
    volume = 0.0
    for a, b, c in T:
        volume += _dot(P[a], _cross(P[b], P[c])) / 6.0
    closed = mesh.closed
    chord = max(sag, mesh.delta)
    if any(f.kind == "other" for f in fits):
        chord = max(chord, mesh.diagonal * 1e-3)
    body = Body(0, name or "Body1", "solid" if closed else "sheet", tuple(range(len(faces))), volume)
    return BrepModel(
        name=name,
        bodies=(body,),
        faces=tuple(faces),
        edges=edges,
        vertices=vertices,
        axis_groups=_axis_groups(faces, tol),
        points=tuple(points),
        normals=tuple(normals),
        triangles=tuple(triangles),
        tri_face=tuple(tri_face),
        face_uv=tuple(face_uv),
        box=(lo, hi),
        diagonal=diagonal,
        tolerance=tol,
        chord=chord,
        closed=closed,
        skipped=(),
        warnings=() if closed else ("the mesh is not closed: hidden lines and sections may be wrong",),
    )


def _edge_kind(mesh, chain, sides, sharp, fits, side_normals, face_of, cos_tangent) -> str:
    if len(sides) < 2:
        return "open"
    fa, fb = fits[sides[0]], fits[sides[1]]
    if not sharp:
        if fa.kind == "other" or fb.kind == "other":
            return "tangent"
        pairs = [
            (a, b) for a, b in zip(side_normals[0], side_normals[1], strict=True) if not math.isnan(a[0])
        ]
        if pairs and all(_dot(a, b) >= cos_tangent for a, b in pairs):
            return "tangent"
    # convex when the triangle on side 1 turns away behind side 0's triangle, tried from
    # the middle of the chain out, past slivers whose normal means nothing
    m = (len(chain) - 1) // 2
    order = sorted(range(len(chain) - 1), key=lambda i: abs(i - m))
    for i in order[:64]:
        u, v = chain[i], chain[i + 1]
        key = (u, v) if u < v else (v, u)
        tris = mesh.edges.get(key, [])
        t0 = next((t for t in tris if face_of[t] == sides[0]), None)
        t1 = next((t for t in tris if face_of[t] == sides[1]), None)
        if t0 is None or t1 is None or mesh.thin[t0] or mesh.thin[t1]:
            continue
        w = next(x for x in mesh.T[t1] if x != u and x != v)
        return "convex" if _dot(_sub(mesh.P[w], mesh.P[u]), mesh.N[t0]) < 0.0 else "concave"
    return "convex"


def _loops(mesh: _Mesh, tris: list[int], k: int, face_of, edge_of_side) -> tuple:
    """The face's boundary as rings of edge keys: its triangles' sides that border another
    face (or none), chained corner to corner."""
    out_of: dict[int, list[int]] = {}
    for t in tris:
        a, b, c = mesh.T[t]
        for u, v in ((a, b), (b, c), (c, a)):
            key = (u, v) if u < v else (v, u)
            ts = mesh.edges[key]
            if len(ts) == 2 and face_of[ts[0]] == face_of[ts[1]] == k:
                continue
            out_of.setdefault(u, []).append(v)
    loops = []
    while out_of:
        start = next(iter(out_of))
        ring: list[tuple[int, int]] = []
        u = start
        for _ in range(len(mesh.T) * 3 + 1):
            nxt = out_of.get(u)
            if not nxt:
                break
            v = nxt.pop()
            if not nxt:
                del out_of[u]
            side = (u, v) if u < v else (v, u)
            key = edge_of_side.get((side[0], side[1], k))
            if key is not None and (not ring or ring[-1] != key):
                ring.append(key)
            u = v
            if u == start:
                break
        while len(ring) > 1 and ring[0] == ring[-1]:
            ring.pop()
        if ring:
            loops.append(tuple(ring))
    return tuple(loops)


def models_of(bodies: Sequence[MeshBody], *, name: str = "") -> BrepModel:
    """One model of a mesh file's chosen bodies, body ``k`` being ``bodies[k]``."""
    if not bodies:
        raise InvalidArgumentError("there is no body to draw", detail={"parameter": "bodies"})
    models = []
    for b in bodies:
        m = b.model
        models.append(
            BrepModel(
                **{
                    **m.__dict__,
                    "bodies": tuple(Body(x.index, b.name, x.type, x.faces, x.volume) for x in m.bodies),
                }
            )
        )
    return merge(models, name=name)


def sizes(model: BrepModel) -> list[float]:
    """The lengths of the model's straight edges and the diameters of its circles: the
    sizes a unit is guessed from."""
    out = []
    for e in model.edges.values():
        if e.curve.kind == "line" and e.ends is not None:
            out.append(math.dist(*e.ends))
        elif e.curve.kind == "circle":
            out.append(2.0 * e.curve.radius)
    return out


__all__ = ["CREASE_DEGREES", "MeshBody", "model_of_mesh", "models_of", "sizes"]
