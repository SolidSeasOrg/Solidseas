"""Parts' tessellations kept on disk from one run to the next (provisional).

:class:`DiskTessellationCache` is a :class:`solidseas.tesscache.TessellationCache` that
also keeps each entry in a folder, so a command run again, or a batch of drawings of
assemblies that share parts, tessellates each part once. ``solidseas drawing new`` uses
one by default (``--no-cache`` turns it off), and :func:`solidseas.geometry.display_geometry`
takes one as ``brep_cache`` like the in-memory cache.

**Where.** ``tessellations`` in SolidSeas' cache folder
(:func:`solidseas.catalog.store.cache_dir`: ``SOLIDSEAS_CACHE_DIR`` when set, else
``%LOCALAPPDATA%\\SolidSeas`` on Windows and ``$XDG_CACHE_HOME/solidseas`` elsewhere),
one file an entry in a folder named for the first two hex digits of its name. Folders
are made owner-only on Linux and macOS, and a folder that is a link, or that another
account could replace, is not used.

**Keys.** An entry is named by the SHA-256 of its key as the in-memory cache keys it
(the part document's digest, the configuration, the body for a drawing's entry and the
settings that change the triangles) and the SolidSeas version, so a new version never
reads an older one's triangles. The file holds the key's text too, and an entry whose
key is not the one asked for is not used.

**Size.** At most ``max_disk_bytes`` (:data:`DEFAULT_DISK_BYTES`) together. A hit marks
its file as used now; when a write takes the folder over the bound, the least recently
used files go until it is under nine tenths of it. Several runs writing at once may each
pass the bound briefly before one of them trims it.

**Format.** A file is untrusted when read. It starts with :data:`MAGIC`, the format
version (:data:`FORMAT`), the entry's kind, the length of what follows and its SHA-256;
then a JSON header of at most :data:`MAX_META_BYTES` and a list of arrays, each its type
code, its count and its bytes, little-endian. The file's size is checked before it is
read, every count against the bytes left before an array is made, and the header and
arrays against each other (lengths, ranges and every index) before an entry is built.
Nothing is unpickled. A file that fails any check is deleted and the part tessellated
again; one written by a newer format is left alone.

**Writes** go to a temporary name in the entry's folder and are renamed over the final
name, so a run reading the folder while another writes it sees a whole entry or none.
Nothing here raises for the disk: a folder that cannot be made, a full disk or a file
that cannot be read leaves the entry to memory alone, and :attr:`DiskTessellationCache.problem`
says why the folder is not used.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import stat
import struct
import sys
import time
from array import array
from typing import Any

from . import __version__
from .errors import InvalidArgumentError, ReaderWarning
from .formats.solidworks.mesh import FaceTess, Mesh
from .tesscache import DEFAULT_MAX_BYTES, CachedBody, CachedTessellation, TessellationCache

MAGIC = b"SSTC"
FORMAT = 1
KIND_DISPLAY, KIND_BODY = 1, 2
SUFFIX = ".tess"
FOLDER = "tessellations"
DEFAULT_DISK_BYTES = 1 << 30
# What one file may hold: an entry larger than this is neither written nor read.
MAX_ENTRY_BYTES = 512 << 20
MAX_META_BYTES = 4 << 20
MAX_ARRAYS = 32
# A temporary file older than this was left by a run that stopped while writing.
STALE_SECONDS = 3600.0
TRIM_TO = 0.9
_HEAD = struct.Struct("<4sHBxQ32s")
_ARRAY = struct.Struct("<c3xQ")
# The array types an entry holds, with the bytes of each item.
_ITEMS = {"f": 4, "d": 8, "I": 4, "i": 4, "q": 8, "Q": 8}
_SUPPORTED = all(array(t).itemsize == n for t, n in _ITEMS.items())
_SWAP = sys.byteorder != "little"


class BadEntry(Exception):
    """A cache file that is not a whole, consistent entry of this format."""


class NewerEntry(Exception):
    """A cache file of a newer format than this SolidSeas reads."""


def default_folder() -> str:
    """``tessellations`` in SolidSeas' cache folder. Nothing is made."""
    from .catalog.store import cache_dir

    return os.path.join(cache_dir(), FOLDER)


