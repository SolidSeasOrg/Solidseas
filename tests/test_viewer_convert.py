"""The viewer's File > Convert (``solidseas_app.viewer.convertfile`` and ``.convertaction``),
the OCCT backend extension's front in the viewer.

The conversion runs in the export's own process, as Export STEP's does
(``printing.export_in_process`` with job ``convert``), and starts the OCCT helper from
there: here a stand-in for it, a program the backend takes for a checkout's interpreter
(``test_occt_backend.install_standin_program``), so no Open CASCADE is needed. The
window's dialogs are stood in for, so none is ever shown.
"""

import os
import time

import pytest

import sab_writers as S
import test_occt_backend as B
from solidseas import open_document
from solidseas.convert import occt
from solidseas_app.viewer import convertfile, printing
from support import FIXTURES, fixture_path

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError:
    HAVE_QT = False
else:
    HAVE_QT = True

needs_qt = pytest.mark.skipif(not HAVE_QT, reason="PySide6 is not installed: the window is not tested")


@pytest.fixture
def standin(tmp_path, monkeypatch):
    """The stand-in helper, reached from this process and from the ones it starts."""
    occt.forget()
    log = B.install_standin_program(tmp_path, monkeypatch)
    yield log
    occt.forget()


@pytest.fixture
def out(tmp_path):
    folder = tmp_path / "out"
    folder.mkdir()
    return folder


def _request(target, name="o02_boxA.SLDPRT", fmt="iges", folder=FIXTURES, **extra) -> dict:
    path = name if os.path.isabs(str(name)) else fixture_path(name)
    return {
        "job": "convert",
        "format": fmt,
        "path": str(path),
        "folder": str(folder),
        "target": str(target),
        **extra,
    }


def test_what_converts_to_what_and_why_not():
    """What Convert offers comes from the conversion engine's routes: never a document's
    own format, and STEP not for what File > Export STEP writes."""
    assert convertfile.targets(None) == convertfile.targets("solidworks") == ("iges", "brep")
    assert convertfile.targets("parasolid") == ("iges", "brep")
    # SolidSeas writes Parasolid of the bodies its readers build; IGES and BREP through STEP
    assert convertfile.targets("step") == ("iges", "brep", "parasolid", "sldprt")
    assert convertfile.targets("iges") == ("step", "brep", "parasolid")
    assert convertfile.targets("occt_brep") == ("step", "iges", "parasolid")
    # SolidSeas writes STEP of an ACIS or Alibre Design part itself, and the OCCT backend the rest
    assert convertfile.targets("acis") == convertfile.targets("alibre")
    assert convertfile.targets("acis") == ("step", "iges", "brep", "parasolid")
    # a mesh file's STEP is a solid of planar faces, which Export STEP writes and IGES and
    # BREP are made from; its Parasolid is the same solid
    assert convertfile.targets("stl") == convertfile.targets("3mf") == ("iges", "brep", "parasolid")
    assert convertfile.targets("inventor") == convertfile.targets("vrml") == ()
    for content in (None, "parasolid", "step", "iges", "occt_brep", "acis", "alibre", "stl", "gltf"):
        assert convertfile.unavailable(content, "part") is None
    assert convertfile.unavailable(None, "drawing") == convertfile.DRAWING
    assert convertfile.unavailable("vrml", "part").startswith("VRML files hold triangles")
    assert convertfile.unavailable("inventor", "part") == (
        "SolidSeas converts SOLIDWORKS, Parasolid, STEP, ACIS, Alibre Design, IGES, BREP, 3MF, AMF, "
        "glTF, OBJ, OFF, PLY and STL files, not Inventor files"
    )
    # the menu item is there while a backend beyond SolidSeas' own is: here, none is
    assert not convertfile.offered()
    offered = ("iges", "brep")
    assert convertfile.format_of_name("a/part.IGES", offered) == "iges"
    assert convertfile.format_of_name("part.brep", offered) == "brep"
    assert convertfile.format_of_name("part.step", offered) is None
    assert convertfile.format_of_name("part", offered) is None
    assert convertfile.extensions("brep") == (".brep",) and convertfile.extensions("iges")[0] == ".igs"
    assert convertfile.extensions("parasolid") == (".x_t", ".x_b")
    assert convertfile.format_of_name("a/box.X_B", ("iges", "parasolid")) == "parasolid"


