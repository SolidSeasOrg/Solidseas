"""The clean-room generator's imported body (``docs/sldprt-spec`` 15.7).

Implementation-side tests: a STEP box written here (tests/p21_writers.py) is read with
SolidSeas' own ``model_parasolid``, carried into the IR as transmit bytes, written as a
part, and read back with SolidSeas' public reader. No SOLIDWORKS-made file is used.
"""

import dataclasses
import struct
import sys
import zlib
from datetime import UTC, datetime

import pytest

import p21_writers
from solidseas import open_document
from solidseas.formats import open_any
from solidseas.nativewrite import container, ir
from solidseas.nativewrite import generate as gen
from solidseas.parasolid import model_parasolid

IDENT = gen.Identity(
    when=datetime(2026, 3, 7, 9, 5, 1, tzinfo=UTC),
    key_index=7,
    anim_guid="{0F1E2D3C-4B5A-4978-8695-A4B3C2D1E0F9}",
    exch_front="11111111-2222-4333-8444-555555555555",
    exch_top="21111111-2222-4333-8444-555555555555",
    exch_right="31111111-2222-4333-8444-555555555555",
    exch_doc="41111111-2222-4333-8444-555555555555",
    exch_config="51111111-2222-4333-8444-555555555555",
)
AP203 = "CONFIG_CONTROL_DESIGN"  # the STEP schema of protocol AP203
FILE_NAME = "box.step"
ZLB_MAGIC = bytes.fromhex("231DD571DA8148A2A85898B21B89EF99")  # docs/FORMAT.md 4.1


@pytest.fixture(scope="module")
def step_box(tmp_path_factory):
    """The 10 by 20 by 30 mm box of p21_writers as a STEP file of AP203, read with
    ``model_parasolid``: (transmit, counts)."""
    path = tmp_path_factory.mktemp("step") / FILE_NAME
    path.write_bytes(p21_writers.box_file(schema=AP203))
    with open_any(str(path)) as doc:
        m = model_parasolid(doc)
    return m.transmit_bytes(), dict(m.counts)


@pytest.fixture(scope="module")
def step_pair(tmp_path_factory):
    """Two boxes in one STEP file, read with ``model_parasolid``: (transmit, counts)."""
    f, _ids = p21_writers.part_file(
        lambda f: [p21_writers.box_brep(f), p21_writers.box_brep(f, origin=(50.0, 0.0, 0.0), name="box2")],
        schema=AP203,
    )
    path = tmp_path_factory.mktemp("step") / "pair.step"
    path.write_bytes(f.bytes())
    with open_any(str(path)) as doc:
        m = model_parasolid(doc)
    return m.transmit_bytes(), dict(m.counts)


def imported(read: tuple[bytes, dict], **kw) -> ir.ImportedBody:
    """The body ``read`` gives, (transmit, counts), as an IR item; ``kw`` changes any field."""
    transmit, counts = read
    values = dict(
        id="i1",
        name="Imported1",
        file_name=FILE_NAME,
        modified="2026-03-01T08:30:15.25Z",
        format="STEP",
        protocol="AP203",
        transmit=transmit,
        box_min=(0.0, 0.0, 0.0),
        box_max=(0.01, 0.02, 0.03),
        solids=counts["solids"],
        sheets=counts["sheets"],
        nomenclature="part",
        part_number="BX-10 & <20>",
        source="NOT_KNOWN",
        revision="A",
        definition="design",
    )
    values.update(kw)
    return ir.ImportedBody(**values)


def design(*features, properties=()) -> ir.Document:
    return ir.Document("imported", list(features), properties=list(properties))


def box(n: int) -> list:
    pts = [
        ir.Point(f"p{n}{i}", x, y) for i, (x, y) in enumerate(((0, 0), (0.01, 0), (0.01, 0.02), (0, 0.02)))
    ]
    lines = [ir.Curve(f"l{n}{i}", "line", [pts[i].id, pts[(i + 1) % 4].id]) for i in range(4)]
    sk = ir.Sketch(f"s{n}", f"Sketch{n}", ir.Plane.named("xy"), pts, lines)
    return [sk, ir.Extrude(f"e{n}", f"Extrude{n}", sk.id, 0.03)]


