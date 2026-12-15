"""A SOLIDWORKS part of a STEP file's body, written by SolidSeas with no SOLIDWORKS.

:func:`step_part` reads the one solid of a STEP part as a Parasolid transmit
(:func:`solidseas.parasolid.model_parasolid`), measures its box, takes the file's product
data, and has :func:`solidseas.nativewrite.generate.write_part` write a part whose only
feature is that body imported (``docs/sldprt-spec/15.7-imported-body.md``). The generator
opens no file: this module gives it everything as an :class:`~.ir.ImportedBody`.

The part says what it was imported from as SOLIDWORKS records an import: the file's name
(never its folder), its last write time, and the format and protocol texts. The only texts
the specification knows are those of a STEP AP203 file, so a STEP file of any schema is
recorded as one (AP214 and AP242 files hold the same B-rep body). Whether SOLIDWORKS opens
such a part has not been tried: the specification's open questions (15.7.10) say what
rests on hypotheses.
"""

from __future__ import annotations

import datetime
import math
import os
import re
from dataclasses import dataclass, field
from typing import Any

from ..errors import NotRepresentableError, UnsupportedOperationError

# What the part records of the file imported (spec 15.7.6): the only texts it gives.
FORMAT, PROTOCOL = "STEP", "AP203"
DEFAULT_MAX_SECONDS = 120.0
# A file name the part can hold: no folder, no control character, at most this long.
MAX_NAME = 200
_BAD = re.compile(r"[\x00-\x1f\x7f/\\:]")
POINT = 29  # the XT node type of a point


@dataclass(frozen=True)
class StepPart:
    """A SOLIDWORKS part written from a STEP file: its bytes, and what went into it
    (``report``: ``faces``, ``schema`` the file's own, ``recorded_as`` what the part says
    it was imported from, ``file_name``, ``modified``, ``box_m``)."""

    data: bytes
    report: dict[str, Any] = field(default_factory=dict)
    warnings: tuple = ()


def step_part(
    doc,
    *,
    name: str | None = None,
    modified: datetime.datetime | None = None,
    max_seconds: float = DEFAULT_MAX_SECONDS,
) -> StepPart:
    """The STEP part ``doc`` (an open :class:`~solidseas.formats.step.StepDocument`) as a
    SOLIDWORKS part named ``name`` (default: the file's name without its extension).

    ``modified`` is the import's file time; by default the file's last write time, or now
    for a file read from memory. Raises ``UnsupportedOperationError`` for anything but a
    STEP part of exactly one solid body and no surface body (rules ``model_file`` and
    ``one_solid``), and what :func:`~solidseas.parasolid.model_parasolid` and the
    generator raise for a body they cannot write."""
    from ..formats.solidworks.parasolid import read_file
    from ..parasolid import model_parasolid
    from . import ir
    from .generate import Identity, write_part

    if getattr(doc, "format", None) != "step":
        raise UnsupportedOperationError(
            "SolidSeas writes a SOLIDWORKS part only from a STEP file; convert the file to STEP first",
            detail={"rule": "model_file", "value": getattr(doc, "format", None)},
        )
    m = model_parasolid(doc, name=name, body_types=("solid", "sheet"), max_seconds=max_seconds)
    solids, sheets = m.counts["solids"], m.counts["sheets"]
    if solids != 1 or sheets:
        raise UnsupportedOperationError(
            "SolidSeas writes a SOLIDWORKS part of one solid body, and this file holds "
            + _bodies(solids, sheets),
            detail={"rule": "one_solid", "value": f"{solids} solids, {sheets} sheets"},
        )
    transmit = m.transmit_bytes()
    box = _box(read_file(transmit))
    file_name = _file_name(doc)
    when = _modified(doc, modified)
    root = doc.root_product(max_seconds)
    texts = {
        "nomenclature": getattr(root, "name", None),
        "part_number": getattr(root, "id_text", None),
        "source": getattr(root, "formation_source", None),
        "revision": getattr(root, "formation_id", None),
        "definition": getattr(root, "definition_id", None),
    }
    stem = os.path.splitext(file_name)[0] or file_name
    body = ir.ImportedBody(
        id="import1",
        name=stem,
        file_name=file_name,
        modified=when,
        format=FORMAT,
        protocol=PROTOCOL,
        transmit=transmit,
        box_min=box[0],
        box_max=box[1],
        solids=1,
        sheets=0,
        **{k: (v or "")[:MAX_NAME] for k, v in texts.items()},
    )
    part_name = (name or stem).strip() or "part"
    try:
        data = write_part(ir.Document(part_name, [body]), identity=Identity.new(file_stem=part_name))
    except ir.IRError as exc:
        raise UnsupportedOperationError(
            f"the body cannot be written as a SOLIDWORKS part: {exc}", detail={"rule": "not_representable"}
        ) from exc
    _check(data, part_name)
    report = {
        "bodies": 1,
        "solids": 1,
        "sheets": 0,
        "faces": m.counts["faces"],
        "schema": getattr(doc, "variant", None),
        "recorded_as": f"{FORMAT} {PROTOCOL}",
        "file_name": file_name,
        "modified": when,
        "box_m": [list(box[0]), list(box[1])],
        "exact": True,
        "partial": False,
    }
    return StepPart(data, report, tuple(m.warnings))


