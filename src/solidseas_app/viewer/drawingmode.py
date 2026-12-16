"""The choice of how a drawing starts, and Express drawings (``docs/DRAWINGS.md``,
"Drawing modes").

Pressing Drawing (File > New Drawing, the toolbar button, Make Drawing in a right-click
menu) shows :class:`ModeDialog` unless the viewer's ``drawing_mode`` setting names a
mode already (chosen with "Remember my choice", or on the Settings window's Drawings
page):

* **Express** makes a simple drawing with no questions and opens it in the editor
  (:class:`ExpressRun`).
* **Guided** asks a few plain questions in turn, each saying why it matters, and opens
  the drawing in the editor (:mod:`.drawingguided`).
* **Expert** opens the New Drawing wizard (:mod:`.drawingwizard`) with every option.

:class:`ExpressRun` does in a worker thread what the wizard does over its pages: reads
the part (``DrawingWorker.probe``), makes the drawing with
``solidseas.drawing.express``'s options and fields, and writes the ``.ssdrw`` in the
folder the wizard would offer (Drawing Settings' folder, else the part's own), under
the same rules (``drawingwizard.write_drawing``). It writes no PDF or DXF: the editor
exports them. The UI thread never waits on the drawing process.

:class:`ExpressProgress` is the small window shown while it works: the part's name,
the stage the drawing is at (the wizard's :data:`.drawingwizard.STAGE_WORDS`, then
saving it and opening the editor) on a progress bar, and Cancel, which ends the
drawing process's request. It closes once the editor is open or the drawing failed.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QCommandLinkButton,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QProgressDialog,
    QVBoxLayout,
    QWidget,
)

from . import experimental

EXPRESS, GUIDED, EXPERT = "express", "guided", "expert"
MODES = (EXPRESS, GUIDED, EXPERT)
MODE_TITLES = {EXPRESS: "Express", GUIDED: "Guided", EXPERT: "Expert"}
MODE_WORDS = {
    EXPRESS: "A simple drawing with the key sizes, straight to the editor",
    GUIDED: "A few plain questions, one at a time, then the editor",
    EXPERT: "Every option, in the New Drawing wizard",
}
AVAILABLE = MODES  # every mode is offered
REMEMBER_TEXT = "Remember my choice"
REMEMBER_TIP = "Start this kind of drawing straight away from now on. Settings > Drawings changes it."
MIN_WIDTH = 460  # pixels: each choice's words on one line or two
EXPRESS_BUSY = "An Express drawing is being made. Wait for it to open in the editor."
PROGRESS_TITLE = "Making a Drawing"
PROGRESS_WIDTH = 420  # pixels: the part's name and the stage on a line each
# The stages after the drawing process's (drawingwizard.STAGE_START), per cent and words
LATER_STAGES = {"write": (97, "Saving the drawing"), "editor": (99, "Opening it in the editor")}


class ModeDialog(QDialog):
    """How to start the drawing of ``name``: Express, Guided or Expert, and whether to
    remember the choice. :attr:`chosen` is the mode clicked,
    None when cancelled; :attr:`remember` the tick."""

    def __init__(self, parent: QWidget | None, name: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"New Drawing of {name}")
        self.setMinimumWidth(MIN_WIDTH)
        self.chosen: str | None = None
        layout = QVBoxLayout(self)
        layout.addWidget(experimental.note_label(experimental.drawings_note()))
        layout.addWidget(QLabel("How would you like to make the drawing?"))
        self.buttons: dict[str, QCommandLinkButton] = {}
        for mode in MODES:
            title = MODE_TITLES[mode] + ("" if mode in AVAILABLE else " (coming soon)")
            button = QCommandLinkButton(title, MODE_WORDS[mode])
            button.setEnabled(mode in AVAILABLE)
            button.clicked.connect(lambda _on=False, m=mode: self.choose(m))
            self.buttons[mode] = button
            layout.addWidget(button)
        self.remember_box = QCheckBox(REMEMBER_TEXT)
        self.remember_box.setToolTip(REMEMBER_TIP)
        layout.addWidget(self.remember_box)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        box.rejected.connect(self.reject)
        layout.addWidget(box)
        self.buttons[EXPRESS].setDefault(True)

    @property
    def remember(self) -> bool:
        return self.remember_box.isChecked()

    def choose(self, mode: str) -> None:
        if mode not in AVAILABLE:
            return
        self.chosen = mode
        self.accept()


def ask_mode(parent: QWidget | None, name: str) -> tuple[str | None, bool]:  # pragma: no cover - modal
    """The mode the user picks for the drawing of ``name`` and whether to remember it;
    (None, False) when cancelled."""
    dialog = ModeDialog(parent, name)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None, False
        return dialog.chosen, dialog.remember
    finally:
        dialog.deleteLater()


def express_request(part: str, probe: Any, settings: Any) -> Any:
    """The :class:`.drawingwizard.Request` of an Express drawing of ``part``, read as
    ``probe``: the part's own unit, or for a part that states none the one SolidSeas
    guessed when Drawing Settings draw parts in their own unit; draft quality for a part
    over Drawing Settings' face count, as the wizard does."""
    from solidseas.drawing.express import express_fields, express_options

    from .drawingwizard import Request, unit_question

    units = "part"
    if unit_question(probe, settings) and probe.unit in ("in", "mm"):
        units = probe.unit
    faces = int(probe.counts.get("faces", 0)) if probe.counts else 0
    options = express_options(
        units=units,
        configuration=probe.configuration,
        quality="draft" if faces > settings.limits.draft_faces else "normal",
    )
    fields = express_fields(settings)
    return Request(part, options, tuple(sorted(fields.items())), settings)


