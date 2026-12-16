"""The viewer's side of File Explorer's right-click menu: its command-line options
(``solidseas_app.viewer.app``), and Open's requests run one after another in the window
(``solidseas_app.viewer.contextactions``). The other entries run without the window
(``tests/test_viewer_quickjob.py``); one handed over by a launch of an earlier version runs
here as the same job, its messages and confirmation recorded rather than shown."""

import os
import shutil
import subprocess
import sys
import time

import pytest

from support import FIXTURES

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError:
    pytest.skip("PySide6 is not installed: the window is not tested", allow_module_level=True)

from solidseas_app.viewer import app as viewer_app
from solidseas_app.viewer import handoff as h
from solidseas_app.viewer import quickjob

PART, ASSEMBLY, DRAWING = "o02_boxA.SLDPRT", "o08_asm_2x_boxA.SLDASM", "o18_drw_boxA.SLDDRW"
SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    viewer_app.use_system_fonts()
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _wait(app, condition, timeout: float = 60.0) -> None:
    end = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out waiting for the viewer")
        app.processEvents()
        time.sleep(0.005)


def _shown(window, path: str) -> bool:
    """Whether the details panel shows the file at ``path`` itself, as a row of the list."""
    source = window._source
    if window._entry is None or source is None or window._apart is not None or source.nested:
        return False
    return os.path.normcase(os.path.abspath(source.path)) == os.path.normcase(os.path.abspath(path))


class Menu:
    """A window with the right-click menu's queue, its messages recorded rather than shown,
    and its folder listings counted."""

    def __init__(self, app, folder) -> None:
        from solidseas_app.viewer.contextactions import ContextActions
        from solidseas_app.viewer.window import MainWindow

        self.app, self.folder = app, folder
        self.window = w = MainWindow(None)
        w.show()
        self.actions = ContextActions(w)
        self.messages: list[str] = []
        self.actions.message = lambda icon, text: self.messages.append(text)
        self.listings = 0
        original = w.open_folder

        def counted(folder, select=None):
            self.listings += 1
            original(folder, select)

        w.open_folder = counted

    def path(self, name: str) -> str:
        return os.path.join(str(self.folder), name)

    def ask(self, action: str, name: str) -> None:
        self.actions.add(h.Request(action, self.path(name)), forward=False)

    def run(self, action: str, name: str) -> None:
        n = len(self.actions.ran)
        before = len(self.messages)
        self.ask(action, name)
        _wait(self.app, lambda: len(self.actions.ran) > n or len(self.messages) > before)
        _wait(self.app, lambda: not self.window.busy)

    def close(self) -> None:
        self.actions.close()
        assert self.window.shutdown()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()


@pytest.fixture
def menu(app, tmp_path):
    for name in os.listdir(FIXTURES):
        if os.path.isfile(os.path.join(FIXTURES, name)):
            shutil.copy(os.path.join(FIXTURES, name), tmp_path / name)
    m = Menu(app, tmp_path)
    yield m
    m.close()


# -- the command line ------------------------------------------------------------------------


def test_each_right_click_option_takes_one_file_and_goes_alone():
    p = viewer_app.build_parser()
    for option, action in (
        ("--open", "open"),
        ("--print", "print"),
        ("--export-to-step", "export-step"),
        ("--export-to-stl", "export-stl"),
        ("--make-drawing", "drawing"),
        ("--copy-bom", "copy-bom"),
    ):
        assert p.parse_args([option, "C:\\Parts\\bracket.sldprt"]).request == (
            action,
            "C:\\Parts\\bracket.sldprt",
        )
    assert p.parse_args([]).request is None and p.parse_args(["folder"]).request is None
    # the self-test's own --export-step is still a switch
    assert p.parse_args(["--self-test", "f", "--report", "r", "--export-step"]).export_step is True
    for wrong in (
        ["--print", "a.sldprt", "--open", "b.sldprt"],
        ["--print", "a.sldprt", "folder"],
        ["--print"],
        ["--print", " "],
        ["--self-test", str(FIXTURES), "--report", "r.json", "--open", "a.sldprt"],
        ["--self-test-formats", "--report", "r.json", "--copy-bom", "a.sldasm"],
        ["--print", "a.sldprt", "--force"],
    ):
        assert viewer_app.main(wrong) == viewer_app.EXIT_USAGE, wrong


# -- the requests ----------------------------------------------------------------------------


