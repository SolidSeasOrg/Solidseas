"""Synthetic assemblies for the assembly drawing tests: a stand-in for the source stage
built from ``drawing_parts`` solids, so the model stage and everything after it run as
on a file, with parts list lines of several instances each (a plate and the screws
that hold something to it, as a kit of hardware is drawn).
"""

from __future__ import annotations

import hashlib

import drawing_parts
from drawing_parts import MM, box
from solidseas.drawing import assembly
from solidseas.drawing import types as T
from solidseas.drawing.source import DrawingSource, SourceBody, SourceUnits
from solidseas.formats.solidworks.components import Placement
from solidseas.formats.solidworks.parasolid import ParasolidBody

IDENTITY = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def kit_stage(lines, name: str = "kit.SLDASM"):
    """A source stage for an assembly whose parts list is ``lines``, each ``(item, file
    stem, part number, description, Part, [translation in metres, ...])``: one parts list
    line of as many instances as translations, named ``STEM-1``, ``STEM-2`` and so on."""
    placed, instances, bom, records = [], [], [], []
    for item, stem, number, description, part, places in lines:
        xt, _truth = drawing_parts.build(part)
        body = ParasolidBody("Config-0/body1", 0, "Default", "partition", None, "solid", xt)
        ids = []
        for k, at in enumerate(places, 1):
            inst = f"{stem}-{k}"
            ids.append(inst)
            body_name = f"{inst}/Config-0/body1"
            instances.append(assembly.AssemblyInstance(inst, inst, stem, "Default", item, (len(placed),)))
            placed.append(assembly.PlacedBody(body, body_name, Placement(IDENTITY, at), inst))
            records.append(SourceBody(body_name, "solid", 6, True))
        bom.append(
            T.BomLine(
                item,
                number,
                description,
                quantity=len(places),
                instances=tuple(ids),
                file=f"{stem}.SLDPRT",
            )
        )
    digest = hashlib.sha256(repr([(ln[0], ln[1], ln[5]) for ln in lines]).encode()).hexdigest()

    def stage(part=None, *, configuration=None, bodies=None, units=None, title_names=(), limits=None):
        return DrawingSource(
            name=name,
            format=assembly.FORMAT,
            kind="brep",
            configuration="Default",
            bodies=tuple(records),
            units=SourceUnits("mm", "file", None, "mm"),
            material=None,
            properties=(),
            hints=(),
            sha256=hashlib.sha256(digest.encode()).hexdigest(),
            geometry_digest=digest,
            properties_digest="0" * 64,
            _bodies=tuple(placed),
            assembly=assembly.AssemblyContents(tuple(instances), tuple(placed), tuple(bom)),
        )

    return stage


def plate_kit(screws: int = 4):
    """A 120 x 80 x 10 mm plate (item 1), a 40 x 30 x 15 mm block on it (item 2) and
    ``screws`` 6 x 6 x 20 mm screws standing on the plate round the block (item 3, part
    number 91290A250, described as socket head cap screws), and two 10 x 10 x 4 mm
    spacers (item 4)."""
    spots = [(8, 8), (106, 8), (8, 66), (106, 66), (57, 8), (57, 66), (8, 37), (106, 37)]
    return kit_stage(
        [
            (
                "1",
                "base_plate",
                "BASE-PLATE",
                "BASE PLATE",
                box(120 * MM, 80 * MM, 10 * MM),
                [(0.0, 0.0, 0.0)],
            ),
            (
                "2",
                "block",
                "BLOCK",
                "MOUNTING BLOCK",
                box(40 * MM, 30 * MM, 15 * MM),
                [(40 * MM, 25 * MM, 10 * MM)],
            ),
            (
                "3",
                "91290A250",
                "91290A250",
                "SHCS M5 X 20",
                box(6 * MM, 6 * MM, 20 * MM),
                [(x * MM, y * MM, 10 * MM) for x, y in spots[:screws]],
            ),
            (
                "4",
                "spacer",
                "SP-10",
                "SPACER",
                box(10 * MM, 10 * MM, 4 * MM),
                [(25 * MM, 30 * MM, 10 * MM), (85 * MM, 40 * MM, 10 * MM)],
            ),
        ]
    )
