"""What a drawing is made from: ``DrawingSource`` (``docs/DRAWINGS.md`` 6.2).

:func:`open_source` reads a part, read-only, and returns its name (the file name
only), format, configuration, bodies (name, type, face count, which are drawn),
units and where they came from, material, effective properties (bounded),
KeyWords hints, and three hashes: the file's SHA-256, the geometry digest (every
face's signature at 1e-7 m, so a save that changed no geometry keeps it) and the
digest of the properties the title block reads.

It takes SOLIDWORKS parts and assemblies, and parts in STEP, Parasolid (``.x_t``,
``.x_b``) and Alibre Design files (:data:`MODEL_FORMATS`). An assembly is read by
:func:`.assembly.open_assembly`, whose source has format ``sldasm`` and its
instances, placed bodies and parts list in ``assembly``. A part of another format
is read by its reader in :mod:`solidseas.formats`, which hands each body over as a
Parasolid transmit in metres, as a SOLIDWORKS part's are, so every stage after
this one draws it the same way; such a file has no configuration, and its source
has the reader's format id (``step``, ``parasolid``, ``alibre``). The .x_b
SOLIDWORKS writes for a multi-body part holds one assembly that only gathers its
bodies where they are, and is drawn as that part; an assembly of those formats,
and a file that holds triangles rather than B-rep bodies, are refused with rule
``format_later``. A SOLIDWORKS drawing is refused with ``not_implemented`` (rule
``drawing``), any other format with rule ``format_later``, by its extension,
opening nothing. When a part states no unit (a Parasolid file never does: its
transmit is in metres whatever unit the part was designed in), the unit is guessed
from its sizes (whole thousandths of an inch against whole hundredths of a
millimetre), with the evidence, and the wizard asks the user to confirm it every
time (Q3).
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from dataclasses import dataclass, field
from typing import Any

from ..errors import ConfigurationNotFoundError, InvalidArgumentError, UnsupportedOperationError
from ..tessellate.surfaces import Geometry
from ..tessellate.topology import CURVE_TYPES, EDGE, SURFACE_TYPES, FaceFailed, Topology
from . import keys, numbers
from .limits import DEFAULT_LIMITS, DrawingLimits

SOLIDWORKS_PARTS = (".sldprt",)
SOLIDWORKS_ASSEMBLIES = (".sldasm",)
SOLIDWORKS_OTHER = {".slddrw": "drawing"}
# The formats besides SOLIDWORKS whose parts are drawn (docs/DRAWINGS.md 3.5, dwg-sources),
# by their registry ids: their readers give each body as a Parasolid transmit in metres
MODEL_FORMATS = ("step", "parasolid", "alibre")
# The mesh formats whose parts are drawn from their triangles (docs/drawings/meshes.md),
# by their registry ids: each object a body, its faces found by .meshmodel
MESH_FORMATS = ("stl", "3mf", "obj", "ply", "off", "gltf", "amf")
MAX_PROPERTIES = 1000
LENGTH_UNITS = {
    "mm": "mm",
    "cm": "mm",
    "m": "mm",
    "um": "mm",
    "micron": "mm",
    "in": "in",
    "ft": "in",
    "mil": "in",
}


@dataclass(frozen=True)
class SourceBody:
    name: str
    type: str
    faces: int
    selected: bool
    hidden: bool = False


@dataclass(frozen=True)
class SourceUnits:
    """The drawing unit and where it came from: ``file`` (the part states it), ``guessed``
    (with the evidence) or ``user``."""

    unit: str
    origin: str
    evidence: numbers.UnitGuess | None = None
    stated: str | None = None  # the part's own length unit, when it states one


@dataclass(frozen=True)
class DrawingSource:
    """A part or an assembly as a drawing starts from it (6.2). An assembly's
    ``bodies`` are its instances' placed bodies, and ``assembly`` holds its instances
    and parts list (:class:`.assembly.AssemblyContents`); a part's is None."""

    name: str
    format: str
    kind: str
    configuration: str | None
    bodies: tuple[SourceBody, ...]
    units: SourceUnits
    material: str | None
    properties: tuple[tuple[str, str], ...]
    hints: tuple[float, ...]
    sha256: str | None
    geometry_digest: str
    properties_digest: str
    warnings: tuple[str, ...] = ()
    _bodies: tuple = field(default=(), repr=False, compare=False)
    assembly: Any = field(default=None, repr=False, compare=False)

    def selected_bodies(self) -> list:
        """The ``ParasolidBody`` objects of the bodies to draw, in order (an assembly's
        :class:`.assembly.PlacedBody` objects)."""
        chosen = {b.name for b in self.bodies if b.selected}
        return [b for b in self._bodies if b.name in chosen]

    def property(self, *names: str) -> str | None:
        """The first of ``names`` the part has a non-empty value for (compared without
        case): how the title block finds its fields."""
        folded = {k.casefold(): v for k, v in self.properties}
        for n in names:
            v = folded.get(n.casefold())
            if v is not None and v.strip():
                return v
        return None