def test_open_selects_each_file_of_one_folder_without_listing_it_again(menu):
    menu.run("open", PART)
    _wait(menu.app, lambda: _shown(menu.window, menu.path(PART)))
    menu.run("open", ASSEMBLY)
    _wait(menu.app, lambda: _shown(menu.window, menu.path(ASSEMBLY)))
    assert menu.listings == 1 and menu.messages == []
    assert menu.actions.ran == [("open", menu.path(PART)), ("open", menu.path(ASSEMBLY))]


def test_a_request_the_file_s_type_does_not_take_is_refused_in_a_plain_message(menu, tmp_path):
    menu.run("print", DRAWING)
    assert "3D Print is not offered for SLDDRW files" in menu.messages[-1]
    menu.run("copy-bom", PART)
    assert "Copy BOM is not offered for SLDPRT files" in menu.messages[-1]
    menu.run("open", "gone.sldprt")
    assert "there is no file there now" in menu.messages[-1]
    assert menu.listings == 0 and menu.actions.ran == []  # refused before anything was opened


def test_open_waits_while_a_dialog_is_open(menu, monkeypatch):
    from solidseas_app.viewer import contextactions

    dialog = [object()]
    monkeypatch.setattr(contextactions.QApplication, "activeModalWidget", lambda: dialog[0])
    menu.ask("open", PART)
    _wait(menu.app, lambda: "waits for the open dialog" in menu.window.statusBar().currentMessage())
    t = time.monotonic()
    while time.monotonic() - t < 0.6:
        menu.app.processEvents()
    assert menu.actions.ran == [] and menu.listings == 0
    dialog[0] = None
    _wait(menu.app, lambda: menu.actions.ran)
    assert menu.actions.ran == [("open", menu.path(PART))]


SEND = """
import sys
from PySide6.QtCore import QCoreApplication
from solidseas_app.viewer import handoff
app = QCoreApplication([])
name, action, path = sys.argv[1:]
print(handoff.claim(handoff.Request(action, path), name=name).kind)
"""


