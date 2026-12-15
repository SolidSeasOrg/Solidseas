"""The clean-room rules of docs/CLEANROOM.md that a program can check.

The generator (``solidseas.nativewrite.generate``) is written from the
specification alone. These tests belong to the analysis side: they may read
the SOLIDWORKS-made fixtures, and they hold the generator to section 4 of the
rules. Until the generator exists the tests that run it are skipped; the
source and package checks run now.
"""

import importlib
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "solidseas" / "nativewrite"
GENERATE = PACKAGE / "generate"
FIXTURES = ROOT / "tests" / "fixtures"
RUN = 32  # bytes: the longest run the output may share with a SOLIDWORKS-made file
# Names the generator's source must not contain: fixtures, the research code, the readers.
FORBIDDEN_IN_GENERATOR = (
    "fixtures", "swnative", "research", "read_document", "open_container", "formats.solidworks",
    "SEED", "seed",
)
# A fixture's name, or a file name or glob with a SOLIDWORKS extension: a word or wildcard
# character right before the extension.
FIXTURE_NAME = re.compile(r"\bo\d\d_|[\w*?\]-]\.SLD(?:PRT|ASM|DRW)\b")
EXTENSION = re.compile(r"\bSLD(?:PRT|ASM|DRW)\b")  # with its dot or without, as a word
# The extension alone, as a string, is a constant the specification gives in these sections
# (15.7.4: the document's file name in an import's mark record). It may appear only so, and
# only on a line that cites one of them.
EXTENSION_ALONE = re.compile(r"""(["'])\.SLD(?:PRT|ASM|DRW)\1""")
EXTENSION_SECTIONS = ("15.7.4",)
# Names no shipped nativewrite module may contain.
FORBIDDEN_IN_PACKAGE = ("swnative", "tests/fixtures", "research/")


