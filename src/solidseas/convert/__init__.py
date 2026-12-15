"""Conversion: one job interface, several backends (``docs/ARCHITECTURE.md`` section 5,
provisional).

A backend declares the conversions it does, each a pair of registry ids, source and target
(:meth:`Backend.pairs`, by default every format it ``reads`` to every format it
``writes``), and says whether it can work here and now (:meth:`Backend.unavailable`).
The engine chooses by source and target, never by target alone:

* ``native`` (:mod:`.native`): SolidSeas itself, always there. It writes STEP of a
  SOLIDWORKS part or assembly, a Parasolid file, and a part read from a STEP, ACIS SAB or
  Alibre Design file or a mesh file (:mod:`solidseas.step`), and Parasolid of the same
  STEP, ACIS, Alibre and mesh files (:func:`solidseas.parasolid.model_parasolid`).
* ``occt`` (:mod:`.occt`): Open CASCADE, through the helper of the OCCT backend extension
  (``docs/EXTENSIONS.md`` section 9, ``docs/OCCT.md`` tier 1). It reads IGES and OCCT's
  BREP into a STEP model that SolidSeas' own STEP reader then reads, so these files open
  wherever a STEP file opens, and it converts IGES, BREP and STEP to each other.

* ``solidworks`` (:mod:`.solidworks`): SolidSeas' own SOLIDWORKS, through the CAD Bridge,
  on a Windows PC with SOLIDWORKS. It imports a STEP, Parasolid or IGES file and saves it
  as a SOLIDWORKS part (SLDPRT), which is how every other format SolidSeas writes STEP of
  becomes one too.

:data:`ORDER` says which backend is tried first when more than one declares a pair: the
native one, then the OCCT backend, then CadQuery, which is not built yet, then SOLIDWORKS.
When no one backend does a pair, two do it through STEP (:data:`VIA`): the first writes
STEP of the source, the second converts that STEP, as a SOLIDWORKS part becomes IGES
through the STEP SolidSeas writes of it. :func:`routes` lists
every route the backends declare, best first, and :func:`route` the one taken here now.

The registry (:mod:`solidseas.formats.registry`) names, for each format no reader of
SolidSeas' own reads, that a backend reads it (``FormatSpec.backend``); the format is
readable exactly when a backend that turns it into STEP is available (:func:`reader`,
:func:`unavailable`).

:func:`convert` writes a file of one format as another through the first route whose
backends are all available. A backend that refuses the document itself (an assembly the
native STEP writer does not take, or geometry it cannot write without loss) hands it to
the next such route, if there is one. The output is created new, as every export is
(:func:`solidseas.export.write_new`); a SOLIDWORKS part is always a new file, never
written over one, whatever ``overwrite`` says.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from typing import Any

from ..errors import (
    FormatNotSupportedError,
    InvalidArgumentError,
    NotRepresentableError,
    UnsupportedOperationError,
)

# What ``convert`` writes, by the name a person gives it, and the registry id of each.
# ``parasolid`` is a text transmit (.x_t) unless the file is named .x_b; ``x_t`` and
# ``x_b`` say which.
TARGETS = {
    "iges": "iges",
    "brep": "occt_brep",
    "step": "step",
    "parasolid": "parasolid",
    "x_t": "parasolid",
    "x_b": "parasolid",
    "sldprt": "solidworks",
}
EXTENSIONS = {
    "iges": (".igs", ".iges"),
    "occt_brep": (".brep",),
    "step": (".step", ".stp"),
    "parasolid": (".x_t", ".x_b"),
    "solidworks": (".sldprt",),
}
MIME_TYPES = {
    "iges": "model/iges",
    "occt_brep": "application/octet-stream",
    "step": "model/step",
    "parasolid": "application/octet-stream",
    "solidworks": "application/octet-stream",
}
PARASOLID = "parasolid"
BINARY_PARASOLID = (".x_b", ".xmt_bin")  # the names of a Parasolid file that is binary

NATIVE = "native"
SOLIDWORKS = "solidworks"  # the registry id of SOLIDWORKS documents: as a target, a part
# The backends by preference, best first, for a pair more than one of them converts.
# CadQuery keeps its place for when it is built.
ORDER = (NATIVE, "occt", "cadquery", "solidworks")
# The format two backends meet in when no one backend converts a pair.
VIA = "step"
# The backend that is a target's own program, tried before the others where it can run: a
# SOLIDWORKS part SOLIDWORKS saves is an import SOLIDWORKS made itself.
OWN_PROGRAM = {"solidworks": "solidworks"}
# How a message says which backend made a file.
MADE_BY = {NATIVE: "written by SolidSeas", "occt": "through Open CASCADE", "solidworks": "through SOLIDWORKS"}
# The order formats are named in when a message lists them.
_NAMED = ("solidworks", "parasolid", "step", "acis", "alibre", "iges", "occt_brep")


class Backend:
    """A conversion backend: its ``name``, the words a message calls it by (``title``), the
    registry ids it ``reads`` and the ones it ``writes``."""

    name: str = ""
    title: str = ""
    reads: frozenset[str] = frozenset()
    writes: frozenset[str] = frozenset()

    def pairs(self) -> frozenset[tuple[str, str]]:
        """Every conversion the backend does, as ``(source, target)`` registry ids: by
        default each format it reads to each format it writes. A backend whose targets
        depend on the source says so here."""
        return frozenset((s, t) for s in self.reads for t in self.writes)

    def unavailable(self) -> str | None:
        """Why the backend cannot work here now, in words for the person using SolidSeas
        that name what to add; None when it can."""
        raise NotImplementedError

    def convert_bytes(
        self, data: bytes, format_id: str, target: str, *, name: str | None = None
    ) -> Converted:
        """The file ``data`` of ``format_id`` as a file of ``target`` (a pair of
        :meth:`pairs`), in memory; ``name`` is the product name it gets where the format
        has one."""
        raise NotImplementedError

    def convert_document(
        self,
        doc,
        format_id: str,
        target: str,
        *,
        name: str | None = None,
        configuration: str | None = None,
        allow_partial: bool = False,
    ) -> Converted:
        """The open document ``doc`` of ``format_id`` as a file of ``target``, in memory.
        By default the document's own bytes go through :meth:`convert_bytes`, its name as
        the product name where that can hold it; ``configuration`` and ``allow_partial``
        are for a backend that reads the document itself (the native one)."""
        from ..formats._source import Source

        source = getattr(doc, "source", None)
        if not isinstance(source, Source):
            raise UnsupportedOperationError(
                f"{self.title} converts files, and this document's bytes cannot be read",
                detail={"rule": "model_file", "value": format_id},
            )
        data = source.read_all(doc.limits.whole_read_bytes, "whole_read_bytes")
        return self.convert_bytes(data, format_id, target, name=_product_name(name or ""))


@dataclass(frozen=True)
class Converted:
    """What a backend made: the file's ``data``, its ``format``, the backend's ``report``
    of what it read and wrote, and its ``warnings`` (``ReaderWarning``)."""

    format: str
    data: bytes
    report: dict[str, Any] = field(default_factory=dict)
    warnings: tuple[Any, ...] = ()


@dataclass(frozen=True)
class Hop:
    """One backend's part of a route: ``backend`` converts ``source`` to ``target``."""

    backend: Backend
    source: str
    target: str


