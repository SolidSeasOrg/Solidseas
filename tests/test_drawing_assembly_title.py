"""An assembly drawing's title block reads the assembly's own document: its
properties, else its file name, and never the properties of a part it holds,
whose parts list lines carry their own (``docs/drawings/assemblies.md``)."""

from __future__ import annotations

from dataclasses import replace

from builders import TreeXml, assembly_with_tree
from drawing_golden_support import settings as company_settings
from drawing_parts import MM, box
from solidseas.drawing import display as D
from solidseas.drawing import document, pipeline
from solidseas.formats.solidworks import open_document
from test_drawing_assembly import _synthetic_assembly

PART = (("PartNo", "PLATE-7"), ("Revision", "1"), ("DwgNo", "PLATE-7-DWG"), ("Title", "PLATE 7"))


def _assembly(own_properties):
    """Two plates as an assembly whose own properties are ``own_properties``, each
    plate's parts list line holding the plate's properties."""
    stage = _synthetic_assembly(
        [
            ("1", "plate7", box(40 * MM, 30 * MM, 5 * MM), (0.0, 0.0, 0.0)),
            ("2", "plate8", box(40 * MM, 30 * MM, 5 * MM), (60 * MM, 0.0, 0.0)),
        ]
    )

    def source(*args, **kw):
        src = stage(*args, **kw)
        contents = src.assembly
        lines = tuple(replace(line, properties=PART) for line in contents.bom)
        return replace(src, properties=tuple(own_properties), assembly=replace(contents, bom=lines))

    return pipeline.run(None, settings=company_settings(), stages={"source": source})


def _title_block(drawing) -> dict:
    (first, *_rest) = D.sheets_of(drawing.sheet)
    return dict(next(a for a in first.annotations if isinstance(a, D.TitleBlock)).fields)


def test_the_title_block_reads_the_assemblys_own_properties():
    own = (("PartNo", "ASM-100"), ("Revision", "B"), ("DwgNo", "ASM-100-DWG"), ("Title", "FRAME"))
    made = _assembly(own)
    fields = _title_block(made.drawing)
    assert (fields["part_number"], fields["number"], fields["title"]) == ("ASM-100", "ASM-100-DWG", "FRAME")
    assert fields["model"].startswith("ASM-100 B "), fields["model"]
    assert document.title_text(made.drawing, "part_number") == "ASM-100"
    assert made.drawing.model["part_number"] == "ASM-100" and made.drawing.model["model_revision"] == "B"


def test_an_assembly_without_properties_is_named_by_its_file_not_by_a_part():
    made = _assembly(())
    fields = _title_block(made.drawing)
    stem = made.source.name.rsplit(".", 1)[0]
    assert fields["number"] == fields["part_number"] == stem.upper()
    assert fields["model"].startswith(f"{stem} "), fields["model"]
    assert "PLATE" not in " ".join(fields[k] for k in ("number", "part_number", "title", "model"))
    assert made.drawing.model["part_number"] is None


def test_a_sub_assemblys_configuration_of_the_same_name_is_not_the_assemblys(tmp_path):
    # The configuration whose properties the title block reads is the assembly's own,
    # found by its id. A sub-assembly's "Default" listed first in the component tree
    # lent the assembly's "Default" its id (0, not 1), and the sub-assembly's file was
    # counted among the assembly's own.
    t = TreeXml()
    t.file("2", "C:\\J\\sub.SLDASM", "ASSEMBLY")
    t.file("3", "C:\\J\\p.SLDPRT")
    t.model("m2", "2", "Default")
    t.model("m3", "3", "Default")
    t.configuration("Default", "m2")  # swID 0, the sub-assembly's
    t.top("m1", "Default")  # swID 1, the assembly's own
    t.ref("m1", "sub", 1, "m2")
    t.ref("m2", "p", 1, "m3")
    path = tmp_path / "top.SLDASM"
    path.write_bytes(assembly_with_tree(t))
    with open_document(str(path)) as doc:
        assert doc.configuration("Default").id == 1
        assert doc.metadata.own_file_ids == {"1"}
        assert [c["model_ref"] for c in doc.metadata.tree["configs"]] == ["m1"]
        tree = doc.components()
        assert tree.configuration == "Default"
        assert [c.name for c in tree.children] == ["sub-1"]
        assert [c.name for c in tree.children[0].children] == ["p-1"]
