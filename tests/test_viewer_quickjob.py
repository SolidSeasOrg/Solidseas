"""File Explorer's right-click entries but Open, each run with no viewer window
(``solidseas_app.viewer.quickjob``).

Every job runs end to end on a copy of the fixtures, through the code of the viewer's own
command: the slicer's launch, the Save As dialog, the export folder's dialog and the drawing
editor are stood in for, and so are the message boxes and confirmations, which are recorded.
A session-wide guard here fails a test whose job makes the main window, lists a folder or
uses the hand-off. The processes that check what a launch loads, and how it ends, run the
viewer's own ``main``."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from support import FIXTURES

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError:
    pytest.skip("PySide6 is not installed: the window is not tested", allow_module_level=True)

from solidseas_app.viewer import app as viewer_app
from solidseas_app.viewer import printing, quickjob, reading
from solidseas_app.viewer.contextmenu import Request
from solidseas_app.viewer.settings import Settings, SettingsStore

PART, ASSEMBLY, DRAWING = "o02_boxA.SLDPRT", "o08_asm_2x_boxA.SLDASM", "o18_drw_boxA.SLDDRW"
TODAY = "2026-10-03"


def _real_handoff():
    from solidseas_app.viewer import handoff

    return handoff.claim, handoff.listen


REAL_HANDOFF = _real_handoff()  # before the guard below replaces them


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    viewer_app.use_system_fonts()
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture
def models(tmp_path) -> Path:
    """A copy of the fixtures, for the files the jobs write next to their models."""
    folder = tmp_path / "models"
    shutil.copytree(FIXTURES, folder)
    return folder


@pytest.fixture(autouse=True)
def no_window_listing_or_handoff(monkeypatch):
    """A job makes no main window, lists no folder and never hands anything over."""
    from solidseas_app.viewer import handoff, window, workers

    used: list[str] = []

    def refuse(what):
        def refused(*_a, **_k):
            used.append(what)
            raise AssertionError(f"a right-click job used {what}")

        return refused

    monkeypatch.setattr(window.MainWindow, "__init__", refuse("the main window"))
    monkeypatch.setattr(workers, "listing_work", refuse("a folder listing"))
    monkeypatch.setattr(workers, "scan", refuse("a folder listing"))
    monkeypatch.setattr(handoff, "claim", refuse("the hand-off"))
    monkeypatch.setattr(handoff, "listen", refuse("the hand-off"))
    yield used
    assert used == []


@pytest.fixture
def slicer(tmp_path, monkeypatch) -> list:
    """Bambu Studio installed, its launch recorded: the programs started."""
    exe = tmp_path / "Bambu Studio" / "bambu-studio.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    exe.chmod(0o755)
    program = printing.Program("bambu", "Bambu Studio", str(exe), ("3mf", "stl", "step"))
    monkeypatch.setattr(printing, "detect", lambda *a, **k: [program])
    monkeypatch.setattr(printing, "today", lambda: TODAY)
    started: list = []
    monkeypatch.setattr(printing, "launch", lambda program, path: started.append((program, path)))
    return started


def _store(tmp_path, **changes) -> SettingsStore:
    store = SettingsStore(str(tmp_path / "Viewer.ini"))
    if changes:
        assert store.save(Settings().but(**changes))
    return store


def _wait(app, condition, timeout: float = 120.0) -> None:
    end = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out waiting for the job")
        app.processEvents()
        time.sleep(0.005)


def _job(action: str, path, store, **stand_ins) -> quickjob.QuickJob:
    """A job whose message boxes and confirmation are recorded (``messages``, ``notices``)
    rather than shown, and whose exit code lands in ``codes``."""
    job = quickjob.QuickJob(Request(action, os.path.abspath(str(path))), store)
    job.messages, job.notices, job.codes = [], [], []
    job.message = lambda icon, text: job.messages.append(text)

    def notice(text, long=False):
        job.notices.append((text, long))
        job.end(quickjob.EXIT_DONE)

    job.notice = notice
    for name, value in stand_ins.items():
        setattr(job, name, value)
    job.finished.connect(job.codes.append)
    return job


def _run(app, *jobs: quickjob.QuickJob, timeout: float = 120.0) -> None:
    for job in jobs:
        job.start()
    _wait(app, lambda: all(job.codes for job in jobs), timeout)
    for job in jobs:
        job.close()


# -- Copy BOM ---------------------------------------------------------------------------------
def test_copy_bom_puts_the_bom_tab_s_table_on_the_clipboard_and_says_how_many_rows(app, models, tmp_path):
    from solidseas import bom as bom_lib
    from solidseas import model, open_document

    app.clipboard().setText("")
    job = _job("copy-bom", models / ASSEMBLY, _store(tmp_path))
    _run(app, job)
    assert job.codes == [quickjob.EXIT_DONE] and job.messages == []
    with open_document(str(models / ASSEMBLY), within=str(models)) as doc:
        boms = bom_lib.build_boms(doc, None, roots=reading.roots_for(str(models)))
    expected = bom_lib.tsv_text(model.bom_data(boms[reading.BOM_TYPE_SHOWN]))
    assert app.clipboard().text() == expected  # what Edit > Copy BOM copies from the BOM tab
    assert expected.splitlines()[0].split("\t")[:4] == ["ITEM NO.", "PART NUMBER", "DESCRIPTION", "QTY."]
    rows = len(expected.splitlines()) - 1
    [(text, _long)] = job.notices
    assert text.startswith(f"BOM of {ASSEMBLY} copied: {rows} row")
    assert job.title() == f"Copy BOM - {ASSEMBLY}"


def test_copy_bom_of_a_file_that_does_not_open_says_so_and_leaves_the_clipboard(app, tmp_path):
    bad = tmp_path / "broken.SLDASM"
    bad.write_bytes(b"not a SOLIDWORKS document" * 40)
    app.clipboard().setText("before")
    job = _job("copy-bom", bad, _store(tmp_path))
    _run(app, job)
    assert job.codes == [quickjob.EXIT_NOT_DONE] and job.notices == []
    assert job.messages[0].startswith("broken.SLDASM has no BOM to copy.\n\n")
    assert app.clipboard().text() == "before"


def test_the_progress_window_shows_only_once_a_job_has_run_past_its_delay(app, models, tmp_path, monkeypatch):
    real = reading.read_bom_pooled

    def slow(*a, **k):
        time.sleep(0.6)
        return real(*a, **k)

    monkeypatch.setattr(reading, "read_bom_pooled", slow)
    shown: list[str] = []
    monkeypatch.setattr(quickjob.Progress, "show", lambda self: shown.append(self.windowTitle()))
    monkeypatch.setattr(quickjob, "DELAY_MS", 60_000)
    _run(app, _job("copy-bom", models / ASSEMBLY, _store(tmp_path)))
    assert shown == []  # done well before its delay: no progress window
    monkeypatch.setattr(quickjob, "DELAY_MS", 100)
    job = _job("copy-bom", models / ASSEMBLY, _store(tmp_path))
    _run(app, job)
    assert shown == [f"Copying the BOM - {ASSEMBLY}"] and job.codes == [quickjob.EXIT_DONE]


def test_cancel_in_the_progress_window_stops_the_job_and_copies_nothing(app, models, tmp_path, monkeypatch):
    real = reading.read_bom_pooled

    def slow(*a, **k):
        time.sleep(1.0)
        return real(*a, **k)

    monkeypatch.setattr(reading, "read_bom_pooled", slow)
    monkeypatch.setattr(quickjob, "DELAY_MS", 0)
    app.clipboard().setText("before")
    job = _job("copy-bom", models / ASSEMBLY, _store(tmp_path))
    job.start()
    _wait(app, lambda: job.progress is not None and job.progress.isVisible())
    job.progress.cancel_button.click()
    assert job.progress.label.text() == "Cancelling..."
    _wait(app, lambda: job.codes)
    job.close()
    assert job.codes == [quickjob.EXIT_NOT_DONE] and job.messages == [] and job.notices == []
    assert app.clipboard().text() == "before"


# -- refusals ---------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "action, name, words",
    [
        ("print", DRAWING, "3D Print is not offered for SLDDRW files"),
        ("copy-bom", PART, "Copy BOM is not offered for SLDPRT files"),
        ("export-step", "gone.SLDPRT", "there is no file there now"),
        ("drawing", DRAWING, "Make Drawing is not offered for SLDDRW files"),
    ],
)
def test_the_menu_s_checks_come_first_and_refuse_in_its_words(app, models, tmp_path, action, name, words):
    job = _job(action, models / name, _store(tmp_path))
    _run(app, job)
    assert job.codes == [quickjob.EXIT_NOT_DONE] and len(job.messages) == 1 and words in job.messages[0]
    assert job.controller is None  # refused before any command was made


def test_a_relative_path_is_refused_as_the_menu_never_gives_one(app, tmp_path):
    job = quickjob.QuickJob(Request("print", "bracket.SLDPRT"), _store(tmp_path))
    said = []
    job.message = lambda icon, text: said.append(text)
    codes = []
    job.finished.connect(codes.append)
    job.start()
    _wait(app, lambda: codes)
    assert codes == [quickjob.EXIT_NOT_DONE] and "full path" in said[0]


# -- 3D Print ---------------------------------------------------------------------------------
def test_3d_print_writes_next_to_the_model_and_opens_the_slicer(app, models, tmp_path, slicer):
    store = _store(tmp_path)
    job = _job("print", models / PART, store)
    _run(app, job)
    assert job.codes == [quickjob.EXIT_DONE] and job.messages == []
    [(program, path)] = slicer
    assert program.endswith("bambu-studio.exe") and path == str(models / f"o02_boxA {TODAY}.3mf")
    assert os.path.isfile(path)
    [(text, long)] = job.notices
    assert text.startswith(f"Saved {path} and opened it in Bambu Studio")
    # what the button itself writes: Bambu Studio, found, is now the program, which is said
    assert printing.load_choice(store).program == "bambu"
    assert "Bambu Studio is now the 3D Print program" in text and long
    again = _job("print", models / PART, store)
    _run(app, again)
    [(text, long)] = again.notices
    assert text == f"Saved {models / f'o02_boxA {TODAY} (2).3mf'} and opened it in Bambu Studio." and not long


def test_two_3d_prints_at_once_take_a_name_each(app, models, tmp_path, slicer):
    first = _job("print", models / PART, _store(tmp_path))
    second = _job("print", models / PART, _store(tmp_path))
    _run(app, first, second)
    assert first.codes == second.codes == [quickjob.EXIT_DONE]
    written = sorted(p for _exe, p in slicer)
    assert written == [str(models / f"o02_boxA {TODAY} (2).3mf"), str(models / f"o02_boxA {TODAY}.3mf")]
    assert all(os.path.isfile(p) for p in written)


def test_3d_print_with_next_to_the_model_off_says_why_it_is_in_the_temporary_folder(
    app, models, tmp_path, slicer, monkeypatch
):
    import tempfile

    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setenv("TMPDIR", str(temp))
    monkeypatch.setenv("TEMP", str(temp))
    monkeypatch.setenv("TMP", str(temp))
    monkeypatch.setattr(tempfile, "tempdir", None)
    job = _job("print", models / PART, _store(tmp_path, print_next_to_model=False))
    _run(app, job)
    assert job.codes == [quickjob.EXIT_DONE]
    [(_exe, path)] = slicer
    assert os.path.commonpath([path, str(temp)]) == str(temp)
    [(text, long)] = job.notices
    assert "in the temporary folder, not next to the model" in text and printing.SETTING_OFF in text
    assert long  # kept as long as the status line keeps it in the viewer


def test_3d_print_cancelled_at_the_program_question_does_nothing(app, models, tmp_path, monkeypatch):
    monkeypatch.setattr(printing, "detect", lambda *a, **k: [])  # no slicer found: the button asks
    asked = []
    from solidseas_app.viewer import printaction

    monkeypatch.setattr(
        printaction, "choose_program", lambda parent, detected, pick, title=None: asked.append(title)
    )
    job = _job("print", models / PART, _store(tmp_path))
    _run(app, job)
    assert asked == [f"Choose a 3D print program - {PART}"]
    assert job.codes == [quickjob.EXIT_NOT_DONE] and job.messages == [] and job.notices == []


# -- Export STEP ------------------------------------------------------------------------------
def test_export_step_suggests_the_viewer_s_name_and_writes_the_file(app, models, tmp_path):
    asked = []

    def ask(suggested):
        asked.append(suggested)
        return suggested

    job = _job("export-step", models / PART, _store(tmp_path), ask_step_path=ask)
    _run(app, job)
    assert asked == [str(models / "o02_boxA_SSC.step")]  # next to the model, marked as a conversion
    assert job.codes == [quickjob.EXIT_DONE] and job.messages == []
    assert (models / "o02_boxA_SSC.step").read_bytes().startswith(b"ISO-10303-21;")
    [(text, _long)] = job.notices
    assert text.startswith(f"Wrote {models / 'o02_boxA_SSC.step'}")


def test_export_step_cancelled_in_its_save_dialog_writes_nothing(app, models, tmp_path):
    job = _job("export-step", models / PART, _store(tmp_path), ask_step_path=lambda suggested: "")
    _run(app, job)
    assert job.codes == [quickjob.EXIT_NOT_DONE] and job.messages == [] and job.notices == []
    assert not (models / "o02_boxA_SSC.step").exists()


def test_export_step_of_a_file_the_export_does_not_write_says_why(app, tmp_path):
    odd = tmp_path / "shape.stl"  # a STEP file under an STL name: what it holds decides
    odd.write_bytes(b"ISO-10303-21;\nHEADER;\nENDSEC;\n")
    job = _job("export-step", odd, _store(tmp_path), ask_step_path=lambda s: pytest.fail("asked"))
    _run(app, job)
    assert job.codes == [quickjob.EXIT_NOT_DONE]
    assert job.messages[0].startswith("shape.stl cannot be exported as STEP: ")


# -- Export STL -------------------------------------------------------------------------------
def test_export_stl_asks_for_the_folder_with_stl_chosen_and_writes_there(app, models, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    asked = []

    def ask(first):
        asked.append(first)
        return str(out), "stl", False

    job = _job("export-stl", models / ASSEMBLY, _store(tmp_path), ask_export_folder=ask)
    _run(app, job)
    assert asked == [str(models)]  # the model's folder, as the viewer's export offers
    assert job.codes == [quickjob.EXIT_DONE] and job.messages == []
    [written] = list(out.iterdir())
    assert written.suffix == ".stl"
    [(text, _long)] = job.notices
    assert text.startswith(f"Wrote {written}")


def test_export_stl_s_dialog_is_the_viewer_s_with_stl_chosen(app, models, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog, QLabel

    from solidseas_app.viewer import window

    seen = {}

    def exec_(dialog):
        seen["title"], seen["format"] = dialog.windowTitle(), dialog.format.currentData()
        seen["folder"], seen["parent"] = dialog.folder.text(), dialog.parent()
        seen["note"] = " ".join(w.text() for w in dialog.findChildren(QLabel) if w.wordWrap())
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(window.ExportDialog, "exec", exec_)
    job = _job("export-stl", models / ASSEMBLY, _store(tmp_path))  # with the job's own dialog
    _run(app, job)
    assert seen == {
        "title": f"Export STL - {ASSEMBLY}",
        "format": "stl",
        "folder": str(models),
        "parent": None,
        # the model's folder is allowed here, as a new _SSC file: the words say so
        "note": window.PRINT_EXPORT_NOTE,
    }
    assert job.codes == [quickjob.EXIT_NOT_DONE] and job.messages == []


def test_export_step_s_save_dialog_opens_over_an_owner_centred_on_the_screen(
    app, models, tmp_path, monkeypatch
):
    """Windows puts a file dialog with no owner in the screen's top-left corner and opens
    one with its top-left at its owner's: the owner is a Save As's size, centred, shown,
    titled for the taskbar, and gone once the dialog closes."""
    from solidseas_app.viewer import stepaction

    seen = {}

    def save_path(parent, title, suggested):
        area = parent.screen().availableGeometry()
        seen["shown"], seen["title"] = parent.isVisible(), parent.windowTitle()
        seen["centred"] = parent.geometry().center() == area.center()
        width, height = quickjob.FILE_DIALOG_SIZE  # narrowed to a smaller screen
        seen["fits"] = (parent.width(), parent.height()) == (
            min(width, area.width()),
            min(height, area.height()),
        )
        seen["owner"] = parent
        return ""

    monkeypatch.setattr(stepaction, "save_path", save_path)
    job = _job("export-step", models / PART, _store(tmp_path))  # with the job's own dialog
    _run(app, job)
    owner = seen.pop("owner")
    assert seen == {
        "shown": True,
        "title": f"Export STEP - {PART}",
        "centred": True,
        "fits": True,
    }
    assert not owner.isVisible()


# -- Make Drawing -----------------------------------------------------------------------------
def _editor_class():
    from PySide6.QtWidgets import QWidget

    class Editor(QWidget):
        """The drawing editor, stood in for: a window that records what it opens."""

        opened: list = []

        def __init__(self, worker, path, *, settings=None, settings_path=None, parent=None) -> None:
            super().__init__(parent)
            self.path, self.given_parent = path, parent
            Editor.opened.append(self)

    return Editor


@pytest.fixture
def drawing_setup(monkeypatch):
    """Drawing Settings past their first use, and the editor stood in for."""
    from solidseas.drawing import settings as drawing_settings
    from solidseas_app.viewer import drawingaction

    settings = drawing_settings.DrawingSettings()
    for group, key, value in (
        ("company", "name", "Example Engineering Co."),
        ("people", "people", [{"name": "Alex Drafter", "initials": "AD"}]),
        ("standard", "unit_for_unstated", "mm"),
    ):
        settings = drawing_settings.with_value(settings, group, key, value)
    drawing_settings.save_settings(settings)
    editor = _editor_class()
    monkeypatch.setattr(drawingaction, "_editor_class", lambda: editor)
    monkeypatch.setattr(
        quickjob.QuickJob, "_drawing_settings", staticmethod(lambda *_a, **_k: pytest.fail("first use asked"))
    )
    return editor


def test_make_drawing_writes_the_express_drawing_opens_the_editor_and_ends_when_it_closes(
    app, models, tmp_path, drawing_setup
):
    job = _job("drawing", models / PART, _store(tmp_path))
    job.start()
    _wait(app, lambda: drawing_setup.opened or job.codes)
    assert job.messages == [] and job.codes == []  # the job lasts while the editor is open
    [editor] = drawing_setup.opened
    assert editor.given_parent is None  # a window of its own
    assert editor.path == str(models / "O02_BOXA.ssdrw")  # named for its part number, as in the viewer
    assert os.path.isfile(editor.path)
    editor.close()
    _wait(app, lambda: job.codes)
    job.close()
    assert job.codes == [quickjob.EXIT_DONE] and job.notices == []


def test_make_drawing_takes_the_next_name_when_another_drawing_takes_it_meanwhile(
    app, models, tmp_path, drawing_setup, monkeypatch
):
    """Two Make Drawing launches at once, of parts of one name: the second to write finds
    the name it chose taken and chooses again."""
    from solidseas.drawing import document

    real = document.save
    calls = []

    def save(drawing, path, **kw):
        if not calls:
            Path(path).write_bytes(b"another drawing")  # written by the other launch meanwhile
        calls.append(os.path.basename(path))
        return real(drawing, path, **kw)

    monkeypatch.setattr(document, "save", save)
    job = _job("drawing", models / PART, _store(tmp_path))
    job.start()
    _wait(app, lambda: drawing_setup.opened or job.codes)
    [editor] = drawing_setup.opened
    assert calls == ["O02_BOXA.ssdrw", "O02_BOXA (2).ssdrw"]
    assert editor.path == str(models / "O02_BOXA (2).ssdrw")
    assert (models / "O02_BOXA.ssdrw").read_bytes() == b"another drawing"  # never replaced
    editor.close()
    _wait(app, lambda: job.codes)
    job.close()


def test_make_drawing_with_drawings_switched_off_says_so(app, models, tmp_path, drawing_setup):
    job = _job("drawing", models / PART, _store(tmp_path, drawings=False))
    _run(app, job)
    assert job.codes == [quickjob.EXIT_NOT_DONE] and drawing_setup.opened == []
    assert job.messages == [quickjob.DRAWINGS_OFF.format(name=PART)]


def test_make_drawing_shows_making_a_drawing_once_past_its_delay(
    app, models, tmp_path, drawing_setup, monkeypatch
):
    from solidseas_app.viewer import drawingmode

    real = drawingmode.make_express

    def slow(*a, **k):
        time.sleep(0.6)
        return real(*a, **k)

    monkeypatch.setattr(drawingmode, "make_express", slow)
    monkeypatch.setattr(quickjob, "DELAY_MS", 100)
    titles = []
    real_progress = quickjob.QuickJob._drawing_progress

    def progress(self, name):
        window = real_progress(self, name)
        titles.append((window.windowTitle(), window.parent()))
        return window

    monkeypatch.setattr(quickjob.QuickJob, "_drawing_progress", progress)
    job = _job("drawing", models / PART, _store(tmp_path))
    job.start()
    _wait(app, lambda: drawing_setup.opened or job.codes)
    assert titles == [(f"Making a Drawing - {PART}", None)]
    drawing_setup.opened[0].close()
    _wait(app, lambda: job.codes)
    job.close()


# -- the launch -------------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def no_daily_check(monkeypatch):
    """Nothing here opens the viewer, but should a job do so its daily update check must not
    reach for the network."""
    from solidseas_app.viewer import updates

    monkeypatch.setattr(updates.UpdateController, "start_automatic", lambda self, *a, **k: False)
    monkeypatch.setattr(viewer_app, "_add_packages_beside", lambda *a, **k: None)


def test_a_launch_runs_its_job_and_returns_its_exit_code(app, models, monkeypatch):
    said = []
    monkeypatch.setattr(quickjob.QuickJob, "message", lambda self, icon, text: said.append(text))
    monkeypatch.setattr(quickjob.QuickJob, "notice", lambda self, text, long=False: self.end(0))
    assert viewer_app.main(["--copy-bom", str(models / ASSEMBLY)]) == quickjob.EXIT_DONE
    assert viewer_app.main(["--copy-bom", str(models / PART)]) == quickjob.EXIT_NOT_DONE
    assert "Copy BOM is not offered for SLDPRT files" in said[-1]
    from PySide6.QtWidgets import QApplication

    assert QApplication.instance() is app  # a test's application is left as it was


def test_a_launch_never_hands_its_job_to_a_viewer_that_is_running(app, models, monkeypatch):
    from solidseas_app.viewer import handoff as h

    name = f"SolidSeasTest-{os.getpid()}-{time.monotonic_ns()}"
    # The real hand-off: a viewer's server runs, and a job that handed over would reach it.
    monkeypatch.setattr(h, "claim", REAL_HANDOFF[0])
    monkeypatch.setattr(h, "listen", REAL_HANDOFF[1])
    monkeypatch.setattr(h, "server_name", lambda lite=None: name)
    monkeypatch.setattr(quickjob.QuickJob, "notice", lambda self, text, long=False: self.end(0))
    viewer = h.claim(None, name=name)
    assert viewer.kind == h.SERVE
    try:
        assert viewer_app.main(["--copy-bom", str(models / ASSEMBLY)]) == quickjob.EXIT_DONE
        app.processEvents()
        assert viewer.server.take() == []
    finally:
        viewer.server.close()
        try:
            os.remove(h.lock_path(name))
        except FileNotFoundError:
            pass


DRIVER = r"""
import atexit, sys
from solidseas_app.viewer import app as viewer_app, quickjob
quickjob.NOTICE_MS = 100
quickjob.QuickJob.message = lambda self, icon, text: print("MESSAGE", text.splitlines()[0], flush=True)
watched = ("PySide6.QtNetwork", "solidseas_app.viewer.handoff", "solidseas_app.viewer.window")
atexit.register(lambda: print("AT EXIT", [m for m in watched if m in sys.modules], flush=True))
code = viewer_app.main(sys.argv[1:])
from PySide6.QtWidgets import QApplication
print("TORN DOWN", QApplication.instance() is None, flush=True)
sys.exit(code)
"""


@pytest.mark.parametrize("edition", ["full", "lite"])
def test_a_launch_loads_no_handoff_qtnetwork_or_window_and_ends_through_qt_s_teardown(models, edition):
    """Copy BOM in a process of its own, as File Explorer starts it: the job ends, Qt tears
    the application down before main returns (on Windows, where the clipboard's data goes
    to the system), the interpreter ends normally, and neither the hand-off, QtNetwork
    nor the viewer's window was ever imported."""
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", SOLIDSEAS_EDITION=edition)
    out = subprocess.run(
        [sys.executable, "-c", DRIVER, "--copy-bom", str(models / ASSEMBLY)],
        capture_output=True,
        text=True,
        env=env,
        timeout=180,
    )
    lines = out.stdout.splitlines()
    assert out.returncode == 0, out.stderr
    assert lines[-2:] == ["TORN DOWN True", "AT EXIT []"], out.stdout + out.stderr


