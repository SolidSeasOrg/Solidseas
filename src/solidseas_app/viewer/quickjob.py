"""File Explorer's right-click entries but Open, each run in a process of its own with no
viewer window (:func:`run`).

A launch with ``--print``, ``--export-to-step``, ``--export-to-stl``, ``--make-drawing`` or
``--copy-bom`` and a file (:mod:`.contextmenu`) runs that one job and exits. It opens no
main window and lists no folder, and it never uses the hand-off (:mod:`.handoff`): it
neither waits on a viewer that is running nor becomes one, and it imports neither the
hand-off nor QtNetwork, in either edition. Each of several files chosen together is a
launch, and so a job, of its own. Open still opens the viewer (:mod:`.contextactions`).

The file is checked first, by the menu's own rules (:func:`.contextmenu.refusal`). Each
job then runs the code of the viewer's command, the command's controller given a stand-in
for the window (:class:`Host`, never shown) that holds the viewer's settings, read from
its own store, and the file as the window has it once the entry has opened its folder:
in that folder, in its active configuration (:func:`target_of`).

* **3D Print** is :meth:`.printaction.PrintController.start`: the program the settings
  name (asked for, and remembered, the first time, as the button does), the format,
  the 3MF written next to the model or in the temporary folder, and the program started
  through :func:`.printing.launch`. What the status line would say is the confirmation.
* **Export STEP...** is :class:`.stepaction.StepController`: when File > Export STEP
  would be off for the file (:func:`.printing.step_unavailable`) its reason is said;
  otherwise its Save As dialog, its export and its question about geometry STEP cannot
  hold.
* **Export STL...** is the list's Convert To > STL, File > Export for 3D Printing with
  STL chosen: its dialog of a folder and a format, then the same export
  (:func:`.window.printing_export_request`) and words.
* **Make Drawing** is :class:`.drawingaction.DrawingController` started as Express:
  Drawing Settings first on first use, the Making a Drawing window, the drawing written
  as Express writes it, then the drawing editor, which stands on its own (the viewer
  opens it without a parent too). The job ends when the editor is closed. With drawings
  switched off on the Settings window's Drawings page, that is said instead.
* **Copy BOM** reads the assembly's BOM as the details panel does, in a worker process
  of the listing's (:func:`.reading.read_bom_pooled`), and puts the BOM the BOM tab
  shows first (:data:`.reading.BOM_TYPE_SHOWN`) on the clipboard as Edit > Copy BOM does
  (:func:`solidseas.bom.tsv_text`).

Settings are only read, except where the command itself writes in the viewer: the 3D
Print program chosen the first time, Drawing Settings saved on first use, the folders
Qt's file dialogs remember. Lite and the machine policy hold as in the window: the menu's
rules come from the edition, and every file is read by the library's own code, which
applies the policy and the extensions switched on.

Every window a job shows stands alone, with no owner, so it has a button of its own in
the taskbar, with the viewer's icon and a title saying what it does to which file. A
progress window (:class:`Progress`) shows only once a job has run :data:`DELAY_MS`; a
confirmation (:class:`Notice`) closes itself after a few seconds. A refusal or a failure
is said in a message box in the viewer's own words. The exit code is :data:`EXIT_DONE`,
or :data:`EXIT_NOT_DONE` when the job was refused, failed or was cancelled.

The process ends through Qt's own teardown of the application (:func:`run`): on Windows
that is when Qt hands the clipboard's data to the system (``OleFlushClipboard``), so the
copied BOM stays on the clipboard after the process has gone.

:class:`QuickJob` runs one job in any process: a viewer that is handed a request other
than Open over its pipe (by a launch of an earlier version) runs it the same way.
``message``, ``notice``, ``ask_step_path`` and ``ask_export_folder`` are methods that
tests replace.
"""

from __future__ import annotations

import os
import sys
import traceback
from typing import Any

from PySide6.QtCore import QEvent, QObject, QStandardPaths, Qt, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from solidseas import __version__, edition

