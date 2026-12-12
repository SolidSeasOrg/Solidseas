"""Balloons on every instance of the parts list lines chosen, and the company's item
numbers from a lookup file (docs/drawings/assemblies.md): the lookup's reading and its
bounds, both balloon styles on a generated kit of a plate, a block, screws and spacers,
the bound on balloons, Drawing Settings, the saved drawing, the editor's moves, the
PDF, SVG and DXF, and ``solidseas drawing new`` on an assembly file.

Every item number here is made up.
"""

from __future__ import annotations

import functools
import io
import json
import math
import shutil
from dataclasses import replace

import pytest

from drawing_kits import plate_kit
from solidseas import cli
from solidseas.drawing import display as D
from solidseas.drawing import document, edit, itemnumbers, pipeline, svg
from solidseas.drawing import settings as S
from solidseas.drawing import types as T
from solidseas.drawing.dxf import write_dxf
from solidseas.drawing.itemnumbers import ItemNumbers, parse_item_numbers
from solidseas.drawing.layout.index import Box
from solidseas.drawing.limits import DrawingLimits
from solidseas.drawing.pdf import write_pdf
from solidseas.drawing.plan import assembly as plan_assembly
from solidseas.errors import InvalidArgumentError
from support import fixture_path

FIELDS = {"drawn_by": "Ann Example"}
CHOSEN = ("*SHCS*", "sp-*")  # the screws by description, the spacers by part number
LOOKUP = (
    b"Part Number,Stock No.,Description\r\n"
    b"91290A250,HW-1001,Socket head cap screw M5 x 20\r\n"
    b"SP-10,HW-1002,\r\n"
    b"BASE-PLATE,HW-1003,\r\n"
)


def _settings(**assemblies) -> S.DrawingSettings:
    s = S.DrawingSettings()
    s = replace(s, company=replace(s.company, name="Example Engineering Co."))
    return replace(s, assemblies=replace(s.assemblies, **assemblies)) if assemblies else s


@functools.cache
def kit(style: str | None = "each", screws: int = 4, chosen=CHOSEN, lookup: bytes | None = None):
    options = T.DrawingOptions(
        balloon_each=chosen,
        balloon_style=style,
        item_numbers=None if lookup is None else parse_item_numbers(lookup),
    )
    return pipeline.run(
        None, settings=_settings(), fields=FIELDS, options=options, stages={"source": plate_kit(screws)}
    )


def balloons(d, item: str | None = None) -> list:
    out = [a for page in D.sheets_of(d.sheet) for a in page.annotations if isinstance(a, D.Balloon)]
    return [b for b in out if item is None or b.item == item]


def parts_list(d):
    (parts,) = [a for a in d.sheet.annotations if isinstance(a, D.PartsList)]
    return parts


def leaders(b) -> list:
    """Every leader of a balloon, each (the point on its part, its end on the circle)."""
    return [(b.leader[0], b.leader[-1]), *b.more] if len(b.leader) > 1 else []


def layout_trouble(d) -> list:
    return [
        (c.code, c.message) for c in d.checks if c.code.startswith(("ASM", "L.")) and c.level != "information"
    ]


# --------------------------------------------------------------------------- the lookup file