@dataclass(frozen=True)
class Route:
    """How a file of one format becomes another: its ``hops``, one backend each. The first
    takes the open document, each next one the file the one before made."""

    hops: tuple[Hop, ...]

    @property
    def source(self) -> str:
        return self.hops[0].source

    @property
    def target(self) -> str:
        return self.hops[-1].target

    @property
    def backends(self) -> tuple[str, ...]:
        """The names of its backends, in the order they run."""
        return tuple(h.backend.name for h in self.hops)

    def unavailable(self) -> str | None:
        """Why the route cannot run here now: the words of its first backend that cannot;
        None when every one can."""
        for hop in self.hops:
            why = hop.backend.unavailable()
            if why is not None:
                return why
        return None


def _backends() -> dict[str, Backend]:
    from . import native, occt, solidworks

    return {b.name: b for b in (native.BACKEND, occt.BACKEND, solidworks.BACKEND)}


def backend(name: str) -> Backend:
    """The backend called ``name``; ``KeyError`` for none."""
    return _backends()[name]


def backends() -> dict[str, Backend]:
    """Every backend this library has, by name, in the order of :data:`ORDER`."""
    rank = {n: i for i, n in enumerate(ORDER)}
    found = _backends()
    return {n: found[n] for n in sorted(found, key=lambda n: (rank.get(n, len(ORDER)), n))}