def _check(data: bytes, name: str) -> None:
    """Read the part back as any SOLIDWORKS part is read: one part, its one solid the
    import's. Raises ``RuntimeError`` when it does not, so nothing is written."""
    from .. import open_document

    try:
        with open_document(data, name=name + ".sldprt") as part:
            kinds = [(b.body_type, b.source) for b in part.parasolid().bodies]
            doc_type = part.doc_type
    except Exception as exc:
        raise RuntimeError(f"the part made from the STEP file could not be read back: {exc}") from exc
    if doc_type != "part" or kinds != [("solid", "local-bodies")]:
        raise RuntimeError("the part made from the STEP file does not read back as one imported solid")


def _bodies(solids: int, sheets: int) -> str:
    parts = []
    if solids != 1 or not sheets:
        parts.append(f"{solids} solid bod{'y' if solids == 1 else 'ies'}")
    if sheets:
        parts.append(f"{sheets} surface bod{'y' if sheets == 1 else 'ies'}")
    return " and ".join(parts)


def _box(xt) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """The body's axis-aligned box in metres: its vertices' box, exact, grown where its
    triangles reach further (a curved face bulging past its edges) to the triangles plus
    the tessellation's chord, so the box holds the surface, at most that chord loose. The
    triangles are single precision, so they move a side only by more than that precision."""
    from ..tessellate import tessellate_transmit

    names = xt.field_names(POINT)
    at = names.index("pvec") if "pvec" in names else None
    points = [nd.vals[at] for nd in xt.nodes if nd.type == POINT and at is not None]
    t = tessellate_transmit(xt, body_types=("solid",))
    tri = t.mesh.bbox()
    if not points and tri is None:
        raise NotRepresentableError(
            "the body's faces could not be measured, so its box is unknown",
            detail={"rule": "no_box"},
        )
    lo = [min(p[k] for p in points) if points else math.inf for k in range(3)]
    hi = [max(p[k] for p in points) if points else -math.inf for k in range(3)]
    if tri is not None:
        for k in range(3):
            if tri[0][k] < lo[k] - _slack(lo[k]):
                lo[k] = float(tri[0][k]) - t.chord_m
            if tri[1][k] > hi[k] + _slack(hi[k]):
                hi[k] = float(tri[1][k]) + t.chord_m
    return (tuple(float(v) for v in lo), tuple(float(v) for v in hi))  # type: ignore[return-value]


def _slack(v: float) -> float:
    """How far a single-precision coordinate can be from ``v`` by rounding alone."""
    return 0.0 if not math.isfinite(v) else abs(v) * 1e-6 + 1e-9


def _file_name(doc) -> str:
    """The name of the file imported, with no folder (CLEANROOM.md 5): the document's own
    name, or the stem SolidSeas gave a file read from memory, as a ``.step``."""
    raw = doc.name or (os.path.basename(doc.path) if doc.path else "") or "model.step"
    base = re.split(r"[\\/]", raw)[-1]
    base = _BAD.sub("_", base).strip(" .") or "model.step"
    if not os.path.splitext(base)[1]:
        base += ".step"
    if len(base) > MAX_NAME:
        stem, ext = os.path.splitext(base)
        base = stem[: MAX_NAME - len(ext)] + ext
    return base


def _modified(doc, modified: datetime.datetime | None) -> str:
    """The import's file time as ISO 8601 in UTC, to the microsecond."""
    if modified is None:
        path = getattr(doc, "path", None)
        try:
            when = os.stat(path).st_mtime if path else None
        except OSError:
            when = None
        modified = (
            datetime.datetime.fromtimestamp(when, datetime.UTC)
            if when is not None
            else datetime.datetime.now(datetime.UTC)
        )
    elif modified.tzinfo is None:
        modified = modified.replace(tzinfo=datetime.UTC)
    t = modified.astimezone(datetime.UTC)
    return t.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