from . import contextmenu, printing, reading
from .contextmenu import Request
from .printaction import PrintTarget
from .wording import error_message, plural

EXIT_DONE, EXIT_NOT_DONE = 0, 1
DELAY_MS = 1000  # a job's progress window shows once it has run this long
FILE_DIALOG_SIZE = (960, 540)  # about the size Windows opens a Save As at
NOTICE_MS = 5000  # how long a confirmation stays
LONG_NOTICE_MS = 10000  # one the viewer's status line would keep longer (a print in the temporary folder)
LONG_STATUS_MS = 12000  # a status line message kept longer than this is a long one
PROGRESS_WIDTH = 420  # pixels
DOING = {  # the title of a job's progress window, before the file's name
    "print": "Preparing a 3D Print",
    "export-step": "Exporting STEP",
    "export-stl": "Exporting STL",
    "drawing": "Making a Drawing",
    "copy-bom": "Copying the BOM",
}
DRAWINGS_OFF = (
    "Drawings are switched off. Turn them on on the Drawings page of the Settings window to make a "
    "drawing of {name}."
)
NO_BOM = "{name} has no BOM to copy."
COPIED = "BOM of {name} copied: {rows}"
COPIED_DETAIL = "The {type} BOM of configuration {configuration}, as a table with a tab between columns."
WENT_WRONG = "Something went wrong, and {doing} {name} was not done.\n\n{trace}"


def target_of(path: str) -> PrintTarget:
    """What a job works on: the file at ``path``, read within its own folder, which is the
    opened folder (where an assembly's components are found first), in its active
    configuration. What it holds is told by its first bytes (:func:`solidseas.formats.registry.detect`),
    as the listing tells it, and whether it is a part or an assembly by its name; the
    command's own export reads the rest."""
    from solidseas.formats import registry

    folder = os.path.dirname(path)
    try:
        content = registry.detect(path, within=folder).format
    except Exception:  # unreadable here: the export says why when it reads it
        content = None
    doc_type = reading.doc_type_of({"path": path})
    return PrintTarget(
        reading.Source(path, folder),
        folder,
        None,
        os.path.basename(path),
        doc_type=doc_type,
        content_format=content,
    )


# --------------------------------------------------------------------------- the stand-in
class StatusLine(QObject):
    """The status line of a :class:`Host`: what a command says there is kept, not shown.
    ``changed`` tells a progress window; :attr:`ms` is how long the last message was to
    stay (0: until replaced)."""

    changed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.text = ""
        self.ms = 0
        self.said: list[str] = []

    def showMessage(self, text: str, ms: int = 0) -> None:  # noqa: N802 (QStatusBar's name)
        self.text, self.ms = text, ms
        if text:
            self.said.append(text)
        self.changed.emit(text)

    def clearMessage(self) -> None:  # noqa: N802
        self.text, self.ms = "", 0
        self.changed.emit("")

    def currentMessage(self) -> str:  # noqa: N802
        return self.text


class Host(QWidget):
    """What a job gives the viewer's controllers as their window: the settings (read once
    from ``store``), the store itself, the opened folder and the document (``target``),
    a status line that keeps what they say, and the window's way of starting a job in a
    pool. It is never shown; the controllers' dialogs are made without it (see
    :class:`QuickJob`)."""

    def __init__(self, store: Any, target: PrintTarget) -> None:
        super().__init__()
        self.store = store
        self.settings = store.load()
        self.target = target
        self.folder: str | None = target.folder
        self.status = StatusLine(self)
        self._jobs: set = set()

    def statusBar(self) -> StatusLine:  # noqa: N802 (QMainWindow's name)
        return self.status

    def print_target(self) -> PrintTarget:
        return self.target

    def _update_actions(self) -> None:
        """The window's menus follow its commands; a job has none."""

    def _start(self, pool: QThreadPool, job: Any, on_progress=None, on_finished=None) -> Any:
        from .workers import start_job

        return start_job(self._jobs, pool, job, on_progress, on_finished)


