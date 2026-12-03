"""Help > Check for Updates, the daily check and the updater (``docs/UPDATES.md``).

* **Check for Updates...** in the Help menu asks GitHub for the latest release
  (:func:`solidseas_app.update.newer_release`) on a thread of its own and says what it
  found: a newer version, this one being the newest, or why it could not tell.
* **The daily check.** After the window opens (:meth:`UpdateController.start_automatic`),
  once a day at most, while Settings > General's "Check for updates once a day" is on (the
  default): the same question, on a worker thread, silent when it fails. The time of the
  last one is kept in the ``[Updates]`` section of ``Viewer.ini``.
* **When a newer version is out**, a button in the status bar says so; it opens the Update
  Available window: the version, the release's notes as plain text, Release Page and, for a
  copy the installer put there, Install.
* **Install** downloads the installer into a new folder of the account's own in the
  temporary folder, checks the release's signed ``SHA256SUMS.txt`` and the installer's
  SHA-256 (:func:`solidseas_app.update.download_installer`), with progress and Cancel. Then,
  once the person agrees, it closes SolidSeas' other windows (one that asks to save and is
  kept open stops it), starts the installer silently in the copy's own install mode and
  closes the viewer; the installer starts it again when it has finished. Anything that
  fails leaves the installed copy as it was and says why.
* A copy that runs on its own (``SolidSeasViewer.exe``) is offered its release page, and a
  source checkout is told a newer version exists.

The machine policy's ``DisableUpdates`` turns all of it off (:mod:`solidseas_app.online`
refuses every request too): the menu entry says why, and the daily check does not run.
"""

from __future__ import annotations

import datetime
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Qt, QThreadPool, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from solidseas import __version__, policy

from .. import online, update
from .wording import tip
from .workers import Job

SECTION = "updates"  # the [Updates] section of Viewer.ini
DAY_SECONDS = 24 * 3600
AUTO_DELAY_MS = 15_000  # the daily check waits until the window has settled
TITLE = "Check for Updates"
AVAILABLE = "Update Available"
POLICY_OFF = "Set by your administrator: SolidSeas does not check for updates on this PC."
ERROR_ELEVATION_REQUIRED = 740


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


def _stamp(when: datetime.datetime) -> str:
    return when.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_stamp(text: str | None) -> datetime.datetime | None:
    if not text:
        return None
    try:
        when = datetime.datetime.strptime(text.strip(), "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return when.replace(tzinfo=datetime.UTC)


def launch_installer(command: list[str]) -> None:
    """Start the installer ``command`` on its own, as 3D Print starts a slicer, so it
    outlives the viewer: no shell, no console, the viewer's packaging left out of its
    environment and DLL search order (:func:`.printing.launch_environment`). Where Windows
    says the installer needs an administrator, it is started through the shell, which
    asks the person."""
    from .printing import _DefaultDllDirectory, launch_environment

    frozen = bool(getattr(sys, "frozen", False))
    options: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "shell": False,
        "cwd": os.path.dirname(command[0]) or None,
        "env": launch_environment(bundle=getattr(sys, "_MEIPASS", None) if frozen else None),
    }
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    else:
        options["start_new_session"] = True
    with _DefaultDllDirectory(frozen):
        try:
            subprocess.Popen(command, **options)
        except OSError as exc:
            if getattr(exc, "winerror", None) != ERROR_ELEVATION_REQUIRED:
                raise
            os.startfile(command[0], "runas", subprocess.list2cmdline(command[1:]), options["cwd"])  # type: ignore[attr-defined]