def test_a_solidworks_part_is_offered_only_while_something_here_can_make_it(tmp_path, out, monkeypatch):
    """SOLIDWORKS Part is a file type of Convert while a route to it can run here: SolidSeas'
    own of a STEP file's solid always, SolidSeas' own SOLIDWORKS (the CAD Bridge on a
    Windows PC with SOLIDWORKS) for the rest: here a stand-in bridge, run in this process.
    The part is always a new file."""
    import p21_writers as P
    import test_convert_solidworks as W
    from solidseas import convert
    from solidseas.convert import native, occt
    from solidseas.errors import OutputRefusedError
    from solidseas.swapi import batch

    assert "sldprt" in convertfile.targets("step") and not convertfile.offered()
    assert "sldprt" not in convertfile.targets("acis") and "sldprt" not in convertfile.targets("parasolid")
    models = tmp_path / "models"
    models.mkdir()
    (models / "bracket.step").write_bytes(P.box_file())
    made = out / "bracket.sldprt"
    data = convertfile.convert_file(str(models / "bracket.step"), str(models), str(made), format="sldprt")
    assert (data["format"], data["source_format"], data["backend"]) == ("sldprt", "step", "native")
    with open_document(made.read_bytes(), name="bracket.sldprt") as part:
        assert [b.feature for b in part.parasolid().bodies] == ["bracket.step<1>"]
    made.unlink()
    template = tmp_path / "Part.prtdot"
    template.write_bytes(b"")
    monkeypatch.setattr(batch, "_registry_restore", lambda: None)
    here = W.make(template=template)
    found = {b.name: b for b in (native.BACKEND, occt.BACKEND, here)}
    monkeypatch.setattr(convert, "_backends", lambda: dict(found))
    assert convertfile.offered()
    assert convertfile.targets(None) == convertfile.targets("solidworks") == ("iges", "brep")
    assert convertfile.targets("step") == ("iges", "brep", "parasolid", "sldprt")
    assert convertfile.targets("parasolid") == ("iges", "brep", "sldprt")
    assert convertfile.targets("acis") == ("step", "iges", "brep", "parasolid", "sldprt")
    assert convertfile.targets("stl") == ("iges", "brep", "parasolid", "sldprt")  # STEP: Export STEP
    assert convertfile.extensions("sldprt") == (".sldprt",)
    assert convertfile.format_of_name("a/box.SLDPRT", ("step", "sldprt")) == "sldprt"
    target = out / "box.sldprt"
    data = convertfile.convert_file(
        str(fixture_path("o02_boxA.x_b")), str(FIXTURES), str(target), format="sldprt", overwrite=True
    )
    assert (data["format"], data["source_format"], data["backend"]) == ("sldprt", "parasolid", "solidworks")
    assert target.read_bytes().startswith(b"fake SLDPRT of ") and os.listdir(out) == ["box.sldprt"]
    lines = convertfile.written_lines(data)
    assert lines[1] == "SOLIDWORKS part through SOLIDWORKS: 1 solid(s), 6 face(s)"
    assert any("Break Link" in line for line in lines)
    with pytest.raises(OutputRefusedError, match="never replaces"):
        convertfile.convert_file(
            str(fixture_path("o02_boxA.x_b")), str(FIXTURES), str(target), format="sldprt", overwrite=True
        )
    assert os.listdir(out) == ["box.sldprt"]