def express_folder(part: str, settings: Any) -> str:
    """Where an Express drawing is written: Drawing Settings' folder, else the part's."""
    return settings.files.folder or os.path.dirname(part)


def make_express(
    worker: Any,
    part: str,
    configuration: str | None,
    settings: Any,
    opened: str | None,
    cancelled: Callable[[], bool] = lambda: False,
    running: threading.Event | None = None,
    progress: Callable[[dict], None] | None = None,
) -> Any:
    """Read ``part``, make its Express drawing and write it: the
    :class:`.drawingwizard.Written`. Raises what reading, making or writing raised; a
    part SolidSeas refuses raises ``InvalidArgumentError`` with the reason.
    ``progress``, when given, hears each stage start (``{"stage": ...}``): ``source``
    as the part is read, the drawing process's stages, then ``write``."""
    from solidseas.errors import ConfigurationNotFoundError, InvalidArgumentError

    from .drawingwizard import build_drawing, write_drawing

    def ask(fn: Callable[..., Any], *args: Any) -> Any:
        if running is not None:
            running.set()
        try:
            return fn(*args)
        finally:
            if running is not None:
                running.clear()

    def say(stage: str) -> None:
        if progress is not None:
            progress({"stage": stage})

    say("source")
    try:
        probe = ask(worker.probe, part, configuration)
    except ConfigurationNotFoundError:
        if configuration is None:
            raise
        probe = ask(worker.probe, part, None)
    if probe.refused is not None:
        raise InvalidArgumentError(probe.refused, detail={"rule": probe.refused_rule or "refused"})
    request = express_request(part, probe, settings)
    answer = build_drawing(worker, request, cancelled, running, progress)
    say("write")
    return write_drawing(answer, express_folder(part, settings), {}, part, opened)