# ------------------------------------------------------------------ the IR
def test_an_imported_body_round_trips_through_json(step_box):
    doc = design(imported(step_box))
    back = ir.from_json(ir.to_json(doc))
    assert back == doc
    assert isinstance(back.features[0], ir.ImportedBody) and back.features[0].transmit == step_box[0]


@pytest.mark.parametrize(
    "name",
    ["C:\\parts\\box.step", "parts/box.step", "/box.step", "C:box.step", "", " ", ".", ".."],
)
def test_a_file_name_with_a_folder_is_refused(step_box, name):
    with pytest.raises(ir.IRError, match="file name alone"):
        ir.validate(design(imported(step_box, file_name=name)))


@pytest.mark.parametrize(
    "change",
    [
        {"modified": "2026-03-01T08:30:15"},  # no offset from UTC
        {"modified": "last Tuesday"},
        {"transmit": b""},
        {"transmit": "PS"},
        {"solids": -1},
        {"sheets": True},
        {"box_min": (0.0, 0.0)},
        {"box_min": (0.0, 0.03, 0.0)},  # above the maximum
        {"box_max": (0.01, float("nan"), 0.03)},
        {"revision": 1},
    ],
)
def test_an_imported_body_the_ir_cannot_hold_is_refused(step_box, change):
    with pytest.raises(ir.IRError):
        ir.validate(design(imported(step_box, **change)))


# ------------------------------------------------------------------ the slots (15.7.6)
def test_the_slots_of_an_imported_body(step_box):
    transmit, counts = step_box
    p = gen.plan(design(imported((transmit, counts))), identity=IDENT)
    s = p.slots
    unix = int(IDENT.when.timestamp())
    filetime = (unix + 11644473600) * 10_000_000
    (f,) = s["features"]
    assert f["name"] == "box.step<1>" and f["imported"] is True
    assert (f["sketch"], f["cut"], f["fillet"], f["log_modified"], f["used_up"]) == (
        False,
        False,
        False,
        True,
        False,
    )
    assert (f["id"], f["body_id"], f["body_label"]) == (38, 101, "body1")
    assert f["transmit"] == transmit
    assert (f["created"], f["modified"], f["time"]) == (unix, unix, filetime)
    assert set(f["folders"]) == {
        "surface",
        "solid",
        "axes",
        "axes_end",
        "planes",
        "planes_end",
        "graphics",
        "graphics_end",
        "sketches",
        "sketches_end",
        "curves",
        "curves_end",
    }
    assert all(v == {"time": filetime} for v in f["folders"].values())
    assert (f["cache_memo"], f["counter_marks"], f["map_counter"]) == (0.0, 6, 5071)
    assert (s["model.imported"], s["model.solid"], s["model.built"], s["model.box"]) == (
        True,
        True,
        False,
        False,
    )
    assert s["hdr.next_id"] == 38
    # 15.6.6's row for an imported body alone.
    assert (s["doc.stamp"], s["doc.stamp2"], s["fixed.id_base"]) == (115, 103, 103)
    assert s["model.min"] == [0.0, 0.0, 0.0] and s["model.max"] == [0.01, 0.02, 0.03]
    assert s["import.path"] == "box.step" and s["import.stem"] == "box"
    # 2026-03-01T08:30:15.25Z as a FILETIME, to the microsecond.
    when = datetime(2026, 3, 1, 8, 30, 15, tzinfo=UTC)
    assert s["import.time"] == (int(when.timestamp()) + 11644473600) * 10_000_000 + 2_500_000
    assert (s["import.format"], s["import.protocol"]) == ("STEP", "AP203")
    assert [(q["name"], q["pid"], q["text"], q["imported"]) for q in s["props"]] == [
        ("Nomenclature", 3, "part", True),
        ("Part Number", 4, "BX-10 & <20>", True),
        ("Source", 5, "NOT_KNOWN", True),
        ("Revision", 6, "A", True),
        ("Definition", 7, "design", True),
    ]
    assert s["props"][1]["xml_text"] == "BX-10 &amp; &lt;20&gt;"
    assert [b["name"] for b in s["bodies"]] == ["box.step<1>"]
    assert p.names == {"i1": "box.step<1>", "Imported1": "box.step<1>"} and p.left_out == []
    kw = {k["id"]: (k["name"], k["type"]) for k in s["meta.kw_features"]}
    assert kw[26] == ("Surface Bodies1", "Surface Bodies") and kw[27] == ("Solid Bodies1", "Solid Bodies")
    assert kw[29] == ("Axes1___EndTag___", "Folder") and kw[37] == ("Curves1___EndTag___", "Folder")
    assert kw[38] == ("box.step<1>", "Multi_CAD_Imported")
    assert s["meta.kw_extrusions"] == []