def _sources(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*.py")) if folder.exists() else []


def test_the_shipped_package_does_not_reach_the_research_code():
    for p in _sources(PACKAGE):
        text = p.read_text(encoding="utf-8")
        for name in FORBIDDEN_IN_PACKAGE:
            assert name not in text, f"{p.relative_to(ROOT)} names {name!r}"
    assert not (ROOT / "src" / "swnative").exists()


@pytest.mark.skipif(not GENERATE.exists(), reason="the generator is not written yet")
def test_the_generator_source_names_no_fixture_research_or_reader():
    for p in _sources(GENERATE):
        code = re.sub(r"#[^\n]*", "", p.read_text(encoding="utf-8"))
        for name in FORBIDDEN_IN_GENERATOR:
            assert name not in code, f"{p.relative_to(ROOT)} names {name!r}"
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            bare = re.sub(r"#.*", "", line)
            where = f"{p.relative_to(ROOT)}:{n}"
            assert not FIXTURE_NAME.search(bare), f"{where} names a fixture or a SOLIDWORKS file"
            if EXTENSION.search(bare):
                assert len(EXTENSION.findall(bare)) == len(EXTENSION_ALONE.findall(bare)), (
                    f"{where} has a SOLIDWORKS extension that is not a string of its own, with its dot")
                assert any(f"# spec {s} " in line for s in EXTENSION_SECTIONS), (
                    f"{where} has a SOLIDWORKS extension with no citation of {EXTENSION_SECTIONS}")


def test_the_fixture_name_guard_catches_names_and_allows_the_specification_extension():
    """The guard above: a fixture's name, a file name or a glob is caught; the extension alone
    as a string is the constant section 15.7.4 gives."""
    for caught in ('"o09_import_step"', "glob('*.SLDPRT')", '"part.SLDPRT"', '"o02_boxA.SLDPRT"'):
        assert FIXTURE_NAME.search(caught), caught
    allowed = """('put', 'cstr', (('=', '$doc.name+".SLDPRT"'),), '15.7.4 x.srl:69'),"""
    assert not FIXTURE_NAME.search(allowed)
    assert len(EXTENSION.findall(allowed)) == len(EXTENSION_ALONE.findall(allowed)) == 1
    disguised = '"." + "SLDPRT"'
    assert len(EXTENSION.findall(disguised)) == 1 and len(EXTENSION_ALONE.findall(disguised)) == 0


@pytest.mark.skipif(not GENERATE.exists(), reason="the generator is not written yet")
def test_every_generator_constant_cites_the_specification():
    """A hex or long numeric literal is a constant from the specification and needs ``# spec``."""
    literal = re.compile(r"(0x[0-9A-Fa-f]{3,}|bytes\.fromhex\(|b\"\\x|\b\d{4,}\b)")
    for p in _sources(GENERATE):
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if literal.search(code):
                where = f"{p.relative_to(ROOT)}:{n}"
                assert "# spec " in line, f"{where} has a constant with no '# spec' citation"


# ------------------------------------------------------------------ the generator's output
def _generate_sample():
    gen = importlib.import_module("solidseas.nativewrite.generate")
    from solidseas.nativewrite import solidcraft

    doc = solidcraft.read_ir(FIXTURES / "solidcraft" / "rect-extrude-40x30x10.solidcraft")
    return gen, doc


def _unlike_any_fixture(variant: int = 0):
    """A design and an identity no fixture has: a box of sizes no fixture has, with file
    custom properties no fixture has, saved in 2031 with made-up GUIDs. ``variant`` 1 is the
    same shape with every value changed, so bytes the two outputs share are the generator's
    constants and nothing else."""
    from datetime import UTC, datetime

    from solidseas.nativewrite import ir

    gen = importlib.import_module("solidseas.nativewrite.generate")
    w, h, d = ((0.0373, 0.0217, 0.0139), (0.0291, 0.0446, 0.0287))[variant]
    pts = [ir.Point(f"p{k}", x, y) for k, (x, y) in enumerate(
        [(0.0, 0.0), (w, 0.0), (w, h), (0.0, h)], 1)]
    lines = [ir.Curve(f"l{k}", "line", [f"p{k}", f"p{k % 4 + 1}"]) for k in range(1, 5)]
    rels = [ir.Constraint("k1", "coincident", ["origin", "p1"]),
            ir.Constraint("k2", "horizontal", curves=["l1"]),
            ir.Constraint("k3", "horizontal", curves=["l3"]),
            ir.Constraint("k4", "vertical", curves=["l2"]),
            ir.Constraint("k5", "vertical", curves=["l4"])]
    sketch = ir.Sketch("s1", "Sketch1", ir.Plane.named("xy"), pts, lines, rels)
    # One file custom property of each form of spec 15.6.9, in the order of the SPEC_CONSTANTS
    # shape (README 15.0.7): names and values of the same lengths that differ from the first
    # character, the names sorting in this order in both variants, and yes in both. The reals
    # also end in different digits: a shared last digit before the closing tags would be a
    # 32-byte window o14's 3.25 has too.
    P = ir.Property
    props = ([P("Asset Code", "QX-77-1903"), P("Bins", 312, "number"), P("Cost", 18.375, "number"),
              P("Due", "2031-02-14", "date"), P("Enabled", True, "yesno")],
             [P("Fixed Mark", "RW-48-2265"), P("Gaps", 547, "number"), P("Hold", 26.124, "number"),
              P("Ink", "2033-09-27", "date"), P("Jointed", True, "yesno")])[variant]
    doc = ir.Document(name="Bracket blank", features=[sketch, ir.Extrude("e1", "Extrude1", "s1", d)],
                      properties=props)
    guid = ("{:08x}-6d6e-4f70-8172-737475767778", "{:08x}-9a8b-4c7d-9e6f-a5b4c3d2e1f0")[variant]
    ident = gen.Identity(
        # Day and month names, hours and dates of the same lengths, so the members line up.
        when=(datetime(2031, 3, 7, 9, 41, 13, tzinfo=UTC),
              datetime(2033, 4, 8, 17, 5, 58, tzinfo=UTC))[variant],
        key_index=(613, 288)[variant],
        anim_guid="{" + guid.format(0xA1B2C3D4 + variant).upper() + "}",
        exch_front=guid.format(0xF1 + variant), exch_top=guid.format(0xE2 + variant),
        exch_right=guid.format(0xD3 + variant), exch_doc=guid.format(0xC4 + variant),
        exch_config=guid.format(0xB5 + variant),
    )
    return gen, doc, ident


def _members(blob: bytes) -> dict[str, bytes]:
    from solidseas.formats.solidworks.container import open_container

    with open_container(blob) as c:
        return {s.name: c.read(s.name) for s in c.streams()}


def _fixture_windows() -> set[bytes]:
    """Every RUN-byte window of every member of every SOLIDWORKS-made fixture, but runs of one byte."""
    from solidseas.formats.solidworks.container import open_container

    out: set[bytes] = set()
    for f in sorted(FIXTURES.glob("*.SLD*")):
        with open_container(f) as c:
            for s in c.streams():
                d = c.read(s.name)
                for i in range(0, max(0, len(d) - RUN + 1)):
                    w = d[i : i + RUN]
                    if w.count(w[0]) != RUN:
                        out.add(w)
    return out


@pytest.mark.skipif(not GENERATE.exists(), reason="the generator is not written yet")
def test_generation_opens_no_file():
    gen, doc = _generate_sample()
    gen.write_part(doc, allow_partial=True)  # warm up: imports and caches load now, before the hook
    opened: list[str] = []

    def hook(event, args):
        if event == "open" and args and isinstance(args[0], (str, bytes, Path)):
            opened.append(str(args[0]))

    sys.addaudithook(hook)
    before = len(opened)
    gen.write_part(doc, allow_partial=True)
    assert opened[before:] == []


@pytest.mark.skipif(not GENERATE.exists(), reason="the generator is not written yet")
def test_the_output_shares_no_long_run_with_a_solidworks_made_file():
    gen, doc, ident = _unlike_any_fixture(0)
    _, doc2, ident2 = _unlike_any_fixture(1)
    spec_constants = set(getattr(gen, "SPEC_CONSTANTS", ()))
    windows = _fixture_windows()
    other = _members(gen.write_part(doc2, identity=ident2))
    for name, data in _members(gen.write_part(doc, identity=ident)).items():
        assert len(other[name]) == len(data), f"{name} changed length with the values"
        for i in range(0, max(0, len(data) - RUN + 1)):
            w = data[i : i + RUN]
            # A window that differs between the two outputs holds a value of the design or of
            # the identity; it matching a fixture is the value being the same, not a copy.
            if w != other[name][i : i + RUN]:
                continue
            if w in windows and not any(w in c for c in spec_constants):
                pytest.fail(f"{name} at {i} repeats {RUN} bytes of a SOLIDWORKS-made fixture: {w.hex()}")


def _hole_unlike_any_fixture(variant: int = 0):
    """The SPEC_CONSTANTS shape of a box with a hole (README 15.0.7): a box and a circle inside
    it, cut through all in both directions, of sizes no fixture has, and the same shape with
    every value changed."""
    from solidseas.nativewrite import ir

    gen, doc, ident = _unlike_any_fixture(variant)
    (cx, cy, r) = ((0.0181, 0.0102, 0.0041), (0.0133, 0.0219, 0.0057))[variant]
    circle = ir.Sketch("s2", "Sketch2", ir.Plane.named("xy"), [ir.Point("c", cx, cy)],
                       [ir.Curve("k1", "circle", ["c"], radius=r)])
    cut = ir.Extrude("e2", "Hole", "s2", 0.0, operation="cut", direction="midplane", end="through_all")
    return gen, ir.Document(name=doc.name, features=[*doc.features, circle, cut]), ident


@pytest.mark.skipif(not GENERATE.exists(), reason="the generator is not written yet")
def test_a_box_with_a_hole_shares_no_long_run_with_a_solidworks_made_file():
    """The same rule for the cut's records (15.5.12, 15.5.13), once the generator writes them."""
    gen, doc, ident = _hole_unlike_any_fixture(0)
    _, doc2, ident2 = _hole_unlike_any_fixture(1)
    try:
        first = _members(gen.write_part(doc, identity=ident))
    except gen.NativeWriteUnsupported:
        pytest.skip("the generator does not write a hole yet")
    other = _members(gen.write_part(doc2, identity=ident2))
    spec_constants = set(getattr(gen, "SPEC_CONSTANTS", ()))
    windows = _fixture_windows()
    for name, data in first.items():
        assert len(other[name]) == len(data), f"{name} changed length with the values"
        for i in range(0, max(0, len(data) - RUN + 1)):
            w = data[i : i + RUN]
            if w != other[name][i : i + RUN]:
                continue
            if w in windows and not any(w in c for c in spec_constants):
                pytest.fail(f"{name} at {i} repeats {RUN} bytes of a SOLIDWORKS-made fixture: {w.hex()}")


def _fillets_unlike_any_fixture(variant: int = 0):
    """The SPEC_CONSTANTS shape of a box with o11's fillets (README 15.0.7): the box of
    :func:`_unlike_any_fixture` with a fillet on its four edges along its depth, the hole of
    :func:`_hole_unlike_any_fixture`, and a fillet on the hole's edge on the far face. Each radius
    as millimetre text has the same length in both variants and ends in a different digit, none
    of them o11's 3 and 1: KeyWords writes it before the same closing tags in both."""
    from solidseas.nativewrite import ir

    gen, doc, ident = _hole_unlike_any_fixture(variant)
    sketch, box = doc.features[0], doc.features[1]
    w, h = max(p.x for p in sketch.points), max(p.y for p in sketch.points)
    corners = [ir.EdgeRef((x, y, box.depth / 2)) for x, y in ((0.0, 0.0), (w, 0.0), (w, h), (0.0, h))]
    circle = doc.features[2]
    cx, cy, r = circle.points[0].x, circle.points[0].y, circle.curves[0].radius
    round_box = ir.Fillet("f1", "Round", corners, (0.0027, 0.0034)[variant])
    round_rim = ir.Fillet("f2", "Rim", [ir.EdgeRef((cx + r, cy, box.depth))], (0.0006, 0.0008)[variant])
    features = [*doc.features[:2], round_box, *doc.features[2:], round_rim]
    return gen, ir.Document(name=doc.name, features=features, properties=doc.properties), ident


@pytest.mark.skipif(not GENERATE.exists(), reason="the generator is not written yet")
def test_a_box_with_fillets_shares_no_long_run_with_a_solidworks_made_file():
    """The same rule for the fillets' records (15.5.14), once the generator writes them."""
    gen, doc, ident = _fillets_unlike_any_fixture(0)
    _, doc2, ident2 = _fillets_unlike_any_fixture(1)
    try:
        first = _members(gen.write_part(doc, identity=ident))
    except gen.NativeWriteUnsupported:
        pytest.skip("the generator does not write a fillet yet")
    other = _members(gen.write_part(doc2, identity=ident2))
    spec_constants = set(getattr(gen, "SPEC_CONSTANTS", ()))
    windows = _fixture_windows()
    for name, data in first.items():
        assert len(other[name]) == len(data), f"{name} changed length with the values"
        for i in range(0, max(0, len(data) - RUN + 1)):
            w = data[i : i + RUN]
            if w != other[name][i : i + RUN]:
                continue
            if w in windows and not any(w in c for c in spec_constants):
                pytest.fail(f"{name} at {i} repeats {RUN} bytes of a SOLIDWORKS-made fixture: {w.hex()}")


LOCALBODIES = "Config-0-FeatureBodies/LocalBodies"  # spec 15.7.3: it carries the design's transmit


def _import_unlike_any_fixture(folder: Path, variant: int = 0):
    """The SPEC_CONSTANTS shape of an imported body alone (README 15.0.7): a box of sizes no
    fixture has, written as a STEP file of AP203 and read with SolidSeas' own reader, from a
    file name, a time and five properties no fixture has, saved with the identity of
    :func:`_unlike_any_fixture`; and the same shape with every value changed."""
    import p21_writers
    from solidseas.formats import open_any
    from solidseas.nativewrite import ir
    from solidseas.parasolid import model_parasolid

    gen, _doc, ident = _unlike_any_fixture(variant)
    size = ((37.3, 21.7, 13.9), (29.1, 44.6, 28.7))[variant]  # millimetres, as the STEP file has them
    # The import's record writes the name's length right after constants and more constants
    # right after the name (15.7.4). So the names have a length no fixture's import has, and
    # differ in every character but the point, the extension too (README 15.0.7): a length or an
    # extension that matched a fixture's would repeat its window.
    name = ("qx7blanks.step", "RW4PLATES.STEP")[variant]
    step = folder / name
    f, _ids = p21_writers.part_file(
        lambda f: [p21_writers.box_brep(f, size=size)], schema="CONFIG_CONTROL_DESIGN"  # AP203
    )
    step.write_bytes(f.bytes())
    with open_any(str(step)) as d:
        m = model_parasolid(d)
    texts = (("QX-77-1903", "Asset", "MADE", "C7", "Q1"),
             ("RW-48-2265", "Fixed", "BUY_", "D8", "R2"))[variant]
    body = ir.ImportedBody(
        id="i1", name="Imported1", file_name=name,
        modified=("2031-02-14T08:21:43.125Z", "2033-09-27T16:58:06.875Z")[variant],
        format="STEP", protocol="AP203", transmit=m.transmit_bytes(),
        box_min=(0.0, 0.0, 0.0), box_max=tuple(x / 1000 for x in size), solids=1, sheets=0,
        nomenclature=texts[0], part_number=texts[1], source=texts[2], revision=texts[3], definition=texts[4],
    )
    return gen, ir.Document(name="Bracket blank", features=[body]), ident


@pytest.mark.skipif(not GENERATE.exists(), reason="the generator is not written yet")
def test_an_imported_body_shares_no_long_run_with_a_solidworks_made_file(tmp_path):
    """The same rule for an import's records (15.7), once the generator writes them.
    ``LocalBodies`` carries the design's transmit and is left out (README 15.0.7)."""
    gen, doc, ident = _import_unlike_any_fixture(tmp_path, 0)
    _, doc2, ident2 = _import_unlike_any_fixture(tmp_path, 1)
    first = _members(gen.write_part(doc, identity=ident))
    other = _members(gen.write_part(doc2, identity=ident2))
    assert LOCALBODIES in first
    spec_constants = set(getattr(gen, "SPEC_CONSTANTS", ()))
    windows = _fixture_windows()
    for name, data in first.items():
        if name == LOCALBODIES:
            continue
        assert len(other[name]) == len(data), f"{name} changed length with the values"
        for i in range(0, max(0, len(data) - RUN + 1)):
            w = data[i : i + RUN]
            if w != other[name][i : i + RUN]:
                continue
            if w in windows and not any(w in c for c in spec_constants):
                pytest.fail(f"{name} at {i} repeats {RUN} bytes of a SOLIDWORKS-made fixture: {w.hex()}")


@pytest.mark.skipif(not GENERATE.exists(), reason="the generator is not written yet")
def test_the_output_carries_no_personal_information():
    from solidseas.formats.solidworks import open_document

    gen, doc = _generate_sample()
    with open_document(gen.write_part(doc, allow_partial=True)) as d:
        report = d.path_report()
    assert report.paths == () and report.hosts == ()
    assert {a.name for a in report.accounts} <= {"SolidSeas"}  # author fields may name SolidSeas (section 5)
    # The file name at save is the design's own name (15.6.6); every other identity field
    # is empty or names SolidSeas.
    allowed = {"SolidSeas", doc.name, doc.name + ".sldprt", doc.name + ".SLDPRT"}
    assert all(not f.value or f.value in allowed for f in report.identity_fields)
