"""PDM > Automatic Snapshots: a library's automatic snapshots in the viewer
(``solidseas.pdm.autosnap``, ``docs/PDM.md`` 3.1).

* **The setting** (:class:`AutoSnapshotsDialog`): whether the library takes automatic
  snapshots, at each catalog scan, at each save the viewer notices or both, and the
  retention rule (how many of each file to keep, for how many days, and the size limit
  of their copies), with a line of help that says they use disk space in the library.
  Saving writes ``vault.json``'s ``auto_snapshots`` and nothing else.
  **Prune Now** lists what the rule removes and the space it frees, asks, and removes
  only what it listed.
* **Noticed saves** (:class:`SaveWatcher`): while the library takes them at a save and
  a tracked file of it is shown, the viewer looks at the file's size and modification
  time every few seconds. Once a change has held still for one more look (the save has
  finished), it takes an automatic snapshot of that file in a worker thread and reads
  the History tab again. Polling, rather than a folder watch, holds no handle on the
  folder, so other programs can still rename or delete it.

Every read and write runs in a worker thread; the confirmation goes through
:meth:`~.pdmaction.PdmController.ask`, which tests stand in for.
"""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .reading import size_text
from .wording import error_message, plural, tip

SETTINGS_TEXT = "&Automatic Snapshots..."
SETTINGS_TIP = (
    "Keep a copy of each changed file at each catalog scan or noticed save, and remove old copies by a rule"
)
ON_TEXT = "Take automatic snapshots"
HELP_TEXT = (
    "A copy of each changed file is kept in the library's .solidseas folder, which uses disk space. "
    "The rule below removes old automatic snapshots only: versions you check in are always kept."
)
POLL_MS = 2000  # how often a shown file's size and time are looked at

# The setting's limits, as solidseas.pdm.settings checks them.
_MAX_KEEP = 1000
_MAX_DAYS = 3650
_MAX_MB = 1 << 30


def info_work(library: str, rule=None):
    """A Job's work: the library's automatic snapshot setting and what they hold
    (``Vault.auto_snapshots_info``); with ``rule``, the setting saved first."""

    def work(_emit, _cancelled) -> dict[str, Any]:
        from solidseas import pdm

        vault = pdm.open(library)
        if rule is not None:
            vault.set_auto_snapshots(rule)
        return {
            "ok": True,
            "kind": "auto_snapshots",
            "library": vault.root,
            "saved": rule is not None,
            "info": vault.auto_snapshots_info(),
            "vault": vault,
        }

    return work


def prune_work(library: str, plan=None):
    """A Job's work: what the retention rule removes (a dry run), or with ``plan``, that
    dry run's list removed (``Vault.prune``)."""

    def work(_emit, _cancelled) -> dict[str, Any]:
        from solidseas import pdm

        vault = pdm.open(library)
        result = vault.prune(apply=plan is not None, plan=plan)
        return {"ok": True, "kind": "prune", "library": vault.root, "result": result}

    return work


def stat_work(path: str):
    """A Job's work, which only reads: the file's ``(size, mtime_ns)``, None when gone."""

    def work(_emit, _cancelled) -> dict[str, Any]:
        try:
            st = os.stat(path)
        except OSError:
            return {"ok": True, "kind": "stat", "path": path, "stat": None}
        return {"ok": True, "kind": "stat", "path": path, "stat": (st.st_size, st.st_mtime_ns)}

    return work


def saved_work(path: str):
    """A Job's work: an automatic snapshot of the file at ``path``, which was saved
    (``pdm.snapshot_saved``)."""

    def work(_emit, _cancelled) -> dict[str, Any]:
        from solidseas import pdm

        result = pdm.snapshot_saved(path)
        return {"ok": True, "kind": "auto_saved", "path": path, "result": result}

    return work


def usage_line(info: dict[str, Any]) -> str:
    """How many automatic snapshots the library holds and the space their copies take."""
    n = info["snapshots"]
    if not n:
        return "The library holds no automatic snapshots."
    return (
        f"The library holds {plural(n, 'automatic snapshot')} of {plural(info['files'], 'file')}, "
        f"taking {size_text(info['used_bytes'])}."
    )