@pytest.mark.parametrize(
    ("name", "stem"),
    [("box.step", "box"), ("box.v2.STEP", "box.v2"), (".step", ".step"), ("box", "box"), ("box.", "box")],
)
def test_the_import_stem_is_the_name_without_its_extension(step_box, name, stem):
    s = gen.plan(design(imported(step_box, file_name=name)), identity=IDENT).slots
    assert s["import.stem"] == stem and s["import.path"] == name and s["features"][0]["name"] == name + "<1>"


def test_designed_items_say_they_are_not_imported():
    s = gen.plan(ir.Document("one", box(1), properties=[ir.Property("Note", "x")]), identity=IDENT).slots
    assert [f["imported"] for f in s["features"]] == [False, False]
    assert [q["imported"] for q in s["props"]] == [False]
    assert (s["model.imported"], s["model.built"], s["model.box"]) == (False, True, True)
    assert "import.path" not in s


# ------------------------------------------------------------------ the part
def test_an_imported_step_box_is_written_and_reads_back(step_box):
    transmit, counts = step_box
    doc = design(imported((transmit, counts)))
    blob = gen.write_part(doc, identity=IDENT)
    assert blob == gen.write_part(doc, identity=IDENT)  # the same design and identity, the same bytes
    part = container.read_document(blob)
    names = [m.name for m in part.members]
    assert names == sorted(gen.MEMBERS + gen.IMPORT_MEMBERS, key=lambda n: n.encode("utf-8"))
    assert names[0] == "Config-0-FeatureBodies/LocalBodies" and len(names) == 36
    members = gen.assemble(gen.plan(doc, identity=IDENT).slots)
    for m in part.members:
        assert m.data == members[m.name]

    # LocalBodies (15.7.3): one feature, by name, one body, not used up, in one ZLB block.
    raw = part.data("Config-0-FeatureBodies/LocalBodies")
    name = "box.step<1>"
    cstr = b"\xff\xfe\xff" + bytes([len(name)]) + name.encode("utf-16-le")  # README 15.0.3 cstr
    head = struct.pack("<I", 1) + cstr + struct.pack("<III", 0, 1, 0) + b"\0"
    assert raw.startswith(head)
    body_size = struct.unpack_from("<I", raw, len(head))[0]
    assert len(head) + 4 + body_size == len(raw)
    at = len(head) + 4
    assert raw[at] == 0
    block_size = struct.unpack_from("<I", raw, at + 1)[0]
    block = raw[at + 5 :]
    assert len(block) == block_size and block.startswith(ZLB_MAGIC)
    decoded, packed = struct.unpack_from("<II", block, 16)
    assert decoded == len(transmit)
    assert zlib.decompress(block[24 : 24 + packed]) == transmit
    assert len(block) == 24 + packed + 8

    # SolidSeas' reader: a part with the import's five properties and the body in LocalBodies.
    with open_document(blob, name="imported.sldprt") as d:
        assert d.doc_type == "part" and d.warnings == []
        assert d.property_values() == {
            "Nomenclature": "part",
            "Part Number": "BX-10 & <20>",
            "Source": "NOT_KNOWN",
            "Revision": "A",
            "Definition": "design",
        }
        result = d.parasolid()
        (b,) = result.bodies
        assert (b.body_type, b.source, b.feature) == ("solid", "local-bodies", "box.step<1>")
        assert b.valid and result.problems == []
        valid = b.report["valid"]
        assert valid["nodes"] == counts["nodes"] and valid["census"]["FACE"] == counts["faces"] == 6
        assert transmit in b.x_b()
        assert d.embedded_paths() == ([], [])