def test_convert_runs_in_the_export_process_and_writes_the_chosen_file(standin, out):
    target = out / "box.igs"
    result = printing.export_in_process(_request(target))
    assert result["ok"], result
    data = result["data"]
    assert data["file"] == str(target) and os.path.getsize(target) == data["bytes"]
    assert (data["format"], data["source_format"], data["backend"]) == ("iges", "solidworks", "occt")
    assert data["report"]["faces"] == 6 and data["left_out"] == []
    assert os.listdir(out) == ["box.igs"]  # no part file left beside it
    # the part went as the STEP Export STEP writes of it, named after the document
    (sent,) = B._requests(standin)
    assert (sent["args"]["from"], sent["args"]["to"], sent["args"]["name"]) == ("step", "iges", "o02_boxA")
    lines = convertfile.written_lines(data)
    assert lines[1] == "IGES through Open CASCADE: 1 solid(s), 6 face(s)" and len(lines) == 2
    # an existing file is replaced only when the save dialog asked to
    again = printing.export_in_process(_request(target))
    assert not again["ok"] and again["error"]["code"] == "output_refused"
    assert again["error"]["detail"]["rule"] == "exists"
    assert printing.export_in_process(_request(target, overwrite=True))["ok"]
    assert os.listdir(out) == ["box.igs"]


def test_an_iges_file_goes_to_the_backend_as_it_is(tmp_path, standin, out):
    models = tmp_path / "models"
    models.mkdir()
    part = models / "bracket.igs"
    part.write_bytes(B.iges("OPEN INVALID"))
    result = printing.export_in_process(_request(out / "bracket.step", part, "step", models))
    assert result["ok"], result
    data = result["data"]
    assert data["source_format"] == "iges" and (out / "bracket.step").is_file()
    (sent,) = B._requests(standin)
    assert (sent["args"]["from"], sent["args"]["to"]) == ("iges", "step")
    lines = convertfile.written_lines(data)
    assert lines[1] == "STEP through Open CASCADE: 1 solid(s), 6 face(s)"
    assert "2 group(s) of surfaces did not close" in lines[2] and "faults" in lines[3]


def test_without_occt_or_solidworks_a_mesh_file_still_converts_to_parasolid(monkeypatch):
    from solidseas import convert
    from solidseas.convert import native

    monkeypatch.setattr(convert, "_backends", lambda: {native.BACKEND.name: native.BACKEND})
    assert convertfile.targets("stl") == ("parasolid",)
    assert convertfile.targets("step") == ("parasolid", "sldprt")  # a STEP file's solid, as a part
    assert convertfile.unavailable("stl", "part") is None
    assert convertfile.unavailable("vrml", "part").startswith("VRML files hold triangles")


def test_a_mesh_or_step_file_is_written_as_parasolid_by_solidseas(tmp_path, out):
    """No helper is there: the native backend writes the Parasolid, in the export's process,
    text unless the name chosen ends in .x_b, a mesh file's straight from its triangles."""
    from solidseas.formats.solidworks.parasolid import read_file, validate

    for name, target in (("o02_boxA.STL", "box.x_b"), ("o02_boxA.step", "box.x_t")):
        result = printing.export_in_process(_request(out / target, name, "parasolid"))
        assert result["ok"], result
        data = result["data"]
        assert data["backend"] == "native" and data["left_out"] == [], data
        written = (out / target).read_bytes()
        assert validate(read_file(written))["ok"]
        body = written.split(b"**END_OF_HEADER", 1)[1].lstrip(b"*\r\n")
        assert body.startswith(b"PS") == target.endswith(".x_b")
        assert convertfile.written_lines(data)[1] == "Parasolid written by SolidSeas: 1 solid(s), 6 face(s)"
    assert sorted(os.listdir(out)) == ["box.x_b", "box.x_t"]