def prune_question(result) -> str:
    """The confirmation of Prune Now, from its dry run."""
    n = len(result.removed)
    return (
        f"Remove {plural(n, 'automatic snapshot')} and free {size_text(result.freed_bytes)}?\n\n"
        "Only automatic snapshots the rule no longer keeps are removed. Versions you checked in, and "
        "the newest version of each file, are kept."
    )


class AutoSnapshotsDialog(QDialog):
    """PDM > Automatic Snapshots: the setting, the retention rule, what the library holds
    and Prune Now."""

    def __init__(self, parent: QWidget, library: str) -> None:
        super().__init__(parent)
        self.setWindowTitle("Automatic Snapshots")
        self.library = library
        self.on = QCheckBox(ON_TEXT)
        self.help = QLabel(HELP_TEXT)
        self.help.setWordWrap(True)
        self.help.setEnabled(False)  # the help line's greyed text, under the box it explains
        self.at_scan = QCheckBox("At each catalog scan")
        self.at_scan.setToolTip(tip("When the catalog of a folder in the library is scanned"))
        self.at_save = QCheckBox("When a save is noticed")
        self.at_save.setToolTip(tip("When a file shown in this viewer is saved by another program"))
        self.keep = _spin(_MAX_KEEP, " newest of each file")
        self.keep_days = _spin(_MAX_DAYS, " days")
        self.max_mb = _spin(_MAX_MB, " MB")
        self.max_mb.setSpecialValueText("No limit")
        self.max_mb.setSingleStep(256)
        form = QFormLayout()
        form.addRow("Take them", self.at_scan)
        form.addRow("", self.at_save)
        form.addRow("Keep", self.keep)
        form.addRow("Keep all from the last", self.keep_days)
        form.addRow("Size limit", self.max_mb)
        self.rule_help = QLabel(
            "An automatic snapshot is kept while it is among the newest of its file or within the days "
            "given. Past the size limit, the oldest are removed first."
        )
        self.rule_help.setWordWrap(True)
        self.rule_help.setEnabled(False)
        self.usage = QLabel("Reading the library's setting...")
        self.usage.setWordWrap(True)
        self.line = QLabel("")
        self.line.setWordWrap(True)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Close
        )
        self.save_button = self.buttons.button(QDialogButtonBox.StandardButton.Save)
        self.prune_button = self.buttons.addButton("Prune Now...", QDialogButtonBox.ButtonRole.ActionRole)
        self.prune_button.setToolTip(tip("List the automatic snapshots the rule removes, then remove them"))
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.on)
        layout.addWidget(self.help)
        layout.addLayout(form)
        layout.addWidget(self.rule_help)
        layout.addWidget(self.usage)
        layout.addWidget(self.line)
        layout.addStretch(1)
        layout.addWidget(self.buttons)
        for box in (self.on, self.at_scan, self.at_save):
            box.toggled.connect(self._follow)
        self._set_enabled(False)
        self.resize(520, 380)

    def _set_enabled(self, ready: bool) -> None:
        for wdg in (self.on, self.save_button, self.prune_button):
            wdg.setEnabled(ready)
        if ready:
            self._follow()
        else:
            for wdg in (self.at_scan, self.at_save, self.keep, self.keep_days, self.max_mb):
                wdg.setEnabled(False)

    def _follow(self, _on: bool = False) -> None:
        on = self.on.isChecked()
        for wdg in (self.at_scan, self.at_save, self.keep, self.keep_days, self.max_mb):
            wdg.setEnabled(on)
        self.save_button.setEnabled(not on or self.at_scan.isChecked() or self.at_save.isChecked())

    def show_info(self, result: dict[str, Any]) -> None:
        """The library's setting and what it holds, as :func:`info_work` read them."""
        if not result.get("ok"):
            self.usage.setText("The setting could not be read. " + error_message(result.get("error")))
            return
        info = result["info"]
        s = info["settings"]
        for wdg, value in (
            (self.on, s["on"]),
            (self.at_scan, s["when"] in ("scan", "both")),
            (self.at_save, s["when"] in ("save", "both")),
        ):
            wdg.blockSignals(True)
            wdg.setChecked(value)
            wdg.blockSignals(False)
        self.keep.setValue(s["keep"])
        self.keep_days.setValue(s["keep_days"])
        self.max_mb.setValue(s["max_mb"])
        self.usage.setText(usage_line(info))
        self._set_enabled(True)

    def rule(self):
        """The setting as the dialog shows it."""
        from solidseas.pdm import AutoSnapshots

        scan, save = self.at_scan.isChecked(), self.at_save.isChecked()
        when = "both" if scan == save else ("scan" if scan else "save")
        return AutoSnapshots(
            on=self.on.isChecked(),
            when=when,
            keep=self.keep.value(),
            keep_days=self.keep_days.value(),
            max_mb=self.max_mb.value(),
        )

    def busy(self, text: str) -> None:
        self.line.setText(text)
        self._set_enabled(False)