def test_the_written_part_carries_no_path_account_or_host(step_box, tmp_path):
    blob = gen.write_part(design(imported(step_box, file_name="box.step")), identity=IDENT)
    for text in (str(tmp_path).encode(), str(tmp_path).encode("utf-16-le")):
        assert text not in blob  # the folder the STEP file was in
    with open_document(blob, name="imported.sldprt") as d:
        report = d.path_report()
    assert report.complete and report.paths == () and report.hosts == ()
    # CLEANROOM.md 5: author fields are empty or name SolidSeas, as in every designed part; the
    # one other field is the part's own file name at save, the design's name (15.6.6).
    assert {a.name for a in report.accounts} <= {gen.slots.AUTHOR}
    fields = {(f.field, f.value) for f in report.identity_fields}
    assert {v for k, v in fields if k != "file_name_at_save"} <= {gen.slots.AUTHOR}
    assert {v for k, v in fields if k == "file_name_at_save"} <= {"imported"}


def test_a_large_body_is_one_zlib_chunk(step_box):
    # spec question (15.7.10 question 8): one chunk at any size, which docs/FORMAT.md 4.1 allows.
    transmit, counts = step_box
    big = transmit + bytes(300_000)
    blob = gen.write_part(design(imported((big, counts))), identity=IDENT)
    raw = container.read_document(blob).data("Config-0-FeatureBodies/LocalBodies")
    block = raw[raw.index(ZLB_MAGIC) :]
    decoded, packed = struct.unpack_from("<II", block, 16)
    assert decoded == len(big) and len(block) == 24 + packed + 8


def _user_properties(xml: bytes) -> tuple[list, list, list]:
    """docProps/custom.xml's UserDefinedProperties: its children, the named property
    elements and the name dictionary's entries."""
    import xml.etree.ElementTree as ET

    user = ET.fromstring(xml).findall("propertySection")[1]
    named = [e for e in user if e.tag == "property" and e.get("name")]
    return list(user), named, user.findall("propertyNameDictionaryElement")


def test_an_imports_properties_come_before_the_name_dictionary(step_box):
    # 15.7.9: the order turns on model.imported; a designed part keeps 15.1.4's, whatever the count.
    members = gen.assemble(gen.plan(design(imported(step_box)), identity=IDENT).slots)
    children, named, dictionary = _user_properties(members["docProps/custom.xml"])
    assert [e.get("name") for e in named] == [
        "Nomenclature",
        "Part Number",
        "Source",
        "Revision",
        "Definition",
    ]
    assert children.index(named[-1]) < children.index(dictionary[0])
    assert [(e.get("name"), e.get("pid")) for e in dictionary] == [
        ("", "0"),
        ("Definition", "7"),
        ("Nomenclature", "3"),
        ("Part Number", "4"),
        ("Revision", "6"),
        ("Source", "5"),
    ]
    props = [ir.Property(n, "x") for n in ("Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot")]
    members = gen.assemble(gen.plan(ir.Document("one", box(1), properties=props), identity=IDENT).slots)
    children, named, dictionary = _user_properties(members["docProps/custom.xml"])
    assert len(named) == 6 and children.index(dictionary[-1]) < children.index(named[0])


def test_the_imported_shape_of_spec_constants(step_box):
    shapes = [pair for pair in gen._shapes() if pair[0][0].name == "imported"]
    assert len(shapes) == 1
    (doc_a, id_a), (doc_b, id_b) = shapes[0]
    (a,), (b,) = doc_a.features, doc_b.features
    # 15.0.7: the box, the file's name and time and the five texts differ, each text keeping its length.
    assert a.box_max != b.box_max and a.modified != b.modified
    for k in ("file_name", *ir.IMPORT_TEXTS[2:]):
        ta, tb = getattr(a, k), getattr(b, k)
        assert len(ta) == len(tb) and ta[0] != tb[0], k
    assert (a.format, a.protocol) == (b.format, b.protocol) == ("STEP", "AP203")
    # The transmit is the design's: a real one changes LocalBodies alone, which is left out.
    stand_in = gen.assemble(gen.plan(doc_a, identity=id_a).slots)
    real_doc = ir.Document(doc_a.name, [dataclasses.replace(a, transmit=step_box[0])])
    real = gen.assemble(gen.plan(real_doc, identity=id_a).slots)
    assert stand_in.keys() == real.keys() == set(gen.MEMBERS + gen.IMPORT_MEMBERS)
    assert [n for n in stand_in if stand_in[n] != real[n]] == ["Config-0-FeatureBodies/LocalBodies"]
    # The import's own records give constant runs, the ID map's text among them (15.7.4).
    text = "MISSING_PERSISTENT_ID".encode("utf-16-le")
    assert any(text in m for m in real.values()) and any(text in c for c in gen.SPEC_CONSTANTS)


