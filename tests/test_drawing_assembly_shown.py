"""Components an assembly drawing leaves out, and sub-assemblies it draws as one box
(docs/drawings/assemblies.md, "Components left out and simplified").

The assemblies are built by ``builders.TreeXml``: a top assembly holding the
sub-assembly o15 (o02 and o07 inside, placed as in o16), a copy of o02 named as a
reference component (``RADIO REF``) and a hidden o07. The parts and o15 are copies of
the fixtures, in a folder of their own.
"""

from __future__ import annotations

import json
import math
import shutil
import time
from dataclasses import replace
from pathlib import Path

import pytest

from builders import TreeXml, assembly_with_tree
from solidseas import cli
from solidseas import geometry as geo
from solidseas.drawing import assembly, document, facegraph, merge, pipeline, shown
from solidseas.drawing import display as D
from solidseas.drawing import settings as S
from solidseas.drawing import types as T
from solidseas.drawing.plan.assembly import not_shown_items
from solidseas.drawing.source import open_source
from solidseas.errors import InvalidArgumentError, UnsupportedOperationError
from solidseas.formats.solidworks import open_document
from solidseas.formats.solidworks.components import Placement
from support import fixture_path

O02, O07, O15, O16 = "o02_boxA.SLDPRT", "o07_boxB_h31.SLDPRT", "o15_sub_asm.SLDASM", "o16_asm_features.SLDASM"
SUB = "o15_sub_asm-1"
INNER = (f"{SUB}/o02_boxA-1", f"{SUB}/o07_boxB_h31-1")
REF = "RADIO REF-1"
HIDDEN = "o07_boxB_h31-1"
TOL = 1e-6
FIELDS = {"drawn_by": "Ann Example"}


def _settings() -> S.DrawingSettings:
    s = S.DrawingSettings()
    return replace(s, company=replace(s.company, name="Example Engineering Co."))


def _transforms() -> dict[str, str]:
    with open_document(fixture_path(O16)) as doc:
        return {n.id: " ".join(repr(v) for v in n.transform.stored) for n in doc.components().walk()}


def _o15_box() -> str:
    """o16's stored box of o15, as swBoundingBox text: what SOLIDWORKS writes for it."""
    with open_document(fixture_path(O16)) as doc:
        g = geo.display_geometry(doc, leave_out=lambda c: "measure" if c.id == SUB else None)
    (s,) = [s for s in g.left_out if s.id == SUB]
    return " ".join(repr(v) for v in (*s.box[0], *s.box[1]))


def _tree(*, sub_box: str | None = None) -> TreeXml:
    """top -> o15 (o02, o07 inside), RADIO REF (o02), a hidden o07."""
    tf = _transforms()
    t = TreeXml()
    t.top("m1")
    t.file("2", O15, "ASSEMBLY")
    t.file("3", O02)
    t.file("4", O07)
    t.model("m2", "2", bbox=sub_box)
    t.model("m3", "3")
    t.model("m4", "4")
    t.ref("m1", "o15_sub_asm", 1, "m2", transform=tf[SUB])
    t.ref("m2", "o02_boxA", 1, "m3", transform=tf[INNER[0]])
    t.ref("m2", "o07_boxB_h31", 1, "m4", transform=tf[INNER[1]])
    t.ref("m1", "RADIO REF", 1, "m3", transform=tf["o02_boxA-1"])
    t.ref("m1", "o07_boxB_h31", 1, "m4", hidden=True, transform=tf["o02_boxA-2"])
    return t


def _folder(tmp_path: Path, tree: TreeXml, name: str = "job") -> Path:
    folder = tmp_path / name
    folder.mkdir()
    for f in (O02, O07, O15):
        shutil.copyfile(fixture_path(f), folder / f)
    top = folder / "top.SLDASM"
    top.write_bytes(assembly_with_tree(tree))
    return top


@pytest.fixture(scope="module")
def stored_box() -> str:
    return _o15_box()


@pytest.fixture
def top(tmp_path, stored_box) -> Path:
    return _folder(tmp_path, _tree(sub_box=stored_box))


def _bom(src) -> list[tuple[str, str, int]]:
    return [(line.item, line.part_number, line.quantity) for line in src.assembly.bom]


def _info(**kw) -> geo.ComponentInfo:
    base = dict(
        id="RADIO REF-1",
        name="RADIO REF-1",
        component="RADIO REF",
        file_name="radio housing.SLDPRT",
        doc_type="part",
        configuration="Default",
        placement=None,
        box=None,
    )
    return geo.ComponentInfo(**{**base, **kw})