def test_another_entry_handed_over_by_an_earlier_version_runs_as_its_job_without_the_window(
    menu, app, monkeypatch
):
    """A launch of an earlier version hands Copy BOM over: it runs as the job a launch of
    this version runs, and the window lists nothing and shows nothing of it."""
    notices = []
    monkeypatch.setattr(quickjob.QuickJob, "message", lambda self, icon, text: menu.messages.append(text))

    def notice(self, text, long=False):
        notices.append(text)
        self.end(quickjob.EXIT_DONE)

    monkeypatch.setattr(quickjob.QuickJob, "notice", notice)
    app.clipboard().setText("")
    name = f"SolidSeasTest-{os.getpid()}-{time.monotonic_ns()}"
    viewer = h.claim(None, name=name)
    assert viewer.kind == h.SERVE
    menu.actions.serve(viewer.server)
    try:
        sender = subprocess.Popen(  # the earlier version's launch: a process of its own
            [sys.executable, "-c", SEND, name, "copy-bom", menu.path(ASSEMBLY)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": SRC},
        )
        _wait(menu.app, lambda: sender.poll() is not None)
        out, err = sender.communicate()
        assert out.strip() == h.HANDED, err
        _wait(menu.app, lambda: notices)
        _wait(menu.app, lambda: not menu.actions.jobs)
    finally:
        menu.actions.close()
        try:
            os.remove(h.lock_path(name))
        except FileNotFoundError:
            pass
    assert notices[0].startswith(f"BOM of {ASSEMBLY} copied: ")
    assert app.clipboard().text().startswith("ITEM NO.\tPART NUMBER\tDESCRIPTION\tQTY.")
    assert menu.actions.ran == [("copy-bom", menu.path(ASSEMBLY))]
    assert menu.listings == 0 and menu.window._entry is None and menu.messages == []


def test_a_file_opened_from_file_explorer_is_selected_as_soon_as_its_row_is_listed(menu, monkeypatch):
    """The file is selected when the listing has its row, not when the whole folder is
    listed: in a folder of thousands of files that is minutes later, and the right-click
    menu's commands wait for the selection."""
    w = menu.window
    at_finish = []
    finish = w._finish_listing

    def record(result):
        at_finish.append((w._pending_select, w._entry is not None))
        return finish(result)

    monkeypatch.setattr(w, "_finish_listing", record)
    w.show_file(menu.path(PART))
    _wait(menu.app, lambda: at_finish and not w.busy)
    assert at_finish[0] == (None, True)  # already selected and shown when the listing ended
    assert w._entry.get("path") == os.path.basename(menu.path(PART))  # relative to the folder


def test_make_drawing_from_file_explorer_starts_as_express_whatever_the_setting(menu):
    from solidseas_app.viewer.drawingaction import DrawingController

    controller = DrawingController(menu.window)
    started = []
    controller.start_express = lambda target: started.append(target) or {"ok": True}
    controller.choose_mode = lambda name: pytest.fail("the chooser was shown")
    menu.window.open_path(menu.path(PART))
    _wait(menu.app, lambda: _shown(menu.window, menu.path(PART)) and not menu.window.busy)
    target = menu.window.print_target()
    assert controller.start(target, mode="express") == {"ok": True} and started == [target]


# -- the launch ------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def no_daily_check(monkeypatch):
    """A launch through main() opens the whole viewer, whose daily update check would ask
    GitHub after a delay: these tests stay off the network."""
    from solidseas_app.viewer import updates

    monkeypatch.setattr(updates.UpdateController, "start_automatic", lambda self, *a, **k: False)
    monkeypatch.setattr(viewer_app, "_add_packages_beside", lambda *a, **k: None)


@pytest.fixture
def own_server_name(monkeypatch):
    name = f"SolidSeasTest-{os.getpid()}-{time.monotonic_ns()}"
    monkeypatch.setattr(h, "server_name", lambda lite=None: name)
    yield name
    for path in (h.lock_path(name),):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


def test_a_launch_with_a_viewer_running_hands_its_request_over_and_opens_no_window(app, own_server_name):
    from PySide6.QtWidgets import QApplication

    viewer = h.claim(None, name=own_server_name)
    assert viewer.kind == h.SERVE
    windows = set(QApplication.topLevelWidgets())
    try:
        path = os.path.join(str(FIXTURES), PART)
        assert viewer_app.main(["--open", path]) == 0
        assert viewer.server.take() == [h.Request("open", os.path.abspath(path))]
        assert not [w for w in QApplication.topLevelWidgets() if w not in windows and w.isVisible()]
    finally:
        viewer.server.close()


def test_a_launch_with_no_viewer_running_becomes_the_viewer_and_runs_its_own_request(app, own_server_name):
    """The launch opens its window, serves later launches, and opens its own file through
    the same queue; closing the window ends it."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    path = os.path.join(str(FIXTURES), PART)
    seen = {}

    def check() -> None:
        for w in QApplication.topLevelWidgets():
            actions = getattr(w, "context_actions", None)
            if actions is not None and actions.ran and _shown(w, path) and not w.busy:
                seen["ran"] = list(actions.ran)
                seen["serving"] = actions.server is not None and not actions.server.closed
                seen["other"] = h.exchange(own_server_name, None)  # a later launch finds it
                w.close()
                return
        QTimer.singleShot(50, check)

    QTimer.singleShot(50, check)
    assert viewer_app.main(["--open", path]) == 0
    assert seen == {"ran": [("open", os.path.abspath(path))], "serving": True, "other": h.DELIVERED}
    assert h.exchange(own_server_name, None) == h.NOBODY  # it stopped serving as it closed


def test_lite_runs_its_request_in_its_own_window_without_the_handoff(app, monkeypatch):
    """Lite carries no QtNetwork, so it never hands over or serves: the launch opens its own
    window and runs its request there (its menu is offered for one file at a time)."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from solidseas import edition

    def refuse(*_a, **_k):
        raise AssertionError("Lite used the handoff")

    monkeypatch.setattr(edition, "LITE", True)
    monkeypatch.setattr(h, "claim", refuse)
    monkeypatch.setattr(h, "listen", refuse)
    path = os.path.join(str(FIXTURES), PART)
    seen = {}
    earlier = set(QApplication.topLevelWidgets())  # windows other tests left, closed

    def check() -> None:
        for w in QApplication.topLevelWidgets():
            actions = getattr(w, "context_actions", None)
            if w in earlier or actions is None:
                continue
            if actions.ran and _shown(w, path) and not w.busy:
                seen["ran"] = list(actions.ran)
                seen["serving"] = actions.server is not None
                w.close()
                return
        QTimer.singleShot(50, check)

    QTimer.singleShot(50, check)
    assert viewer_app.main(["--open", path]) == 0
    assert seen == {"ran": [("open", os.path.abspath(path))], "serving": False}


def test_the_self_test_never_hands_over_or_serves(app, tmp_path, monkeypatch):
    def refuse(*_a, **_k):
        raise AssertionError("the self-test used the handoff")

    monkeypatch.setattr(h, "claim", refuse)
    monkeypatch.setattr(h, "listen", refuse)
    report = tmp_path / "out" / "selftest.json"
    code = viewer_app.main(["--self-test", str(FIXTURES), "--report", str(report), "--select", PART])
    assert code == 0 and report.is_file()