def test_a_refused_launch_exits_with_its_code_without_the_handoff_or_qtnetwork(models):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", SOLIDSEAS_EDITION="lite")
    out = subprocess.run(
        [sys.executable, "-c", DRIVER, "--print", str(models / DRAWING)],
        capture_output=True,
        text=True,
        env=env,
        timeout=180,
    )
    assert out.returncode == quickjob.EXIT_NOT_DONE, out.stderr
    lines = out.stdout.splitlines()
    assert lines[0].startswith(f"MESSAGE SolidSeas cannot 3D print {DRAWING}")
    assert lines[-2:] == ["TORN DOWN True", "AT EXIT []"]


@pytest.mark.skipif(
    sys.platform != "win32" or not os.environ.get("SOLIDSEAS_TEST_CLIPBOARD"),
    reason="Windows' own clipboard, in a desktop session: set SOLIDSEAS_TEST_CLIPBOARD=1 (it replaces "
    "what the clipboard holds)",
)
def test_the_copied_bom_stays_on_the_clipboard_after_the_process_has_ended(models):  # pragma: no cover
    import ctypes
    from ctypes import wintypes

    env = dict(os.environ, QT_QPA_PLATFORM="windows")
    out = subprocess.run(
        [sys.executable, "-c", DRIVER, "--copy-bom", str(models / ASSEMBLY)],
        capture_output=True,
        text=True,
        env=env,
        timeout=180,
    )
    assert out.returncode == 0, out.stderr
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes, kernel32.GlobalLock.restype = [wintypes.HGLOBAL], wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    assert user32.OpenClipboard(None)
    try:
        handle = user32.GetClipboardData(13)  # CF_UNICODETEXT
        assert handle, "the clipboard is empty once the process has ended"
        text = ctypes.wstring_at(kernel32.GlobalLock(handle))
        kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()
    assert text.startswith("ITEM NO.\tPART NUMBER\tDESCRIPTION\tQTY.")