# --------------------------------------------------------------------------- its windows
class Progress(QDialog):
    """A job's progress window: what it is doing, a busy bar, and Cancel, which emits
    ``canceled`` (as closing the window does) and says Cancelling... until the job ends.
    :meth:`arm` shows it once :data:`DELAY_MS` have passed, unless it was closed by then,
    so a quick job shows none."""

    canceled = Signal()

    def __init__(self, title: str, text: str) -> None:
        super().__init__(None)
        self.setWindowTitle(title)
        self.setMinimumWidth(PROGRESS_WIDTH)
        self.label = QLabel(text)
        self.label.setTextFormat(Qt.TextFormat.PlainText)  # it names a file
        self.label.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self._cancel)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.cancel_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.label)
        layout.addWidget(self.bar)
        layout.addLayout(row)
        self.ended = False
        self.cancelling = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._due)

    def arm(self, ms: int | None = None) -> None:
        self._timer.start(DELAY_MS if ms is None else ms)

    def _due(self) -> None:
        if not self.ended:
            self.show()
            self.raise_()
            self.activateWindow()

    def setLabelText(self, text: str) -> None:  # noqa: N802 (QProgressDialog's name)
        if text and not self.cancelling:
            self.label.setText(text)

    def _cancel(self) -> None:
        if self.cancelling or self.ended:
            return
        self.cancelling = True
        self.label.setText("Cancelling...")
        self.cancel_button.setEnabled(False)
        self.canceled.emit()

    def reject(self) -> None:  # Escape
        self._cancel()

    def close(self) -> bool:
        """The job has ended: the window goes, or never comes."""
        self.ended = True
        self._timer.stop()
        return super().close()

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        if self.ended:
            event.accept()
            return
        event.ignore()  # closed by the job once it has stopped
        self._cancel()


class Notice(QDialog):
    """A confirmation that closes itself after ``ms`` milliseconds: an information icon,
    the words and OK."""

    def __init__(self, title: str, text: str, ms: int) -> None:
        super().__init__(None)
        self.setWindowTitle(title)
        self.setMinimumWidth(PROGRESS_WIDTH)
        icon = QLabel()
        information = self.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation)
        icon.setPixmap(information.pixmap(32, 32))
        icon.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.label = QLabel(text)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row = QHBoxLayout()
        row.addWidget(icon)
        row.addWidget(self.label, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.addLayout(row)
        layout.addWidget(buttons)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.accept)
        self._timer.start(ms)


def show_alone(widget: QWidget) -> None:
    """Show a job's window in front: Windows lets the program File Explorer just started
    take the focus."""
    widget.show()
    widget.raise_()
    widget.activateWindow()


# --------------------------------------------------------------------------- the job
def centred_owner(title: str) -> QWidget:
    """An invisible window, shown, with ``title``: the owner of a native file dialog.
    Windows opens a file dialog with its top-left corner at its owner's, so the owner
    has the size of a usual Save As (:data:`FILE_DIALOG_SIZE`), centred on the screen the
    pointer is on, and the dialog opens centred there. It is a window of its own, so the
    dialog keeps a taskbar button named ``title``."""
    from PySide6.QtCore import QRect, QSize
    from PySide6.QtGui import QCursor, QGuiApplication

    owner = QWidget(None, Qt.WindowType.FramelessWindowHint)
    owner.setWindowTitle(title)
    owner.setWindowOpacity(0.0)
    screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
    if screen is not None:
        area = screen.availableGeometry()
        size = QSize(min(FILE_DIALOG_SIZE[0], area.width()), min(FILE_DIALOG_SIZE[1], area.height()))
        box = QRect(area.topLeft(), size)
        box.moveCenter(area.center())
        owner.setGeometry(box)
    owner.show()
    return owner