def test_a_mesh_file_goes_as_the_step_solidseas_writes_of_its_triangles(standin, out):
    result = printing.export_in_process(_request(out / "box.igs", "o02_boxA.STL"))
    assert result["ok"], result
    data = result["data"]
    assert (data["format"], data["source_format"], data["backend"]) == ("iges", "stl", "occt")
    (sent,) = B._requests(standin)
    assert (sent["args"]["from"], sent["args"]["to"], sent["args"]["name"]) == ("step", "iges", "o02_boxA")
    assert os.listdir(out) == ["box.igs"]


def test_an_acis_part_goes_to_step_through_solidseas_own_writer(tmp_path, out):
    """No helper is there: the native backend writes the STEP, in the export's process."""
    models = tmp_path / "models"
    models.mkdir()
    part = models / "cube.sab"
    part.write_bytes(S.cube(1.0).sab())
    result = printing.export_in_process(_request(out / "cube.step", part, "step", models))
    assert result["ok"], result
    data = result["data"]
    assert (data["source_format"], data["backend"], data["left_out"]) == ("acis", "native", [])
    assert convertfile.written_lines(data)[1] == "STEP written by SolidSeas: 1 solid(s), 6 face(s)"
    assert os.listdir(out) == ["cube.step"]
    # IGES needs the OCCT backend: the export's process says so, and writes nothing
    missing = printing.export_in_process(_request(out / "cube.igs", part, "iges", models))
    assert not missing["ok"] and missing["error"]["detail"]["rule"] == "needs_extension"
    assert "Writing IGES from ACIS files needs the OCCT backend" in missing["error"]["reader_message"]
    assert os.listdir(out) == ["cube.step"]


def test_convert_refusals_write_nothing(standin, out, monkeypatch):
    other = printing.export_in_process(_request(out / "x.step"))  # asked for IGES
    assert not other["ok"] and other["error"]["detail"]["rule"] == "output_extension"
    # without the backend the export's process says what to add, and writes nothing
    monkeypatch.delenv(occt.ENV_PYTHON)
    missing = printing.export_in_process(_request(out / "x.igs"))
    assert not missing["ok"] and missing["error"]["code"] == "format_not_supported"
    assert missing["error"]["detail"]["rule"] == "needs_extension"
    assert os.listdir(out) == []
    assert B._requests(standin) == []


def test_through_open_cascade_a_part_converts_and_reads_back_the_same(tmp_path, out, monkeypatch):
    python = B.ocp_python()
    if python is None:
        pytest.skip("no interpreter where OCP imports (SOLIDSEAS_OCCT_PYTHON, or this one)")
    from solidseas.formats import open_model

    occt.forget()
    monkeypatch.setenv(occt.ENV_PYTHON, python)
    try:
        result = printing.export_in_process(_request(out / "box.igs"))
        assert result["ok"], result
        assert result["data"]["report"]["solids"] == 1 and result["data"]["report"]["valid"] is True
        again = tmp_path / "again"
        again.mkdir()
        result = printing.export_in_process(_request(again / "box.brep", out / "box.igs", "brep", out))
        assert result["ok"], result
        for written in (out / "box.igs", again / "box.brep"):
            with open_model(written) as doc:
                volume = doc.scene().objects[0].measures()["volume_m3"]
            assert volume == pytest.approx(B._step_volume(), rel=1e-9), written
    finally:
        occt.forget()


# --------------------------------------------------------------------------- the window
@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from solidseas_app.viewer.app import use_system_fonts

    use_system_fonts()
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _wait(app, condition, timeout: float = 60.0) -> None:
    end = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out waiting for the viewer")
        app.processEvents()
        time.sleep(0.005)


