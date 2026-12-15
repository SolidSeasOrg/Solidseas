"""The ``native`` conversion backend: SolidSeas' own writers, in this process, with nothing
added (``docs/ARCHITECTURE.md`` section 5, provisional).

It writes STEP AP214 through :mod:`solidseas.step`: a SOLIDWORKS part or assembly, a
Parasolid transmit file, a part read from a STEP, ACIS SAB or Alibre Design file, and the
triangles of an STL, 3MF, OBJ, PLY, OFF, glTF or AMF file as solids and sheets of planar
faces (:data:`solidseas.step.MODEL_FILE_FORMATS`). It writes Parasolid of the same files
but SOLIDWORKS documents and Parasolid files (:data:`PARASOLID_READS`), the bodies their
readers build, through :func:`solidseas.parasolid.model_parasolid`: a binary transmit
(``.x_b``), which :func:`solidseas.convert.convert_document` makes text for an ``.x_t``.
A SOLIDWORKS part's own bodies are written by Export Parasolid
(:meth:`~solidseas.formats.solidworks.Document.parasolid`), not here. It writes a
SOLIDWORKS part of a STEP file's one solid, as an imported body
(:func:`solidseas.nativewrite.fromstep.step_part`), with no SOLIDWORKS; where SOLIDWORKS
itself can run, :func:`solidseas.convert.routes` puts it first for that target.

Needing nothing, it is always available, so
:func:`solidseas.convert.route` takes it first for those pairs, and as the first half of a
route that another backend finishes (a SOLIDWORKS part to IGES: this STEP, then the OCCT
backend's IGES of it).

A part's solids and surface bodies are both written, in the configuration asked for (the
active one by default), an assembly with its parts placed. Geometry STEP cannot hold
without loss is refused (:class:`~solidseas.errors.NotRepresentableError`) unless
``allow_partial`` leaves it out; an assembly or a placed body the reader of a STEP, ACIS or
Alibre file holds is refused too (``UnsupportedOperationError``), which lets the engine try
the next backend that converts the pair.
"""

from __future__ import annotations

from typing import Any

from ..errors import FormatNotSupportedError
from . import Backend, Converted

MAX_LISTED = 1_000  # bodies left out, named in the report
# What solidseas.step writes STEP of: SOLIDWORKS documents and its MODEL_FILE_FORMATS, named
# here so that asking what converts what does not import the writer.
READS = frozenset(
    {"solidworks", "parasolid", "step", "acis", "alibre", "stl", "3mf", "obj", "ply", "off", "gltf", "amf"}
)
# What solidseas.parasolid.model_parasolid writes Parasolid of (its MODEL_FORMATS).
PARASOLID_READS = READS - {"solidworks", "parasolid"}
# What solidseas.nativewrite.fromstep writes a SOLIDWORKS part of.
PART_READS = frozenset({"step"})


class NativeBackend(Backend):
    """See the module notes."""

    name = "native"
    title = "SolidSeas"
    reads = READS
    writes = frozenset({"step", "parasolid", "solidworks"})

    def pairs(self) -> frozenset[tuple[str, str]]:
        return frozenset(
            {(s, "step") for s in READS}
            | {(s, "parasolid") for s in PARASOLID_READS}
            | {(s, "solidworks") for s in PART_READS}
        )

    def unavailable(self) -> str | None:
        return None

    def _check(self, format_id: str, target: str) -> None:
        if (format_id, target) not in self.pairs():
            raise FormatNotSupportedError(
                f"SolidSeas does not convert {format_id} to {target} itself",
                detail={"rule": "no_reader", "value": format_id},
            )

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
        from ..step import step_bytes, step_model

        self._check(format_id, target)
        if target == "parasolid":
            return _parasolid(doc, name=name, configuration=configuration, allow_partial=allow_partial)
        if target == "solidworks":
            return _part(doc, name=name, configuration=configuration)
        model = step_model(
            doc,
            configuration,
            name=name or None,
            body_types=("solid", "sheet"),
            allow_partial=allow_partial,
        )
        return Converted("step", step_bytes(model), _report(model), tuple(model.warnings))

    def convert_bytes(
        self, data: bytes, format_id: str, target: str, *, name: str | None = None
    ) -> Converted:
        """:meth:`convert_document` of ``data`` opened as a file of ``format_id``. An
        assembly's parts are not found this way: it has no folder to look in."""
        from ..formats import open_any, registry

        self._check(format_id, target)
        spec = registry.FORMATS[format_id]
        stem = name or "model"
        forced = None if format_id == registry.SOLIDWORKS else format_id
        with open_any(bytes(data), name=stem + spec.extensions[0], format=forced) as doc:
            return self.convert_document(doc, format_id, target, name=stem)


def _parasolid(doc, *, name: str | None, configuration: str | None, allow_partial: bool) -> Converted:
    """The model file ``doc``'s bodies as a binary Parasolid file (``.x_b``), and the report."""
    from ..errors import ConfigurationNotFoundError
    from ..parasolid import model_parasolid

    if configuration is not None and configuration != doc.active_configuration:
        raise ConfigurationNotFoundError(f"the file has no configuration named {configuration!r}")
    m = model_parasolid(doc, name=name or None, allow_partial=allow_partial)
    report = {
        **{k: m.counts[k] for k in ("bodies", "solids", "sheets", "faces", "nodes")},
        "schema": m.schema,
        "exact": True,
        "partial": any(w.code == "parasolid_bodies_left_out" for w in m.warnings),
        "bodies_written": list(m.bodies)[:MAX_LISTED],
    }
    return Converted("parasolid", m.x_b(), report, m.warnings)


def _part(doc, *, name: str | None, configuration: str | None) -> Converted:
    """The STEP file ``doc``'s one solid as a SOLIDWORKS part, and the report."""
    from ..errors import ConfigurationNotFoundError
    from ..nativewrite.fromstep import step_part

    if configuration is not None and configuration != doc.active_configuration:
        raise ConfigurationNotFoundError(f"the file has no configuration named {configuration!r}")
    p = step_part(doc, name=name or None)
    return Converted("solidworks", p.data, dict(p.report), p.warnings)


def _report(model) -> dict[str, Any]:
    """What the STEP holds, as a backend reports it: its counts, whether it is exact, the
    largest approximation's deviation in millimetres, and the bodies left out."""
    c = model.counts
    dev = model.max_deviation_m
    return {
        "products": c.get("products"),
        "instances": c.get("instances"),
        "solids": c.get("solids"),
        "sheets": c.get("sheets"),
        "faces": c.get("faces"),
        "exact": model.exact,
        "max_deviation_mm": None if dev is None else dev * 1000.0,
        "partial": model.partial,
        "left_out": [
            {"name": b.name, "reason": b.reason, "message": b.message} for b in model.bodies if not b.written
        ][:MAX_LISTED],
    }


BACKEND = NativeBackend()

__all__ = ["BACKEND", "READS", "NativeBackend"]
