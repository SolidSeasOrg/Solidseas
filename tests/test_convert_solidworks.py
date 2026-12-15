"""The ``solidworks`` conversion backend (``solidseas.convert.solidworks``): a STEP, Parasolid
or IGES file, and through SolidSeas' own STEP every format it writes STEP of, made into a
SOLIDWORKS part by SolidSeas' own SOLIDWORKS, through the CAD Bridge.

Nothing here starts SOLIDWORKS. The bridge is the stand-in the swapi tests use
(``swbridge_fake.py``), which speaks the bridge's protocol on every operating system: it
imports, refuses and fails as the bridge does, and ``native_check`` writes a stand-in part.
What only a real SOLIDWORKS can show (the part it saves, its 3D Interconnect link, a
dialog an import raises) is listed for a sitting on the bead SolidSeas-9mi.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

import sab_writers as S
from solidseas import cli, convert, policy
from solidseas.convert import solidworks
from solidseas.convert.solidworks import REFUSALS, SolidWorksBackend
from solidseas.errors import (
    FormatNotSupportedError,
    OutputRefusedError,
    UnsupportedOperationError,
    WorkerTimeoutError,
)
from solidseas.formats import open_model
from solidseas.swapi import batch
from solidseas.swapi.bridge import Bridge
from support import fixture_path

TESTS = Path(__file__).resolve().parent
FAKE = TESTS / "swbridge_fake.py"
STEP_FIXTURE = fixture_path("o02_boxA.step")
XB_FIXTURE = fixture_path("o02_boxA.x_b")
BOX_MM3, BOX_MM2 = 6000.0, 2200.0  # the stand-in's measure: a 10 x 20 x 30 mm box, as o02 is


@pytest.fixture(autouse=True)
def _nothing_outside_the_test(tmp_path, monkeypatch):
    """No registry is read or put back, the temporary folder is the test's own, and no
    installed SOLIDWORKS template is found."""
    monkeypatch.setattr(batch, "_registry_restore", lambda: None)
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.setattr(solidworks, "_swept", False)
    monkeypatch.delenv("ProgramData", raising=False)
    monkeypatch.delenv("PROGRAMDATA", raising=False)


def _stages() -> list[str]:
    return [n for n in os.listdir(tempfile.gettempdir()) if n.startswith(solidworks.STAGE_PREFIX)]


def make(behaviour=None, *, template=None, timeouts=None, started=None) -> SolidWorksBackend:
    """A backend on the stand-in bridge; ``started`` collects each bridge it starts."""

    def factory():
        b = Bridge(command=[sys.executable, str(FAKE), "--behaviour", json.dumps(behaviour or {})])
        if started is not None:
            started.append(b)
        return b

    return SolidWorksBackend(
        factory=factory, solidworks_exe="SLDWORKS.exe", template=template, timeouts=timeouts
    )


@pytest.fixture
def template(tmp_path) -> Path:
    t = tmp_path / "templates" / "Part.prtdot"
    t.parent.mkdir()
    t.write_bytes(b"a stand-in template")
    return t


@pytest.fixture
def installed(monkeypatch):
    """Put ``backend`` beside the native and OCCT ones, in its place."""

    def install(backend: SolidWorksBackend) -> None:
        from solidseas.convert import native, occt

        found = {b.name: b for b in (native.BACKEND, occt.BACKEND, backend)}
        monkeypatch.setattr(convert, "_backends", lambda: dict(found))

    return install


# --------------------------------------------------------------------------- what it declares
def test_it_makes_parts_of_step_parasolid_and_iges_files():
    b = convert.backend("solidworks")
    assert b is solidworks.BACKEND and list(convert.backends()) == ["native", "occt", "solidworks"]
    assert b.pairs() == {("step", "solidworks"), ("parasolid", "solidworks"), ("iges", "solidworks")}
    assert convert.TARGETS["sldprt"] == "solidworks" and convert.EXTENSIONS["solidworks"] == (".sldprt",)
    assert (
        convert.target_name("solidworks") == "SLDPRT"
        and convert.made_by("solidworks") == "through SOLIDWORKS"
    )
    # SolidSeas writes a STEP file's solid itself while SOLIDWORKS cannot run here
    assert [r.backends for r in convert.routes("step", "solidworks")] == [("native",), ("solidworks",)]
    assert [r.backends for r in convert.routes("parasolid", "solidworks")] == [
        ("solidworks",),
        ("native", "solidworks"),
    ]
    # what SolidSeas writes STEP of reaches a part through that STEP, but never a format itself
    for source in ("acis", "alibre"):
        assert [r.backends for r in convert.routes(source, "solidworks")] == [("native", "solidworks")]
    assert convert.routes("solidworks", "solidworks") == []
    assert [r.backends for r in convert.routes("step", "step")] == [("native",), ("occt",)]
    with pytest.raises(UnsupportedOperationError) as exc:
        convert.route("solidworks", "solidworks")
    assert exc.value.detail == {"rule": "model_file", "value": "solidworks"}


def test_it_says_what_is_missing_here(monkeypatch, tmp_path):
    b = solidworks.BACKEND
    if sys.platform != "win32":
        assert b.unavailable() == solidworks.NOT_WINDOWS
        with pytest.raises(FormatNotSupportedError) as exc:
            convert.route("parasolid", "solidworks")
        assert exc.value.detail == {"rule": "needs_extension", "value": "solidworks"}
        needs = "Writing SLDPRT from Parasolid files needs SOLIDWORKS, through the CAD Bridge."
        assert str(exc.value) == f"{needs} {solidworks.NOT_WINDOWS}"
    # on Windows: the bridge first, then SOLIDWORKS itself
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        solidworks, "_bridge", lambda: (None, "The CAD Bridge is switched off in Tools > Extensions.")
    )
    b.forget()
    assert b.unavailable() == "The CAD Bridge is switched off in Tools > Extensions."
    bridge_exe = tmp_path / "SolidSeas.SwBridge.exe"
    bridge_exe.write_bytes(b"")
    monkeypatch.setattr(solidworks, "_bridge", lambda: (str(bridge_exe), None))
    b.forget()
    assert b.unavailable() == solidworks.NO_SOLIDWORKS.format(exe=b.exe())  # conftest's missing SLDWORKS.exe
    sw = tmp_path / "SLDWORKS.exe"
    sw.write_bytes(b"")
    monkeypatch.setenv(solidworks.ENV_SOLIDWORKS, str(sw))
    b.forget()
    assert b.unavailable() is None and b.exe() == sw
    # an administrator's policy holds before anything else, a caller's own bridge included
    monkeypatch.setattr(policy, "current", lambda: policy.Policy(extensions_disabled=True))
    b.forget()
    assert b.unavailable() == solidworks.NOT_ALLOWED == make().unavailable()
    monkeypatch.setattr(policy, "current", lambda: policy.Policy(allowed_extensions=("occt",)))
    assert make().unavailable() == solidworks.NOT_ALLOWED
    b.forget()


def test_the_template_comes_from_the_variable_or_the_newest_installed_solidworks(tmp_path, monkeypatch):
    assert solidworks.find_template() == (None, None)
    data = tmp_path / "ProgramData"
    for year, rel in (("2023", "Part.prtdot"), ("2024", os.path.join("MBD", "part 0051mm to 0250mm.prtdot"))):
        t = data / "SolidWorks" / f"SOLIDWORKS {year}" / "templates" / rel
        t.parent.mkdir(parents=True)
        t.write_bytes(b"")
    (data / "SolidWorks" / "SOLIDWORKS 2025").mkdir()  # installed once, its templates gone
    monkeypatch.setenv("ProgramData", str(data))
    path, where = solidworks.find_template()
    assert where == "installed" and path.endswith(
        os.path.join("SOLIDWORKS 2024", "templates", "MBD", "part 0051mm to 0250mm.prtdot")
    )
    own = tmp_path / "mine.PRTDOT"
    own.write_bytes(b"")
    monkeypatch.setenv(solidworks.ENV_TEMPLATE, str(own))
    assert solidworks.find_template() == (str(own), "environment")
    monkeypatch.setenv(solidworks.ENV_TEMPLATE, str(tmp_path / "gone.prtdot"))
    with pytest.raises(FormatNotSupportedError, match="names no part template"):
        solidworks.find_template()


# --------------------------------------------------------------------------- converting
def test_a_step_file_becomes_a_part_that_solidworks_saved(tmp_path, template, installed):
    started = []
    b = make(template=template, started=started)
    installed(b)
    out = tmp_path / "out"
    out.mkdir()
    with open_model(str(STEP_FIXTURE)) as doc:
        result = convert.convert_document(doc, out / "box.sldprt", "sldprt")
    data = (out / "box.sldprt").read_bytes()
    assert data.startswith(b"fake SLDPRT of ") and data.endswith(b"o02_boxA.step")
    assert (result.format, result.backend, result.source_format, result.route) == (
        "solidworks",
        "solidworks",
        "step",
        ("solidworks",),
    )
    r = result.report
    assert (r["method"], r["template"], r["result_kind"], r["solids"], r["faces"]) == (
        "insert",
        "given",
        "solids",
        1,
        6,
    )
    assert r["imported_feature"] == "MBimport" and r["interconnect"] is True and r["rebuilt"] is True
    assert r["volume_mm3"] == pytest.approx(BOX_MM3) and r["area_mm2"] == pytest.approx(BOX_MM2)
    assert r["source_volume_mm3"] == pytest.approx(BOX_MM3, rel=1e-6)
    assert r["source_area_mm2"] == pytest.approx(BOX_MM2, rel=1e-6)
    assert r["measures_agree"] is True and r["whats_wrong"] == 0 and r["solidworks_revision"] == "fake"
    assert [w.code for w in result.warnings] == ["source_link"]
    assert "Break Link" in result.warnings[0].message
    # the copy it imported was the product's, in a folder of its own that is gone now
    imported_from = data[len(b"fake SLDPRT of ") :].decode()
    assert os.path.basename(imported_from) == "o02_boxA.step" and not os.path.exists(imported_from)
    assert _stages() == []
    assert len(started) == 1 and not started[0].alive  # SOLIDWORKS and its bridge ended
    # a part is never written over a file, whatever overwrite says
    with open_model(str(STEP_FIXTURE)) as doc, pytest.raises(OutputRefusedError, match="never replaces"):
        convert.convert_document(doc, out / "box.sldprt", "sldprt", overwrite=True)
    assert (out / "box.sldprt").read_bytes() == data and len(started) == 2


def test_a_parasolid_file_is_imported_as_it_is_and_load_is_the_way_without_a_template(template):
    made = make().convert_bytes(XB_FIXTURE.read_bytes(), "parasolid", "solidworks", name="o02 box")
    assert made.format == "solidworks" and made.data.endswith(b"o02_box.x_b")  # binary, so .x_b
    assert made.report["method"] == "load" and made.report["template"] is None
    assert made.report["measures_agree"] is True
    # while 3D Interconnect is off, insert is refused before anything is imported, and load takes it
    made = make({"interconnect_off": True}, template=template).convert_bytes(
        STEP_FIXTURE.read_bytes(), "step", "solidworks", name="box"
    )
    assert made.report["method"] == "load" and made.report["template"] is None
    assert _stages() == []


def test_an_acis_part_reaches_solidworks_through_the_step_solidseas_writes(tmp_path, template, installed):
    installed(make(template=template))
    sab = tmp_path / "cube.sab"
    sab.write_bytes(S.cube(10.0).sab())
    result = convert.convert(sab, tmp_path / "cube.sldprt", "sldprt")
    assert (result.route, result.source_format) == (("native", "solidworks"), "acis")
    assert (tmp_path / "cube.sldprt").read_bytes().endswith(b"cube.step")


def test_an_stl_a_step_file_and_a_solidworks_part_convert_each_into_the_others(
    tmp_path, capsys, template, installed
):
    """The six ways between the three, on the box: STEP and the STL to a part through
    SOLIDWORKS (the STL as the solid of planar faces SolidSeas writes as STEP first), the
    part and the STL to STEP natively, the part and STEP to an STL by ``export``. Each
    file SolidSeas writes reads back as the box."""
    from solidseas.formats import open_any

    installed(make(template=template))
    sldprt, step, stl = (fixture_path(n) for n in ("o02_boxA.SLDPRT", "o02_boxA.step", "o02_boxA.STL"))
    out = tmp_path / "out"
    out.mkdir()
    made = convert.convert(step, out / "from_step.sldprt", "sldprt")
    assert (made.route, made.source_format) == (("solidworks",), "step")
    made = convert.convert(stl, out / "from_stl.sldprt", "sldprt")
    assert (made.route, made.source_format) == (("native", "solidworks"), "stl")
    for name in ("from_step.sldprt", "from_stl.sldprt"):
        assert (out / name).read_bytes().startswith(b"fake SLDPRT of ")
    assert convert.convert(sldprt, out / "from_sldprt.step", "step").route == ("native",)
    assert convert.convert(stl, out / "from_stl.step", "step").route == ("native",)
    for src, name in ((sldprt, "from_sldprt.stl"), (step, "from_step.stl")):
        assert cli.main(["export", str(src), "--format", "stl", "-o", str(out / name)]) == 0
    capsys.readouterr()
    for name in ("from_sldprt.step", "from_stl.step", "from_sldprt.stl", "from_step.stl"):
        with open_any(str(out / name)) as doc:
            (body,) = doc.scene().objects
            assert body.measures()["volume_m3"] * 1e9 == pytest.approx(BOX_MM3, rel=1e-6), name


@pytest.mark.parametrize(
    "reason",
    [
        "step_assembly",
        "no_bodies",
        "several_bodies_as_assembly",
        "default_templates_off",
        "iges_levels_dialog",
    ],
)
def test_what_the_bridge_refuses_is_said_in_words(reason, template):
    started = []
    behaviour = {"import_refuse": {"box.step": reason}}
    with pytest.raises(UnsupportedOperationError) as exc:
        make(behaviour, template=template, started=started).convert_bytes(
            STEP_FIXTURE.read_bytes(), "step", "solidworks", name="box"
        )
    assert str(exc.value) == REFUSALS[reason]
    assert exc.value.detail == {"rule": "solidworks_import", "value": reason}
    assert _stages() == [] and not started[0].alive


@pytest.mark.parametrize(
    "behaviour, words, rule",
    [
        (
            {"import_fail": ["box.step"]},
            "SOLIDWORKS could not import the file (swGenericError)",
            "import_failed",
        ),
        (
            {"import_result": {"box.step": "empty"}},
            "SOLIDWORKS imported nothing from the file",
            "import_failed",
        ),
        (
            {"check_fail": ["box.step"]},
            "SOLIDWORKS did not save the part (swGenericSaveError)",
            "save_failed",
        ),
    ],
)
def test_an_import_or_a_save_that_fails_writes_nothing(behaviour, words, rule, template):
    started = []
    with pytest.raises(UnsupportedOperationError) as exc:
        make(behaviour, template=template, started=started).convert_bytes(
            STEP_FIXTURE.read_bytes(), "step", "solidworks", name="box"
        )
    assert str(exc.value) == words and exc.value.detail["rule"] == rule
    assert _stages() == [] and not started[0].alive


def test_a_solidworks_that_will_not_start_or_takes_too_long_is_ended(template):
    data = STEP_FIXTURE.read_bytes()
    with pytest.raises(FormatNotSupportedError, match="needs product activation") as exc:
        make({"start_fail": "solidworks_not_activated"}).convert_bytes(data, "step", "solidworks", name="box")
    assert exc.value.detail == {"rule": "solidworks_not_started", "value": "solidworks_not_activated"}
    with pytest.raises(FormatNotSupportedError, match="did not start"):
        make({"start_fail": True}).convert_bytes(data, "step", "solidworks", name="box")
    started = []
    slow = make(
        {"check_delay": {"box.step": 30}},
        template=template,
        timeouts=batch.Timeouts(export=1.0, close=5.0, exit=5.0),
        started=started,
    )
    with pytest.raises(WorkerTimeoutError, match="took too long saving the part"):
        slow.convert_bytes(data, "step", "solidworks", name="box")
    assert _stages() == [] and not started[0].alive


def test_what_solidworks_reports_of_the_part_becomes_warnings(template):
    data = STEP_FIXTURE.read_bytes()
    bigger = {  # the stand-in's box measure, a sixth larger in volume
        "solid_bodies": 1,
        "sheet_bodies": 0,
        "solid_topology": {"faces": 6, "edges": 12, "vertices": 8},
        "mass": {"api": "IMassProperty2", "volume_m3": 7e-06, "surface_area_m2": 0.0022, "valid": True},
    }
    behaviour = {
        "measures": {"box.step": bigger},
        "whats_wrong": {"box.step": 2},
        "import_result": {"box.step": "surfaces_only"},
        "links_kept": False,
    }
    made = make(behaviour, template=template).convert_bytes(data, "step", "solidworks", name="box")
    assert made.report["links_kept"] is False and made.report["measures_agree"] is False
    assert made.report["volume_difference"] == pytest.approx(1 / 7, rel=1e-3)
    assert [w.code for w in made.warnings] == ["surfaces_only", "whats_wrong", "measures_differ"]
    assert "7,000.0 mm^3" in made.warnings[-1].message and "6,000.0 mm^3" in made.warnings[-1].message


def test_a_pair_it_does_not_declare_and_a_backend_not_here_are_refused():
    with pytest.raises(FormatNotSupportedError, match="does not convert"):
        make().convert_bytes(b"x", "stl", "solidworks")
    with pytest.raises(FormatNotSupportedError) as exc:
        solidworks.BACKEND.convert_bytes(STEP_FIXTURE.read_bytes(), "step", "solidworks")
    assert exc.value.detail["rule"] == "needs_extension"
    assert _stages() == []


# --------------------------------------------------------------------------- the command line
def test_the_command_line_writes_a_new_part_and_says_what_it_needs(tmp_path, capsys, template, installed):
    out = tmp_path / "out"
    out.mkdir()
    code = cli.main(["convert", str(XB_FIXTURE), "--format", "sldprt", "-o", str(out), "--json"])
    env = json.loads(capsys.readouterr().out)
    assert code == 1 and env["error"]["detail"] == {"rule": "needs_extension", "value": "solidworks"}
    assert list(out.iterdir()) == []
    installed(make(template=template))  # SOLIDWORKS makes the part of a STEP file where it runs
    assert cli.main(["convert", str(STEP_FIXTURE), "--format", "sldprt", "-o", str(out)]) == 0
    said = capsys.readouterr().out
    assert (
        f"wrote {out / 'o02_boxA.sldprt'}" in said
        and "SLDPRT through SOLIDWORKS: 1 solid(s), 6 face(s)" in said
    )
    assert "warning: SOLIDWORKS imported the body through 3D Interconnect" in said
    # never over a file, --force or not, and only as .sldprt
    for extra in ([], ["--force"]):
        code = cli.main(
            ["convert", str(STEP_FIXTURE), "--format", "sldprt", "-o", str(out), "--json", *extra]
        )
        env = json.loads(capsys.readouterr().out)
        assert code != 0 and env["error"]["detail"]["rule"] == "exists", extra
    code = cli.main(
        ["convert", str(STEP_FIXTURE), "--format", "sldprt", "-o", str(out / "x.sldasm"), "--json"]
    )
    env = json.loads(capsys.readouterr().out)
    assert code != 0 and env["error"]["detail"]["rule"] == "output_extension"
    code = cli.main(["convert", str(STEP_FIXTURE), "--format", "step", "-o", str(out / "x.sldprt"), "--json"])
    env = json.loads(capsys.readouterr().out)
    assert code != 0 and env["error"]["detail"]["rule"] == "solidworks_file"
    assert sorted(p.name for p in out.iterdir()) == ["o02_boxA.sldprt"]


def test_writing_a_part_by_hand_follows_the_same_rule(tmp_path):
    path, size = convert.write_new_part(tmp_path / "a.sldprt", b"part")
    assert (path, size) == (str(tmp_path / "a.sldprt"), 4)
    with pytest.raises(OutputRefusedError) as exc:
        convert.write_new_part(tmp_path / "a.sldprt", b"other")
    assert exc.value.detail["rule"] == "exists" and (tmp_path / "a.sldprt").read_bytes() == b"part"
    with pytest.raises(OutputRefusedError) as exc:
        convert.write_new_part(tmp_path / "missing" / "b.sldprt", b"part")
    assert exc.value.detail["rule"] == "output_folder"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.sldprt", "temp"]