class Converter:
    def __init__(self, app, out) -> None:
        from solidseas_app.viewer.window import MainWindow

        self.app = app
        self.window = MainWindow(None)
        self.window.show()
        c = self.window.convert
        self.messages: list[str] = []
        self.questions: list[str] = []
        self.answer = False
        self.asked: list[tuple] = []
        self.chosen = (str(out / "out.igs"), "iges")
        c.ask_path = lambda suggested, formats: self.asked.append((suggested, formats)) or self.chosen
        c.message = lambda icon, text: self.messages.append(text)
        c.confirm = lambda text: self.questions.append(text) or self.answer
        self.outcomes: list[dict] = []
        c.finished.connect(self.outcomes.append)
        self.finished: list[int] = []
        self.window.detailsFinished.connect(self.finished.append)

    def open(self, name: str, folder=FIXTURES) -> None:
        self.window.open_folder(str(folder))
        _wait(self.app, lambda: self.window.listing_info is not None)
        assert self.window.select_document(name), name
        generation = self.window.generation
        _wait(self.app, lambda: generation in self.finished)

    def press(self) -> dict:
        n = len(self.outcomes)
        self.window.act_convert.trigger()
        _wait(self.app, lambda: len(self.outcomes) > n)
        return self.outcomes[-1]

    def close(self) -> None:
        assert self.window.shutdown()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()


@pytest.fixture
def converter(app, out):
    made = []

    def make() -> Converter:
        c = Converter(app, out)
        made.append(c)
        return c

    yield make
    for c in made:
        c.close()


@needs_qt
def test_convert_is_in_the_file_menu_only_while_the_occt_backend_is_there(converter, tmp_path, monkeypatch):
    occt.forget()
    w = converter().window
    actions = w.menuBar().actions()[0].menu().actions()
    assert actions.index(w.act_convert) == actions.index(w.act_step) + 1
    assert not w.act_convert.isVisible() and not w.act_convert.isEnabled()
    # switched on: the Extensions page's change reaches the window, and the item is there
    B.install_standin_program(tmp_path, monkeypatch)
    w.extensions_changed()
    assert w.act_convert.isVisible() and not w.act_convert.isEnabled()  # nothing shown yet
    monkeypatch.delenv(occt.ENV_PYTHON)
    w.extensions_changed()
    assert not w.act_convert.isVisible()
    occt.forget()


@needs_qt
def test_convert_writes_the_part_shown(converter, standin, out):
    c = converter()
    c.open("o02_boxA.SLDPRT")
    assert c.window.act_convert.isVisible() and c.window.act_convert.isEnabled()
    outcome = c.press()
    assert outcome["ok"] and outcome["file"] == c.chosen[0] and os.path.isfile(c.chosen[0])
    ((suggested, formats),) = c.asked
    assert suggested == str(FIXTURES / "o02_boxA_SSC.igs") and formats == ("iges", "brep")
    assert c.messages and "IGES through Open CASCADE: 1 solid(s), 6 face(s)" in c.messages[-1]
    assert sorted(os.listdir(out)) == ["out.igs"]
    # a name without an extension gets the file type's, and the type chosen decides
    c.chosen = (str(out / "box"), "brep")
    outcome = c.press()
    assert outcome["ok"] and outcome["file"] == str(out / "box.brep") and outcome["format"] == "brep"
    # a name with one of the formats' extensions decides over the file type chosen
    c.chosen = (str(out / "named.igs"), "brep")
    assert c.press()["format"] == "iges"


@needs_qt
def test_convert_is_off_for_drawings_and_meshes_saying_why(converter, standin):
    c = converter()
    c.open("o18_drw_boxA.SLDDRW")
    assert c.window.act_convert.isVisible() and not c.window.act_convert.isEnabled()
    assert c.window.act_convert.toolTip() == convertfile.DRAWING + "."
    c.open("o02_boxA.STL")  # IGES and BREP of the STEP SolidSeas writes of its triangles
    assert c.window.act_convert.isEnabled()
    c.open("o02_boxA.step")
    assert c.window.act_convert.isEnabled()