def test_generation_with_an_import_reads_no_file(step_box):
    doc = design(imported(step_box))
    gen.write_part(doc, identity=IDENT)
    opened: list[str] = []

    def hook(event, args):
        if event == "open":
            opened.append(str(args[0]))

    sys.addaudithook(hook)
    before = len(opened)
    gen.write_part(doc)
    assert opened[before:] == []


# ------------------------------------------------------------------ refusals (15.7.1)
def refusal(doc: ir.Document) -> list[str]:
    with pytest.raises(gen.NativeWriteUnsupported) as e:
        gen.plan(doc, identity=IDENT)
    return e.value.items


def test_a_feature_after_the_import_is_refused(step_box):
    items = refusal(design(imported(step_box), *box(1)))
    after = "a feature after an imported body is not written yet (only an imported body alone is specified)"
    assert items == [f"Sketch1: {after}", f"Extrude1: {after}"]
    p = gen.plan(design(imported(step_box), *box(1)), identity=IDENT, allow_partial=True)
    assert [f["name"] for f in p.slots["features"]] == ["box.step<1>"]
    assert p.left_out == items


def test_an_import_that_is_not_the_first_feature_is_refused(step_box):
    items = refusal(design(*box(1), imported(step_box)))
    assert items == ["Imported1: an imported body is written only as the part's first feature"]
    p = gen.plan(design(*box(1), imported(step_box)), identity=IDENT, allow_partial=True)
    assert [f["name"] for f in p.slots["features"]] == ["Sketch1", "Boss-Extrude1"]
    assert p.slots["model.imported"] is False


def test_a_transmit_of_two_bodies_is_refused(step_pair):
    transmit, counts = step_pair
    assert (counts["bodies"], counts["solids"]) == (2, 2)  # model_parasolid gives an ASSEMBLY root
    (item,) = refusal(design(imported((transmit, counts))))
    assert item == (
        "Imported1: an imported body is written only from a transmit of one solid body, "
        "not 2 solid and 0 sheet bodies"
    )


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"sheets": 1, "solids": 0}, "not 0 solid and 1 sheet bodies"),
        ({"suppressed": True}, "suppressed imported body"),
        ({"transmit": b"**ABCDEFGHIJKLMNOPQRSTUVWXYZ"}, "not a neutral binary transmit with no text header"),
        ({"protocol": "AP214"}, "only a STEP file of protocol AP203"),
        ({"format": "IGES", "protocol": ""}, "only a STEP file of protocol AP203"),
        ({"file_name": "box\n.step"}, "control character"),
        ({"modified": "1600-12-31T23:59:59Z"}, "before 1601-01-01"),
    ],
)
def test_an_import_out_of_scope_is_refused(step_box, change, reason):
    (item,) = refusal(design(imported(step_box, **change)))
    assert item.startswith("Imported1: ") and reason in item


def test_the_imports_properties_are_checked_like_any_other(step_box):
    (item,) = refusal(design(imported(step_box, part_number="a\x01b")))
    assert item.startswith("property Part Number: ")


def test_design_properties_beside_an_import_are_refused(step_box):
    doc = design(imported(step_box), properties=[ir.Property("Note", "x")])
    items = refusal(doc)
    assert items == ["property Note: file custom properties beside an imported body are not written yet"]
    p = gen.plan(doc, identity=IDENT, allow_partial=True)
    assert [q["name"] for q in p.slots["props"]] == [
        "Nomenclature",
        "Part Number",
        "Source",
        "Revision",
        "Definition",
    ]
    assert p.left_out == [items[0] + "; the part does not carry this property"]


def test_a_refused_import_leaves_the_rest_as_a_designed_part(step_box):
    bad = dataclasses.replace(imported(step_box), suppressed=True)
    p = gen.plan(design(bad, *box(1)), identity=IDENT, allow_partial=True)
    assert [f["name"] for f in p.slots["features"]] == ["Sketch1", "Boss-Extrude1"]
    assert p.left_out == ["Imported1: suppressed imported body"]
    assert gen.assemble(p.slots).keys() == set(gen.MEMBERS)