# Properties of a format's file header that say how the file was written, not what the
# part is, so the title block never takes them: a STEP file's FILE_DESCRIPTION holds the
# exporter's words ("STEP AP203", "Open CASCADE Model"), which a title source named
# Description would otherwise match.
HEADER_FIELDS = {"step": frozenset({"description"})}


def _file_properties(doc, limits: DrawingLimits, warnings: list[str]) -> tuple[tuple[str, str], ...]:
    """A model or mesh file's properties for the title block, bounded, without the
    header fields of :data:`HEADER_FIELDS`."""
    skip = HEADER_FIELDS.get(doc.format, frozenset())
    return _bounded(
        ((p.name, p.text if p.text is not None else "") for p in doc.properties if p.name not in skip),
        limits,
        warnings,
    )


def _refuse(rule: str, message: str, value: str) -> UnsupportedOperationError:
    return UnsupportedOperationError(message, detail={"rule": rule, "value": value})


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _clean(text: Any, limit: int) -> str:
    s = "" if text is None else str(text)
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)
    return s[:limit]


def _hints(keywords: str | None) -> tuple[float, ...]:
    """Numbers in the KeyWords field, for ranking alternatives only (9): never a value."""
    if not keywords:
        return ()
    out = []
    for tok in re.findall(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])", keywords[:4096]):
        try:
            v = float(tok)
        except ValueError:
            continue
        if math.isfinite(v):
            out.append(v)
        if len(out) >= 200:
            break
    return tuple(out)


def _walk(topo: Topology, body):
    """(face, surface node, [edge nodes]) of every face of a body, skipping damage."""
    for f in topo.faces(body):
        try:
            snode = topo.ref(f, "surface", SURFACE_TYPES, required=True)
            edges = []
            for lp in topo.loops(f):
                for fin in topo.fins(lp):
                    e = topo.ref(fin, "edge", (EDGE,))
                    if e is not None:
                        edges.append(e)
        except FaceFailed:
            continue
        yield f, snode, edges


def _face_signature(topo: Topology, geom: Geometry, face, snode, edges, tol: float) -> str:
    """A face's signature from its surface alone, as :mod:`.keys` defines it; a free-form
    face by its type and the box of its vertices."""
    try:
        S = geom.surface(snode)
    except FaceFailed:
        S = None
    name = snode.tname
    sense = topo.sense(face) * topo.sense(snode) * getattr(S, "flip", 1)
    if name == "PLANE" and S is not None:
        return keys.plane(tuple(c * sense for c in S.N), S.P, tol)
    if name == "CYLINDER" and S is not None:
        return keys.cylinder(S.P, S.A, S.r, tol)
    if name == "CONE" and S is not None:
        apex = None if S.t == 0.0 else tuple(S.P[i] - S.A[i] * S.r / S.t for i in range(3))
        return keys.cone(S.P, S.A, math.atan(S.t), tol, apex)
    if name == "SPHERE" and S is not None:
        return keys.sphere(S.C, S.r, tol)
    if name == "TORUS" and S is not None:
        return keys.torus(S.C, S.A, S.R, S.r, tol)
    pts = []
    for e in edges:
        for v in topo.edge_ends(e):
            p = topo.point_of(v) if v is not None else None
            if p is not None:
                pts.append(p)
    if pts:
        box = (
            tuple(min(p[i] for p in pts) for i in range(3)),
            tuple(max(p[i] for p in pts) for i in range(3)),
        )
    else:
        box = ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
    return keys.other_face(name.lower(), box, 0.0, tol)