def test_a_lookup_file_is_read_by_its_headings():
    numbers = parse_item_numbers(LOOKUP)
    assert numbers.heading == "STOCK NO."
    assert numbers.find("", "91290a250") == ("HW-1001", "Socket head cap screw M5 x 20")
    assert numbers.find("other.SLDPRT", "sp-10") == ("HW-1002", "")
    assert numbers.find("other.SLDPRT", "NOPE") is None
    # by file name: without its folder, case ignored, with or without the extension
    by_file = parse_item_numbers(
        "\ufeffFile Name;Item Number;Desc;Notes\n"
        "bracket.SLDPRT;HW-2001;BRACKET, FORMED;x\n"
        "spacer;HW-2002;;\n".encode()
    )
    assert by_file.heading == "ITEM NUMBER"
    assert by_file.find(r"C:\Work\Parts\BRACKET.sldprt") == ("HW-2001", "BRACKET, FORMED")
    assert by_file.find("/work/parts/BRACKET.SLDPRT") == ("HW-2001", "BRACKET, FORMED")
    assert by_file.find("Spacer.SLDPRT") == ("HW-2002", "")
    # tab separated, Windows-1252 as Excel writes it, and headings in other words
    tabbed = parse_item_numbers("P/N\tSKU\tDescription\nA-1\tHW-3001\tWASHER \xd8 6\n".encode("cp1252"))
    assert tabbed.heading == "SKU" and tabbed.find("", "a-1") == ("HW-3001", "WASHER \xd8 6")
    assert parse_item_numbers(b"File,Item\nx,HW-1\n").heading == "ITEM NO.", "ITEM is the list's own"
    assert parse_item_numbers(b"FILE_NAME,item_no\nx,HW-1\n").heading == "ITEM NO"
    # blank rows and rows with nothing to say are passed over; the JSON round trip
    sparse = parse_item_numbers(b"File,Item No.\n\n,\nx.SLDPRT,\ny.SLDPRT,HW-5\n")
    assert sparse.rows == (("y.SLDPRT", "", "HW-5", ""),)
    assert ItemNumbers.from_json(json.loads(json.dumps(sparse.to_json()))) == sparse


@pytest.mark.parametrize(
    ("raw", "said"),
    [
        (b"File Name,Description\na,b\n", "needs an item number column"),
        (b"Item Number,Description\na,b\n", "needs an item number column"),
        (b"Item,SKU,File\na,b,c\n", "names the item number twice (columns 1 and 2)"),
        (b"File Name,Item Number\na.SLDPRT,HW-1\n,HW-2\n", "row 3: no file name or part number"),
        (b"File Name,Item Number\na," + b"x" * 257 + b"\n", "row 2, column 2: longer than 256"),
        (b"File Name,Item Number\na,HW\x07\n", "row 2, column 2: it holds control characters"),
        (b'File Name,Item Number\na,"HW\n1"\n', "row 2, column 2: it holds control characters or a line"),
        (
            b"File Name,Item Number\na.SLDPRT,HW-1\nb,HW-2\nA.sldprt,HW-3\n",
            "row 4: 'a.sldprt' is also on row 2",
        ),
        (b'File Name,Item Number\na,"HW-1\n', "row 2"),
        (b"File Name,Item\x00Number\n", "not text"),
        (b"\n\n", "no header row"),
    ],
)
def test_a_lookup_file_that_is_not_one_is_refused_naming_the_row(raw, said):
    with pytest.raises(InvalidArgumentError) as caught:
        parse_item_numbers(raw)
    assert said in str(caught.value) and str(caught.value).startswith("item numbers: ")
    assert caught.value.detail["parameter"] == "item_numbers"