def routes(source: str, target: str) -> list[Route]:
    """Every route the backends declare from ``source`` to ``target`` (registry ids),
    whether or not they can run here now, best first: each backend that converts the pair
    alone, by :data:`ORDER` (but the target's own program first while it can run here,
    :data:`OWN_PROGRAM`), then each pair of backends that meet in STEP (:data:`VIA`),
    the one that writes STEP of the source first. Empty when nothing converts the pair. A
    route through STEP never ends in the format it started from: a SOLIDWORKS part made a
    SOLIDWORKS part again through STEP would only lose its features."""
    ordered = list(backends().values())
    found = [Route((Hop(b, source, target),)) for b in ordered if (source, target) in b.pairs()]
    own = OWN_PROGRAM.get(target)
    if own is not None:  # the target's own program first, where it can run
        found.sort(key=lambda r: not (r.hops[0].backend.name == own and r.unavailable() is None))
    if VIA in (source, target) or source == target:
        return found
    for first in ordered:
        if (source, VIA) not in first.pairs():
            continue
        for second in ordered:
            if second is not first and (VIA, target) in second.pairs():
                found.append(Route((Hop(first, source, VIA), Hop(second, VIA, target))))
    return found


def _usable(source: str, target: str) -> list[Route]:
    declared = routes(source, target)
    if not declared:
        can = sources(target)
        raise UnsupportedOperationError(
            f"{format_name(source)} files cannot be converted to {target_name(target)}: "
            + (f"only {names(can)} files can" if can else "SolidSeas has no backend that writes them"),
            detail={"rule": "model_file", "value": source},
        )
    usable = [r for r in declared if r.unavailable() is None]
    if not usable:
        needed = [(h.backend.title, h.backend.unavailable()) for h in declared[0].hops]
        title, why = next(((t, w) for t, w in needed if w is not None), needed[-1])
        said = f"Writing {target_name(target)} from {format_name(source)} files needs {title}."
        raise FormatNotSupportedError(
            f"{said} {why or ''}".strip(), detail={"rule": "needs_extension", "value": target}
        )
    return usable


def route(source: str, target: str) -> Route:
    """The route a conversion from ``source`` to ``target`` takes here now: the first of
    :func:`routes` whose backends are all available. Raises ``UnsupportedOperationError``
    (rule ``model_file``) when no backend converts the pair, saying which formats can
    be, and ``FormatNotSupportedError`` (rule ``needs_extension``, ``detail.value`` the
    target) with what to add when backends that convert it are declared but none can run
    here now."""
    return _usable(source, target)[0]


def sources(target: str) -> frozenset[str]:
    """The registry ids some route converts to ``target``."""
    found = set()
    for b in backends().values():
        found.update(s for s, _ in b.pairs())
    return frozenset(s for s in found if routes(s, target))


def reader(format_id: str) -> Backend:
    """The backend that turns a file of ``format_id`` into STEP for SolidSeas' readers
    (:mod:`solidseas.formats.occt`): the first, by :data:`ORDER`, that converts the pair
    alone from the file's bytes and is available here, else the first that converts it,
    whose :meth:`Backend.convert_bytes` then says what it needs. ``KeyError`` for a
    format no backend turns into STEP."""
    found = [r.hops[0].backend for r in routes(format_id, VIA) if len(r.hops) == 1]
    if not found:
        raise KeyError(format_id)
    return next((b for b in found if b.unavailable() is None), found[0])


def unavailable(format_id: str) -> str | None:
    """Why no backend can read ``format_id`` here now (None when one can): the words of
    the backend that reads it (:func:`reader`), or that none reads it."""
    from ..formats import registry

    spec = registry.FORMATS.get(format_id)
    if spec is None or spec.backend is None:
        return f"SolidSeas has no backend that reads {spec.name if spec else format_id} files"
    try:
        return reader(format_id).unavailable()
    except KeyError:
        return f"SolidSeas has no backend that reads {spec.name} files"


def target_format(name: str) -> str:
    """The registry id ``convert`` writes for ``name`` (``iges``, ``brep``, ``step``,
    ``parasolid``, ``x_t``, ``x_b`` or ``sldprt``)."""
    fmt = TARGETS.get(str(name).lower()) if isinstance(name, str) else None
    if fmt is None:
        raise InvalidArgumentError(
            f"format is one of {', '.join(TARGETS)}", detail={"parameter": "format", "value": str(name)[:16]}
        )
    return fmt