# --------------------------------------------------------------------------- patterns
def test_a_pattern_names_an_instance_by_its_name_or_its_file_in_any_case():
    info = _info()
    assert shown.matching(("*ref*",), info) == "*ref*"
    assert shown.matching(("radio ref",), info) == "radio ref", "the name without its number"
    assert shown.matching(("RADIO REF-1",), info) == "RADIO REF-1"
    assert shown.matching(("Radio Housing",), info) == "Radio Housing", "the file name without its extension"
    assert shown.matching(("*.sldprt",), info) == "*.sldprt"
    assert shown.matching(("bracket*", "radio?ref"), info) == "radio?ref", "the first that matches"
    assert shown.matching(("bracket*", "*REF-2"), info) is None


@pytest.mark.parametrize(
    "field, value",
    [
        ("exclude", ["*REF*"]),  # a list, not a tuple
        ("exclude", ("",)),
        ("exclude", ("  ",)),
        ("simplify", ("a\tb",)),
        ("simplify", ("x" * 257,)),
        ("simplify", ("*",) * 201),
        ("exclude", (3,)),
        ("show_hidden", "yes"),
    ],
)
def test_the_patterns_are_checked(field, value):
    with pytest.raises(InvalidArgumentError) as info:
        T.DrawingOptions(**{field: value})
    assert info.value.detail["parameter"] == field


def test_the_source_stage_is_given_only_what_is_set():
    assert shown.choice(T.DrawingOptions()) == {}
    o = T.DrawingOptions(exclude=("*REF*",), simplify=("pump*",), show_hidden=True)
    assert shown.choice(o) == {"exclude": ("*REF*",), "simplify": ("pump*",), "show_hidden": True}


# --------------------------------------------------------------------------- the box
def test_a_simplified_sub_assembly_is_one_solid_of_six_faces():
    body = shown.box_body((-0.01, 0.0, 0.002), (0.03, 0.02, 0.012))
    assert (body.name, body.body_type) == (shown.BOX_BODY, "solid")
    m = facegraph.from_bodies([body], name="box")
    assert len(m.faces) == 6 and {f.kind for f in m.faces} == {"plane"} and len(m.edges) == 12
    assert m.closed is not False
    assert m.box[0] == pytest.approx((-0.01, 0.0, 0.002)) and m.box[1] == pytest.approx((0.03, 0.02, 0.012))


def test_a_box_too_thin_or_not_finite_is_not_usable():
    assert shown.usable_box(((0, 0, 0), (1, 1, 1)))
    assert not shown.usable_box(None)
    assert not shown.usable_box(((0, 0, 0), (1, 1, 0)))
    assert not shown.usable_box(((0, 0, 0), (1, math.inf, 1)))


def test_the_parts_box_is_measured_in_the_sub_assemblys_own_axes():
    turn = ((0.0, -1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))  # a quarter turn about Z
    outer = Placement(turn, (1.0, 2.0, 3.0))
    own = Placement(((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)), (0.1, 0.0, 0.0))
    # the part in the top frame: the sub-assembly's placement after the part's own
    placed = Placement(turn, outer.apply(own.translation_m))
    box = shown.frame_box(outer, [(placed, ((0.0, 0.0, 0.0), (0.2, 0.1, 0.05)))])
    assert box[0] == pytest.approx((0.1, 0.0, 0.0)) and box[1] == pytest.approx((0.3, 0.1, 0.05))
    assert shown.frame_box(outer, []) is None


# --------------------------------------------------------------------------- display_geometry
def test_an_instance_left_out_is_not_read_nor_anything_under_it(top):
    asked = []

    def leave_out(c):
        asked.append((c.id, c.hidden))
        return "a reference component" if c.id == SUB else None

    with open_document(top) as doc:
        g = geo.display_geometry(doc, leave_out=leave_out, allow_outside_roots=False)
    # nothing under the sub-assembly is asked about; the hidden part is, saying it is hidden
    assert sorted(asked) == sorted([(SUB, False), (REF, False), (HIDDEN, True)])
    assert {(s.id, s.reason, s.message) for s in g.left_out} == {
        (SUB, "left_out", "a reference component"),
        (HIDDEN, "hidden", geo.LEFT_OUT_REASONS["hidden"]),
    }
    assert [i.id for i in g.instances] == [REF]
    c = g.counts
    assert (c["left_out"], c["hidden"], c["parts"]) == (1, 1, 3)
    assert c["placed"] + c["skipped"] + c["suppressed"] + c["hidden"] + c["left_out"] == c["parts"]
    (sub,) = [s for s in g.left_out if s.id == SUB]
    assert sub.placement is not None and shown.usable_box(sub.box), "its placement and stored box, for a box"