@needs_qt
def test_convert_keeps_to_the_opened_folder_when_the_setting_says_so(converter, standin):
    """Settings > General > Look for Referenced Files Only in the Opened Folder reaches
    Convert's request as it does Export STEP's (SolidSeas-0mpq)."""
    c = converter()
    requests: list[dict] = []

    def record(request, cancelled):
        requests.append(dict(request))
        return {"ok": False, "error": {"code": "recorded", "message": "recorded"}}

    c.window.convert.export = record
    c.open("o02_boxA.SLDPRT")
    c.press()
    c.window.change_settings(references_inside_only=True)
    c.press()
    assert [r.get("outside") for r in requests] == [None, False]


# --------------------------------------------------------------------- the list's Convert To menu
def test_the_lists_convert_to_menu_offers_each_format_a_document_can_be_written_as():
    """Convert To lists every format a part or an assembly can be written as, never its
    own, each by the export that writes it, and the ones a backend that is not here would
    write off, saying what they need. A SOLIDWORKS part of a file SolidSeas writes none of
    says to convert it to STEP first."""

    def listed(content, doc_type="part", windows=True):
        return [
            (i.format, i.how, i.reason) for i in convertfile.menu_items(content, doc_type, windows=windows)
        ]

    occt_needed = "needs the OCCT extension"
    step_first = "convert to STEP first"
    assert (
        listed(None)
        == listed("solidworks")
        == [
            ("step", "step", None),
            ("iges", "convert", occt_needed),
            ("brep", "convert", occt_needed),
            ("parasolid", "parasolid", None),
            ("stl", "print", None),
            ("3mf", "print", None),
        ]
    )
    assert [f for f, _, _ in listed(None, "assembly")] == ["step", "iges", "brep", "stl", "3mf"]
    assert listed("stl") == [
        ("step", "step", None),
        ("iges", "convert", occt_needed),
        ("brep", "convert", occt_needed),
        ("parasolid", "convert", None),
        ("sldprt", "convert", step_first),
        ("3mf", "print", None),
    ]
    assert listed("stl", windows=False) == listed("stl")
    off = {i.format: i for i in convertfile.menu_items("stl", "part", windows=True)}["sldprt"]
    assert off.unavailable.startswith("SolidSeas writes a SOLIDWORKS part of a STEP file's solid.")
    assert "CAD Bridge" in off.unavailable
    assert listed("step") == [  # SolidSeas writes the part of a STEP file's solid itself
        ("iges", "convert", occt_needed),
        ("brep", "convert", occt_needed),
        ("parasolid", "convert", None),
        ("sldprt", "convert", None),
        ("stl", "print", None),
        ("3mf", "print", None),
    ]
    assert listed("acis")[0] == ("step", "convert", None)  # SolidSeas writes its STEP itself
    assert ("parasolid", "convert", occt_needed) in listed("iges")  # through the OCCT backend's STEP
    assert "parasolid" not in [f for f, _, _ in listed("parasolid")]  # its own format
    assert listed(None, "drawing") == [] and listed("stl", None) == []
    item = convertfile.menu_items("step", "part", windows=True)[0]
    assert item.name == "IGES" and "Tools > Extensions" in item.unavailable


def test_the_convert_to_menu_runs_what_the_backends_here_can(tmp_path, monkeypatch):
    """With the OCCT backend here, IGES and BREP are on and tagged with its stage; with
    SolidSeas' own SOLIDWORKS here, SOLIDWORKS Part is, off Windows too."""
    import test_convert_solidworks as W
    from solidseas import convert
    from solidseas.convert import native, occt
    from solidseas.swapi import batch
    from solidseas_app.viewer import experimental

    occt.forget()
    B.install_standin_program(tmp_path, monkeypatch)
    template = tmp_path / "Part.prtdot"
    template.write_bytes(b"")
    monkeypatch.setattr(batch, "_registry_restore", lambda: None)
    found = {b.name: b for b in (native.BACKEND, occt.BACKEND, W.make(template=template))}
    monkeypatch.setattr(convert, "_backends", lambda: dict(found))
    try:
        items = {i.format: i for i in convertfile.menu_items("stl", "part", windows=False)}
        assert [f for f in items] == ["step", "iges", "brep", "parasolid", "sldprt", "3mf"]
        assert all(i.unavailable is None for i in items.values())
        assert (items["iges"].extension, items["brep"].extension) == ("occt", "occt")
        assert items["sldprt"].extension == "cad-bridge" and items["step"].extension is None
        assert items["parasolid"].extension is None  # SolidSeas' own
        assert experimental.extension_stage("occt") and experimental.extension_stage("cad-bridge")
    finally:
        occt.forget()


