"""File > Convert's workings, without Qt: the document shown, written as STEP, IGES, BREP,
Parasolid or a SOLIDWORKS part through :mod:`solidseas.convert`, run in the export's own process
(:func:`.printing.export_in_process`, job ``convert``).

What a document converts to comes from the conversion engine: the formats a route of its
backends reaches from the document's format (:func:`solidseas.convert.routes`), never
its own format, and STEP not for a SOLIDWORKS document or a Parasolid file, which File >
Export STEP writes (:func:`targets`). A SOLIDWORKS part is offered only while a route to
it can run here: SolidSeas writes one of a STEP file's one solid itself, as an imported
body, and SOLIDWORKS, through the CAD Bridge extension, makes one of the rest (and of a
STEP file too, where it can run). Convert is in the
File menu while a backend beyond SolidSeas' own can run here (:func:`offered`): it is the
front of the OCCT backend extension and of the CAD Bridge (``docs/EXTENSIONS.md`` section
9).

The document is opened read-only as Export STEP opens it (:func:`.printing._opened`). A
SOLIDWORKS part or assembly, or a Parasolid file, goes as the STEP File > Export STEP
writes of it (:func:`.stepexport.step_of`): the configuration the details panel shows, an
assembly's components found in the opened folder, a part of surfaces only as its
surfaces; that STEP then takes the rest of its route. Any other file goes to the engine
as it is, along the route :func:`solidseas.convert.route` picks: an IGES file to the OCCT
backend, an ACIS or Alibre Design part through the STEP SolidSeas writes of it. Parasolid
is written by SolidSeas from the bodies the file's reader builds, a mesh file's triangles
as solids and sheets of planar faces, never through STEP: a text file (``.x_t``) unless
the name chosen ends in ``.x_b``. The
file made is written to ``.<name>.<token>.part`` beside the file the user chose (created
new) and then given that file's name, as Export STEP's is (:func:`.stepexport.part_path`),
so a process stopped while writing leaves no file under that name. A SOLIDWORKS part is
always a new file: one already there is never replaced, and so is any file in the
opened folder or the document's own folder (:func:`.printing.check_target`), which the
save dialog suggests, with ``_SSC`` added to the document's name.

The list's right-click menu has a Convert To submenu for a part's or an assembly's row
(:func:`menu_items`): every format the document can be written as, each entry opening
the save dialog of the export that writes it, File > Export STEP for STEP where that
writes the document's format, Export Parasolid for a SOLIDWORKS part's own bodies,
Export for 3D Printing for STL and 3MF, and Convert for the rest, Parasolid of a STEP,
ACIS, Alibre Design or mesh file among them. An entry whose
conversion needs what is not here (the OCCT backend extension, or SOLIDWORKS and the
CAD Bridge on Windows) is there but off, saying what it needs; a SOLIDWORKS Part of a file
SolidSeas writes no part of says to convert the file to STEP first.
"""

import os
import sys
from dataclasses import dataclass
from typing import Any

from solidseas.errors import OutputRefusedError

from . import reading, stepexport

TITLE = "Convert"
# The formats Convert writes, by the names solidseas.convert takes, in the order the save
# dialog lists them, each with its file type and the extension a name without one gets.
OFFERED = ("step", "iges", "brep", "parasolid", "sldprt")
NAMES = {
    "iges": "IGES",
    "brep": "BREP",
    "step": "STEP",
    "parasolid": "Parasolid",
    "sldprt": "SOLIDWORKS part",
}
FILTERS = {
    "iges": "IGES files (*.igs *.iges)",
    "brep": "BREP files (*.brep)",
    "step": "STEP files (*.step *.stp)",
    "parasolid": "Parasolid files (*.x_t *.x_b)",
    "sldprt": "SOLIDWORKS part files (*.sldprt)",
}
# The formats offered only while a route to them can run here, not merely declared.
HERE_ONLY = ("sldprt",)
DRAWING = (
    "IGES, BREP, STEP, Parasolid and SOLIDWORKS parts hold 3D models, not drawings: convert the model the "
    "drawing shows instead"
)
MESH = "{name} files hold triangles, not the exact faces and edges IGES and BREP are made of"
OTHER = "SolidSeas converts {formats} files, not {name} files"
# The list's Convert To submenu: its entries in the order it lists them, the names they
# show, and what an entry that is off says it needs, by the backend that is not here.
MENU = ("step", "iges", "brep", "parasolid", "sldprt", "stl", "3mf")
MENU_NAMES = {**NAMES, "sldprt": "SOLIDWORKS Part", "stl": "STL", "3mf": "3MF"}
MESHES = ("stl", "3mf")  # written by Export for 3D Printing, listed after a separator
NEEDS = {"occt": "needs the OCCT extension", "solidworks": "needs SOLIDWORKS and the CAD Bridge"}
# A SOLIDWORKS Part entry that is off for a file SolidSeas writes no part of itself.
STEP_FIRST = "convert to STEP first"
PART_FROM_STEP = (
    "SolidSeas writes a SOLIDWORKS part of a STEP file's solid. Convert this file to STEP first, "
    "then convert the STEP file to a SOLIDWORKS part."
)
PART_FROM_STEP_WINDOWS = " SOLIDWORKS with the CAD Bridge extension converts it directly."
EXTENSION_OF = {"occt": "occt", "solidworks": "cad-bridge"}  # the extension each backend comes with