def test_a_hidden_instance_is_drawn_when_asked(top):
    with open_document(top) as doc:
        g = geo.display_geometry(doc, include_hidden=True, allow_outside_roots=False)
    assert HIDDEN in {i.id for i in g.instances} and g.left_out == () and g.counts["hidden"] == 0
    with pytest.raises(InvalidArgumentError):
        with open_document(top) as doc:
            geo.display_geometry(doc, leave_out="*REF*")


# --------------------------------------------------------------------------- the drawing's source
def test_a_hidden_component_is_not_drawn_by_default_and_keeps_its_line(top):
    """SOLIDWORKS' BOM counts a hidden component, and whoever kits the parts still picks
    it: it keeps its parts list line, only its drawing waits for --show-hidden."""
    s = open_source(top)
    ids = [i.id for i in s.assembly.instances]
    assert ids == [*INNER, REF] and HIDDEN not in ids
    assert (HIDDEN, "it is hidden in the assembly") in s.assembly.left_out
    assert _bom(s) == [("1", "o15_sub_asm", 1), ("2", "o02_boxA", 1), ("3", "o07_boxB_h31", 1)]
    assert {i.item for i in s.assembly.instances} == {"1", "2"}, "no instance drawn for item 3"
    assert f"{HIDDEN} is not drawn: it is hidden in the assembly" in s.warnings
    every = open_source(top, show_hidden=True)
    assert HIDDEN in [i.id for i in every.assembly.instances] and every.assembly.left_out == ()
    assert _bom(every) == _bom(s)
    assert every.geometry_digest != s.geometry_digest


def test_a_hidden_component_is_listed_as_not_shown_until_it_is_drawn(top):
    run = pipeline.run(str(top), settings=_settings(), fields=FIELDS)
    plan = run.plan[0]
    assert [line.item for line in plan.bom] == ["1", "2", "3"]
    assert "3" not in {b.item for b in plan.balloons}
    notes = [n.text for _k, n in run.drawing.notes] + [getattr(n, "text", "") for n in plan.notes]
    assert any(not_shown_items(t) == {"3"} for t in notes), notes
    shown_run = pipeline.run(
        str(top), settings=_settings(), fields=FIELDS, options=T.DrawingOptions(show_hidden=True)
    )
    assert "3" in {b.item for b in shown_run.plan[0].balloons}
    assert not any(not_shown_items(n.text) for _k, n in shown_run.drawing.notes)


def test_an_excluded_component_is_not_drawn_nor_listed(top):
    s = open_source(top, exclude=("*ref*",))
    assert [i.id for i in s.assembly.instances] == list(INNER)
    assert (REF, "it is excluded by the pattern '*ref*'") in s.assembly.left_out
    assert _bom(s) == [("1", "o15_sub_asm", 1), ("2", "o07_boxB_h31", 1)], "numbered again; o07 is hidden"
    assert len(s.bodies) == 2


def test_an_excluded_component_is_not_listed_even_when_hidden(top):
    s = open_source(top, exclude=("o07*",))
    assert (HIDDEN, "it is excluded by the pattern 'o07*'") in s.assembly.left_out
    assert (HIDDEN, "it is hidden in the assembly") not in s.assembly.left_out
    assert [p for _i, p, _q in _bom(s)] == ["o15_sub_asm", "o02_boxA"]


def test_a_pattern_on_a_file_name_reaches_inside_sub_assemblies(top):
    s = open_source(top, exclude=("O07_BOXB_H31.sldprt",), show_hidden=True)
    assert [i.id for i in s.assembly.instances] == [INNER[0], REF]
    assert {i for i, _why in s.assembly.left_out} == {INNER[1], HIDDEN}
    assert [p for _i, p, _q in _bom(s)] == ["o15_sub_asm", "o02_boxA"], "o15 keeps its line: o02 is in it"