@needs_qt
def test_a_rows_convert_to_menu_writes_that_row_as_the_format_chosen(converter, tmp_path, out, monkeypatch):
    """Right-click a row, Convert To: each entry opens the dialog of the export that
    writes that format, for the row clicked, not the document the details show."""
    import shutil

    from PySide6.QtWidgets import QDialog

    from solidseas_app.viewer import window as window_module
    from solidseas_app.viewer.documents import NAME

    models = tmp_path / "models"
    models.mkdir()
    for name in ("o02_boxA.STL", "o02_boxA.SLDPRT", "o18_drw_boxA.SLDDRW"):
        shutil.copy(fixture_path(name), models / name)
    (models / "broken.SLDPRT").write_bytes(b"not a SOLIDWORKS part" * 40)
    c = converter()
    w = c.window
    c.open("o02_boxA.SLDPRT", folder=models)

    def submenu(name: str):
        index = w.proxy.mapFromSource(w.model.index(w.model.find(name), NAME))
        found = [a for a in w.list_menu(index).actions() if a.text() == "Convert To"]
        return found[0] if found else None

    def texts(action) -> list[str]:
        return [a.text() for a in action.menu().actions()]

    def choose(action, text: str) -> None:
        (entry,) = [a for a in action.menu().actions() if a.text() == text]
        assert entry.isEnabled(), text
        entry.trigger()

    stl = submenu("o02_boxA.STL")
    assert texts(stl) == [
        "STEP...",
        "IGES (needs the OCCT extension)",
        "BREP (needs the OCCT extension)",
        "Parasolid...",
        "SOLIDWORKS Part (convert to STEP first)",
        "",
        "3MF...",
    ]
    assert "o02_boxA.STL in another format" in stl.toolTip()
    iges = stl.menu().actions()[1]
    assert not iges.isEnabled() and "OCCT backend extension" in iges.toolTip()
    assert texts(submenu("o02_boxA.SLDPRT"))[3:] == ["Parasolid...", "", "STL...", "3MF..."]
    assert submenu("o18_drw_boxA.SLDDRW") is None  # a drawing has no Convert To
    broken = submenu("broken.SLDPRT")
    assert broken is not None and not broken.isEnabled() and "cannot be converted" in broken.toolTip()

    # STEP of the mesh row, though the details show the SOLIDWORKS part: Export STEP's dialog
    steps: list[dict] = []
    w.step.finished.connect(steps.append)
    w.step.ask_path = lambda suggested: str(out / "box.step")
    w.step.message = lambda icon, text: None
    choose(stl, "STEP...")
    _wait(c.app, lambda: steps)
    assert steps[0]["ok"] and steps[0]["file"] == str(out / "box.step")
    assert (out / "box.step").read_bytes().startswith(b"ISO-10303-21;")

    # 3MF of it: Export for 3D Printing's dialog, showing 3MF first
    requests: list[dict] = []
    shown: list[str] = []
    formats: list[str] = []

    def accept(dialog):
        formats.append(dialog.format.currentData())
        dialog.folder.setText(str(out))
        return QDialog.DialogCode.Accepted

    def record(request, cancelled):
        requests.append(dict(request))
        return {"ok": False, "error": {"code": "recorded", "message": "recorded"}}

    monkeypatch.setattr(window_module.ExportDialog, "exec", accept)
    monkeypatch.setattr(window_module, "show_message", lambda _p, _i, _t, text: shown.append(text))
    monkeypatch.setattr(printing, "export_in_process", record)
    choose(submenu("o02_boxA.STL"), "3MF...")
    _wait(c.app, lambda: requests and w._export_job is None)
    assert formats == ["3mf"] and requests[0]["fmt"] == "3mf"
    assert requests[0]["path"] == str(models / "o02_boxA.STL") and requests[0]["out_dir"] == str(out)

    # Parasolid of the part: Export Parasolid's dialog, writing the part's own bodies
    choose(submenu("o02_boxA.SLDPRT"), "Parasolid...")
    _wait(c.app, lambda: len(shown) == 2)
    assert shown[-1].startswith("Wrote ") and any(p.suffix.lower() == ".x_b" for p in out.iterdir())

    # Parasolid of the mesh row: Convert's dialog, offering Parasolid alone, beside the model
    c.chosen = (str(out / "mesh.x_t"), "parasolid")
    n = len(c.outcomes)
    choose(submenu("o02_boxA.STL"), "Parasolid...")
    _wait(c.app, lambda: len(c.outcomes) > n)
    assert c.asked[-1] == (str(models / "o02_boxA_SSC.x_t"), ("parasolid",))
    sent = requests[-1]  # the export's process is stood in for above
    assert (sent["job"], sent["format"], sent["target"]) == ("convert", "parasolid", str(out / "mesh.x_t"))
    assert sent["path"] == str(models / "o02_boxA.STL")


