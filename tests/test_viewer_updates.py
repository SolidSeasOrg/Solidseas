"""Help > Check for Updates, the daily check and the updater in the viewer
(``solidseas_app.viewer.updates``), with Qt offscreen, against the local stand-in for GitHub
(``release_server``). The installer is never started: the controller's launcher is a stand-in
that records the command."""

import datetime
import os
import subprocess
import tempfile
import time

import pytest

from release_server import FakeGitHub, loopback
from solidseas import __version__, policy
from test_viewer import app, needs_qt  # noqa: F401  (the Qt application, as a fixture)

pytestmark = [needs_qt, pytest.mark.usefixtures("app")]

NEWER = "99.0.0"
SETUP = f"SolidSeas-Setup-{NEWER}.exe"


def _wait(condition, timeout: float = 20.0) -> None:
    from PySide6.QtWidgets import QApplication

    end = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out waiting for the update check")
        QApplication.processEvents()
        time.sleep(0.005)


@pytest.fixture
def github():
    fake = FakeGitHub()
    with loopback():
        yield fake
    fake.close()


@pytest.fixture
def temp(tmp_path, monkeypatch):
    """The temporary folder the download folders are made in."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


_made: list = []  # the controllers a test made, stopped and waited for after it


@pytest.fixture(autouse=True)
def _stop_controllers():
    yield
    while _made:
        controller = _made.pop()
        controller.stop()
        assert controller.pool.waitForDone(10000)


@pytest.fixture
def window(tmp_path):
    from solidseas_app.viewer.settings import SettingsStore
    from solidseas_app.viewer.window import MainWindow

    w = MainWindow(SettingsStore(str(tmp_path / "Viewer.ini")))
    w.drawings.settings_path = str(tmp_path / "Drawing.json")
    yield w
    w.shutdown()
    w.close()
    w.deleteLater()


class Calls:
    """What the controller asked of the person and of Windows."""

    def __init__(self, answer: bool = True, close_others: bool = True) -> None:
        self.answer = answer
        self.closes = close_others
        self.launched: list[list[str]] = []
        self.opened: list[str] = []
        self.asked: list[str] = []
        self.informed: list[str] = []
        self.warned: list[str] = []
        self.quit = 0

    def launch(self, command):
        self.launched.append(command)

    def ask(self, title, text):
        self.asked.append(text)
        return self.answer

    def quit_app(self):
        self.quit += 1


def _controller(window, github, kind=None, calls=None, now=None, **kw):
    from solidseas_app import update
    from solidseas_app.viewer.updates import UpdateController

    calls = calls or Calls()
    controller = UpdateController(
        window,
        endpoints=github.endpoints,
        key=github.key,
        kind=kind or update.INSTALLED,
        launch=calls.launch,
        open_url=calls.opened.append,
        ask=calls.ask,
        inform=lambda title, text: calls.informed.append(text),
        warn=lambda title, text: calls.warned.append(text),
        quit_app=calls.quit_app,
        close_others=lambda: calls.closes,
        **({"now": now} if now else {}),
        **kw,
    )
    _made.append(controller)
    return controller, calls


def _publish(github, version=NEWER, **kw):
    github.publish(version, {f"SolidSeas-Setup-{version}.exe": b"MZ the new one"}, **kw)


def _idle(controller):
    return controller.action.isEnabled() and not controller._jobs


# --------------------------------------------------------------------------- the menu and the check
def test_help_has_check_for_updates_and_the_window_reaches_no_network_on_its_own(window):
    texts = [a.text() for a in window.help_menu.actions() if not a.isSeparator()]
    assert texts[0] == "Check for &Updates..." and texts[-1] == "&About SolidSeas Viewer"
    assert window.updates.notice.isHidden() and window.updates.release is None
    assert not window.updates._jobs  # nothing asked of GitHub until the app starts the daily check


def test_check_for_updates_shows_a_newer_version_with_its_notes(window, github):
    _publish(github, notes="Faster drawings.\n<b>not markup</b>")
    controller, calls = _controller(window, github)
    assert controller.check_now()
    _wait(lambda: controller.dialog is not None)
    assert not controller.notice.isHidden() and controller.notice.text() == f"Update available: {NEWER}"
    dialog = controller.dialog
    assert dialog.windowTitle() == "Update Available"
    assert dialog.notes.toPlainText() == "Faster drawings.\n<b>not markup</b>"
    assert dialog.install_button is not None and dialog.install_button.isEnabled()
    assert dialog.install_button.text() == "Install" and dialog.page_button.text() == "Release Page"
    dialog.page_button.click()
    assert calls.opened == [f"{github.base}/tag/v{NEWER}"]
    dialog.close()
    controller.notice.click()  # the status bar's notice opens it again
    assert controller.dialog is not dialog and controller.dialog.isVisible()
    controller.dialog.close()
    assert github.requests[0][1]["User-Agent"] == f"SolidSeas/{__version__}"


def test_check_for_updates_says_when_this_is_the_newest_or_it_could_not_tell(window, github):
    _publish(github, version=__version__)
    controller, calls = _controller(window, github)
    controller.check_now()
    _wait(lambda: calls.informed)
    assert calls.informed == [f"SolidSeas Viewer {__version__} is the newest version."]
    assert controller.notice.isHidden() and controller.dialog is None
    github.statuses["/api/latest"] = 503
    controller.check_now()
    _wait(lambda: calls.warned)
    assert calls.warned[0].startswith("SolidSeas could not check for updates.") and "503" in calls.warned[0]
    assert controller.action.isEnabled()


def test_the_machine_policy_turns_the_check_and_the_setting_off(window, github, temp, policy_reader):
    from solidseas_app.viewer.preferences import PreferencesDialog
    from solidseas_app.viewer.updates import POLICY_OFF

    _publish(github)
    release = _release(github)
    github.requests.clear()
    policy_reader(policy.Policy(updates_disabled=True, locked=True))
    controller, calls = _controller(window, github)
    assert not controller.check_now() and calls.informed == [POLICY_OFF]
    assert not controller.start_automatic(0)
    controller.found(release)  # found before the policy came
    dialog = controller.show_release()
    assert not dialog.install_button.isEnabled() and dialog.how.text() == POLICY_OFF
    assert not controller.install(release) and calls.informed == [POLICY_OFF, POLICY_OFF]
    dialog.close()
    assert github.requests == [] and list(temp.iterdir()) == []
    dialog = PreferencesDialog(window, window.settings, None)
    assert not dialog.check_updates.isEnabled() and "administrator" in dialog.check_updates.toolTip()
    assert dialog.values().check_for_updates, "the person's own choice is kept for when it is lifted"
    dialog.deleteLater()


def _release(github):
    from solidseas_app import update

    return update.latest_release(endpoints=github.endpoints)  # the fixture allows loopback


def test_the_setting_turns_the_daily_check_off(window, github, temp):
    from solidseas_app.viewer.preferences import PreferencesDialog

    _publish(github)
    window.settings = window.settings.but(check_for_updates=False)
    controller, _calls = _controller(window, github)
    assert not controller.start_automatic(0)
    assert github.requests == []
    dialog = PreferencesDialog(window, window.settings, None)
    assert dialog.check_updates.isEnabled() and not dialog.check_updates.isChecked()
    dialog.check_updates.setChecked(True)
    assert dialog.values().check_for_updates
    dialog.deleteLater()


def test_the_daily_check_runs_once_a_day_and_says_nothing_when_it_fails(window, github, temp):
    from solidseas_app.viewer import updates

    _publish(github)
    clock = [datetime.datetime(2026, 12, 3, 9, 0, tzinfo=datetime.UTC)]
    controller, calls = _controller(window, github, now=lambda: clock[0])
    assert window.settings.check_for_updates  # on until the person turns it off
    assert controller.start_automatic(0)
    _wait(lambda: controller.release is not None)
    assert controller.dialog is None, "the daily check only says so in the status bar"
    assert not controller.notice.isHidden()
    assert window.store.load_section(updates.SECTION) == {"last_check": "2026-12-03T09:00:00Z"}
    clock[0] += datetime.timedelta(hours=23)
    assert not controller.start_automatic(0)
    clock[0] += datetime.timedelta(hours=2)
    github.statuses["/api/latest"] = 500
    asked = len(github.requests)
    assert controller.start_automatic(0)
    _wait(lambda: len(github.requests) > asked and _idle(controller))
    assert calls.warned == [] and calls.informed == []
    clock[0] -= datetime.timedelta(days=30)  # a clock put back: checked again
    asked = len(github.requests)
    assert controller.start_automatic(0)
    _wait(lambda: len(github.requests) > asked and _idle(controller))


# --------------------------------------------------------------------------- installing
def test_install_downloads_checks_and_hands_over_to_the_installer(window, github, temp):
    from solidseas_app.viewer import updates

    _publish(github)
    controller, calls = _controller(window, github)
    controller.check_now()
    _wait(lambda: controller.dialog is not None)
    controller.dialog.install_button.click()
    _wait(lambda: calls.launched)
    (command,) = calls.launched
    folder = os.path.dirname(command[0])
    assert os.path.basename(command[0]) == SETUP and os.path.basename(folder).startswith("SolidSeas-update-")
    assert os.path.dirname(folder) == str(temp)
    with open(command[0], "rb") as f:
        assert f.read() == b"MZ the new one"
    assert command[1:5] == ["/SILENT", "/NORESTART", "/CLOSEAPPLICATIONS", "/RestartViewer=1"]
    assert command[-1] == f"/LOG={os.path.join(folder, 'setup.log')}"
    assert calls.asked and "closes, installs it and starts again" in calls.asked[0]
    assert calls.quit == 1 and calls.warned == []
    assert window.store.load_section(updates.SECTION)["installing"] == NEWER


@pytest.mark.parametrize("tamper", ["signature", "installer", "unsigned"])
def test_a_release_that_fails_its_checks_is_not_installed(window, github, temp, tamper):
    _publish(github, signed=tamper != "unsigned")
    if tamper == "signature":
        path = github.path(NEWER, "SHA256SUMS.txt.minisig")
        github.files[path] = github.sign(b"another list", NEWER)
    elif tamper == "installer":
        github.files[github.path(NEWER, SETUP)] = b"MZ something else"
    controller, calls = _controller(window, github)
    assert controller.install(_release(github))
    _wait(lambda: calls.warned)
    assert calls.warned[0].startswith("SolidSeas Viewer was not updated.")
    expected = {"signature": "does not match", "installer": "not the file", "unsigned": "not signed"}[tamper]
    assert expected in calls.warned[0]
    assert calls.launched == [] and calls.quit == 0 and calls.asked == []
    assert list(temp.iterdir()) == [], "the download's folder is removed"


def test_cancel_or_no_stops_the_update_and_leaves_nothing(window, github, temp, monkeypatch):
    from PySide6.QtWidgets import QPushButton

    from solidseas_app import online, update

    _publish(github)
    release = _release(github)
    started = []

    def slow(release, folder, *, cancelled, **kw):
        started.append(folder)
        while not cancelled():
            time.sleep(0.01)
        raise online.Cancelled("Cancelled.")

    with monkeypatch.context() as patched:
        patched.setattr(update, "download_installer", slow)
        controller, calls = _controller(window, github)
        assert controller.install(release)
        _wait(lambda: started)
        controller.progress.findChild(QPushButton).click()  # the progress window's Cancel
        _wait(lambda: controller._job is None)
    assert calls.warned == [] and calls.launched == [] and list(temp.iterdir()) == []
    declined = Calls(answer=False)
    controller, calls = _controller(window, github, calls=declined)
    controller.install(release)
    _wait(lambda: declined.asked)
    assert declined.launched == [] and declined.quit == 0 and list(temp.iterdir()) == []


def test_a_window_kept_open_stops_the_update(window, github, temp):
    _publish(github)
    controller, calls = _controller(window, github, calls=Calls(close_others=False))
    controller.install(_release(github))
    _wait(lambda: calls.warned)
    assert "close its other windows first" in calls.warned[0]
    assert calls.launched == [] and calls.quit == 0 and list(temp.iterdir()) == []


def test_other_windows_are_closed_as_a_person_would_and_one_may_refuse(window, github):
    from PySide6.QtWidgets import QDialog

    from solidseas_app.viewer.updates import UpdateController

    controller = UpdateController(window, endpoints=github.endpoints)
    _made.append(controller)
    other = QDialog()
    other.show()
    assert controller._close_other_windows() and not other.isVisible()

    class Keeps(QDialog):
        def closeEvent(self, event):  # noqa: N802 (Qt's name)
            event.ignore()  # "Cancel" in a save prompt

    kept = Keeps()
    kept.show()
    assert not controller._close_other_windows() and kept.isVisible()
    kept.hide()
    for w in (other, kept):
        w.deleteLater()


def test_a_copy_without_the_installer_is_shown_the_release_page_or_told(window, github):
    from solidseas_app import update

    _publish(github)
    release = _release(github)
    controller, calls = _controller(window, github, kind=update.PORTABLE)
    controller.found(release)
    dialog = controller.show_release()
    assert dialog.install_button is None and "runs on its own" in dialog.how.text()
    assert not controller.install(release) and calls.opened == [f"{github.base}/tag/v{NEWER}"]
    dialog.close()
    controller, calls = _controller(window, github, kind=update.SOURCE)
    controller.found(release)
    dialog = controller.show_release()
    assert dialog.install_button is None and "source checkout" in dialog.how.text()
    assert not controller.install(release) and "source checkout" in calls.informed[0]
    dialog.close()
    assert calls.launched == []


def test_the_next_start_says_how_the_update_ended(window, github, temp):
    from solidseas_app.viewer import updates

    window.store.save_section(updates.SECTION, {"installing": NEWER, "log": "C:\\Temp\\setup.log"})
    controller, _calls = _controller(window, github)
    window.settings = window.settings.but(check_for_updates=False)
    controller.start_automatic(0)
    message = window.statusBar().currentMessage()
    assert f"The update to SolidSeas Viewer {NEWER} did not finish" in message and "setup.log" in message
    assert window.store.load_section(updates.SECTION) == {}
    window.store.save_section(updates.SECTION, {"installing": "0.0.1"})
    controller.start_automatic(0)
    assert window.statusBar().currentMessage() == f"SolidSeas Viewer was updated to {__version__}."


def test_the_installer_starts_on_its_own_with_no_shell(monkeypatch):
    from solidseas_app.viewer import updates

    started = []

    class Popen:
        def __init__(self, command, **options):
            started.append((command, options))

    monkeypatch.setattr(subprocess, "Popen", Popen)
    updates.launch_installer(["/folder/setup.exe", "/SILENT"])
    ((command, options),) = started
    assert command == ["/folder/setup.exe", "/SILENT"] and options["shell"] is False
    assert options["stdin"] == subprocess.DEVNULL and options["close_fds"] and options["cwd"] == "/folder"
    assert not any(k.startswith("_MEI") for k in options["env"])

    class Elevate:
        def __init__(self, command, **options):
            error = OSError("The requested operation requires elevation")
            error.winerror = 740
            raise error

    shell = []
    monkeypatch.setattr(subprocess, "Popen", Elevate)
    monkeypatch.setattr(os, "startfile", lambda *a: shell.append(a), raising=False)
    updates.launch_installer(["/folder/setup.exe", "/SILENT", "/LOG=a b.log"])
    assert shell == [("/folder/setup.exe", "runas", '/SILENT "/LOG=a b.log"', "/folder")]
