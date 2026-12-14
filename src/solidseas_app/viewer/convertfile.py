"""File > Convert's workings, without Qt: the document shown, written as STEP, IGES, BREP
or a SOLIDWORKS part through :mod:`solidseas.convert`, run in the export's own process
(:func:`.printing.export_in_process`, job ``convert``).

What a document converts to comes from the conversion engine: the formats a route of its
backends reaches from the document's format (:func:`solidseas.convert.routes`), never
its own format, and STEP not for a SOLIDWORKS document or a Parasolid file, which File >
Export STEP writes (:func:`targets`). A SOLIDWORKS part is offered only while a route to
it can run here: SOLIDWORKS makes it, through the CAD Bridge extension. Convert is in the
File menu while a backend beyond SolidSeas' own can run here (:func:`offered`): it is the
front of the OCCT backend extension and of the CAD Bridge (``docs/EXTENSIONS.md`` section
9).

The document is opened read-only as Export STEP opens it (:func:`.printing._opened`). A
SOLIDWORKS part or assembly, or a Parasolid file, goes as the STEP File > Export STEP
writes of it (:func:`.stepexport.step_of`): the configuration the details panel shows, an
assembly's components found in the opened folder, a part of surfaces only as its
surfaces; that STEP then takes the rest of its route. Any other file goes to the engine
as it is, along the route :func:`solidseas.convert.route` picks: an IGES file to the OCCT
backend, an ACIS or Alibre Design part through the STEP SolidSeas writes of it. The
file made is written to ``.<name>.<token>.part`` beside the file the user chose (created
new) and then given that file's name, as Export STEP's is (:func:`.stepexport.part_path`),
so a process stopped while writing leaves no file under that name. A SOLIDWORKS part is
always a new file: one already there is never replaced. The file must lie
outside the opened folder and the document's own folder, as every export of the viewer
does.
"""

import os
from typing import Any

from solidseas import cli as _cli
from solidseas.errors import OutputRefusedError

from . import reading, stepexport

TITLE = "Convert"
# The formats Convert writes, by the names solidseas.convert takes, in the order the save
# dialog lists them, each with its file type and the extension a name without one gets.
OFFERED = ("step", "iges", "brep", "sldprt")
NAMES = {"iges": "IGES", "brep": "BREP", "step": "STEP", "sldprt": "SOLIDWORKS part"}
FILTERS = {
    "iges": "IGES files (*.igs *.iges)",
    "brep": "BREP files (*.brep)",
    "step": "STEP files (*.step *.stp)",
    "sldprt": "SOLIDWORKS part files (*.sldprt)",
}
# The formats offered only while a route to them can run here, not merely declared.
HERE_ONLY = ("sldprt",)
DRAWING = (
    "IGES, BREP, STEP and SOLIDWORKS parts hold 3D models, not drawings: convert the model the drawing "
    "shows instead"
)
MESH = "{name} files hold triangles, not the exact faces and edges IGES and BREP are made of"
MESH_STEP = (
    "File > Export STEP writes {name} files as STEP. IGES and BREP of them need the OCCT extension, and a "
    "SOLIDWORKS part needs SOLIDWORKS and the CAD Bridge"
)
OTHER = "SolidSeas converts {formats} files, not {name} files"


def extensions(name: str) -> tuple[str, ...]:
    """The file extensions of the format ``name`` (``iges``, ``brep``, ``step`` or
    ``sldprt``), the one a name without an extension gets first."""
    from solidseas import convert

    return convert.EXTENSIONS[convert.target_format(name)]


def targets(content: str | None) -> tuple[str, ...]:
    """The formats a document whose content is ``content`` (a registry id; None for a
    SOLIDWORKS document) converts to, in the order the save dialog lists them: those a
    route of the conversion engine reaches (module notes)."""
    from solidseas import convert

    from .printing import STEP_SOURCES

    source = content or "solidworks"

    def reached(name: str) -> bool:
        found = convert.routes(source, convert.TARGETS[name])
        if name in HERE_ONLY:
            return any(r.unavailable() is None for r in found)
        return bool(found)

    return tuple(
        name
        for name in OFFERED
        if convert.TARGETS[name] != source
        and not (name == "step" and source in STEP_SOURCES)
        and reached(name)
    )


def offered() -> bool:
    """Whether File > Convert is in the File menu: while a conversion backend beyond
    SolidSeas' own can run here (the OCCT backend extension, switched on, or SOLIDWORKS
    through the CAD Bridge)."""
    from solidseas import convert

    return any(b.unavailable() is None for name, b in convert.backends().items() if name != convert.NATIVE)


def unavailable(content: str | None, doc_type: str | None) -> str | None:
    """Why File > Convert is off for a document, said for its tooltip, from what the
    listing says of it before anything is read: ``content`` is its registry id (None or
    ``solidworks`` for a SOLIDWORKS document). None when it converts."""
    from solidseas import convert
    from solidseas.formats import registry

    if doc_type == "drawing":
        return DRAWING
    if targets(content):
        return None
    spec = registry.FORMATS.get(content or "")
    name = spec.name if spec is not None else str(content)
    if spec is not None and spec.kind == "mesh":
        return (MESH_STEP if convert.routes(content, "step") else MESH).format(name=name)
    every = set().union(*(convert.sources(convert.TARGETS[f]) for f in OFFERED))
    return OTHER.format(formats=convert.names(every), name=name)


