"""The viewer's side of File Explorer's right-click menu: its command-line options
(``solidseas_app.viewer.app``), and the requests run one after another through the
viewer's own commands (``solidseas_app.viewer.contextactions``). The commands that would
write a file or start a program are stood in for, so each test sees which code path the
request took; Copy BOM runs as it is, onto the clipboard."""

import os
import shutil
import time

import pytest

from support import FIXTURES

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError:
    pytest.skip("PySide6 is not installed: the window is not tested", allow_module_level=True)

from solidseas_app.viewer import app as viewer_app
from solidseas_app.viewer import handoff as h
from solidseas_app.viewer.printaction import PrintTarget

PART, ASSEMBLY, DRAWING = "o02_boxA.SLDPRT", "o08_asm_2x_boxA.SLDASM", "o18_drw_boxA.SLDDRW"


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


class Menu:
    """A window with the right-click menu's queue, its messages and the commands it starts
    recorded rather than shown or run."""

    def __init__(self, app, folder) -> None:
        from solidseas_app.viewer.contextactions import ContextActions
        from solidseas_app.viewer.window import MainWindow

        self.app, self.folder = app, folder
        self.window = w = MainWindow(None)
        w.show()
        self.actions = ContextActions(w)
        self.messages: list[str] = []
        self.actions.message = lambda icon, text: self.messages.append(text)
        self.called: list[tuple] = []
        w.printer.print_resolved = lambda resolve: self.called.append(("print", resolve()))
        w.export_step = lambda: self.called.append(("export-step", w.print_target()))
        w._export_for_printing = lambda target, fmt=None: self.called.append(("export-stl", target, fmt))
        w.drawings.draw_resolved = lambda resolve, mode=None: self.called.append(("drawing", resolve(), mode))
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


def test_each_request_runs_its_command_s_own_code_on_the_file(menu):
    menu.run("print", PART)
    kind, target = menu.called[-1]
    assert kind == "print" and isinstance(target, PrintTarget)
    assert os.path.normcase(target.source.path) == os.path.normcase(menu.path(PART))
    menu.run("export-step", PART)
    assert menu.called[-1][0] == "export-step" and menu.called[-1][1].name == PART
    menu.run("export-stl", ASSEMBLY)
    kind, target, fmt = menu.called[-1]
    assert kind == "export-stl" and target.doc_type == "assembly" and fmt == "stl"
    menu.run("drawing", PART)
    kind, target, mode = menu.called[-1]
    assert kind == "drawing" and target.name == PART and mode == "express"
    assert menu.messages == []
    assert menu.listings == 1  # one folder, listed once for all four
    assert [a for a, _p in menu.actions.ran] == ["print", "export-step", "export-stl", "drawing"]


def test_copy_bom_puts_the_assembly_s_bom_on_the_clipboard_as_a_table(menu, app):
    app.clipboard().setText("")
    menu.run("copy-bom", ASSEMBLY)
    text = app.clipboard().text()
    lines = text.splitlines()
    assert lines[0].split("\t")[:4] == ["ITEM NO.", "PART NUMBER", "DESCRIPTION", "QTY."]
    assert len(lines) >= 2 and all(len(line.split("\t")) == len(lines[0].split("\t")) for line in lines)
    assert menu.window.act_copy_bom.isEnabled()
    assert menu.messages == []


def test_open_selects_each_file_of_one_folder_without_listing_it_again(menu):
    menu.run("open", PART)
    _wait(menu.app, lambda: menu.actions._shown(menu.path(PART)))
    menu.run("open", ASSEMBLY)
    _wait(menu.app, lambda: menu.actions._shown(menu.path(ASSEMBLY)))
    assert menu.listings == 1 and menu.called == [] and menu.messages == []
    assert not menu.window.act_copy_bom.isEnabled() or menu.window.details.bom_shown() is not None


def test_a_request_the_file_s_type_does_not_take_is_refused_in_a_plain_message(menu, tmp_path):
    menu.run("print", DRAWING)
    assert "3D Print is not offered for SLDDRW files" in menu.messages[-1]
    menu.run("copy-bom", PART)
    assert "Copy BOM is not offered for SLDPRT files" in menu.messages[-1]
    menu.run("open", "gone.sldprt")
    assert "there is no file there now" in menu.messages[-1]
    assert menu.called == [] and menu.listings == 0  # refused before anything was opened


def test_drawings_switched_off_say_so_instead_of_drawing(menu):
    w = menu.window
    w.apply_settings(w.settings.but(drawings=False), save=False)
    menu.run("drawing", PART)
    assert "Drawings are switched off" in menu.messages[-1] and menu.called == []


def test_a_second_3d_print_waits_for_the_first_rather_than_cancelling_it(menu):
    w = menu.window
    w.printer.busy = True  # a print whose export runs
    menu.ask("print", PART)
    _wait(menu.app, lambda: "waits for the 3D Print" in w.statusBar().currentMessage())
    t = time.monotonic()
    while time.monotonic() - t < 0.6:
        menu.app.processEvents()
    assert menu.called == []
    w.printer.busy = False
    _wait(menu.app, lambda: menu.called)
    assert menu.called[0][0] == "print"


def test_a_request_handed_over_by_another_launch_runs_in_this_window(menu):
    name = f"SolidSeasTest-{os.getpid()}-{time.monotonic_ns()}"
    viewer = h.claim(None, name=name)
    assert viewer.kind == h.SERVE
    menu.actions.serve(viewer.server)
    try:
        assert h.claim(h.Request("print", menu.path(PART)), name=name).kind == h.HANDED
        _wait(menu.app, lambda: menu.called)
        assert menu.called[0][0] == "print" and menu.called[0][1].name == PART
    finally:
        menu.actions.close()
        try:
            os.remove(h.lock_path(name))
        except FileNotFoundError:
            pass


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
    assert menu.actions._shown(menu.path(PART))


def test_make_drawing_from_file_explorer_starts_as_express_whatever_the_setting(menu):
    from solidseas_app.viewer.drawingaction import DrawingController

    controller = DrawingController(menu.window)
    started = []
    controller.start_express = lambda target: started.append(target) or {"ok": True}
    controller.choose_mode = lambda name: pytest.fail("the chooser was shown")
    menu.window.open_path(menu.path(PART))
    _wait(menu.app, lambda: menu.actions._shown(menu.path(PART)) and not menu.window.busy)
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
        assert viewer_app.main(["--print", path]) == 0
        assert viewer.server.take() == [h.Request("print", os.path.abspath(path))]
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
            if actions is not None and actions.ran and actions._shown(path) and not w.busy:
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
            if actions.ran and actions._shown(path) and not w.busy:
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