def test_a_part_whose_bodies_are_all_hidden_is_left_out_unless_asked(top, monkeypatch):
    """o07's bodies said hidden in its part file (as SOLIDWORKS' Hide Body sets them):
    its instance has nothing to draw. The parts are read in tree order, o07 second."""
    import solidseas.tessellate as tess

    real, calls = tess.shown_bodies, []

    def hide_the_second(bodies):
        calls.append(len(bodies))
        return ([], len(bodies)) if len(calls) == 2 else real(bodies)

    monkeypatch.setattr(tess, "shown_bodies", hide_the_second)
    s = open_source(top)
    assert [i.id for i in s.assembly.instances] == [INNER[0], REF]
    assert (INNER[1], "every solid body of its part is hidden") in s.assembly.left_out
    calls.clear()
    drawn = open_source(top, show_hidden=True)
    assert [i.id for i in drawn.assembly.instances] == [*INNER, REF, HIDDEN] and calls == []
    with pytest.raises(UnsupportedOperationError) as info:
        open_source(top, exclude=("*",))
    assert info.value.detail["rule"] == "no_instances"


def test_a_simplified_sub_assembly_is_one_box_from_its_stored_box(top, stored_box):
    s = open_source(top, simplify=("o15*",))
    a = s.assembly
    assert [i.id for i in a.instances] == [REF, SUB], "the boxes after the parts"
    assert a.simplified == ((SUB, assembly.STORED_BOX),)
    (box,) = [b for b in a.bodies if b.instance == SUB]
    assert box.name == f"{SUB}/box" and box.body.body_type == "solid"
    assert _bom(s) == [("1", "o15_sub_asm", 1), ("2", "o02_boxA", 1), ("3", "o07_boxB_h31", 1)]
    inst = a.instances[1]
    assert (inst.item, inst.part, inst.name) == ("1", O15, SUB) and len(inst.bodies) == 1
    assert f"{SUB} is drawn as one box: {assembly.STORED_BOX}" in s.warnings
    assert not any(i.startswith(SUB + "/") for i, _why in a.left_out), "its contents are not 'not drawn'"
    # the box holds the sub-assembly's parts: o15 is turned 40 degrees about (1, 1, 1) in
    # o16, so its box, square to o15's own axes, stands out past them in the top's
    whole = open_source(top)
    parts = facegraph.from_bodies([b for b in whole.assembly.bodies if b.instance in INNER]).box
    m_box = facegraph.from_bodies([box]).box
    assert all(m_box[0][k] <= parts[0][k] + 1e-9 and parts[1][k] <= m_box[1][k] + 1e-9 for k in range(3))
    # the digest is the box's and moves with it
    assert s.geometry_digest != whole.geometry_digest
    assert open_source(top, simplify=("O15_SUB_ASM",)).geometry_digest == s.geometry_digest


def test_a_sub_assembly_with_no_stored_box_is_measured_from_its_parts(tmp_path, top):
    measured_top = _folder(tmp_path, _tree(), "measured")
    s = open_source(measured_top, simplify=("o15*",))
    assert s.assembly.simplified == ((SUB, assembly.MESH_BOX),)
    assert [i.id for i in s.assembly.instances] == [REF, SUB]
    stored = open_source(top, simplify=("o15*",))
    a = next(b for b in s.assembly.bodies if b.instance == SUB)
    b = next(b for b in stored.assembly.bodies if b.instance == SUB)
    box_a, box_b = facegraph.from_bodies([a]).box, facegraph.from_bodies([b]).box
    assert box_a[0] == pytest.approx(box_b[0], abs=1e-5) and box_a[1] == pytest.approx(box_b[1], abs=1e-5)


def test_a_parts_only_bom_lists_the_simplified_sub_assembly_and_not_its_parts(top):
    s = open_source(top, simplify=("o15*",))
    parts = s.assembly.bom_of("parts")
    files = sorted((r.file_name, r.quantity) for r in parts.rows)
    # o02 once (RADIO REF), o07 once (the hidden one, counted as SOLIDWORKS counts it, not
    # the one inside o15), o15 as one line
    assert files == [(O02, 1), (O07, 1), (O15, 1)]
    indented = s.assembly.bom_of("indented")
    assert all(not i.startswith(SUB + "/") for r in indented.rows for i in r.instances)