# --------------------------------------------------------------------------- keys


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("not finite")
        return value
    if isinstance(value, (tuple, list)):
        return [_plain(v) for v in value]
    raise ValueError(f"a {type(value).__name__} in a key")


def key_text(key: tuple) -> str | None:
    """The key as canonical text (JSON of nested lists, floats as Python writes them so
    they read back exactly), or None for a key holding something else, which stays in
    memory alone."""
    try:
        return json.dumps(_plain(key), separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (ValueError, TypeError, RecursionError):
        return None


def file_name(text: str) -> str:
    """The hex SHA-256 an entry's file is named by: of the SolidSeas version and the key."""
    return hashlib.sha256(f"solidseas {__version__} tessellation\n{text}".encode()).hexdigest()


# --------------------------------------------------------------------------- writing


def _bytes(a: array) -> bytes:
    if _SWAP:
        a = array(a.typecode, a)
        a.byteswap()
    return a.tobytes()


def _mesh_arrays(mesh: Mesh) -> list[array]:
    table = array("q")
    lengths = array("Q")
    strips = array("q")
    for f in mesh.faces:
        has_normals = int(bool(f.has_normals))
        table.extend((f.offset, f.first_vertex, f.n_vertices, f.first_triangle, f.n_triangles, has_normals))
        lengths.append(len(f.strips))
        strips.extend(f.strips)
    return [
        array("f", mesh.positions),
        array("f", mesh.normals),
        array("I", mesh.triangles),
        table,
        lengths,
        strips,
    ]


def _warnings(ws) -> list | None:
    if ws is None:
        return None
    return [[w.code, w.message, w.stream] if isinstance(w, ReaderWarning) else ["", str(w), None] for w in ws]


def _detail_arrays(detail) -> list[array]:
    uv_lengths, uv = array("Q"), array("d")
    for a in detail.face_uv:
        uv_lengths.append(len(a))
        uv.extend(a)
    table, faces = array("q"), array("q")
    points, params, normals, vertices = array("d"), array("d"), array("d"), array("i")
    for (body, node), e in detail.edges.items():
        n = len(e.params)
        if len(e.points) != 3 * n or len(e.normals) != len(e.faces) or len(e.vertices) != len(e.faces):
            raise ValueError("an edge's samples do not line up")
        if any(len(a) != 3 * n for a in e.normals) or any(len(a) != n for a in e.vertices):
            raise ValueError("an edge's samples do not line up")
        table.extend((body, node, n, len(e.faces)))
        faces.extend(e.faces)
        points.extend(e.points)
        params.extend(e.params)
        for a in e.normals:
            normals.extend(a)
        for a in e.vertices:
            vertices.extend(a)
    return [
        array("d", detail.points),
        array("d", detail.normals),
        uv_lengths,
        uv,
        table,
        faces,
        points,
        params,
        normals,
        vertices,
    ]


def encode(text: str, entry: Any) -> bytes | None:
    """``entry`` (a :class:`CachedTessellation` or a :class:`CachedBody`) as a file of
    :data:`FORMAT` under the key ``text``; None for an entry this format does not hold."""
    try:
        if isinstance(entry, CachedTessellation):
            kind = KIND_DISPLAY
            m = entry.mesh
            meta = {
                "configuration": entry.configuration,
                "stream": entry.stream,
                "warnings": _warnings(entry.warnings),
                "chord_m": entry.chord_m,
                "mesh_stream": m.stream,
                "dropped_degenerate": m.dropped_degenerate,
                "welded": entry.welded is not None,
            }
            welded = entry.welded or (array("d"), array("I"))
            arrays = [*_mesh_arrays(m), array("d", welded[0]), array("I", welded[1])]
        elif isinstance(entry, CachedBody):
            kind = KIND_BODY
            t = entry.tessellation
            m = t.mesh
            meta = {
                "configuration": t.configuration,
                "bodies": list(t.bodies),
                "chord_m": t.chord_m,
                "angle_deg": t.angle_deg,
                "counts": dict(t.counts),
                "skipped": [[s.body, s.face, s.surface, s.reason, s.detail] for s in t.skipped],
                "reasons": dict(t.reasons),
                "closed": t.closed,
                "truncated": list(t.truncated),
                "warnings": _warnings(t.warnings),
                "seconds": t.seconds,
                "checks": dict(t.checks),
                "mesh_stream": m.stream,
                "dropped_degenerate": m.dropped_degenerate,
                "detail": t.detail is not None,
            }
            ids = array("q")
            for body, node in t.face_ids:
                ids.extend((body, node))
            detail = _detail_arrays(t.detail) if t.detail is not None else [array(c) for c in "ddQdqqdddi"]
            welded = array("d")
            for p in t._points:
                welded.extend(p)
            shells = array("q", t.face_shells)
            arrays = [*_mesh_arrays(m), ids, shells, *detail, welded, array("I", t._triangles)]
        else:
            return None
        meta = {"key": text, "solidseas": __version__, **meta}
        head = json.dumps(meta, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")
    except (ValueError, TypeError, OverflowError, AttributeError):
        return None
    if len(head) > MAX_META_BYTES:
        return None
    parts = [struct.pack("<I", len(head)), head, struct.pack("<I", len(arrays))]
    for a in arrays:
        parts.append(_ARRAY.pack(a.typecode.encode("ascii"), len(a)))
        parts.append(_bytes(a))
    payload = b"".join(parts)
    return _HEAD.pack(MAGIC, FORMAT, kind, len(payload), hashlib.sha256(payload).digest()) + payload


# --------------------------------------------------------------------------- reading


def _need(ok: bool, why: str) -> None:
    if not ok:
        raise BadEntry(why)


def _arrays(payload: bytes, at: int, types: str) -> list[array]:
    (count,) = struct.unpack_from("<I", payload, at)
    at += 4
    _need(count == len(types) and count <= MAX_ARRAYS, "the entry holds other arrays")
    out = []
    for code in types:
        _need(at + _ARRAY.size <= len(payload), "an array runs past the end")
        tc, n = _ARRAY.unpack_from(payload, at)
        at += _ARRAY.size
        _need(tc == code.encode("ascii"), "an array has another type")
        size = n * _ITEMS[code]
        _need(size <= len(payload) - at, "an array runs past the end")  # before it is made
        a = array(code)
        a.frombytes(payload[at : at + size])
        if _SWAP:
            a.byteswap()
        out.append(a)
        at += size
    _need(at == len(payload), "the entry has bytes after its arrays")
    return out


def _text(v: Any, none: bool = False) -> Any:
    _need(isinstance(v, str) or (none and v is None), "a text field is not text")
    return v


def _number(v: Any) -> float:
    _need(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v), "a number is not one")
    return float(v)


def _whole(v: Any) -> int:
    _need(isinstance(v, int) and not isinstance(v, bool), "a count is not a whole number")
    return v


def _counts(v: Any) -> dict[str, int]:
    _need(isinstance(v, dict), "counts are not a mapping")
    return {_text(k): _whole(n) for k, n in v.items()}


def _read_warnings(v: Any, none: bool = False) -> tuple[ReaderWarning, ...] | None:
    if v is None and none:
        return None
    _need(isinstance(v, list), "warnings are not a list")
    out = []
    for w in v:
        _need(isinstance(w, list) and len(w) == 3, "a warning is not one")
        out.append(ReaderWarning(_text(w[0]), _text(w[1]), _text(w[2], none=True)))
    return tuple(out)


def _mesh(meta: dict, arrays: list[array]) -> Mesh:
    positions, normals, triangles, table, lengths, strips = arrays
    _need(len(positions) % 3 == 0 and len(normals) in (0, len(positions)), "the mesh's vertices are uneven")
    _need(len(triangles) % 3 == 0, "the mesh's triangles are uneven")
    n_vertices, n_triangles = len(positions) // 3, len(triangles) // 3
    _need(not triangles or max(triangles) < n_vertices, "a triangle names a vertex the mesh lacks")
    _need(len(table) % 6 == 0 and len(lengths) == len(table) // 6, "the mesh's faces are uneven")
    _need(sum(lengths) == len(strips), "the mesh's strips are uneven")
    m = Mesh(_text(meta.get("mesh_stream")))
    m.positions, m.normals, m.triangles = positions, normals, triangles
    m.dropped_degenerate = _whole(meta.get("dropped_degenerate"))
    faces = []
    at = 0
    for k, n_strips in enumerate(lengths):
        offset, v0, nv, t0, nt, has_normals = table[6 * k : 6 * k + 6]
        _need(0 <= v0 and 0 <= nv and v0 + nv <= n_vertices, "a face's vertices lie outside the mesh")
        _need(0 <= t0 and 0 <= nt and t0 + nt <= n_triangles, "a face's triangles lie outside the mesh")
        _need(has_normals in (0, 1), "a face's normals flag is not one")
        faces.append(FaceTess(offset, v0, nv, t0, nt, tuple(strips[at : at + n_strips]), bool(has_normals)))
        at += n_strips
    m.faces = faces
    return m


def _display(meta: dict, arrays: list[array]) -> CachedTessellation:
    mesh = _mesh(meta, arrays[:6])
    positions, triangles = arrays[6:]
    welded = None
    if meta.get("welded") is True:
        _need(len(positions) % 3 == 0 and len(triangles) % 3 == 0, "the welded mesh is uneven")
        _need(not triangles or max(triangles) < len(positions) // 3, "a welded triangle names no vertex")
        welded = (positions, triangles)
    else:
        _need(meta.get("welded") is False and not positions and not triangles, "the welded mesh is unasked")
    return CachedTessellation(
        _text(meta.get("configuration"), none=True),
        _text(meta.get("stream"), none=True),
        mesh,
        _read_warnings(meta.get("warnings"), none=True),
        _number(meta.get("chord_m")),
        welded,
    )


def _body(meta: dict, arrays: list[array]):
    from .tessellate import EdgeDetail, SkippedFace, TessDetail, Tessellation

    mesh = _mesh(meta, arrays[:6])
    ids, shells = arrays[6:8]
    d_points, d_normals, uv_lengths, uv, table = arrays[8:13]
    e_faces, e_points, e_params, e_normals, e_vertices = arrays[13:18]
    welded, welded_triangles = arrays[18:20]
    n_faces = len(mesh.faces)
    n_vertices = len(mesh.positions) // 3
    _need(len(ids) == 2 * n_faces, "the face ids do not match the faces")
    _need(len(shells) in (0, n_faces), "the face shells do not match the faces")
    detail = None
    if meta.get("detail") is True:
        _need(len(d_points) == len(d_normals) == len(mesh.positions), "the detail is uneven")
        _need(len(uv_lengths) == n_faces and sum(uv_lengths) == len(uv), "the faces' (u, v) are uneven")
        face_uv = []
        at = 0
        for f, n in zip(mesh.faces, uv_lengths, strict=True):
            _need(n == 2 * f.n_vertices, "a face's (u, v) do not match its vertices")
            face_uv.append(uv[at : at + n])
            at += n
        _need(len(table) % 4 == 0, "the edges are uneven")
        n_edges = len(table) // 4
        sizes = [(table[4 * k + 2], table[4 * k + 3]) for k in range(n_edges)]
        _need(all(n >= 0 and f >= 0 for n, f in sizes), "an edge has a negative count")
        _need(sum(f for _n, f in sizes) == len(e_faces), "the edges' faces are uneven")
        _need(sum(3 * n for n, _f in sizes) == len(e_points), "the edges' samples are uneven")
        _need(sum(n for n, _f in sizes) == len(e_params), "the edges' parameters are uneven")
        _need(sum(3 * n * f for n, f in sizes) == len(e_normals), "the edges' normals are uneven")
        _need(sum(n * f for n, f in sizes) == len(e_vertices), "the edges' vertices are uneven")
        inside = not e_vertices or (min(e_vertices) >= -1 and max(e_vertices) < n_vertices)
        _need(inside, "an edge names a vertex the mesh lacks")
        edges = {}
        af = ap = an = av = 0
        for k, (n, f) in enumerate(sizes):
            key = (table[4 * k], table[4 * k + 1])
            _need(key not in edges, "an edge is listed twice")
            edges[key] = EdgeDetail(
                e_points[3 * ap : 3 * (ap + n)],
                e_params[ap : ap + n],
                tuple(e_faces[af : af + f]),
                tuple(e_normals[an + 3 * n * j : an + 3 * n * (j + 1)] for j in range(f)),
                tuple(e_vertices[av + n * j : av + n * (j + 1)] for j in range(f)),
            )
            af, ap, an, av = af + f, ap + n, an + 3 * n * f, av + n * f
        detail = TessDetail(edges, tuple(face_uv), d_points, d_normals)
    else:
        _need(meta.get("detail") is False, "the detail flag is not one")
        _need(not any(arrays[8:18]), "the entry holds detail it was made without")
    _need(len(welded) % 3 == 0 and len(welded_triangles) % 3 == 0, "the shared vertices are uneven")
    _need(
        not welded_triangles or max(welded_triangles) < len(welded) // 3, "a shared triangle names no vertex"
    )
    points = [(welded[i], welded[i + 1], welded[i + 2]) for i in range(0, len(welded), 3)]
    skipped = meta.get("skipped")
    _need(isinstance(skipped, list), "the skipped faces are not a list")
    faces_skipped = []
    for s in skipped:
        _need(isinstance(s, list) and len(s) == 5, "a skipped face is not one")
        faces_skipped.append(SkippedFace(_text(s[0]), _whole(s[1]), _text(s[2]), _text(s[3]), _text(s[4])))
    bodies, truncated, closed = meta.get("bodies"), meta.get("truncated"), meta.get("closed")
    _need(isinstance(bodies, list) and isinstance(truncated, list), "a list field is not a list")
    _need(closed is None or isinstance(closed, bool), "closed is not one")
    tess = Tessellation(
        mesh=mesh,
        face_ids=tuple((ids[2 * k], ids[2 * k + 1]) for k in range(n_faces)),
        configuration=_text(meta.get("configuration"), none=True),
        bodies=tuple(_text(b) for b in bodies),
        chord_m=_number(meta.get("chord_m")),
        angle_deg=_number(meta.get("angle_deg")),
        counts=_counts(meta.get("counts")),
        skipped=tuple(faces_skipped),
        reasons=_counts(meta.get("reasons")),
        closed=closed,
        truncated=tuple(_text(t) for t in truncated),
        warnings=_read_warnings(meta.get("warnings")),
        seconds=_number(meta.get("seconds")),
        checks=_counts(meta.get("checks")),
        face_shells=tuple(shells),
        detail=detail,
        _points=points,
        _triangles=welded_triangles,
    )
    return CachedBody(tess)


def decode(data: bytes, text: str) -> Any:
    """The entry a file holds, checked whole (see the module notes) and for the key
    ``text``. Raises :class:`BadEntry` for anything else, :class:`NewerEntry` for a
    newer format."""
    _need(len(data) >= _HEAD.size, "the file is shorter than its header")
    magic, version, kind, length, digest = _HEAD.unpack_from(data, 0)
    _need(magic == MAGIC, "the file is not a tessellation")
    if version > FORMAT:
        raise NewerEntry(version)
    _need(version == FORMAT, "the file is of an older format")
    payload = memoryview(data)[_HEAD.size :]
    _need(length == len(payload), "the file is not as long as its header says")
    _need(hashlib.sha256(payload).digest() == digest, "the file's checksum does not match")
    payload = payload.tobytes()
    _need(len(payload) >= 4, "the file has no header")
    (meta_len,) = struct.unpack_from("<I", payload, 0)
    _need(meta_len <= MAX_META_BYTES and 4 + meta_len + 4 <= len(payload), "the header is too long")
    try:
        meta = json.loads(payload[4 : 4 + meta_len].decode("ascii"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise BadEntry("the header is not JSON") from None
    _need(isinstance(meta, dict), "the header is not a mapping")
    _need(meta.get("key") == text and meta.get("solidseas") == __version__, "the entry is another key's")
    at = 4 + meta_len
    if kind == KIND_DISPLAY:
        return _display(meta, _arrays(payload, at, "ffIqQqdI"))
    _need(kind == KIND_BODY, "the entry is of an unknown kind")
    return _body(meta, _arrays(payload, at, "ffIqQq" + "qq" + "ddQdqqdddi" + "dI"))


# --------------------------------------------------------------------------- the cache


def _flags(*names: str) -> int:
    return sum(getattr(os, n, 0) for n in names)


_READ = _flags("O_RDONLY", "O_BINARY", "O_NOFOLLOW", "O_CLOEXEC")
_CREATE = _flags("O_WRONLY", "O_CREAT", "O_EXCL", "O_BINARY", "O_NOFOLLOW", "O_CLOEXEC")


class DiskTessellationCache(TessellationCache):
    """A :class:`~solidseas.tesscache.TessellationCache` (at most ``max_bytes`` in
    memory) whose entries are also kept in ``folder`` (:func:`default_folder` when
    None), at most ``max_disk_bytes`` there (see the module notes). Beside the in-memory
    cache's counts, ``disk_hits`` (entries read from disk; ``hits`` counts them too),
    ``written``, ``bad`` (files that failed their checks and were deleted), ``evicted``
    (files let go for room) and ``errors`` (reads and writes the disk refused) count
    what the folder did."""

    def __init__(
        self,
        folder: str | os.PathLike | None = None,
        *,
        max_disk_bytes: int = DEFAULT_DISK_BYTES,
        max_bytes: int = DEFAULT_MAX_BYTES,
    ) -> None:
        super().__init__(max_bytes)
        if isinstance(max_disk_bytes, bool) or not isinstance(max_disk_bytes, int) or max_disk_bytes < 0:
            raise InvalidArgumentError(
                "max_disk_bytes must be a whole number of at least 0", detail={"parameter": "max_disk_bytes"}
            )
        self.folder = os.path.abspath(os.fspath(folder) if folder is not None else default_folder())
        self.max_disk_bytes = max_disk_bytes
        self.max_entry_bytes = min(MAX_ENTRY_BYTES, max_disk_bytes)
        self.problem: str | None = None
        if not _SUPPORTED:
            self.problem = "this Python's arrays are not of the sizes the files use"
        self._made = False
        self._on_disk: int | None = None  # the folder's bytes as last counted, and written since
        self.disk_hits = self.written = self.bad = self.evicted = self.errors = 0

    # ---------------------------------------------------------------- the folder

    def _usable(self) -> bool:
        """Whether the folder can be used, making it the first time (owner-only on
        Linux and macOS); :attr:`problem` says why when it cannot."""
        if self.problem is not None:
            return False
        if self._made:
            return True
        from .catalog.store import _is_link, _open_to_others

        try:
            missing = []
            p = self.folder
            while not os.path.isdir(p):
                missing.append(p)
                parent = os.path.dirname(p)
                if parent == p:
                    break
                p = parent
            for folder in reversed(missing):
                try:
                    os.mkdir(folder, 0o700)
                except FileExistsError:
                    pass
        except OSError as exc:
            self.problem = f"its folder could not be made: {exc.strerror or exc}"
            return False
        if _is_link(self.folder):
            self.problem = "its folder is a link, which is never written through"
        elif _open_to_others(self.folder) is not None:
            self.problem = "its folder is not private: another account owns it or may replace it"
        if self.problem is not None:
            return False
        self._made = True
        return True

    def _path(self, text: str) -> str:
        name = file_name(text)
        return os.path.join(self.folder, name[:2], name[2:] + SUFFIX)

    # ---------------------------------------------------------------- reading

    def get(self, key: tuple | None, *, whole: bool = False) -> Any:
        """The entry under ``key`` from memory, else from disk (kept in memory then);
        None when neither holds it, as :meth:`TessellationCache.get`."""
        if key is None:
            return None
        with self._lock:
            entry = self._find(key, whole)
            if entry is not None:
                self.hits += 1
                return entry
        entry = self._read(key)
        if entry is not None and whole and getattr(entry, "warnings", None) is None:
            entry = None
        with self._lock:
            if entry is None:
                self.misses += 1
                return None
            self.hits += 1
            self.disk_hits += 1
        TessellationCache.put(self, key, entry)
        return entry

    def _read(self, key: tuple) -> Any:
        text = key_text(key)
        if text is None or self.problem is not None or not os.path.isdir(self.folder):
            return None
        path = self._path(text)
        try:
            fd = os.open(path, _READ)
        except FileNotFoundError:
            return None
        except OSError:
            with self._lock:
                self.errors += 1
            return None
        try:
            with os.fdopen(fd, "rb") as fh:
                st = os.fstat(fh.fileno())
                if not stat.S_ISREG(st.st_mode) or not _HEAD.size <= st.st_size <= self.max_entry_bytes:
                    raise BadEntry("the file is not a plain file of an entry's size")
                data = fh.read(st.st_size + 1)
            entry = decode(data, text)
        except NewerEntry:
            return None
        except BadEntry:
            self._drop(path)
            return None
        except MemoryError:
            raise
        except (OSError, ValueError, struct.error):
            with self._lock:
                self.errors += 1
            return None
        try:
            os.utime(path)  # used now: the last to go
        except OSError:
            pass
        return entry

    def _drop(self, path: str) -> None:
        with self._lock:
            self.bad += 1
        try:
            os.remove(path)
        except OSError:
            pass

    # ---------------------------------------------------------------- writing

    def put(self, key: tuple | None, entry: Any) -> bool:
        """Keep ``entry`` in memory and on disk; True when either kept it."""
        kept = super().put(key, entry)
        return self._write(key, entry) or kept

    def _write(self, key: tuple | None, entry: Any) -> bool:
        if key is None:
            return False
        text = key_text(key)
        if text is None:
            return False
        data = encode(text, entry)
        if data is None or len(data) > self.max_entry_bytes or not self._usable():
            return False
        path = self._path(text)
        folder = os.path.dirname(path)
        temp = os.path.join(folder, f".{secrets.token_hex(8)}.tmp")
        try:
            try:
                os.mkdir(folder, 0o700)
            except FileExistsError:
                pass
            fd = os.open(temp, _CREATE, 0o600)
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                os.replace(temp, path)
            except BaseException:
                try:
                    os.remove(temp)
                except OSError:
                    pass
                raise
        except OSError:
            with self._lock:
                self.errors += 1
            return False
        with self._lock:
            self.written += 1
            if self._on_disk is not None:
                self._on_disk += len(data)
            trim = self._on_disk is None or self._on_disk > self.max_disk_bytes
        if trim:
            self.trim()
        return True

    def trim(self) -> int:
        """Count the folder's entries and, when they hold more than ``max_disk_bytes``,
        delete the least recently used until they hold at most nine tenths of it; the
        temporary files of runs that stopped while writing go too. Returns the bytes
        left."""
        files = []
        now = time.time()
        try:
            folders = [e.path for e in os.scandir(self.folder) if e.is_dir(follow_symlinks=False)]
        except OSError:
            return 0
        for folder in folders:
            try:
                found = list(os.scandir(folder))
            except OSError:
                continue
            for e in found:
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                if e.name.endswith(".tmp"):
                    if now - st.st_mtime > STALE_SECONDS:
                        try:
                            os.remove(e.path)
                        except OSError:
                            pass
                    continue
                if e.name.endswith(SUFFIX):
                    files.append((st.st_mtime_ns, st.st_size, e.path))
        total = sum(size for _t, size, _p in files)
        if total > self.max_disk_bytes:
            files.sort()
            goal = int(self.max_disk_bytes * TRIM_TO)
            for _t, size, path in files:
                if total <= goal:
                    break
                try:
                    os.remove(path)
                except FileNotFoundError:
                    pass
                except OSError:
                    continue
                total -= size
                with self._lock:
                    self.evicted += 1
        with self._lock:
            self._on_disk = total
        return total

    def stats(self) -> dict[str, int]:
        out = super().stats()
        with self._lock:
            out.update(
                disk_hits=self.disk_hits,
                written=self.written,
                bad=self.bad,
                evicted=self.evicted,
                errors=self.errors,
                max_disk_bytes=self.max_disk_bytes,
            )
        return out


__all__ = [
    "DEFAULT_DISK_BYTES",
    "FORMAT",
    "MAGIC",
    "BadEntry",
    "DiskTessellationCache",
    "decode",
    "default_folder",
    "encode",
    "file_name",
    "key_text",
]