@dataclass(frozen=True)
class ConvertResult:
    """A file :func:`convert` wrote: its ``path``, ``format`` (a registry id), size in
    ``bytes``, the ``backend`` that made it, the format it came from (``source_format``),
    the backend's ``report``, the backends of the ``route`` taken, in the order they ran,
    and their ``warnings``."""

    path: str
    format: str
    bytes: int
    backend: str
    source_format: str
    report: dict[str, Any]
    route: tuple[str, ...] = ()
    warnings: tuple[Any, ...] = ()


def source_format(doc) -> str:
    """The registry id of the open document ``doc``: ``solidworks`` for a SOLIDWORKS
    document, else its format."""
    from ..formats import registry
    from ..formats.base import ModelDocument

    return doc.format if isinstance(doc, ModelDocument) else registry.SOLIDWORKS


def convert(
    src: str | os.PathLike,
    out: str | os.PathLike,
    format: str,
    *,
    overwrite: bool = False,
    within: Any = None,
    max_file_bytes: int | None = None,
) -> ConvertResult:
    """Write the file ``src`` as ``format`` (:data:`TARGETS`) to ``out``
    (module notes): :func:`convert_document` of ``src`` opened read-only as
    ``open_any`` opens it, with ``within`` and ``max_file_bytes``."""
    from ..formats import open_any

    target_format(format)
    with open_any(os.fspath(src), within=within, max_file_bytes=max_file_bytes) as doc:
        return convert_document(doc, out, format, overwrite=overwrite)


def convert_document(
    doc,
    out: str | os.PathLike,
    format: str,
    *,
    overwrite: bool = False,
    configuration: str | None = None,
    allow_partial: bool = False,
) -> ConvertResult:
    """Write the open document ``doc`` as ``format`` (:data:`TARGETS`: a Parasolid file is
    text unless ``x_b`` or a file named ``.x_b`` asks for binary) to ``out`` through
    :func:`route`, checked before anything is read: it raises what that
    raises (``FormatNotSupportedError`` with rule ``needs_extension`` naming what to add,
    ``UnsupportedOperationError`` with rule ``model_file`` for a document no backend
    converts: a mesh, say, has no surfaces to write). ``configuration`` and
    ``allow_partial`` go to the native backend's STEP (:func:`solidseas.step.step_model`),
    which raises what it raises for a document it cannot write when no other route is
    left to try, and the export raises what it raises for the output
    (``OutputRefusedError`` for a file that exists, unless ``overwrite``; for a SOLIDWORKS
    part whatever ``overwrite`` says, :func:`write_new_part`)."""
    from ..export import write_new

    target = target_format(format)
    fmt = source_format(doc)
    usable = _usable(fmt, target)
    stem = os.path.splitext(
        os.path.basename(getattr(doc, "name", None) or getattr(doc, "path", None) or "model")
    )[0]
    taken, made = _first_that_takes(
        usable, doc, stem, configuration=configuration, allow_partial=allow_partial
    )
    if target == PARASOLID and _parasolid_text(format, out):  # the backend writes binary
        from ..parasolid import as_text

        made = replace(made, data=as_text(made.data, _product_name(stem) or "model"))

    def write(fh) -> int:
        fh.write(made.data)
        return len(made.data)

    if target == SOLIDWORKS:
        path, size = write_new_part(out, made.data)
    else:
        path, size = write_new(out, write, overwrite=overwrite)
    return ConvertResult(
        path,
        target,
        size,
        taken.hops[-1].backend.name,
        fmt,
        dict(made.report),
        taken.backends,
        tuple(made.warnings),
    )


def _parasolid_text(name: str, out: str | os.PathLike) -> bool:
    """Whether the Parasolid file ``out`` written as ``name`` is text: ``x_t``, or
    ``parasolid`` for a file not named as a binary one."""
    said = str(name).lower()
    if said in ("x_t", "x_b"):
        return said == "x_t"
    return os.path.splitext(os.fspath(out))[1].lower() not in BINARY_PARASOLID