# --------------------------------------------------------------------------- the drawing
def test_the_drawing_balloons_the_box_once_and_keeps_the_choice(top):
    options = T.DrawingOptions(exclude=("*REF*",), simplify=("o15*",), show_hidden=True)
    run = pipeline.run(str(top), settings=_settings(), fields=FIELDS, options=options)
    d, plan = run.drawing, run.plan[0]
    assert [(line.item, line.part_number) for line in plan.bom] == [
        ("1", "o15_sub_asm"),
        ("2", "o07_boxB_h31"),
    ]
    assert sorted(b.item for b in plan.balloons) == ["1", "2"]
    (parts,) = [a for a in d.sheet.annotations if isinstance(a, D.PartsList)]
    assert [r[1] for r in parts.rows] == ["O15_SUB_ASM", "O07_BOXB_H31"]
    assert (d.options.exclude, d.options.simplify, d.options.show_hidden) == (("*REF*",), ("o15*",), True)
    assert any("excluded by the pattern '*REF*'" in w for w in d.warnings)
    text = document.dumps(d)
    back, problems = document.loads(text)
    assert problems == [] and back.options == d.options
    saved = json.loads(text)["options"]
    assert (saved["exclude"], saved["simplify"], saved["show_hidden"]) == (["*REF*"], ["o15*"], True)
    plain = json.loads(document.dumps(pipeline.run(str(top), settings=_settings(), fields=FIELDS).drawing))
    assert not {"exclude", "simplify", "show_hidden"} & set(plain["options"]), "written only when set"
    same, report = merge.regenerate(d, str(top))
    assert report.model_unchanged, "read again with the same choice"
    assert [a.rows for a in same.sheet.annotations if isinstance(a, D.PartsList)] == [parts.rows]


# --------------------------------------------------------------------------- settings and the command
SCHEMA = {"schema": "solidseas.drawing-settings/1"}


def test_drawing_settings_hold_the_patterns():
    s, problems = S.from_dict(
        {**SCHEMA, "assemblies": {"exclude": ["*REF*", "*SKETCH*"], "simplify": ["PUMP*"]}}
    )
    assert (
        problems == []
        and s.assemblies.exclude == ("*REF*", "*SKETCH*")
        and s.assemblies.simplify == ("PUMP*",)
    )
    assert S.from_dict(S.to_dict(s))[0] == s
    bad, problems = S.from_dict({**SCHEMA, "assemblies": {"exclude": ["", "*REF*"]}})
    assert problems and bad.assemblies.exclude == ()
    assert S.DrawingSettings().assemblies.exclude == () and S.DrawingSettings().assemblies.simplify == ()


def test_the_viewer_passes_the_patterns_to_the_drawing_process():
    from solidseas_app.viewer.drawingproc import options_from_json, options_to_json

    o = T.DrawingOptions(exclude=("*REF*",), simplify=("pump*",), show_hidden=True)
    assert options_from_json(json.loads(json.dumps(options_to_json(o)))) == o


def test_the_wizards_probe_reads_the_assembly_as_its_drawing_will(top):
    """Page 1 lists the instances the drawing will draw: the probe takes the patterns."""
    from solidseas_app.viewer.drawingproc import _answer

    def probe(**extra):
        header, _frames = _answer(json.dumps({"op": "probe", "part": str(top), **extra}).encode())
        return json.loads(header)

    whole = probe()["result"]
    assert [b["name"] for b in whole["bodies"]] == [*INNER, REF]
    shown_only = probe(exclude=["*REF*"], simplify=["o15*"])["result"]
    assert [b["name"] for b in shown_only["bodies"]] == [SUB]
    assert shown_only["assembly"]["items"] == 2, "o15, and the hidden o07's line"
    refused = probe(exclude="*REF*")
    assert refused["ok"] is False and refused["error"]["detail"]["parameter"] == "exclude"