def _sizes(topo: Topology, geom: Geometry, edges) -> list[float]:
    """Lengths of straight edges and diameters of circles: the sizes a unit is guessed
    from."""
    out = []
    for e in edges:
        try:
            node = topo.ref(e, "curve", CURVE_TYPES)
            name = node.tname if node is not None else ""
            if name == "LINE":
                a, b = topo.edge_ends(e)
                pa = topo.point_of(a) if a is not None else None
                pb = topo.point_of(b) if b is not None else None
                if pa is not None and pb is not None:
                    out.append(math.dist(pa, pb))
            elif name == "CIRCLE":
                out.append(2.0 * topo.number(node, "radius"))
        except (FaceFailed, ArithmeticError, TypeError, ValueError):
            continue
    return out


def _body_records(all_bodies, bodies: tuple[str, ...] | None, show_hidden: bool = False):
    """``(records, signatures, sizes)`` of a part's bodies: each body's record (its face
    count, whether it is drawn and whether SOLIDWORKS hides it), every face's signature
    for the geometry digest, and the sizes a unit is guessed from. ``bodies`` names the
    bodies to draw (None: every solid body that is not hidden, or with ``show_hidden``
    every solid body); a name the part does not have is refused."""
    from ..tessellate import shown_bodies

    shown, _hidden = shown_bodies(all_bodies)
    shown_ids = {id(b) for b in shown}
    if bodies is not None:
        names = {b.name for b in all_bodies}
        missing = [n for n in bodies if n not in names]
        if missing:
            raise InvalidArgumentError(
                f"the part has no body named {missing[0]!r}", detail={"parameter": "bodies"}
            )
    records = []
    signatures: list[str] = []
    sizes: list[float] = []
    for b in all_bodies:
        topo = Topology(b.transmit)
        geom = Geometry(topo, 1e-4)
        count = 0
        for tb in topo.bodies():
            for face, snode, edges in _walk(topo, tb):
                count += 1
                signatures.append(_face_signature(topo, geom, face, snode, edges, keys.DIGEST_TOLERANCE))
                sizes.extend(_sizes(topo, geom, edges))
        hidden = id(b) not in shown_ids
        shown = show_hidden or not hidden
        selected = (b.name in bodies) if bodies is not None else (b.body_type == "solid" and shown)
        records.append(SourceBody(b.name, b.body_type or "unknown", count, selected, hidden))
    return records, signatures, sizes


def _unit_info(units: str | None, stated: str | None, sizes: list[float]) -> SourceUnits:
    """The drawing's unit: the user's, else the one the part states, else a guess."""
    if units is not None:
        return SourceUnits(units, "user", None, stated)
    if stated is not None:
        return SourceUnits(stated, "file", None, stated)
    guess = numbers.guess_units(sizes)
    return SourceUnits(guess.unit, "guessed", guess, None)


def _bounded(items, limits: DrawingLimits, warnings: list[str]) -> tuple[tuple[str, str], ...]:
    """Property (name, value) pairs, control characters taken out and cut to the
    limits, the first :data:`MAX_PROPERTIES` of them."""
    items = list(items)
    props = [
        (_clean(k, limits.title_chars), _clean(v, limits.string_chars)) for k, v in items[:MAX_PROPERTIES]
    ]
    if len(items) > MAX_PROPERTIES:
        warnings.append(f"only the first {MAX_PROPERTIES} properties are read")
    return tuple(props)


