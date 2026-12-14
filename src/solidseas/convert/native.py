"""The ``native`` conversion backend: SolidSeas' own writers, in this process, with nothing
added (``docs/ARCHITECTURE.md`` section 5, provisional).

It writes STEP AP214 through :mod:`solidseas.step`: a SOLIDWORKS part or assembly, a
Parasolid transmit file, a part read from a STEP, ACIS SAB or Alibre Design file, and the
triangles of an STL, 3MF, OBJ, PLY, OFF, glTF or AMF file as solids and sheets of planar
faces (:data:`solidseas.step.MODEL_FILE_FORMATS`). Needing nothing, it is always available, so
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


class NativeBackend(Backend):
    """See the module notes."""

    name = "native"
    title = "SolidSeas"
    reads = READS
    writes = frozenset({"step"})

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
            {"name": b.name, "reason": b.reason, "message": b.message}
            for b in model.bodies
            if not b.written
        ][:MAX_LISTED],
    }


BACKEND = NativeBackend()

__all__ = ["BACKEND", "READS", "NativeBackend"]