def format_of_name(path: str, offered: tuple[str, ...]) -> str | None:
    """The format among ``offered`` whose extension ``path`` ends in, if any."""
    ext = os.path.splitext(path)[1].lower()
    for name in offered:
        if ext and ext in extensions(name):
            return name
    return None


def convert_file(
    path: str,
    folder: str,
    target: str,
    *,
    format: str,
    within: str | None = None,
    nested: tuple[str, ...] = (),
    configuration: str | None = None,
    allow_partial: bool = False,
    overwrite: bool = False,
    token: str | None = None,
    outside: bool = True,
) -> dict[str, Any]:
    """Write the document at ``path`` (opened read-only ``within`` the opened ``folder``, or
    the nested document ``nested`` leads to) as ``format`` (``iges``, ``brep``, ``step`` or
    ``sldprt``) to ``target``, along the route the conversion engine picks (module notes); an
    assembly's component files are found as Export STEP finds them, without ``outside``
    in the opened folder alone (:func:`.stepexport.step_of`). Returns what was written,
    for the window; raises what :func:`solidseas.convert.convert_document` raises
    (``FormatNotSupportedError`` with rule ``needs_extension`` when a backend the route
    needs is not there, ``UnsupportedOperationError`` for a document no backend
    converts), what SolidSeas' own STEP of it raises (``NotRepresentableError`` naming
    each body refused, unless ``allow_partial``), and ``OutputRefusedError``."""
    from solidseas import convert
    from solidseas.formats import open_model
    from solidseas.step import step_bytes

    from .printing import STEP_SOURCES, _opened

    fmt = convert.target_format(format)
    read = [os.path.abspath(folder), os.path.dirname(os.path.abspath(path))]
    if fmt == convert.SOLIDWORKS:  # a new file, always
        overwrite = False
        target = _cli.check_new_part(target, os.path.abspath(path), allow_source_dir=False, source_dirs=read)
    else:
        target = _cli.check_output_file(
            target, [os.path.abspath(path)], allow_source_dir=False, force=overwrite, source_dirs=read
        )
    ext = os.path.splitext(target)[1].lower()
    accepted = convert.EXTENSIONS[fmt]
    if ext not in accepted:
        raise OutputRefusedError(
            f"{NAMES.get(format, format)} files end in {' or '.join(accepted)}, not {ext or 'nothing'}",
            detail={"rule": "output_extension"},
        )
    part = stepexport.part_path(target, token or os.urandom(8).hex())
    nested = tuple(nested)
    stem = reading.export_stem(path, nested)
    left_out: list[dict[str, Any]] = []
    warnings: list[dict[str, str]] = []
    with _opened(path, within or folder, nested) as doc:
        source = convert.source_format(doc)
        if source in STEP_SOURCES:  # SolidSeas' own STEP of it, as Export STEP writes it
            model = stepexport.step_of(
                doc, path, folder, nested, configuration, allow_partial=allow_partial, outside=outside
            )
            left_out = [
                {"name": b.name, "reason": b.reason, "message": b.message}
                for b in model.bodies
                if not b.written
            ][: stepexport.MAX_LISTED]
            warnings = [{"code": w.code, "message": w.message} for w in model.warnings]
            with open_model(step_bytes(model), name=stem + ".step") as step_doc:
                result = convert.convert_document(step_doc, part, format)
            # and what the backend that took that STEP said of it (SOLIDWORKS' link, say)
            warnings += [{"code": w.code, "message": w.message} for w in result.warnings]
        else:
            result = convert.convert_document(doc, part, format, allow_partial=allow_partial)
            left_out = list(result.report.get("left_out") or [])[: stepexport.MAX_LISTED]
            warnings = [{"code": w.code, "message": w.message} for w in result.warnings]
    try:
        stepexport._claim(part, target, overwrite)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    return {
        "file": target,
        "bytes": result.bytes,
        "format": format,
        "source_format": source,
        "backend": result.backend,
        "report": dict(result.report),
        "left_out": left_out,
        "warnings": warnings,
    }


def written_lines(data: dict[str, Any]) -> list[str]:
    """What the window says of a file Convert wrote, from :func:`convert_file`'s result."""
    r = data.get("report") or {}
    what = ", ".join(
        f"{r[k]} {label}"
        for k, label in (("solids", "solid(s)"), ("faces", "face(s)"))
        if isinstance(r.get(k), int)
    )
    from solidseas.convert import made_by

    name = NAMES.get(data.get("format"), str(data.get("format")))
    lines = [
        f"Wrote {data['file']}  ({reading.size_text(data['bytes'])})",
        f"{name} {made_by(str(data.get('backend')))}" + (f": {what}" if what else ""),
    ]
    left = int(r.get("open_shells") or 0) + int(r.get("free_faces") or 0)
    if left and data.get("source_format") == "iges":
        lines.append(
            f"Note: {left} group(s) of surfaces did not close into a solid when sewn at 0.01 mm; "
            "they are written as surfaces."
        )
    if r.get("valid") is False:
        lines.append("Note: Open CASCADE's check found faults in the shape, so parts of it may be wrong.")
    lines += stepexport.left_out_lines(data.get("left_out") or [])
    lines += [
        f"Note: {w['message']}"
        for w in data.get("warnings") or []
        if w["code"] not in ("step_approximated", "bodies_left_out", "step_bodies_left_out")
    ]
    return lines