def open_source(
    path_or_document,
    *,
    configuration: str | None = None,
    bodies: tuple[str, ...] | None = None,
    units: str | None = None,
    title_names: tuple[str, ...] = (),
    limits: DrawingLimits = DEFAULT_LIMITS,
    exclude: tuple[str, ...] = (),
    simplify: tuple[str, ...] = (),
    show_hidden: bool = False,
) -> DrawingSource:
    """Read a part or a SOLIDWORKS assembly for a drawing (6.2): a path, an open
    SOLIDWORKS ``Document`` or an open model document of :data:`MODEL_FORMATS`.
    ``bodies`` names the bodies to draw (None: every solid body SOLIDWORKS shows; an
    assembly's instances by id); ``units`` (``in`` or ``mm``) is the user's choice and
    overrides what the part states; ``title_names`` are the property names the title
    block reads, which the properties digest covers. ``exclude`` and ``simplify`` name
    an assembly's components to leave out and its sub-assemblies to draw as one box
    each (:mod:`.shown`); a part has none. ``show_hidden`` draws what the model hides:
    an assembly's hidden components, and the bodies a SOLIDWORKS part hides."""
    from ..formats import registry
    from ..formats.base import ModelDocument, open_model
    from ..formats.solidworks import open_document
    from ..tesscache import active as active_cache
    from ..tessellate import bodies_of
    from .assembly import open_assembly

    if units not in (None, "in", "mm"):
        raise InvalidArgumentError("units must be 'in', 'mm' or None", detail={"parameter": "units"})
    kw = {"configuration": configuration, "bodies": bodies, "units": units, "title_names": title_names}
    chosen = {"exclude": tuple(exclude), "simplify": tuple(simplify), "show_hidden": bool(show_hidden)}
    own = False
    if isinstance(path_or_document, (str, os.PathLike)):
        path = os.fspath(path_or_document)
        ext = os.path.splitext(path)[1].lower()
        if ext in SOLIDWORKS_OTHER:
            raise _refuse(
                "drawing", "a drawing is made from a part or an assembly; this is a drawing", ext[1:]
            )
        if ext in SOLIDWORKS_ASSEMBLIES:
            return open_assembly(path, limits=limits, **kw, **chosen)
        if ext in SOLIDWORKS_PARTS:
            doc = open_document(path)
        else:
            spec = registry.by_extension(ext)
            if spec is None or spec.id not in (*MODEL_FORMATS, *MESH_FORMATS):
                raise _refuse(
                    "format_later", "drawings from this format come in a later release", ext[1:] or "unknown"
                )
            doc = open_model(path)
        own = True
    else:
        doc = path_or_document
        path = getattr(doc, "path", None)
    try:
        if isinstance(doc, ModelDocument):
            return _model_source(doc, path, limits=limits, **kw)
        doc_type = doc.doc_type
        if doc_type == "assembly":
            return open_assembly(doc, limits=limits, **kw, **chosen)
        if doc_type == "drawing":
            raise _refuse(
                "drawing", "a drawing is made from a part or an assembly; this is a drawing", doc_type
            )
        if doc_type != "part":
            raise _refuse("format_later", "this document is not a part", str(doc_type))
        warnings = [str(w) for w in doc.warnings]
        cfg_name, all_bodies, body_warnings, _n = bodies_of(doc, configuration)
        warnings += [str(w) for w in body_warnings]
        cache = active_cache()  # the model stage keys each body by its document
        if cache is not None:
            cache.note_bodies(doc, cfg_name, all_bodies)
        records, signatures, sizes = _body_records(all_bodies, bodies, chosen["show_hidden"])
        stated_raw = (doc.units or {}).get("length") if isinstance(doc.units, dict) else None
        stated = LENGTH_UNITS.get(stated_raw) if isinstance(stated_raw, str) else None
        unit_info = _unit_info(units, stated, sizes)
        props_raw = doc.property_values(cfg_name) if cfg_name is not None else doc.property_values()
        props = _bounded(props_raw.items(), limits, warnings)
        material = _clean(doc.material, limits.title_chars) or None
        hints = _hints(doc.fields.keywords)
        sha = _sha256(path) if path else None
        name = os.path.basename(path) if path else (getattr(doc, "name", "") or "part")
        return DrawingSource(
            name=name,
            format="sldprt",
            kind="brep",
            configuration=cfg_name,
            bodies=tuple(records),
            units=unit_info,
            material=material,
            properties=props,
            hints=hints,
            sha256=sha,
            geometry_digest=keys.digest(signatures),
            properties_digest=keys.properties_digest(dict(props), title_names),
            warnings=tuple(warnings),
            _bodies=tuple(all_bodies),
        )
    finally:
        if own:
            doc.close()