def test_a_lookup_file_is_bounded(monkeypatch, tmp_path):
    with pytest.raises(InvalidArgumentError, match="larger than 2 MiB"):
        parse_item_numbers(b"File,SKU\n" + b"x" * itemnumbers.MAX_BYTES)
    big = tmp_path / "big.csv"
    big.write_bytes(b"File,SKU\n" + b"a,b\n" * (itemnumbers.MAX_BYTES // 4))
    with pytest.raises(InvalidArgumentError, match="larger than"):
        itemnumbers.read_item_numbers(big)
    monkeypatch.setattr(itemnumbers, "MAX_ROWS", 2)
    with pytest.raises(InvalidArgumentError, match="more than 2 rows"):
        parse_item_numbers(b"File,SKU\na,1\nb,2\nc,3\n")
    with pytest.raises(InvalidArgumentError):
        ItemNumbers.from_json({"heading": "SKU", "rows": [["a", "", "1", ""]] * 3})
    for bad in ({"heading": "SKU"}, {"heading": "SKU", "rows": [["a", "1"]]}, {"heading": "", "rows": []}):
        with pytest.raises(InvalidArgumentError):
            ItemNumbers.from_json(bad)


# --------------------------------------------------------------------------- a balloon on each instance


def test_without_a_choice_each_line_has_one_balloon():
    d = kit(style=None, chosen=None).drawing
    assert sorted(b.item for b in balloons(d)) == ["1", "2", "3", "4"]
    assert all(b.key == "" and b.more == () for b in balloons(d))


def test_every_instance_of_a_chosen_line_has_a_balloon():
    run = kit("each")
    d = run.drawing
    assert len(balloons(d, "1")) == len(balloons(d, "2")) == 1, "lines not chosen keep one balloon"
    screws, spacers = balloons(d, "3"), balloons(d, "4")
    assert len(screws) == 4 and len(spacers) == 2
    assert sorted(b.name for b in screws) == ["3", "3@91290A250-2", "3@91290A250-3", "3@91290A250-4"]
    assert sorted(b.name for b in spacers) == ["4", "4@spacer-2"]
    # each on its own instance: four leaders ending at four different places
    assert len({tuple(round(v, 3) for v in b.leader[0]) for b in screws}) == 4
    for b in balloons(d):
        tip = b.leader[-1]
        assert math.hypot(tip[0] - b.centre[0], tip[1] - b.centre[1]) == pytest.approx(b.radius)
    assert layout_trouble(d) == []
    assert not [w for w in run.orchestrated.planned.detail.warnings if "balloon" in w]
    assert parts_list(d).rows == parts_list(kit(style=None, chosen=None).drawing).rows
    assert not any(isinstance(a, D.Balloon) and a.more for a in d.sheet.annotations)


def test_one_balloon_with_a_leader_to_each_instance():
    d = kit("leaders", screws=8).drawing
    screws = balloons(d, "3")
    assert sum(len(leaders(b)) for b in screws) == 8, "a leader to every screw"
    assert len({tuple(round(v, 3) for v in p) for b in screws for p, _e in leaders(b)}) == 8
    grouped = [b for b in screws if b.more]
    assert grouped, "the screws share balloons"
    painted = svg.to_svg(d.sheet)
    for b in grouped:
        assert f">{len(b.more) + 1}X<" in painted, "the quantity beside the balloon"
        for _p, end in leaders(b):
            assert math.hypot(end[0] - b.centre[0], end[1] - b.centre[1]) == pytest.approx(b.radius)
    # no leader passes through another balloon
    for b in balloons(d):
        for other in balloons(d):
            if other is b:
                continue
            r = other.radius
            circle = Box(other.centre[0] - r, other.centre[1] - r, other.centre[0] + r, other.centre[1] + r)
            for p, e in leaders(b):
                assert not _through(p, e, circle), (b.name, other.name)
    assert layout_trouble(d) == []


def _through(a, b, box: Box, steps: int = 200) -> bool:
    inner = box.grow(-0.2)
    return any(
        inner.x0 < a[0] + (b[0] - a[0]) * k / steps < inner.x1
        and inner.y0 < a[1] + (b[1] - a[1]) * k / steps < inner.y1
        for k in range(steps + 1)
    )


def test_the_pattern_matches_the_file_name_part_number_description_and_item_number():
    line = T.BomLine("3", "91290A250", "SHCS M5 X 20", quantity=4, file=r"C:\Parts\screw_m5.SLDPRT")
    assert plan_assembly.chosen(line, ("*shcs*",)) and plan_assembly.chosen(line, ("9*A*",))
    assert plan_assembly.chosen(line, ("SCREW_M5",)) and plan_assembly.chosen(line, ("screw_m5.sldprt",))
    assert not plan_assembly.chosen(line, ("*washer*", "HW-*"))
    assert plan_assembly.chosen(replace(line, item_number="HW-1001"), ("HW-*",))
    assert plan_assembly.balloon_key("3", "91290A250-2") == "3@91290A250-2"
    long = plan_assembly.balloon_key("3", "x" * 400)
    assert long.startswith("3@#") and len(long) < 60


def test_a_drawing_carries_at_most_its_bound_of_balloons():
    options = T.DrawingOptions(balloon_each=("*SHCS*",))
    run = pipeline.run(
        None,
        settings=_settings(),
        fields=FIELDS,
        options=options,
        limits=DrawingLimits(balloons=6),
        stages={"source": plate_kit(8)},
    )
    assert len(balloons(run.drawing, "3")) == 1, "eight more would pass six"
    said = [w for w in run.orchestrated.planned.detail.warnings if "item 3" in w]
    assert said == [
        "item 3 (91290A250) has one balloon rather than one on each of its 8 instances: a drawing carries "
        "at most 6 balloons and leaders"
    ]
    with pytest.raises(InvalidArgumentError):
        DrawingLimits(balloons=5001)


def test_drawing_settings_choose_when_the_options_do_not():
    settings = _settings(balloon_each=("*shcs*",), balloon_style="leaders")
    run = pipeline.run(None, settings=settings, fields=FIELDS, stages={"source": plate_kit()})
    screws = balloons(run.drawing, "3")
    assert sum(len(leaders(b)) for b in screws) == 4 and any(b.more for b in screws)
    assert len(balloons(run.drawing, "4")) == 1, "the spacers are not chosen"
    none = T.DrawingOptions(balloon_each=())  # the options' own choice, of nothing, wins
    plain = pipeline.run(None, settings=settings, fields=FIELDS, options=none, stages={"source": plate_kit()})
    assert len(balloons(plain.drawing, "3")) == 1
    assert plan_assembly.balloon_choice(T.DrawingOptions(balloon_style="each"), settings) == (
        ("*shcs*",),
        "each",
    )


def test_options_check_the_patterns_and_style():
    for bad in (
        {"balloon_each": ["*"]},
        {"balloon_each": ("",)},
        {"balloon_each": ("x" * 257,)},
        {"balloon_each": ("a",) * 65},
        {"balloon_style": "fan"},
        {"item_numbers": {"heading": "SKU", "rows": []}},
    ):
        with pytest.raises(InvalidArgumentError):
            T.DrawingOptions(**bad)


# --------------------------------------------------------------------------- files and editing


@pytest.mark.parametrize("style", ["each", "leaders"])
def test_the_balloons_are_written_to_the_pdf_svg_and_dxf(style):
    import dxf_reader
    from pdf_reader import PdfDocument

    d = kit(style).drawing
    count = len(balloons(d))
    dxf = io.BytesIO()
    write_dxf(d, dxf)
    circles = [
        e for e in dxf_reader.read(dxf.getvalue()).entities if e.type == "SPLINE" and e.layer == "NOTES"
    ]
    assert len(circles) == count
    assert svg.to_svg(d.sheet).count(">3</text>") >= len(balloons(d, "3")) + 1
    pdf = io.BytesIO()
    write_pdf(d, pdf)
    words = [r.text for r in PdfDocument(pdf.getvalue()).text_runs()]
    assert words.count("3") >= len(balloons(d, "3")) + 1  # the balloons and the parts list's row
    if style == "leaders":
        assert "4X" in words or "2X" in words
        text = dxf.getvalue().decode("ascii", "replace")
        assert "4X" in text or "2X" in text


@pytest.mark.parametrize("style", ["each", "leaders"])
def test_a_drawing_with_balloons_on_every_instance_is_saved_and_read_back(style):
    d = kit(style, lookup=LOOKUP).drawing
    data = document.dumps(d)
    back, problems = document.loads(data)
    assert problems == []
    assert back.options == d.options
    assert back.options.balloon_each == CHOSEN and back.options.item_numbers.heading == "STOCK NO."
    was, now = balloons(d), balloons(back)
    assert [(b.item, b.key, len(b.more)) for b in now] == [(b.item, b.key, len(b.more)) for b in was]
    assert [c for b in now for _p, e in leaders(b) for c in e] == pytest.approx(
        [c for b in was for _p, e in leaders(b) for c in e], abs=1e-3
    )
    assert document.dumps(back) == data


def test_a_drawing_without_them_is_written_as_before():
    d = kit(style=None, chosen=None).drawing
    data = document.dumps(d)
    options = json.loads(data)["options"]
    assert not {"balloon_each", "balloon_style", "item_numbers"} & set(options)
    sheet = json.loads(data)["sheet"]
    encoded = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("k") == "balloon":
                encoded.append(node["v"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(sheet)
    assert len(encoded) == 4 and all(len(v) == 5 for v in encoded), "item, centre, radius, leader, view"


def test_an_unreadable_lookup_in_a_drawing_file_is_said_and_left_out():
    d = kit("each", lookup=LOOKUP).drawing
    raw = json.loads(document.dumps(d))
    raw["options"]["item_numbers"] = {"heading": "SKU", "rows": "nonsense"}
    back, problems = document.loads(json.dumps(raw).encode())
    assert back.options.item_numbers is None and back.options.balloon_each == CHOSEN
    assert any(p.startswith("options.item_numbers") and "no item numbers" in p for p in problems)


def test_an_instance_balloon_is_moved_and_put_back():
    d = kit.__wrapped__("each").drawing  # a run of its own: edits need its model open
    name = "3@91290A250-3"
    (was,) = [b for b in balloons(d) if b.name == name]
    anchor = was.leader[0]
    moved, _checks = edit.move_balloon(d, name, 30.0, 25.0)
    (now,) = [b for b in balloons(moved) if b.name == name]
    assert now.leader[0] == pytest.approx(anchor) and now.centre == pytest.approx(
        (anchor[0] + 30, anchor[1] + 25)
    )
    assert len(balloons(moved, "3")) == 4, "the others stay"
    assert moved.options.balloons == ((name, 30.0, 25.0),)
    assert document.loads(document.dumps(moved))[0].options.balloons == ((name, 30.0, 25.0),)
    reset, _checks = edit.reset_balloon(moved, name)
    assert reset.options.balloons == ()
    (back,) = [b for b in balloons(reset) if b.name == name]
    assert back.centre == pytest.approx(was.centre)
    with pytest.raises(InvalidArgumentError):
        edit.move_balloon(d, "3@nothing-9", 1.0, 1.0)


def test_a_balloon_with_several_leaders_moves_with_them():
    d = kit.__wrapped__("leaders").drawing
    (group,) = [b for b in balloons(d, "3") if b.more][:1]
    moved, _checks = edit.move_balloon(d, group.name, -20.0, 30.0)
    (now,) = [b for b in balloons(moved) if b.name == group.name]
    # flat, since pytest.approx takes no nested sequences
    was = [c for p, _e in leaders(group) for c in p]
    assert [c for p, _e in leaders(now) for c in p] == pytest.approx(was)
    for _p, end in leaders(now):
        assert math.hypot(end[0] - now.centre[0], end[1] - now.centre[1]) == pytest.approx(now.radius)


def test_the_choice_and_the_lookup_are_set_by_editing():
    d = kit.__wrapped__(style=None, chosen=None).drawing
    fanned, _checks = edit.set_balloon_each(d, ["sp-*"], "leaders")
    assert fanned.options.balloon_each == ("sp-*",) and fanned.options.balloon_style == "leaders"
    assert sum(len(leaders(b)) for b in balloons(fanned, "4")) == 2
    numbered, _checks = edit.set_item_numbers(fanned, parse_item_numbers(LOOKUP))
    assert parts_list(numbered).columns[:3] == ("ITEM", "PART NO.", "STOCK NO.")
    cleared, _checks = edit.set_item_numbers(numbered, None)
    assert parts_list(cleared).columns == parts_list(d).columns
    with pytest.raises(InvalidArgumentError):
        edit.set_balloon_each(d, ["x"] * 65)


# --------------------------------------------------------------------------- item numbers in the parts list


def test_the_parts_list_shows_the_item_numbers_and_the_lookups_descriptions():
    run = kit("each", lookup=LOOKUP)
    parts = parts_list(run.drawing)
    assert parts.columns == ("ITEM", "PART NO.", "STOCK NO.", "DWG NO.", "DESCRIPTION", "QTY.")
    rows = {r[0]: r for r in parts.rows}
    assert rows["3"][2] == "HW-1001" and rows["3"][4] == "SOCKET HEAD CAP SCREW M5 X 20"
    assert rows["4"][2] == "HW-1002" and rows["4"][4] == "SPACER", "an empty description keeps the line's"
    assert rows["1"][2] == "HW-1003" and rows["2"][2] == "", "the block is not in the lookup"
    said = [w for w in run.orchestrated.planned.detail.warnings if "lookup" in w]
    assert len(said) == 1 and said[0].startswith("item 2 is not in")
    assert [line.item_number for line in run.plan[0].bom] == ["HW-1003", "", "HW-1001", "HW-1002"]
    # a pattern may name the item number
    by_number = kit("each", chosen=("HW-1001",), lookup=LOOKUP).drawing
    assert len(balloons(by_number, "3")) == 4 and len(balloons(by_number, "4")) == 1


def test_a_bom_editor_parts_list_takes_the_item_numbers_and_keeps_typed_descriptions():
    from solidseas.bom import build_bom
    from solidseas.bomtable import row_keys, spec
    from solidseas.formats.solidworks import open_document

    name = "o16_asm_features.SLDASM"
    with open_document(fixture_path(name)) as doc:
        keys = row_keys(build_bom(doc, bom_type="top"))
    edited = spec(
        "top",
        ["item", "part_number", "description", "quantity"],
        overrides={(keys["1"], "description"): "Typed in the editor"},
    )
    lookup = parse_item_numbers(
        b"File Name,Part Number,Item No.,Description\n"
        b"o02_boxA.SLDPRT,,HW-2001,FROM THE LOOKUP\n"
        b",o07_boxB_h31,HW-2004,ALSO FROM THE LOOKUP\n"
    )
    options = T.DrawingOptions(parts_list=T.parts_list_text(edited), item_numbers=lookup)
    run = pipeline.run(fixture_path(name), settings=_settings(), fields=FIELDS, options=options)
    parts = parts_list(run.drawing)
    assert parts.columns == ("ITEM NO.", "PART NUMBER", "STOCK NO.", "DESCRIPTION", "QTY.")
    rows = {r[1].strip(): r for r in parts.rows}
    assert rows["O02_BOXA"][2:4] == ("HW-2001", "TYPED IN THE EDITOR")
    assert rows["O07_BOXB_H31"][2:4] == ("HW-2004", "ALSO FROM THE LOOKUP")


# --------------------------------------------------------------------------- the viewer and the command


def test_the_drawing_process_carries_the_new_options():
    from solidseas_app.viewer import drawingproc

    options = T.DrawingOptions(
        balloon_each=("*SHCS*",), balloon_style="leaders", item_numbers=parse_item_numbers(LOOKUP)
    )
    assert (
        drawingproc.options_from_json(json.loads(json.dumps(drawingproc.options_to_json(options)))) == options
    )
    assert drawingproc._DECODERS["item_numbers"](options.item_numbers.to_json()) == options.item_numbers


def _cli(capsys, *argv) -> tuple[int, dict]:
    code = cli.main(["drawing", *argv, "--json"])
    out, err = capsys.readouterr()
    assert err == "", err
    return code, json.loads(out)


def _place(tmp_path):
    parts, out = tmp_path / "parts", tmp_path / "out"
    parts.mkdir()
    out.mkdir()
    for name in ("o08_asm_2x_boxA.SLDASM", "o02_boxA.SLDPRT"):
        shutil.copyfile(fixture_path(name), parts / name)
    settings = tmp_path / "Drawing.json"
    settings.write_text(json.dumps(S.to_dict(_settings())), encoding="utf-8")
    return parts, out, settings


def test_drawing_new_balloons_every_instance_and_numbers_the_items(capsys, tmp_path):
    parts, out, settings = _place(tmp_path)
    lookup = tmp_path / "items.csv"
    lookup.write_bytes(b'File Name,Item Number,Description\no02_boxA,HW-4001,"BOX, SMALL"\n')
    asm = str(parts / "o08_asm_2x_boxA.SLDASM")
    argv = ("new", asm, "--out", str(out), "--settings", str(settings), "--pdf", "--dxf")
    code, env = _cli(capsys, *argv, "--balloon-each", "o02*", "--item-numbers", str(lookup))
    assert code == 0 and env["ok"], env
    data = env["data"]
    assert data["drawing"]["counts"]["balloons"] == 2, "a balloon on each of the two boxes"
    assert sorted(f["kind"] for f in data["files"]) == ["dxf", "pdf", "ssdrw"]
    saved = next(f["path"] for f in data["files"] if f["kind"] == "ssdrw")
    loaded = document.load(saved)
    assert loaded.options.balloon_each == ("o02*",) and loaded.options.balloon_style is None
    parts_list_ = parts_list(loaded)
    assert parts_list_.columns[2] == "ITEM NUMBER" and parts_list_.rows[0][2] == "HW-4001"
    assert parts_list_.rows[0][4] == "BOX, SMALL"
    # one balloon with two leaders
    shutil.rmtree(out)
    out.mkdir()
    code, env = _cli(capsys, *argv, "--balloon-each", "o02*", "--balloon-style", "leaders")
    assert code == 0 and env["data"]["drawing"]["counts"]["balloons"] == 1


def test_drawing_new_refuses_a_bad_lookup_and_the_options_on_a_part(capsys, tmp_path):
    parts, out, settings = _place(tmp_path)
    lookup = tmp_path / "items.csv"
    lookup.write_bytes(b"File Name,Item Number\no02_boxA,HW-1\n,HW-2\n")
    asm = str(parts / "o08_asm_2x_boxA.SLDASM")
    code, env = _cli(
        capsys, "new", asm, "--out", str(out), "--settings", str(settings), "--item-numbers", str(lookup)
    )
    assert code != 0 and env["error"]["code"] == "invalid_argument"
    assert "row 3" in env["error"]["reader_message"] and env["error"]["detail"]["parameter"] == "item-numbers"
    part = str(parts / "o02_boxA.SLDPRT")
    code, env = _cli(
        capsys, "new", part, "--out", str(out), "--settings", str(settings), "--balloon-each", "x"
    )
    assert code != 0 and "for an assembly's drawing" in env["error"]["reader_message"]
    assert env["error"]["detail"]["parameter"] == "balloon-each"
    assert list(out.iterdir()) == []


def test_drawing_new_takes_the_lookup_drawing_settings_name(capsys, tmp_path):
    parts, out, _settings_file = _place(tmp_path)
    lookup = tmp_path / "items.csv"
    lookup.write_bytes(b"Part Number,SKU\no02_boxA,HW-6001\n")
    settings = tmp_path / "With.json"
    settings.write_text(json.dumps(S.to_dict(_settings(item_numbers=str(lookup)))), encoding="utf-8")
    asm = str(parts / "o08_asm_2x_boxA.SLDASM")
    code, env = _cli(capsys, "new", asm, "--out", str(out), "--settings", str(settings))
    assert code == 0, env
    saved = next(f["path"] for f in env["data"]["files"] if f["kind"] == "ssdrw")
    assert parts_list(document.load(saved)).columns[2] == "SKU"
    lookup.unlink()  # a file that is gone is said, and the drawing is made without it
    shutil.rmtree(out)
    out.mkdir()
    code, env = _cli(capsys, "new", asm, "--out", str(out), "--settings", str(settings))
    assert code == 0, env
    assert any("assemblies.item_numbers" in w for w in env["data"]["warnings"])