def extensions(name: str) -> tuple[str, ...]:
    """The file extensions of the format ``name`` (one of :data:`OFFERED`), the one a name
    without an extension gets first."""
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
        return MESH.format(name=name)
    every = set().union(*(convert.sources(convert.TARGETS[f]) for f in OFFERED))
    return OTHER.format(formats=convert.names(every), name=name)


@dataclass(frozen=True)
class MenuItem:
    """An entry of the list's Convert To submenu. ``format`` is one of :data:`MENU`;
    ``how`` the export that writes it: ``step`` (File > Export STEP), ``parasolid``
    (Export Parasolid), ``print`` (Export for 3D Printing) or ``convert`` (Convert, as
    ``format``). ``unavailable`` says in full why it cannot run here now and ``reason``
    the same in a few words, for an entry that is off; ``extension`` names the extension
    whose stage tags the entry (:func:`.experimental.extension_stage`), for a conversion
    one does."""

    format: str
    how: str
    unavailable: str | None = None
    reason: str | None = None
    extension: str | None = None

    @property
    def name(self) -> str:
        return MENU_NAMES[self.format]


def menu_items(
    content: str | None, doc_type: str | None, *, windows: bool | None = None
) -> tuple[MenuItem, ...]:
    """The Convert To entries of the list's row of a document whose content is
    ``content`` (a registry id; None for a SOLIDWORKS document) and whose type is
    ``doc_type``: none but for a part or an assembly, never the document's own format,
    and a SOLIDWORKS part, which only SOLIDWORKS makes, only on Windows (``windows``:
    None for this computer) or while a route to it can run here."""
    from solidseas import convert

    from .printing import STEP_SOURCES

    if doc_type not in ("part", "assembly"):
        return ()
    source = content or convert.SOLIDWORKS
    windows = sys.platform == "win32" if windows is None else windows
    found: list[MenuItem] = []
    for name in MENU:
        if name in MESHES:
            if source != name:
                found.append(MenuItem(name, "print"))
        elif name == "parasolid":
            if source == convert.SOLIDWORKS and doc_type == "part":  # its own bodies, exactly
                found.append(MenuItem(name, "parasolid"))
            elif source != convert.TARGETS[name]:
                item = _converted(source, name, windows)
                if item is not None:
                    found.append(item)
        elif name == "step" and source in STEP_SOURCES:
            found.append(MenuItem(name, "step"))
        elif convert.TARGETS[name] != source:
            item = _converted(source, name, windows)
            if item is not None:
                found.append(item)
    return tuple(found)


def _converted(source: str, name: str, windows: bool) -> MenuItem | None:
    """The Convert entry for ``name`` of a document of ``source``: on while a route of the
    conversion engine can run here, else off saying what the best route needs; None when
    no backend converts the pair. A SOLIDWORKS part that cannot be made here says to
    convert the file to STEP first, which SolidSeas makes one of."""
    from solidseas import convert

    declared = convert.routes(source, convert.TARGETS[name])
    for r in declared:
        if r.unavailable() is None:
            used = [EXTENSION_OF[b] for b in r.backends if b in EXTENSION_OF]
            return MenuItem(name, "convert", extension=used[0] if used else None)
    if not declared:
        return None
    if name == "sldprt":
        return MenuItem(
            name,
            "convert",
            unavailable=PART_FROM_STEP + (PART_FROM_STEP_WINDOWS if windows else ""),
            reason=STEP_FIRST,
        )
    missing = next(h.backend for h in declared[0].hops if h.backend.unavailable() is not None)
    return MenuItem(
        name,
        "convert",
        unavailable=missing.unavailable(),
        reason=NEEDS.get(missing.name, f"needs {missing.title}"),
    )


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
    the nested document ``nested`` leads to) as ``format`` (one of :data:`OFFERED`) to
    ``target``, along the route the conversion engine picks (module notes); an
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

    from .printing import STEP_SOURCES, _opened, check_target

    fmt = convert.target_format(format)
    # a SOLIDWORKS part is a new file always, and so is any file next to the model
    target, overwrite = check_target(
        target, path, folder, overwrite=overwrite, part=fmt == convert.SOLIDWORKS
    )
    ext = os.path.splitext(target)[1].lower()
    accepted = convert.EXTENSIONS[fmt]
    if ext not in accepted:
        raise OutputRefusedError(
            f"{NAMES.get(format, format)} files end in {' or '.join(accepted)}, not {ext or 'nothing'}",
            detail={"rule": "output_extension"},
        )
    # the backend is told which Parasolid to write: the part file's name does not say
    named = ("x_b" if ext == ".x_b" else "x_t") if fmt == convert.PARASOLID else format
    part = stepexport.part_path(target, token or os.urandom(8).hex())
    nested = tuple(nested)
    stem = reading.export_stem(path, nested)
    left_out: list[dict[str, Any]] = []
    warnings: list[dict[str, str]] = []
    with _opened(path, within or folder, nested) as doc:
        source = convert.source_format(doc)
        if source in STEP_SOURCES and fmt != convert.PARASOLID:  # its STEP, as Export STEP writes it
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
                result = convert.convert_document(step_doc, part, named)
            # and what the backend that took that STEP said of it (SOLIDWORKS' link, say)
            warnings += [{"code": w.code, "message": w.message} for w in result.warnings]
        else:
            result = convert.convert_document(doc, part, named, allow_partial=allow_partial)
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