# --------------------------------------------------------------------- next to the model, as _SSC
def test_a_conversion_next_to_the_model_is_a_new_file_named_ssc(tmp_path):
    """By default a conversion goes next to its model, named with _SSC: the dialogs
    suggest the first free name there, a file there is never replaced, and a folder a 3D
    Print file could not go to is not suggested."""
    import shutil

    from solidseas.errors import OutputRefusedError
    from solidseas_app.viewer import wording

    models = tmp_path / "models"
    models.mkdir()
    shutil.copy(fixture_path("o02_boxA.SLDPRT"), models)
    part, folder = str(models / "o02_boxA.SLDPRT"), str(models)
    assert printing.suggested_path(part, folder, "o02_boxA", ".step", "Docs") == str(
        models / "o02_boxA_SSC.step"
    )
    assert printing.export_folder_default(part, folder, "Docs") == folder
    for _ in range(2):
        printing.export_to_folder(part, folder, "3mf", folder, overwrite=True)
    assert sorted(os.listdir(models)) == ["o02_boxA.SLDPRT", "o02_boxA_SSC (2).3mf", "o02_boxA_SSC.3mf"]
    (models / "o02_boxA_SSC.step").write_bytes(b"made before")
    assert printing.suggested_path(part, folder, "o02_boxA", ".step", "Docs") == str(
        models / "o02_boxA_SSC (2).step"
    )
    assert "never replaces a file where it reads" in wording.refusal_text(
        {"detail": {"rule": printing.BESIDE_EXISTS}}
    )
    try:
        (tmp_path / "linked").symlink_to(models, target_is_directory=True)
    except OSError:  # no right to make links here
        return
    linked = str(tmp_path / "linked" / "o02_boxA.SLDPRT")
    assert printing.suggested_path(linked, str(tmp_path / "linked"), "o02_boxA", ".step", "Docs") == (
        os.path.join("Docs", "o02_boxA_SSC.step")
    )
    with pytest.raises(OutputRefusedError) as refused:
        printing.export_to_folder(linked, str(tmp_path / "linked"), "stl", str(tmp_path / "linked"))
    assert refused.value.detail["rule"] == printing.BESIDE_FOLDER
    assert wording.refusal_text({"detail": refused.value.detail}).startswith(
        "SolidSeas does not write there:"
    )