def write_new_part(out: str | os.PathLike, data: bytes) -> tuple[str, int]:
    """Write the SOLIDWORKS part ``data`` to ``out``, a new file: never over a file, whatever
    is there, never to a device or a stream, through a temporary name and a rename, as the
    native part writer writes its parts (:func:`solidseas.nativewrite.container.write_new_file`).
    Returns the absolute path and the size; raises ``OutputRefusedError``."""
    from ..errors import OutputRefusedError
    from ..export import _refuse_special
    from ..nativewrite.container import write_new_file

    target = os.path.abspath(os.fspath(out))
    _refuse_special(target)
    exists = OutputRefusedError(
        f"{target} already exists; a SOLIDWORKS part SolidSeas writes never replaces a file",
        detail={"rule": "exists"},
    )
    if os.path.lexists(target):
        raise exists
    if not os.path.isdir(os.path.dirname(target)):
        raise OutputRefusedError(
            f"the folder {os.path.dirname(target)} does not exist", detail={"rule": "output_folder"}
        )
    try:
        write_new_file(target, data)
    except FileExistsError:
        raise exists from None
    return target, len(data)


def _first_that_takes(usable: list[Route], doc, stem: str, **options: Any) -> tuple[Route, Converted]:
    """The first route of ``usable`` whose backends take the document, and what it made.
    A backend that refuses the document itself passes it to the next route; when none is
    left, the first refusal is raised."""
    refused: BaseException | None = None
    for i, r in enumerate(usable):
        try:
            return r, _run(r, doc, stem, **options)
        except (UnsupportedOperationError, NotRepresentableError) as exc:
            refused = refused or exc
            if i + 1 < len(usable):
                continue
            if refused is exc:
                raise
            raise refused from exc
    raise AssertionError("no route to run")  # pragma: no cover - _usable never returns none


def _run(r: Route, doc, stem: str, **options: Any) -> Converted:
    first = r.hops[0]
    made = first.backend.convert_document(doc, first.source, first.target, name=stem, **options)
    warnings = list(made.warnings)
    for hop in r.hops[1:]:
        made = hop.backend.convert_bytes(made.data, hop.source, hop.target, name=_product_name(stem))
        warnings += made.warnings
    return replace(made, warnings=tuple(warnings))


def _product_name(stem: str) -> str | None:
    """The product name a file written gets: the source's name when it is plain ASCII
    (Open CASCADE writes it as it is), else the backend's default."""
    clean = stem.strip()
    if clean and len(clean) <= 120 and all(32 <= ord(c) < 127 and c != "'" for c in clean):
        return clean
    return None


def target_name(format_id: str) -> str:
    """The name a person knows ``format_id`` by: IGES, BREP, STEP, Parasolid, SLDPRT."""
    known = {"iges": "IGES", "occt_brep": "BREP", "step": "STEP", PARASOLID: "Parasolid"}
    return {**known, SOLIDWORKS: "SLDPRT"}.get(format_id, format_id)


def format_name(format_id: str) -> str:
    """The registry's name of ``format_id`` (``SOLIDWORKS``, ``Parasolid``, ``ACIS``...)."""
    from ..formats import registry

    spec = registry.FORMATS.get(format_id)
    return spec.name if spec is not None else format_id


def names(format_ids) -> str:
    """The formats ``format_ids`` named in a sentence: ``SOLIDWORKS, Parasolid and STEP``."""
    ids = sorted(set(format_ids), key=lambda f: (_NAMED.index(f) if f in _NAMED else len(_NAMED), f))
    said = [format_name(f) for f in ids]
    return ", ".join(said[:-1]) + " and " + said[-1] if len(said) > 1 else "".join(said)


def made_by(backend_name: str) -> str:
    """How a message says the backend ``backend_name`` made a file."""
    return MADE_BY.get(backend_name, f"through the {backend_name} backend")


__all__ = [
    "EXTENSIONS",
    "MIME_TYPES",
    "NATIVE",
    "ORDER",
    "PARASOLID",
    "TARGETS",
    "SOLIDWORKS",
    "VIA",
    "Backend",
    "ConvertResult",
    "Converted",
    "Hop",
    "Route",
    "backend",
    "backends",
    "convert",
    "convert_document",
    "format_name",
    "made_by",
    "names",
    "reader",
    "route",
    "routes",
    "source_format",
    "sources",
    "target_format",
    "target_name",
    "unavailable",
    "write_new_part",
]