class UpdateDialog(QDialog):
    """Update Available: the version, the release's notes as plain text, Release Page, and
    Install for a copy the installer put there."""

    def __init__(self, parent: QWidget | None, controller: UpdateController, release: update.Release) -> None:
        super().__init__(parent)
        self.setWindowTitle(AVAILABLE)
        self.resize(640, 480)
        self.controller = controller
        self.release = release
        heading = QLabel(f"SolidSeas Viewer {release.version} is available. You have {__version__}.")
        heading.setTextFormat(Qt.TextFormat.PlainText)
        bold = heading.font()
        bold.setBold(True)
        heading.setFont(bold)
        notes_label = QLabel("What's new:")
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setPlainText(release.notes or "The release has no notes.")
        self.how = QLabel(controller.how_text(release))
        self.how.setTextFormat(Qt.TextFormat.PlainText)
        self.how.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self.page_button = QPushButton("Release Page")
        self.page_button.setToolTip(tip("Open the release's page on GitHub in your browser"))
        self.page_button.clicked.connect(lambda: controller.open_page(release))
        buttons.addButton(self.page_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.install_button: QPushButton | None = None
        if controller.kind == update.INSTALLED:
            self.install_button = QPushButton("Install")
            self.install_button.setToolTip(
                tip("Download the installer, check its signature, close SolidSeas Viewer and install it")
            )
            self.install_button.setDefault(True)
            self.install_button.setEnabled(controller.allowed())
            self.install_button.clicked.connect(lambda: controller.install(release))
            buttons.addButton(self.install_button, QDialogButtonBox.ButtonRole.AcceptRole)
        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addWidget(notes_label)
        layout.addWidget(self.notes, 1)
        layout.addWidget(self.how)
        layout.addWidget(buttons)


class UpdateController(QObject):
    """Check for Updates, the daily check and Install for ``window`` (module notes). The
    window gives ``settings`` (``check_for_updates``), ``store`` (the ``[Updates]``
    section) and its status bar. ``endpoints``, ``key``, ``kind`` and the callables stand
    in for GitHub, the release key, how this copy runs and the dialogs in tests."""

    def __init__(
        self,
        window: Any,
        *,
        endpoints: update.Endpoints = update.GITHUB,
        key: str = update.RELEASE_KEY,
        kind: str | None = None,
        pol: Callable[[], policy.Policy] = policy.current,
        launch: Callable[[list[str]], None] | None = None,
        open_url: Callable[[str], Any] | None = None,
        ask: Callable[[str, str], bool] | None = None,
        inform: Callable[[str, str], Any] | None = None,
        warn: Callable[[str, str], Any] | None = None,
        quit_app: Callable[[], Any] | None = None,
        close_others: Callable[[], bool] | None = None,
        now: Callable[[], datetime.datetime] = _now,
    ) -> None:
        super().__init__(window)
        self.window = window
        self.endpoints = endpoints
        self.key = key
        self.kind = kind or update.how_installed()
        self.pol = pol
        self.launch = launch or launch_installer
        self.open_url = open_url or (lambda url: QDesktopServices.openUrl(QUrl(url)))
        self.ask = ask or self._ask
        self.inform = inform or (lambda title, text: QMessageBox.information(self.window, title, text))
        self.warn = warn or (lambda title, text: QMessageBox.warning(self.window, title, text))
        self.quit_app = quit_app or self.window.close
        self.close_others = close_others or self._close_other_windows
        self.now = now
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.release: update.Release | None = None  # the newer release found, if any
        self.dialog: UpdateDialog | None = None
        self.progress: QProgressDialog | None = None
        self._job: Job | None = None
        self._jobs: set[Job] = set()
        self.action = QAction("Check for &Updates...", window)
        self.action.setStatusTip("Ask GitHub whether a newer version of SolidSeas Viewer is out")
        self.action.triggered.connect(lambda _on=False: self.check_now())
        self.notice = QPushButton()
        self.notice.setFlat(True)
        self.notice.setCursor(Qt.CursorShape.PointingHandCursor)
        self.notice.clicked.connect(lambda: self.show_release())
        self.notice.hide()
        window.statusBar().addPermanentWidget(self.notice)

    # ----------------------------------------------------------------- state
    def _section(self) -> dict[str, str]:
        return self.window.store.load_section(SECTION)

    def _save(self, **values: str | None) -> None:
        section = self._section()
        for k, v in values.items():
            if v is None:
                section.pop(k, None)
            else:
                section[k] = v
        self.window.store.save_section(SECTION, section or None)

    def allowed(self) -> bool:
        return not self.pol().updates_disabled

    def due(self) -> bool:
        """Whether a day has passed since the last daily check (or there has been none, or
        its time is in the future, as after a clock was put back)."""
        last = _parse_stamp(self._section().get("last_check"))
        now = self.now()
        return last is None or last > now or (now - last).total_seconds() >= DAY_SECONDS

    def how_text(self, release: update.Release) -> str:
        if self.kind == update.INSTALLED:
            if not self.allowed():
                return POLICY_OFF
            return (
                f"Install downloads SolidSeas-Setup-{release.version}.exe from GitHub, checks it against "
                "the release's signed list, closes SolidSeas Viewer, installs the new version and starts it "
                "again. Your settings are kept."
            )
        if self.kind == update.PORTABLE:
            return (
                "This copy of SolidSeas Viewer runs on its own, without the installer, so it is not updated "
                "in place. Download the new SolidSeasViewer.exe, or the installer, from the release page."
            )
        return (
            "This copy of SolidSeas runs from a source checkout. Update the checkout to get the new version."
        )

    # ----------------------------------------------------------------- checking
    def _start(self, work, done) -> Job:
        job = Job(work)
        self._jobs.add(job)

        def finished(result: Any, job: Job = job) -> None:
            try:
                done(result)
            finally:
                QTimer.singleShot(0, lambda: self._jobs.discard(job))

        job.signals.finished.connect(finished)
        self.pool.start(job)
        return job

    def _check_work(self, _emit, cancelled) -> dict[str, Any]:
        try:
            return {
                "ok": True,
                "release": update.newer_release(endpoints=self.endpoints, cancelled=cancelled),
            }
        except (online.OnlineError, update.UpdateError) as exc:
            return {"ok": False, "message": str(exc)}

    def check_now(self) -> bool:
        """Help > Check for Updates...: ask now, and say what was found."""
        if not self.allowed():
            self.inform(TITLE, POLICY_OFF)
            return False
        self.action.setEnabled(False)
        self.window.statusBar().showMessage("Checking for updates...", 15000)
        self._start(self._check_work, lambda result: self._checked(result, manual=True))
        return True

    def start_automatic(self, delay_ms: int = AUTO_DELAY_MS) -> bool:
        """The daily check (module notes), ``delay_ms`` after the window opened; also says how
        an update started last time ended. Whether a check was set to run."""
        self._report_last_install()
        try:
            update.remove_old_downloads()
        except Exception:  # tidying the temporary folder never stops the viewer
            pass
        if (
            not getattr(self.window.settings, "check_for_updates", True)
            or not self.allowed()
            or not self.due()
        ):
            return False
        QTimer.singleShot(max(0, delay_ms), self._automatic)
        return True

    def _automatic(self) -> None:
        if not getattr(self.window.settings, "check_for_updates", True) or not self.allowed():
            return
        self._save(last_check=_stamp(self.now()))  # at most once a day, whether or not it worked
        self._start(self._check_work, lambda result: self._checked(result, manual=False))

    def _checked(self, result: dict[str, Any], *, manual: bool) -> None:
        self.action.setEnabled(True)
        if manual:
            self.window.statusBar().clearMessage()
        if not result.get("ok"):
            if manual:  # the daily check says nothing when it cannot reach GitHub
                self.warn(
                    TITLE, f"SolidSeas could not check for updates. {result.get('message', '')}".strip()
                )
            return
        release = result.get("release")
        if release is None:
            if manual:
                self.inform(TITLE, f"SolidSeas Viewer {__version__} is the newest version.")
            return
        self.found(release)
        if manual:
            self.show_release()

    def found(self, release: update.Release) -> None:
        """Say in the status bar that ``release`` is out."""
        self.release = release
        self.notice.setText(f"Update available: {release.version}")
        self.notice.setToolTip(
            tip(f"SolidSeas Viewer {release.version} is out. See what changed and install it.")
        )
        self.notice.show()

    def show_release(self) -> UpdateDialog | None:
        """The Update Available window for the release found (module notes)."""
        if self.release is None:
            return None
        if self.dialog is not None:
            self.dialog.close()
        self.dialog = UpdateDialog(self.window, self, self.release)
        self.dialog.show()
        self.dialog.raise_()
        return self.dialog

    def open_page(self, release: update.Release) -> None:
        self.open_url(self.endpoints.page(release.version))

    # ----------------------------------------------------------------- installing
    def _ask(self, title: str, text: str) -> bool:
        box = QMessageBox(QMessageBox.Icon.Question, title, text, parent=self.window)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        return box.exec() == QMessageBox.StandardButton.Yes

    def install(self, release: update.Release) -> bool:
        """Install ``release`` (module notes); a portable copy gets its release page, a source
        checkout a word. Whether a download started."""
        if self.kind == update.PORTABLE:
            self.open_page(release)
            return False
        if self.kind != update.INSTALLED:
            self.inform(AVAILABLE, self.how_text(release))
            return False
        if not self.allowed():
            self.inform(AVAILABLE, POLICY_OFF)
            return False
        if self._job is not None:
            return False
        try:
            folder = update.new_download_folder()
        except OSError as exc:
            self.warn(AVAILABLE, f"The update was not downloaded: no folder could be made for it ({exc}).")
            return False
        progress = QProgressDialog(
            f"Downloading SolidSeas Viewer {release.version}...", "Cancel", 0, 100, self.window
        )
        progress.setWindowTitle(AVAILABLE)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setValue(0)
        self.progress = progress

        def work(emit, cancelled) -> dict[str, Any]:
            try:
                path = update.download_installer(
                    release,
                    folder,
                    endpoints=self.endpoints,
                    key=self.key,
                    cancelled=cancelled,
                    progress=lambda done, total: emit((done, total)),
                )
                return {"ok": True, "path": path}
            except online.Cancelled:
                return {"ok": False, "cancelled": True}
            except (online.OnlineError, update.UpdateError, OSError) as exc:
                return {"ok": False, "message": str(exc)}

        job = Job(work)
        job.signals.progress.connect(self._progress)
        progress.canceled.connect(job.cancel)
        self._job = job
        self._jobs.add(job)
        job.signals.finished.connect(lambda result: self._downloaded(result, release, folder))
        self.pool.start(job)
        progress.show()
        return True

    def _progress(self, value: tuple[int, int | None]) -> None:
        done, total = value
        if self.progress is None:
            return
        if total:
            self.progress.setMaximum(100)
            self.progress.setValue(min(99, int(done * 100 / total)))
        else:
            self.progress.setMaximum(0)  # busy: the size is not known

    def _downloaded(self, result: dict[str, Any], release: update.Release, folder: str) -> None:
        job, self._job = self._job, None
        if job is not None:
            QTimer.singleShot(0, lambda: self._jobs.discard(job))
        if self.progress is not None:
            self.progress.close()
            self.progress.deleteLater()
            self.progress = None
        if not result.get("ok"):
            shutil.rmtree(folder, ignore_errors=True)
            if not result.get("cancelled"):
                self.warn(AVAILABLE, f"SolidSeas Viewer was not updated. {result.get('message', '')}".strip())
            return
        if not self.ask(
            AVAILABLE,
            f"The installer for SolidSeas Viewer {release.version} is downloaded and checked. "
            "SolidSeas Viewer now closes, installs it and starts again. Install now?",
        ):
            shutil.rmtree(folder, ignore_errors=True)
            return
        self.start_installer(result["path"], release, folder)

    def _close_other_windows(self) -> bool:
        """Close SolidSeas' other windows, as the person closing each would; False when one
        stays open (it asked to save and was kept)."""
        for widget in QApplication.topLevelWidgets():
            if widget is self.window or not widget.isVisible() or not widget.isWindow():
                continue
            if widget.windowType() not in (Qt.WindowType.Window, Qt.WindowType.Dialog):
                continue
            widget.close()
            if widget.isVisible():
                return False
        return True

    def start_installer(self, path: str, release: update.Release, folder: str) -> bool:
        """Start the checked installer at ``path`` and close the viewer (module notes)."""
        if self.dialog is not None:
            self.dialog.close()
        if not self.close_others():
            shutil.rmtree(folder, ignore_errors=True)
            self.warn(
                AVAILABLE,
                "SolidSeas Viewer was not updated: close its other windows first, then install again.",
            )
            return False
        here = os.path.dirname(os.path.abspath(sys.executable))
        log = os.path.join(folder, "setup.log")
        command = update.installer_command(path, here, log=log)
        try:
            self.launch(command)
        except OSError as exc:
            shutil.rmtree(folder, ignore_errors=True)
            self.warn(
                AVAILABLE, f"SolidSeas Viewer was not updated: the installer could not be started ({exc})."
            )
            return False
        self._save(installing=release.version, log=log)
        self.quit_app()
        return True

    def _report_last_install(self) -> None:
        """Say once, when the viewer starts, how the update started last time ended."""
        section = self._section()
        wanted = section.get("installing")
        if not wanted:
            return
        log = section.get("log", "")
        self._save(installing=None, log=None)
        if update.is_newer(wanted):  # this copy is still older than what was being installed
            where = f" Setup's log is {log}." if log else ""
            self.window.statusBar().showMessage(
                f"The update to SolidSeas Viewer {wanted} did not finish.{where}", 30000
            )
        else:
            self.window.statusBar().showMessage(f"SolidSeas Viewer was updated to {__version__}.", 15000)

    def stop(self) -> None:
        """Cancel a check or a download in progress; the window waits for :attr:`pool`."""
        for job in list(self._jobs):
            job.cancel()
        self.pool.clear()


__all__ = [
    "AVAILABLE",
    "POLICY_OFF",
    "SECTION",
    "TITLE",
    "UpdateController",
    "UpdateDialog",
    "launch_installer",
]