class QuickJob(QObject):
    """One right-click job (see the module notes): :meth:`start` runs it, ``finished``
    carries its exit code once it has ended, and :meth:`close` ends what it started.
    :attr:`said` keeps every message and confirmation, :attr:`controller` the command's
    controller and :attr:`progress` the progress window while there is one."""

    finished = Signal(int)

    def __init__(self, request: Request, store: Any, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.request = request
        self.store = store
        self.path = request.path
        self.name = os.path.basename(request.path) or request.path
        self.host: Host | None = None
        self.controller: Any = None
        self.progress: Progress | None = None
        self.editor: Any = None
        self.code: int | None = None
        self.said: list[str] = []
        self._words = ""  # what Export STEP said of the file it wrote
        self._notice: Notice | None = None
        self._pool: QThreadPool | None = None
        self._listing: Any = None
        self._job: Any = None

    # -- words ---------------------------------------------------------------------------
    def title(self, what: str | None = None) -> str:
        """A window's title: what it is (the entry's text by default) and the file's name."""
        entry = contextmenu.BY_ACTION.get(self.request.action)
        what = what or (entry.text.rstrip(".") if entry is not None else "SolidSeas")
        return f"{what} - {self.name}"

    def message(self, icon: QMessageBox.Icon, text: str) -> None:
        """A message box of its own, in plain text, until it is closed."""
        from .window import show_message

        self.said.append(text)
        show_message(None, icon, self.title(), text)

    def notice(self, text: str, long: bool = False) -> None:
        """The confirmation that the job is done, kept :data:`NOTICE_MS`, or with ``long``
        :data:`LONG_NOTICE_MS`; the job ends once it has closed."""
        self.said.append(text)
        box = Notice(self.title(), text, LONG_NOTICE_MS if long else NOTICE_MS)
        box.finished.connect(lambda _r: self.end(EXIT_DONE))
        self._notice = box
        show_alone(box)

    def ask_step_path(self, suggested: str) -> str:
        """Export STEP's Save As dialog (:func:`.stepaction.save_path`), over an owner of
        its own (:func:`centred_owner`): Windows puts a file dialog with no owner in the
        screen's top-left corner, and centres one over its owner."""
        from .stepaction import save_path

        owner = centred_owner(self.title())
        try:
            return save_path(owner, self.title(), suggested)
        finally:
            owner.close()
            owner.deleteLater()

    def ask_export_folder(self, first: str) -> tuple[str, str, bool] | None:
        """Export for 3D Printing's dialog (:class:`.window.ExportDialog`), STL chosen, at
        ``first``: the folder, the format and whether to overwrite; None when cancelled."""
        from .window import PRINT_EXPORT_NOTE, PRINT_FORMATS, ExportDialog, pick_folder

        remember = self.host.settings.remember_session if self.host is not None else True
        dialog = ExportDialog(
            None,
            self.title(),
            first,
            text_option=False,
            pick=lambda parent, title, start: pick_folder(parent, title, start, remember=remember),
            formats=PRINT_FORMATS,
            note=PRINT_EXPORT_NOTE,
        )
        if dialog.format.findData("stl") >= 0:
            dialog.format.setCurrentIndex(dialog.format.findData("stl"))
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return None
            out_dir = dialog.folder.text().strip()
            if not out_dir:
                return None
            return out_dir, dialog.format.currentData(), dialog.overwrite.isChecked()
        finally:
            dialog.deleteLater()

    # -- the run -------------------------------------------------------------------------
    def start(self) -> None:
        """Check the file, then run the job; a refusal is said and ends it."""
        try:
            why = contextmenu.refusal(self.request.action, self.path, lite=edition.LITE)
            if why is not None:
                self.message(QMessageBox.Icon.Warning, why)
                self.end(EXIT_NOT_DONE)
                return
            self.host = Host(self.store, target_of(self.path))
            {
                "print": self._print,
                "export-step": self._export_step,
                "export-stl": self._export_stl,
                "drawing": self._drawing,
                "copy-bom": self._copy_bom,
            }[self.request.action]()
        except Exception:
            self.failed(traceback.format_exc())

    def failed(self, trace: str) -> None:
        """Something the job did raised: said, with where, and the job ends."""
        if sys.stderr is not None:
            sys.stderr.write(trace)
        entry = contextmenu.BY_ACTION.get(self.request.action)
        doing = entry.text.rstrip(".") if entry is not None else self.request.action
        self.message(
            QMessageBox.Icon.Critical, WENT_WRONG.format(doing=doing, name=self.name, trace=trace[-2000:])
        )
        self.end(EXIT_NOT_DONE)

    def end(self, code: int) -> None:
        """The job has ended with ``code``: its progress window goes, and ``finished``
        follows once the event loop is free. Only the first end counts."""
        if self.code is not None:
            return
        self.code = code
        self._close_progress()
        QTimer.singleShot(0, lambda: self.finished.emit(code))

    def close(self) -> None:
        """End what the job started: a command's export or drawing process, the listing's
        worker, the windows it left."""
        c = self.controller
        if c is not None:
            c.shutdown()  # ends its export's or its drawing's process
        if self._job is not None:
            self._job.cancel()
        if self._listing is not None:
            self._listing.close()
        for pool in (self._pool, getattr(c, "pool", None)):
            if pool is not None:
                pool.clear()
                pool.waitForDone(5000)
        self._close_progress()
        if self.host is not None:
            self.host.deleteLater()

    def _show_progress(self, text: str, cancel) -> Progress:
        """A progress window for what runs now, shown once it has run :data:`DELAY_MS`;
        Cancel calls ``cancel`` (None: the caller connects it)."""
        self._close_progress()
        window = Progress(self.title(DOING[self.request.action]), text)
        if cancel is not None:
            window.canceled.connect(cancel)
        self.progress = window
        window.arm()
        return window

    def _follow_status(self) -> None:
        """The progress window says what the command's status line says."""
        assert self.host is not None
        from .printaction import CANCEL_HINT

        def said(text: str) -> None:
            if self.progress is not None and text:
                self.progress.setLabelText(text.removesuffix(CANCEL_HINT))

        self.host.status.changed.connect(said)

    def _close_progress(self) -> None:
        window, self.progress = self.progress, None
        if window is not None:
            try:
                window.close()
                window.deleteLater()
            except RuntimeError:  # its command closed it and Qt has deleted it
                pass

    # -- 3D Print ------------------------------------------------------------------------
    def _print(self) -> None:
        from .printaction import CANCEL_HINT, PrintController, choose_program

        assert self.host is not None
        c = PrintController(self.host)
        self.controller = c
        c._message = self.message
        c.ask = lambda detected: choose_program(
            None, detected, c.pick_file, title=self.title("Choose a 3D print program")
        )
        c.finished.connect(self._printed)
        self._follow_status()
        c.start(self.host.target)
        if self.code is not None:
            return
        if c.busy:  # its export runs
            self._show_progress(self.host.status.text.removesuffix(CANCEL_HINT), c.cancel)
        elif c.last is None:
            self.end(EXIT_NOT_DONE)  # the question of which program was cancelled

    def _printed(self, outcome: dict[str, Any]) -> None:
        self._close_progress()
        if not outcome.get("ok"):
            self.end(EXIT_NOT_DONE)  # cancelled, or said in a message
            return
        assert self.host is not None
        status = self.host.status
        self.notice(outcome.get("note") or status.text, long=status.ms > LONG_STATUS_MS)

    # -- Export STEP ---------------------------------------------------------------------
    def _export_step(self) -> None:
        from .stepaction import StepController, ask_yes_no

        assert self.host is not None
        target = self.host.target
        why = printing.step_unavailable(target.model_format, target.doc_type)
        if why is not None:
            self.message(QMessageBox.Icon.Information, f"{self.name} cannot be exported as STEP: {why}.")
            self.end(EXIT_NOT_DONE)
            return
        c = StepController(self.host)
        self.controller = c
        c.ask_path = self.ask_step_path
        c.confirm = lambda text: ask_yes_no(None, self.title(), text)
        c.message = self._step_said
        c.make_progress = lambda text: self._show_progress(text, None)
        c.finished.connect(self._step_done)
        c.start(target)
        if self.code is None and not c.busy:
            self.end(EXIT_NOT_DONE)  # the Save As dialog was cancelled

    def _step_said(self, icon: QMessageBox.Icon, text: str) -> None:
        """Export STEP's words: what it wrote is the confirmation, the rest a message."""
        if icon == QMessageBox.Icon.Information:
            self._words = text
        else:
            self.message(icon, text)

    def _step_done(self, outcome: dict[str, Any]) -> None:
        self._close_progress()
        if outcome.get("ok"):
            self.notice(self._words)
        else:
            self.end(EXIT_NOT_DONE)

    # -- Export STL ----------------------------------------------------------------------
    def _export_stl(self) -> None:
        from .window import printing_export_request
        from .workers import Job

        assert self.host is not None
        target = self.host.target
        documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        first = printing.export_folder_default(target.source.path, target.folder, documents)
        chosen = self.ask_export_folder(first)
        if chosen is None:
            self.end(EXIT_NOT_DONE)
            return
        out_dir, fmt, overwrite = chosen
        request = printing_export_request(target, fmt, out_dir, overwrite, self.host.settings)

        def work(_emit, cancelled):
            return printing.export_in_process(request, cancelled)

        job = Job(work)
        self._job = job
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        text = f"Exporting {target.name} for 3D printing..."
        self.host.status.showMessage(text)
        self._show_progress(text, job.cancel)
        self.host._start(self._pool, job, on_finished=lambda r: self._stl_done(job, r, out_dir))

    def _stl_done(self, job: Any, result: dict[str, Any], out_dir: str) -> None:
        from .window import export_failed_text, printing_export_text

        self._close_progress()
        if job.cancelled or result.get("cancelled"):
            self.end(EXIT_NOT_DONE)
            return
        if not result.get("ok"):
            text = export_failed_text(result, out_dir=out_dir, path=self.path)
            self.message(QMessageBox.Icon.Warning, text)
            self.end(EXIT_NOT_DONE)
            return
        self.notice(printing_export_text(result["data"]))

    # -- Make Drawing --------------------------------------------------------------------
    def _drawing(self) -> None:
        from .drawingaction import DrawingController

        assert self.host is not None
        c = DrawingController(self.host)
        self.controller = c
        if not c.enabled:
            self.message(QMessageBox.Icon.Information, DRAWINGS_OFF.format(name=self.name))
            self.end(EXIT_NOT_DONE)
            return
        c.message = self.message
        c.make_progress = self._drawing_progress
        c.progress_delay_ms = max(1, DELAY_MS)
        c.make_settings_dialog = self._drawing_settings
        c.opened.connect(self._editor_opened)
        outcome = c.start(self.host.target, mode="express")
        if not outcome.get("ok"):
            self.end(EXIT_NOT_DONE)  # refused, said in a message
            return
        run = c.express
        run.done.connect(self._drawn)  # after the controller's own, which opens the editor
        run.failed.connect(lambda _words: self.end(EXIT_NOT_DONE))
        run.cancelled.connect(lambda: self.end(EXIT_NOT_DONE))

    def _drawing_progress(self, name: str) -> Any:
        """The Making a Drawing window (:class:`.drawingmode.ExpressProgress`), of its own."""
        from .drawingmode import ExpressProgress

        window = ExpressProgress(None, name)
        window.setWindowTitle(self.title(DOING["drawing"]))
        return window

    @staticmethod
    def _drawing_settings(_parent: Any, **kwargs: Any) -> Any:
        """Drawing Settings on first use, a window of its own."""
        from .drawingsettings import DrawingSettingsDialog

        return DrawingSettingsDialog(None, **kwargs)

    def _drawn(self, _path: str) -> None:
        if self.editor is None:
            self.end(EXIT_NOT_DONE)  # the editor could not open it, said in a message

    def _editor_opened(self, editor: Any) -> None:
        self.editor = editor
        editor.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (Qt's name)
        if watched is self.editor and event.type() == QEvent.Type.Close:
            QTimer.singleShot(0, self._editor_closed)  # once the editor has taken or refused it
        return False

    def _editor_closed(self) -> None:
        editor = self.editor
        try:
            still = editor is not None and editor.isVisible()
        except RuntimeError:  # deleted with its window
            still = False
        if not still:
            self.end(EXIT_DONE)

    # -- Copy BOM ------------------------------------------------------------------------
    def _copy_bom(self) -> None:
        from .listingpool import ListingPool
        from .workers import Job

        assert self.host is not None
        pool = ListingPool(workers=1)
        self._listing = pool
        path, folder = self.path, self.host.target.folder
        outside = not self.host.settings.references_inside_only

        def work(_emit, _cancelled):
            return reading.read_bom_pooled(path, folder, pool, outside=outside)

        job = Job(work)
        self._job = job
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._show_progress(f"Reading the BOM of {self.name}...", self._cancel_bom)
        self.host._start(self._pool, job, on_finished=lambda r: self._bom_read(job, r))

    def _cancel_bom(self) -> None:
        if self._job is not None:
            self._job.cancel()
        if self._listing is not None:
            self._listing.close()  # its worker ends, and the read waiting on it with it

    def _bom_read(self, job: Any, section: dict[str, Any]) -> None:
        from solidseas.bom import TYPE_NAMES, tsv_text

        self._close_progress()
        if job.cancelled:
            self.end(EXIT_NOT_DONE)
            return
        none = NO_BOM.format(name=self.name)
        if not section.get("ok"):
            text = f"{none}\n\n" + error_message(section.get("error"), path=self.path)
            self.message(QMessageBox.Icon.Warning, text)
            self.end(EXIT_NOT_DONE)
            return
        data = section.get("data") or {}
        kind = data.get("kind")
        bom = (data.get("boms") or {}).get(reading.BOM_TYPE_SHOWN) if kind == "assembly" else None
        if bom is None:
            what = {"part": "A part", "drawing": "A drawing"}.get(str(kind), "This document")
            self.message(QMessageBox.Icon.Information, f"{none} {what} has no bill of materials of its own.")
            self.end(EXIT_NOT_DONE)
            return
        QApplication.clipboard().setText(tsv_text(bom))
        rows = plural(len(bom["rows"]), "row")
        detail = COPIED_DETAIL.format(type=TYPE_NAMES[bom["type"]], configuration=bom["configuration"])
        self.notice(f"{COPIED.format(name=self.name, rows=rows)}\n\n{detail}")


# --------------------------------------------------------------------------- the process
def run(request: Request, store: Any) -> int:
    """Run ``request``'s job in this process with no viewer window, until it ends: its
    exit code. An application made here is torn down by Qt before this returns, which on
    Windows is when the clipboard's data goes to the system; one that was there already
    (a test's) is left as it was."""
    from .app import use_system_fonts, window_icon

    use_system_fonts()
    app = QApplication.instance()
    own = app is None
    if own:
        app = QApplication(sys.argv[:1])
    app.setApplicationName("SolidSeas Viewer")
    app.setApplicationVersion(__version__)
    app.setWindowIcon(window_icon())
    quits = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)  # the job ends the process, whichever window closes last
    job = QuickJob(request, store)
    job.finished.connect(app.exit)
    hook = sys.excepthook

    def excepthook(kind, value, tb) -> None:  # an exception in one of the job's slots
        job.failed("".join(traceback.format_exception(kind, value, tb)))

    sys.excepthook = excepthook
    QTimer.singleShot(0, job.start)
    try:
        code = app.exec()
    finally:
        sys.excepthook = hook
        job.close()
        app.setQuitOnLastWindowClosed(quits)
    job.deleteLater()
    if own:
        app.processEvents()
        app.shutdown()  # Qt's teardown: on Windows, OleFlushClipboard
    return code


__all__ = [
    "centred_owner",
    "DELAY_MS",
    "EXIT_DONE",
    "EXIT_NOT_DONE",
    "Host",
    "Notice",
    "Progress",
    "QuickJob",
    "run",
    "target_of",
]