def _bodies_of_a_part(doc) -> bool:
    """Whether a model document whose head says assembly holds one part's bodies: the
    .x_b SOLIDWORKS writes for a multi-body part, whose one assembly only gathers its
    bodies where they are (:func:`solidseas.formats.xt.bodies_in_place`)."""
    if doc.format != "parasolid":
        return False
    from ..formats._source import Clock
    from ..formats.xt import bodies_in_place

    return bodies_in_place(doc.transmit(Clock(doc.limits.seconds)))


def _model_source(
    doc,
    path: str | None,
    *,
    configuration: str | None,
    bodies: tuple[str, ...] | None,
    units: str | None,
    title_names: tuple[str, ...],
    limits: DrawingLimits,
) -> DrawingSource:
    """The source of a part read by one of the readers of :data:`MODEL_FORMATS`: its
    bodies as Parasolid transmits, named as the file names them (``Body<n>`` where it
    names none), with no configuration. Its unit is the one the file states; a unit a
    reader assumed or one its format fixes (a Parasolid transmit is in metres) is no
    statement of the part's, so the unit is guessed then."""
    from ..formats.solidworks.parasolid import ParasolidBody

    fmt = doc.format
    if fmt not in (*MODEL_FORMATS, *MESH_FORMATS):
        raise _refuse("format_later", "drawings from this format come in a later release", fmt or "unknown")
    if configuration is not None:
        raise ConfigurationNotFoundError(
            f"the file has no configuration named {configuration!r}", detail={"parameter": "configuration"}
        )
    if fmt in MESH_FORMATS:
        return _mesh_source(doc, path, bodies=bodies, units=units, title_names=title_names, limits=limits)
    refs = doc.bodies(max_seconds=limits.seconds_source) or []
    if doc.doc_type == "assembly" and not _bodies_of_a_part(doc):
        raise _refuse(
            "format_later",
            "drawings of assemblies are made from SOLIDWORKS assemblies in this release",
            fmt,
        )
    if not refs and doc.kind == "mesh":  # a STEP file of triangles
        return _mesh_source(doc, path, bodies=bodies, units=units, title_names=title_names, limits=limits)
    warnings = [str(w) for w in doc.warnings]
    if not refs:
        warnings.append("the file holds no bodies")
    all_bodies = []
    taken: set[str] = set()
    for k, ref in enumerate(refs, 1):
        name = _clean(ref.name, limits.title_chars).strip() if ref.name else ""
        name = name or f"Body{k}"
        if name in taken:
            n = 2
            while f"{name} ({n})" in taken:
                n += 1
            name = f"{name} ({n})"
        taken.add(name)
        all_bodies.append(
            ParasolidBody(name, 0, None, "file", None, ref.body_type or "unknown", ref.transmit)
        )
    records, signatures, sizes = _body_records(all_bodies, bodies)
    stated_raw = (doc.units or {}).get("length") if (doc.units or {}).get("source") == "file" else None
    stated = LENGTH_UNITS.get(stated_raw) if isinstance(stated_raw, str) else None
    unit_info = _unit_info(units, stated, sizes)
    props = _file_properties(doc, limits, warnings)
    sha = _sha256(path) if path else None
    name = os.path.basename(path) if path else (getattr(doc, "name", "") or "part")
    return DrawingSource(
        name=name,
        format=fmt,
        kind="brep",
        configuration=None,
        bodies=tuple(records),
        units=unit_info,
        material=None,
        properties=props,
        hints=_hints(getattr(doc.fields, "keywords", None)),
        sha256=sha,
        geometry_digest=keys.digest(signatures),
        properties_digest=keys.properties_digest(dict(props), title_names),
        warnings=tuple(warnings),
        _bodies=tuple(all_bodies),
    )