def test_drawing_new_takes_the_patterns_and_adds_the_settings_ones(tmp_path, top, monkeypatch, capsys):
    cfg = tmp_path / "cfg" / "solidseas"
    cfg.mkdir(parents=True)
    (cfg / S.FILE_NAME).write_text(
        json.dumps(
            {**SCHEMA, "company": {"name": "Example Engineering Co."}, "assemblies": {"exclude": ["*REF*"]}}
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(S, "settings_folder", lambda *a, **k: str(cfg))
    out = tmp_path / "out"
    out.mkdir()
    argv = ["drawing", "new", str(top), "--out", str(out), "--number", "1234-200", "--drawn-by", "Ann Bee"]
    code = cli.main([*argv, "--simplify", "O15*", "--exclude", "*ref*", "--show-hidden", "--json"])
    env = json.loads(capsys.readouterr().out)
    assert code == 0 and env["ok"], env
    data = env["data"]
    assert data["drawing"]["counts"]["items"] == 2 and data["drawing"]["counts"]["balloons"] == 2
    assert any(f"{SUB} is drawn as one box" in w for w in data["warnings"])
    saved = next(f["path"] for f in data["files"] if f["kind"] == "ssdrw")
    d = document.read(saved).drawing
    # the settings' patterns first, then the command's, each once
    assert (
        d.options.exclude == ("*REF*", "*ref*") and d.options.simplify == ("O15*",) and d.options.show_hidden
    )
    cli.main(["drawing", "check", saved, "--model", str(top), "--json"])
    checked = json.loads(capsys.readouterr().out)
    assert checked["ok"] and checked["data"]["model_check"]["verified"] is True, checked


# --------------------------------------------------------------------------- cost
BOUGHT_PARTS = 40


def _big(tmp_path: Path, n: int) -> tuple[Path, list[str]]:
    """top -> one bought sub-assembly of ``n`` parts, each a file of its own (copies of
    o02, ten to a row 50 mm apart), and one o07 beside it. The sub-assembly's box is
    stored, as SOLIDWORKS stores it."""
    folder = tmp_path / "big"
    folder.mkdir()
    shutil.copyfile(fixture_path(O07), folder / O07)
    t = TreeXml()
    t.top("m1")
    t.file("2", "BOUGHT.SLDASM", "ASSEMBLY")
    t.file("4", O07)
    rows = math.ceil(n / 10)
    t.model("m2", "2", bbox=f"0 0 0 {0.05 * min(n, 10)!r} {0.05 * rows!r} 0.05")
    t.model("m4", "4")
    t.ref("m1", "BOUGHT", 1, "m2")
    t.ref("m1", "o07_boxB_h31", 1, "m4", transform=f"1 0 0 0 0 1 0 0 0 0 1 0 0 {0.05 * rows + 0.1!r} 0 1")
    names = []
    for k in range(n):
        name = f"BOUGHT-PART-{k:03d}.SLDPRT"
        shutil.copyfile(fixture_path(O02), folder / name)
        names.append(name)
        t.file(f"p{k}", name)
        t.model(f"mp{k}", f"p{k}")
        x, y = 0.05 * (k % 10), 0.05 * (k // 10)
        t.ref("m2", name[:-7], 1, f"mp{k}", transform=f"1 0 0 0 0 1 0 0 0 0 1 0 {x!r} {y!r} 0 1")
    top = folder / "top.SLDASM"
    top.write_bytes(assembly_with_tree(t))
    return top, names


def test_a_large_bought_sub_assembly_drawn_as_a_box_reads_nothing_inside_it(tmp_path):
    n = BOUGHT_PARTS
    top, names = _big(tmp_path, n)
    times = {}
    runs = {}
    for label, options in (("whole", T.DrawingOptions()), ("box", T.DrawingOptions(simplify=("bought",)))):
        t0 = time.perf_counter()
        src = open_source(top, **shown.choice(options))
        t1 = time.perf_counter()
        runs[label] = pipeline.run(str(top), settings=_settings(), fields=FIELDS, options=options)
        times[label] = (t1 - t0, time.perf_counter() - t1)
        assert len(src.assembly.instances) == (n + 1 if label == "whole" else 2)
    boxed = runs["box"].plan[0]
    assert [(line.part_number, line.quantity) for line in boxed.bom] == [("BOUGHT", 1), ("o07_boxB_h31", 1)]
    assert sorted(b.item for b in boxed.balloons) == ["1", "2"]
    assert times["box"][1] < times["whole"][1], times
    # nothing inside it is read for the drawing: its parts may be gone
    for name in names:
        (top.parent / name).unlink()
    again = open_source(top, simplify=("bought",))
    assert again.assembly.simplified == (("BOUGHT-1", assembly.STORED_BOX),)
    assert not any("is not drawn" in w for w in again.warnings), again.warnings
    print(
        f"\n{n} parts in a bought sub-assembly: source {times['whole'][0]:.2f} s whole, "
        f"{times['box'][0]:.2f} s as a box; whole drawing {times['whole'][1]:.2f} s whole, "
        f"{times['box'][1]:.2f} s as a box"
    )
