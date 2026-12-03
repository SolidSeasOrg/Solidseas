"""Tools > Extensions: the Extensions page (``docs/EXTENSIONS.md`` section 4).

One row per first-party extension (:data:`solidseas_app.extensions.CATALOG`): its name
and what it does, its status (built in, added with its version, or not added), an On
switch, Details (what it adds, needs and reaches, and its notices) and, for an added
package, Remove. Get extensions... opens the releases page in the person's browser
(Windows opens the address; the viewer reaches no network for it). Add from file...
takes a package the person downloaded, checks it (:func:`~solidseas_app.extensions.check_package`)
before anything is unpacked, adds it and asks whether to switch it on.

A packaged extension that is not added has Install, and one added at another version than
this SolidSeas has Update: it downloads the package from this version's own release on
GitHub (:func:`solidseas_app.extensions.download.fetch_package`, which checks it against
the core's accepted hashes and the release's signed list) on a worker thread, with
progress and Cancel, then adds it as Add from file does. A copy of SolidSeas that accepts
no package (a source checkout or a pip installation) says so instead, and the machine
policy's ``DisableUpdates`` turns Install and Update off; Add from file still works.

Switches are saved at once to ``Extensions.json``. The viewer's own menus follow at
once; a chat's SolidSeas server reads the file when the chat starts it, which the page
says. A switch an administrator set (``DisableExtensions``, ``AllowedExtensions``) is
off and says so.

Every extension is experimental or still in development: each row's name carries its tag
(:func:`.experimental.extension_stage`), and the page starts with what that means.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from solidseas import __version__, policy

from .. import extensions as X
from .. import online, update
from ..extensions import download
from . import experimental
from .wording import tip
from .workers import Job

CHAT_NOTE = "A chat that uses SolidSeas sees a change the next time it starts SolidSeas."
NO_DOWNLOADS = (
    "This copy of SolidSeas runs from a source checkout or a pip installation, which accept no "
    "extension packages, so none is offered for download."
)
SETTING_LABELS = {
    "photos": ("Photos folder", "Where you put photos of your tools (Pictures\\Gridfinity when empty)"),
    "bins": ("Bins folder", "Where bins are saved (Documents\\Gridfinity bins when empty)"),
    "tracefinity_url": ("Tracefinity address", "Tracefinity on this PC (http://127.0.0.1:3077 when empty)"),
    "ssh": ("Tracefinity server", "user@server, when Tracefinity runs on a server of yours"),
    "ssh_key": ("SSH key file", "The key for that server (the one tracefinity-server.ps1 made when empty)"),
}


class SettingsDialog(QDialog):
    """An extension's settings (:data:`solidseas_app.extensions.SETTINGS`): one field each,
    empty for the default; a setting its environment variable sets is shown and off."""

    def __init__(self, parent: QWidget | None, extension_id: str, state: X.ExtensionState) -> None:
        super().__init__(parent)
        m = X.CATALOG[extension_id]
        self.setWindowTitle(f"{m.name} Settings")
        self.extension_id = extension_id
        self.fields: dict[str, QLineEdit] = {}
        form = QFormLayout()
        saved = state.settings.get(extension_id, {})
        for key, env in X.SETTINGS[extension_id].items():
            label, hint = SETTING_LABELS.get(key, (key, ""))
            edit = QLineEdit(saved.get(key, ""))
            edit.setPlaceholderText(hint)
            if os.environ.get(env, "").strip():
                edit.setText(os.environ[env])
                edit.setEnabled(False)
                edit.setToolTip(tip(f"Set by {env}, which comes first"))
            self.fields[key] = edit
            form.addRow(label + ":", edit)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def applied_to(self, state: X.ExtensionState) -> X.ExtensionState:
        for key, edit in self.fields.items():
            if edit.isEnabled():
                state = X.with_setting(state, self.extension_id, key, edit.text())
        return state


def details_text(m: X.Manifest) -> str:
    lines = [m.description, ""]
    if m.adds:
        lines.append("Adds: " + "; ".join(m.adds) + ".")
    for need in m.needs:
        lines.append(f"Needs {need['what']}. {need['missing']}")
    reach = {
        "none": "no network",
        "loopback": "only programs on this PC",
        "ssh": "this PC, and a server of yours over SSH",
    }
    lines.append(f"Reaches: {reach[m.network]}.")
    if m.folders:
        lines.append("Uses the folders " + ", ".join(m.folders) + ".")
    for notice in m.notices:
        lines += ["", notice]
    return "\n".join(lines)


class ExtensionsDialog(QDialog):
    """The Extensions page (module notes). ``root`` and ``state_file`` are where packages
    and the switches live (the person's own by default); ``accepted`` the packages this
    core takes (:data:`~solidseas_app.extensions.ACCEPTED`); ``ask_file`` and ``ask`` stand
    in for the file and question dialogs in tests, and ``endpoints`` and ``key`` for GitHub
    and the release key."""

    changed = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        root: str | None = None,
        state_file: str | None = None,
        accepted: Any = None,
        pol: Callable[[], policy.Policy] = policy.current,
        ask_file: Callable[[], str] | None = None,
        ask: Callable[[str, str], bool] | None = None,
        open_url: Callable[[str], Any] | None = None,
        endpoints: update.Endpoints = update.GITHUB,
        key: str = update.RELEASE_KEY,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Extensions")
        self.root = root
        self.state_file = state_file
        self.accepted = accepted
        self.endpoints = endpoints
        self.key = key
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.progress: QProgressDialog | None = None
        self._job: Job | None = None
        self._jobs: set[Job] = set()  # kept until each has finished
        self.get_buttons: dict[str, QPushButton] = {}  # Install or Update, for a packaged one
        self.pol = pol
        self.ask_file = ask_file or self._ask_file
        self.ask = ask or self._ask
        self.open_url = open_url or (lambda url: QDesktopServices.openUrl(QUrl(url)))
        self.warn: Callable[[str, str], Any] = lambda title, text: QMessageBox.warning(self, title, text)
        self.said: list[str] = []
        self.switches: dict[str, QCheckBox] = {}
        self.status_labels: dict[str, QLabel] = {}
        self.remove_buttons: dict[str, QPushButton] = {}
        self.names: dict[str, QLabel] = {}  # each extension's name, with its tag

        intro = QLabel(
            "Extensions add what not everyone needs. Switch on the ones you use; a packaged one "
            "needs its package, which you download and add here."
        )
        intro.setWordWrap(True)
        self.experimental_note = experimental.note_label(experimental.extensions_note())
        get = QPushButton("Get extensions...")
        get.setToolTip(tip("Open the page where SolidSeas' extension packages are, in your browser"))
        get.clicked.connect(lambda: self.open_url(X.RELEASES_URL))
        add = QPushButton("Add from file...")
        add.setToolTip(tip("Add an extension package you downloaded (a .zip)"))
        add.clicked.connect(self.add_from_file)
        self.grid = QGridLayout()
        note = QLabel(CHAT_NOTE)
        note.setWordWrap(True)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        self.buttons = close  # hidden where the Settings window hosts the page
        top = QGridLayout()
        top.addWidget(get, 0, 0)
        top.addWidget(add, 0, 1)
        self.no_downloads = QLabel(NO_DOWNLOADS)
        self.no_downloads.setWordWrap(True)
        self.no_downloads.setVisible(not self._accepts_any())
        layout = QVBoxLayout(self)
        layout.addWidget(self.experimental_note)
        layout.addWidget(intro)
        layout.addLayout(top)
        layout.addWidget(self.no_downloads)
        layout.addLayout(self.grid)
        layout.addWidget(note)
        layout.addWidget(close)
        self._build()
        self.refresh()

    # ----------------------------------------------------------------- the rows
    def _build(self) -> None:
        for row, m in enumerate(X.CATALOG.values()):
            stage = experimental.extension_stage(m.id)
            name = QLabel(experimental.tagged(f"<b>{m.name}</b>", stage))
            name.setToolTip(tip(experimental.note(stage)))
            self.names[m.id] = name
            what = QLabel(m.description)
            what.setWordWrap(True)
            status = QLabel()
            switch = QCheckBox("On")
            switch.toggled.connect(lambda on, mid=m.id: self.switch(mid, on))
            details = QPushButton("Details")
            details.clicked.connect(
                lambda _c=False, man=m: QMessageBox.information(self, man.name, details_text(man))
            )
            self.grid.addWidget(name, row * 2, 0)
            self.grid.addWidget(status, row * 2, 1)
            self.grid.addWidget(switch, row * 2, 2)
            self.grid.addWidget(details, row * 2, 3)
            if m.id in X.SETTINGS:
                settings = QPushButton("Settings...")
                settings.clicked.connect(lambda _c=False, mid=m.id: self.edit_settings(mid))
                self.grid.addWidget(settings, row * 2, 4)
            if m.kind == "packaged":
                remove = QPushButton("Remove")
                remove.clicked.connect(lambda _c=False, mid=m.id: self.remove(mid))
                self.grid.addWidget(remove, row * 2, 4)
                self.remove_buttons[m.id] = remove
                get = QPushButton("Install")
                get.clicked.connect(lambda _c=False, mid=m.id: self.install(mid))
                self.grid.addWidget(get, row * 2, 5)
                self.get_buttons[m.id] = get
            self.grid.addWidget(what, row * 2 + 1, 0, 1, 6)
            self.switches[m.id] = switch
            self.status_labels[m.id] = status

    def state(self) -> X.ExtensionState:
        return X.read_state(self.state_file)

    def refresh(self) -> None:
        pol = self.pol()
        state = self.state()
        for s in X.statuses(state, pol=pol, root=self.root):
            mid = s.manifest.id
            if s.manifest.kind == "built_in":
                text = "Built in"
            elif s.added:
                text = f"Added, version {s.added_version}"
            else:
                text = "Not added"
            if s.blocked == "Set by your administrator":
                text += ". Set by your administrator"
            self.status_labels[mid].setText(text)
            switch = self.switches[mid]
            switch.blockSignals(True)
            switch.setChecked(mid in state.on and s.blocked is None)
            switch.setEnabled(s.blocked is None)
            switch.setToolTip(tip(s.blocked or ""))
            switch.blockSignals(False)
            if mid in self.remove_buttons:
                self.remove_buttons[mid].setEnabled(s.added)
            if mid in self.get_buttons:
                self._show_get(s, pol)

    def _accepts_any(self) -> bool:
        accepted = X.ACCEPTED if self.accepted is None else self.accepted
        return any(accepted.get(mid) for mid in X.CATALOG)

    def _show_get(self, s: X.Status, pol: policy.Policy) -> None:
        """Install for a package not added, Update for one added at another version than this
        SolidSeas, nothing for one at this version; off, with the reason, when it cannot be."""
        m = s.manifest
        button = self.get_buttons[m.id]
        button.setVisible(self._accepts_any() and not (s.added and s.added_version == __version__))
        button.setText("Update" if s.added else "Install")
        if pol.updates_disabled:
            why = online.POLICY_OFF
        elif not policy.extension_allowed(pol, m.id):
            why = f"Set by your administrator: {m.name} is off on this PC."
        elif not download.offered(m.id, self.accepted):
            why = f"This version of SolidSeas has no {m.name} package."
        elif self._job is not None:
            why = "A package is being downloaded."
        else:
            why = ""
        button.setEnabled(not why)
        if why:
            button.setToolTip(tip(why))
        elif s.added:
            button.setToolTip(
                tip(f"Replace version {s.added_version} with the one for SolidSeas {__version__}")
            )
        else:
            button.setToolTip(
                tip(f"Download the {m.name} package for SolidSeas {__version__} from GitHub and add it")
            )

    def _say(self, text: str) -> None:
        self.said.append(text)

    # ----------------------------------------------------------------- actions
    def switch(self, extension_id: str, on: bool) -> None:
        X.write_state(self.state_file or X.state_path(), X.switched(self.state(), extension_id, on))
        self.refresh()
        self.changed.emit()

    def edit_settings(self, extension_id: str, dialog: SettingsDialog | None = None) -> bool:
        if dialog is None:  # a test hands in one it has filled already
            dialog = SettingsDialog(self, extension_id, self.state())
            dialog.exec()
        if dialog.result() != QDialog.DialogCode.Accepted:
            return False
        try:
            state = dialog.applied_to(self.state())
        except X.ExtensionError as exc:
            self.warn("Extension Settings", str(exc))
            return False
        X.write_state(self.state_file or X.state_path(), state)
        self.changed.emit()
        return True

    def _ask_file(self) -> str:
        chosen, _f = QFileDialog.getOpenFileName(self, "Add Extension", "", "Extension package (*.zip)")
        return chosen

    def _ask(self, title: str, text: str) -> bool:
        answer = QMessageBox.question(self, title, text)
        return answer == QMessageBox.StandardButton.Yes

    def add_from_file(self) -> bool:
        path = self.ask_file()
        if not path:
            return False
        return self._add(path, "Add Extension")

    def _add(self, path: str, title: str) -> bool:
        """Check the package at ``path``, add it and ask whether to switch it on (one that is
        on already stays on): Add from file's path, and Install's and Update's after the
        download."""
        try:
            checked = X.check_package(path, accepted=self.accepted)
            if not policy.extension_allowed(self.pol(), checked.manifest.id):
                # as for the packages beside the viewer: nothing an administrator left off is unpacked
                self.warn(title, f"Set by your administrator: {checked.manifest.name} is off on this PC.")
                return False
            was_on = checked.manifest.id in self.state().on
            X.add_package(checked, root=self.root)
        except (X.ExtensionError, OSError) as exc:
            self._say(str(exc))
            self.warn(title, f"The package was not added. {exc}")
            return False
        m = checked.manifest
        self.refresh()
        if not was_on and self.ask(title, f"{m.name} {m.version} is added. Switch it on now?"):
            self.switch(m.id, True)
        self.changed.emit()
        return True

    def install(self, extension_id: str) -> bool:
        """Install or Update: download the package of ``extension_id`` for this SolidSeas
        from its release (module notes), then add it as Add from file does. Whether a
        download started."""
        m = X.CATALOG[extension_id]
        added = any(
            s.added for s in X.statuses(self.state(), pol=self.pol(), root=self.root) if s.manifest.id == m.id
        )
        title = "Update Extension" if added else "Install Extension"
        pol = self.pol()
        if self._job is not None:
            return False
        if pol.updates_disabled:
            self.warn(title, online.POLICY_OFF)
            return False
        if not policy.extension_allowed(pol, m.id):
            self.warn(title, f"Set by your administrator: {m.name} is off on this PC.")
            return False
        try:
            folder = update.new_download_folder()
        except OSError as exc:
            self.warn(title, f"The package was not downloaded: no folder could be made for it ({exc}).")
            return False
        progress = QProgressDialog(f"Downloading {m.name}...", "Cancel", 0, 100, self)
        progress.setWindowTitle(title)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setValue(0)
        self.progress = progress
        accepted, endpoints, key = self.accepted, self.endpoints, self.key

        def work(emit, cancelled) -> dict[str, Any]:
            try:
                path = download.fetch_package(
                    m.id,
                    folder,
                    accepted=accepted,
                    endpoints=endpoints,
                    key=key,
                    cancelled=cancelled,
                    progress=lambda done, total: emit((done, total)),
                )
                return {"ok": True, "path": path}
            except online.Cancelled:
                return {"ok": False, "cancelled": True}
            except (X.ExtensionError, online.OnlineError, update.UpdateError, OSError) as exc:
                return {"ok": False, "message": str(exc)}

        job = Job(work)
        job.signals.progress.connect(self._progress)
        job.signals.finished.connect(lambda result: self._downloaded(result, folder, title))
        progress.canceled.connect(job.cancel)
        self._job = job
        self._jobs.add(job)
        self.pool.start(job)
        progress.show()
        self.refresh()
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

    def _downloaded(self, result: dict[str, Any], folder: str, title: str) -> None:
        job, self._job = self._job, None
        QTimer.singleShot(0, lambda: self._jobs.discard(job))  # once its signal has returned
        if self.progress is not None:
            self.progress.close()
            self.progress.deleteLater()
            self.progress = None
        try:
            if result.get("ok"):
                self._add(result["path"], title)
            elif not result.get("cancelled"):
                self._say(result.get("message", ""))
                self.warn(title, f"The package was not added. {result.get('message', '')}".strip())
        finally:
            shutil.rmtree(folder, ignore_errors=True)
            self.refresh()

    def stop(self) -> None:
        """Cancel a download in progress."""
        if self._job is not None:
            self._job.cancel()

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        if not event.spontaneous():  # closed, not minimized: a download stops
            self.stop()
        super().hideEvent(event)

    def remove(self, extension_id: str) -> bool:
        m = X.CATALOG[extension_id]
        if not self.ask("Remove Extension", f"Remove {m.name}? Its package is deleted from this PC."):
            return False
        try:
            X.remove_package(extension_id, root=self.root)
        except (X.ExtensionError, OSError) as exc:
            self.warn("Remove Extension", str(exc))
            return False
        self.switch(extension_id, False)
        return True


__all__ = [
    "CHAT_NOTE",
    "NO_DOWNLOADS",
    "SETTING_LABELS",
    "ExtensionsDialog",
    "SettingsDialog",
    "details_text",
]