def _mesh_source(
    doc,
    path: str | None,
    *,
    bodies: tuple[str, ...] | None,
    units: str | None,
    title_names: tuple[str, ...],
    limits: DrawingLimits,
) -> DrawingSource:
    """The source of a part read from triangles (``docs/drawings/meshes.md``): each
    placed object of the file's scene a body, named as the file names it (``Body<n>``
    where it names none), its faces found in its triangles by
    :func:`.meshmodel.model_of_mesh`; no configuration and no material. A mesh holds
    every triangle the file has, so its triangles are counted against the drawing's
    bound before any face is looked for."""
    import time

    from ..formats.base import IDENTITY
    from .meshmodel import MeshBody, model_of_mesh, sizes

    deadline = time.perf_counter() + limits.seconds_source
    scene = doc.scene(prefer="bodies", max_seconds=limits.seconds_source)
    total = scene.counts.get("triangles") or 0
    if total > limits.triangles:
        raise limits.too_many("triangles", total)
    warnings = [str(w) for w in doc.warnings] + [str(w) for w in scene.warnings]
    if scene.truncated:
        warnings.append("the file holds more triangles than were read; the drawing shows those read")
    taken: set[str] = set()
    all_bodies = []
    for k, item in enumerate(scene.items, 1):
        obj = scene.objects[item.object]
        if not obj.n_triangles:
            continue
        name = _clean(obj.name, limits.title_chars).strip() if obj.name else ""
        name = name or f"Body{k}"
        if name in taken:
            n = 2
            while f"{name} ({n})" in taken:
                n += 1
            name = f"{name} ({n})"
        taken.add(name)
        placement = None if item.placement == IDENTITY else item.placement
        model = model_of_mesh(
            obj.positions, obj.triangles, name=name, placement=placement, limits=limits, deadline=deadline
        )
        warnings.extend(f"{name}: {w}" for w in model.warnings)
        all_bodies.append(MeshBody(name, model, "solid" if model.closed else "sheet"))
    if not all_bodies:
        warnings.append("the file holds no triangles")
    if bodies is not None:
        missing = [n for n in bodies if n not in taken]
        if missing:
            raise InvalidArgumentError(
                f"the part has no body named {missing[0]!r}", detail={"parameter": "bodies"}
            )
    records = []
    signatures: list[str] = []
    found: list[float] = []
    for b in all_bodies:
        selected = b.name in bodies if bodies is not None else True
        records.append(SourceBody(b.name, b.body_type, len(b.model.faces), selected))
        signatures.extend(f.signature for f in b.model.faces)
        found.extend(sizes(b.model))
    stated_raw = (doc.units or {}).get("length") if (doc.units or {}).get("source") == "file" else None
    stated = LENGTH_UNITS.get(stated_raw) if isinstance(stated_raw, str) else None
    unit_info = _unit_info(units, stated, found)
    props = _file_properties(doc, limits, warnings)
    sha = _sha256(path) if path else None
    name = os.path.basename(path) if path else (getattr(doc, "name", "") or "part")
    return DrawingSource(
        name=name,
        format=doc.format,
        kind="mesh",
        configuration=None,
        bodies=tuple(records),
        units=unit_info,
        material=None,
        properties=props,
        hints=_hints(getattr(doc.fields, "keywords", None)),
        sha256=sha,
        geometry_digest=keys.digest(signatures),
        properties_digest=keys.properties_digest(dict(props), title_names),
        warnings=tuple(warnings),
        _bodies=tuple(all_bodies),
    )


def is_mesh(source) -> bool:
    """Whether a drawing source was read from triangles: its sizes are measured from
    them, and its drawing is for reference only."""
    return getattr(source, "kind", None) == "mesh"


__all__ = [
    "MESH_FORMATS",
    "MODEL_FORMATS",
    "HEADER_FIELDS",
    "DrawingSource",
    "SourceBody",
    "SourceUnits",
    "is_mesh",
    "open_source",
]