class ExpressRun(QObject):
    """One Express drawing in progress, in a pool thread of its own. ``done(path)`` is
    emitted once it is written; ``failed(words)`` when it could not be made or
    written; ``cancelled()`` once :meth:`cancel` has stopped it; ``progress(info)``
    as each stage starts (see :func:`make_express`), the last kept in :attr:`heard` for
    a progress window shown later."""

    done = Signal(str)
    failed = Signal(str)
    cancelled = Signal()
    progress = Signal(object)

    def __init__(
        self,
        parent: QObject | None,
        worker: Any,
        part: str,
        *,
        configuration: str | None,
        settings: Any,
        folder: str | None,
    ) -> None:
        super().__init__(parent)
        self.worker = worker
        self.part = os.path.abspath(part)
        self.configuration = configuration
        self.settings = settings
        self.opened = folder
        self.finished = False
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.job: Any = None
        self.running = threading.Event()
        self.stopped = False
        self.heard: Any = None  # the last stage that started

    def start(self) -> None:
        from .drawingwizard import error_words
        from .workers import Job

        running = self.running

        def work(emit: Any, cancelled: Callable[[], bool]) -> dict:
            try:
                written = make_express(
                    self.worker,
                    self.part,
                    self.configuration,
                    self.settings,
                    self.opened,
                    cancelled,
                    running,
                    emit,
                )
            except Exception as exc:  # said to the user, never raised in the pool
                if cancelled():
                    return {"cancelled": True}
                return {"error": error_words(exc)}
            return {"path": written.path}

        self.job = Job(work)
        self.job.signals.progress.connect(self._heard)
        self.job.signals.finished.connect(self._finished)
        self.pool.start(self.job)

    def _heard(self, info: Any) -> None:
        self.heard = info
        self.progress.emit(info)

    def cancel(self) -> None:
        """Stop the drawing: before its next request, and the drawing process's request in
        progress ended. ``cancelled`` is emitted when the thread has finished."""
        if self.finished or self.job is None:
            return
        self.stopped = True
        self.job.cancel()
        if self.running.is_set():
            self.worker.cancel()

    def wait(self, ms: int = 600000) -> bool:
        """Wait for the pool (tests)."""
        return self.pool.waitForDone(ms)

    def _finished(self, result: Any) -> None:
        self.finished = True
        if self.stopped:
            self.cancelled.emit()
        elif isinstance(result, dict) and result.get("path"):
            self.done.emit(result["path"])
        else:
            error = result.get("error") if isinstance(result, dict) else None
            self.failed.emit(str(error or "the drawing could not be made"))


class ExpressProgress(QProgressDialog):
    """The window shown while an Express drawing of ``name`` is made (see the module
    notes): not modal, so the viewer stays usable, and closed by its owner."""

    def __init__(self, parent: QWidget | None, name: str) -> None:
        super().__init__(parent)
        self.name = name
        self.setWindowTitle(PROGRESS_TITLE)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setRange(0, 100)
        self.setMinimumDuration(0)
        self.setAutoClose(False)
        self.setAutoReset(False)
        self.setCancelButtonText("Cancel")
        self.setMinimumWidth(PROGRESS_WIDTH)
        self.stage = ""
        self.show_stage("source")

    def show_stage(self, stage: str) -> None:
        """The bar at ``stage`` and its words under the part's name; a stage it does not
        know leaves it as it is."""
        from .drawingwizard import STAGE_START, STAGE_WORDS

        if stage in STAGE_START:
            value, words = STAGE_START[stage], STAGE_WORDS[stage]
        elif stage in LATER_STAGES:
            value, words = LATER_STAGES[stage]
        else:
            return
        self.stage = stage
        self.setValue(max(value, 1))
        self.setLabelText(f"Making a drawing of {self.name}\n{words}...")

    def heard(self, info: Any) -> None:
        """A stage started in the drawing (``{"stage": ...}``)."""
        if isinstance(info, dict):
            self.show_stage(str(info.get("stage", "")))


__all__ = [
    "AVAILABLE",
    "EXPERT",
    "EXPRESS",
    "GUIDED",
    "LATER_STAGES",
    "MODES",
    "MODE_TITLES",
    "MODE_WORDS",
    "PROGRESS_TITLE",
    "ExpressProgress",
    "ExpressRun",
    "ModeDialog",
    "ask_mode",
    "express_request",
    "make_express",
]