def _spin(top: int, suffix: str) -> QSpinBox:
    box = QSpinBox()
    box.setRange(0, top)
    box.setSuffix(suffix)
    box.setGroupSeparatorShown(True)
    return box


class AutoSnapshots(QObject):
    """The Automatic Snapshots part of one window's PDM menu: the dialog and the save
    watcher (see the module notes). It works through the :class:`~.pdmaction.PdmController`
    ``pdm``: its pool for the writes, its lookups for the reads, its ``ask`` and ``shown``."""

    def __init__(self, pdm) -> None:
        super().__init__(pdm)
        self.pdm = pdm
        self.watcher = SaveWatcher(pdm)
        self.watcher.taken.connect(self._taken)

    # -- the dialog ----------------------------------------------------------------------
    def open_dialog(self) -> AutoSnapshotsDialog | None:
        pdm = self.pdm
        if pdm.library is None:
            return None
        dialog = AutoSnapshotsDialog(pdm.w, pdm.library)
        dialog.save_button.clicked.connect(lambda: self._save(dialog))
        dialog.prune_button.clicked.connect(lambda: self._prune(dialog))
        pdm._open(dialog)
        pdm._start(info_work(pdm.library), lambda result: self._info(dialog, result))
        return dialog

    def _info(self, dialog: AutoSnapshotsDialog, result: dict[str, Any], *, saving: bool = False) -> None:
        if result.get("ok") and result.get("vault") is not None and result["library"] == self.pdm.library:
            self.pdm.vault = result["vault"]  # the setting as it is now, for the save watcher
            self.document_shown(self.watcher.shown)
        if dialog in self.pdm.dialogs:
            if result.get("ok"):
                dialog.show_info(result)
                if saving:
                    dialog.line.setText("The setting was saved.")
            elif saving:
                dialog.line.setText("The setting could not be saved. " + error_message(result.get("error")))
                dialog._set_enabled(True)
            else:
                dialog.show_info(result)
        self.pdm.shown.emit({k: v for k, v in result.items() if k != "vault"})

    def _save(self, dialog: AutoSnapshotsDialog) -> None:
        rule = dialog.rule()
        dialog.busy("Saving the setting...")
        self.pdm._start(
            info_work(dialog.library, rule), lambda result: self._info(dialog, result, saving=True)
        )

    def _prune(self, dialog: AutoSnapshotsDialog) -> None:
        dialog.busy("Looking for automatic snapshots the rule removes...")

        def listed(result: dict[str, Any]) -> None:
            self.pdm.shown.emit(result)
            if dialog not in self.pdm.dialogs:
                return
            dialog._set_enabled(True)
            if not result.get("ok"):
                dialog.line.setText(
                    "The automatic snapshots could not be read. " + error_message(result.get("error"))
                )
                return
            plan = result["result"]
            if not plan.removed and not plan.copies:
                dialog.line.setText("Nothing to remove: the rule keeps every automatic snapshot.")
                return
            if not self.pdm.ask("Prune Now", prune_question(plan)):
                dialog.line.setText("Nothing was removed.")
                return
            dialog.busy("Removing...")
            self.pdm._start(prune_work(dialog.library, plan), lambda r: self._pruned(dialog, r))

        self.pdm._start(prune_work(dialog.library), listed)

    def _pruned(self, dialog: AutoSnapshotsDialog, result: dict[str, Any]) -> None:
        self.pdm.shown.emit(result)
        if result.get("ok"):
            r = result["result"]
            text = (
                f"Removed {plural(len(r.removed), 'automatic snapshot')}, {size_text(r.freed_bytes)} freed."
            )
            if r.failed:
                text += f" {plural(len(r.failed), 'file')} could not be removed."
            self.pdm.w.file_history.refresh([dialog.library])
        else:
            text = "The automatic snapshots could not be removed. " + error_message(result.get("error"))
        if dialog in self.pdm.dialogs:
            dialog.line.setText(text)
            self.pdm._start(info_work(dialog.library), lambda res: self._info(dialog, res))

    # -- noticed saves -----------------------------------------------------------------
    def takes_at_save(self, path: str) -> bool:
        """Whether the library the menu opened takes an automatic snapshot of ``path`` at a
        noticed save, as its settings were read (nothing on disk is read here)."""
        vault = self.pdm.vault
        if vault is None or not vault.settings.auto_snapshots.at_save:
            return False
        return self.pdm.tracked(path)

    def document_shown(self, path: str | None) -> None:
        """The details panel shows the file at ``path`` (None: no file of its own)."""
        self.watcher.watch(path, active=bool(path) and self.takes_at_save(path))

    def _taken(self, result: dict[str, Any]) -> None:
        self.pdm.shown.emit(result)
        r = result.get("result")
        if not result.get("ok"):
            self.pdm._message(
                "An automatic snapshot could not be taken. " + error_message(result.get("error"))
            )
            return
        if r is not None and r.taken:
            name = os.path.basename(result["path"])
            self.pdm._message(f"Automatic snapshot of {name} taken.")
            self.pdm.w.file_history.refresh([result["path"]])
        elif r is not None and r.failed:
            self.pdm._message(
                f"An automatic snapshot of {os.path.basename(result['path'])} could not be taken."
            )

    def stop(self) -> None:
        self.watcher.stop()


class SaveWatcher(QObject):
    """Looks at the shown file's size and modification time every :data:`POLL_MS` while
    ``active``; a change that holds still for one more look is a save, and an automatic
    snapshot of the file is taken (``taken`` carries the job's result)."""

    taken = Signal(object)

    def __init__(self, pdm) -> None:
        super().__init__(pdm)
        self.pdm = pdm
        self.shown: str | None = None  # the file shown, watched or not
        self.path: str | None = None  # the file watched
        self.seen: tuple[int, int] | None = None  # its size and time at the last snapshot or first look
        self.moving: tuple[int, int] | None = None  # a change seen once, waiting to hold still
        self.looking = False
        self.taking = False
        self._generation = 0
        self.timer = QTimer(self)
        self.timer.setInterval(POLL_MS)
        self.timer.timeout.connect(self.poll)

    def watch(self, path: str | None, *, active: bool) -> None:
        self.shown = path
        if path == self.path and active and self.timer.isActive():
            return
        self._generation += 1
        self.path = path if active else None
        self.seen = self.moving = None
        if self.path is None:
            self.timer.stop()
            return
        self.timer.start()
        self.poll()

    def poll(self) -> None:
        """One look at the file, in a lookup thread (it only reads)."""
        if self.path is None or self.looking or self.taking or self.pdm.stopped:
            return
        self.looking = True
        g, path = self._generation, self.path

        def done(result: dict[str, Any]) -> None:
            self.looking = False
            if g != self._generation:
                return
            self.looked(result.get("stat"))

        self.pdm._look(stat_work(path), done)

    def looked(self, now: tuple[int, int] | None) -> None:
        """What one look found: the first sets the baseline; a change is waited on until
        it holds still for one more look, then the file is taken."""
        if now is None:
            self.moving = None
            return
        if self.seen is None:
            self.seen = now
            return
        if now == self.seen:
            self.moving = None
            return
        if now != self.moving:
            self.moving = now  # changing still, or a change seen for the first time
            return
        self.take(now)

    def take(self, now: tuple[int, int]) -> None:
        if self.path is None or self.pdm.stopped:
            return
        self.taking = True
        self.seen, self.moving = now, None
        g, path = self._generation, self.path

        def done(result: dict[str, Any]) -> None:
            self.taking = False
            self.taken.emit(result if g == self._generation else {**result, "late": True})

        self.pdm._start(saved_work(path), done)

    def stop(self) -> None:
        self._generation += 1
        self.path = None
        self.timer.stop()


__all__ = [
    "AutoSnapshots",
    "AutoSnapshotsDialog",
    "SaveWatcher",
    "prune_question",
    "usage_line",
]
