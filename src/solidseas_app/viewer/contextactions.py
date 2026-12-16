"""The window's side of File Explorer's right-click menu: the requests it is handed, run one
after another through the viewer's own commands.

A request (:class:`.contextmenu.Request`) comes from this launch's own command line or from a
later launch (:mod:`.handoff`). :class:`ContextActions` keeps them in order and runs each
as the viewer's command does, so there is one implementation of each:

1. The file is checked first (:func:`.contextmenu.refusal`): it must be there, a file, and
   of a type the entry is offered for. A refusal is said in a message, plain text.
2. A request waits while the command it needs is still busy with an earlier one (a 3D Print
   whose export runs, an Express drawing being made, an Export STEP being written) or a
   dialog is open, the status line saying what it waits for, so a second 3D Print runs
   after the first rather than cancelling it, as the button would.
3. The file is shown as opening it does (:meth:`.window.MainWindow.show_file`): its folder
   is listed, unless it is the folder open, and the file selected. Open ends there.
4. Once the details panel has read it, the command runs on it:

   * **3D Print** as a row's 3D Print does
     (:meth:`.printaction.PrintController.print_resolved`), which says why when it cannot
     be printed;
   * **Export STEP** as File > Export STEP does (:meth:`.window.MainWindow.export_step`),
     with its save dialog; when the entry would be off, its tooltip's reason is said;
   * **Export STL** as Export for 3D Printing does, its dialog showing STL first, as the
     list's Convert To > STL does;
   * **Make Drawing** as Make Drawing does, starting as Express
     (:meth:`.drawingaction.DrawingController.draw_resolved`), which opens the drawing in
     the editor; with drawings switched off on the Settings window's Drawings page, that
     is said instead;
   * **Copy BOM** as Edit > Copy BOM does (:meth:`.window.MainWindow.copy_bom`).

A request whose file never gets shown (the folder could not be listed, or another folder
was opened meanwhile) is dropped, and the message says so. The window is brought forward
for each request handed over (:func:`bring_forward`).

``message`` is an attribute, so the tests stand in for the message box.
"""

from __future__ import annotations

import os
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from solidseas import edition

from . import contextmenu
from .contextmenu import Request

if TYPE_CHECKING:
    from .handoff import Server

POLL_MS = 250
DRAWINGS_OFF = (
    "Drawings are switched off. Turn them on on the Drawings page of the Settings window to make a "
    "drawing of {name}."
)
NOT_SHOWN = "{doing} {name} was not done: the viewer could not show the file.\n\n{path}"
WAITING = {
    "print": "3D Print of {name} waits for the 3D Print that is running...",
    "export-step": "Export STEP of {name} waits for the STEP export that is running...",
    "export-stl": "Export STL of {name} waits for the export that is running...",
    "drawing": "Make Drawing of {name} waits for the drawing being made...",
}
WAITING_DIALOG = "{text} of {name} waits for the open dialog to be closed..."


def bring_forward(window: Any) -> None:
    """Show ``window`` in front: restored when minimised, raised and activated. Windows
    gives the focus only when the process in front allowed it (:func:`.handoff.allow_foreground`);
    otherwise it flashes the taskbar button."""
    state = window.windowState()
    if state & Qt.WindowState.WindowMinimized:
        window.setWindowState((state & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive)
    window.show()
    window.raise_()
    window.activateWindow()


class ContextActions(QObject):
    """The requests of the right-click menu for ``window`` (see the module notes)."""

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self.window = window
        self.queue: deque[Request] = deque()
        self.current: Request | None = None
        self.stage = ""  # of the current request: "wait", then "show"
        self.server: Server | None = None
        self.message: Callable[[QMessageBox.Icon, str], None] = self._message
        self.ran: list[tuple[str, str]] = []  # (action, path) of each request run, for the tests
        self._running = False
        self._poll = QTimer(self)
        self._poll.setInterval(POLL_MS)
        self._poll.timeout.connect(self._pump)
        window.detailsFinished.connect(lambda _g: self._later())
        window.listingFinished.connect(lambda _r: self._later())

    # -- requests ------------------------------------------------------------------------
    def serve(self, server: Server) -> None:
        """Take the requests ``server`` is handed, those that came before the window too."""
        self.server = server
        server.setParent(self)
        server.arrived.connect(self._arrived)
        if server.requests:
            self._later(self._arrived)

    def _arrived(self) -> None:
        if self.server is None:
            return
        for request in self.server.take():
            self.add(request)

    def add(self, request: Request, *, forward: bool = True) -> None:
        """Run ``request`` after those before it; the window comes forward first."""
        if forward:
            bring_forward(self.window)
        self.queue.append(request)
        self._later()

    def close(self) -> None:
        """The window is closing: no request runs any more, and no other is taken."""
        self.queue.clear()
        self.current = None
        self._poll.stop()
        if self.server is not None:
            self.server.close()

    # -- the queue -----------------------------------------------------------------------
    def _later(self, what: Callable[[], None] | None = None) -> None:
        QTimer.singleShot(0, what or self._pump)

    def _message(self, icon: QMessageBox.Icon, text: str) -> None:
        from .window import TITLE, show_message

        show_message(self.window, icon, TITLE, text)

    def _say(self, text: str, ms: int = 0) -> None:
        self.window.statusBar().showMessage(text, ms)

    def _pump(self) -> None:
        if self._running or getattr(self.window, "_closing", False):
            return
        self._running = True
        try:
            self._step()
        finally:
            self._running = False

    def _step(self) -> None:
        while self.current is None and self.queue:
            request = self.queue.popleft()
            why = contextmenu.refusal(request.action, request.path, lite=edition.LITE)
            if why is not None:
                self.message(QMessageBox.Icon.Warning, why)
                continue
            self.current, self.stage = request, "wait"
        r = self.current
        if r is None:
            self._poll.stop()
            return
        name = os.path.basename(r.path)
        if self.stage == "wait":
            waiting = self._waiting(r.action)
            if waiting is not None:
                self._say(waiting.format(name=name, text=contextmenu.BY_ACTION[r.action].text.rstrip(".")))
                self._poll.start()
                return
            self._poll.stop()
            self.stage = "show"
            if not self._shown(r.path):
                self.window.show_file(r.path)
                if r.action == "open":
                    self._finish(r)
                return
        if r.action == "open":
            self._finish(r)
            return
        if self._shown(r.path):
            if self.window.busy:
                return  # its details are still being read: detailsFinished comes back here
            if self._waiting(r.action) is not None:  # started meanwhile: wait for it again
                self.stage = "wait"
                self._later()
                return
            self._finish(r)
            self._run(r)
            return
        w = self.window
        if not (w.busy_listing or w.busy or w._pending_select):
            # Nothing is being listed or read, and the file is not what is shown.
            self._finish(r)
            doing = contextmenu.BY_ACTION[r.action].text.rstrip(".")
            self.message(QMessageBox.Icon.Warning, NOT_SHOWN.format(doing=doing, name=name, path=r.path))

    def _finish(self, r: Request) -> None:
        self.current, self.stage = None, ""
        self.ran.append((r.action, r.path))
        self.window.statusBar().clearMessage()
        self._later()

    def _waiting(self, action: str) -> str | None:
        """What ``action`` waits for (the status line's words), or None to go ahead."""
        if QApplication.activeModalWidget() is not None:
            return WAITING_DIALOG
        w = self.window
        busy = {
            "print": lambda: w.printer.busy,
            "export-step": lambda: w.step.busy,
            "export-stl": lambda: w._export_job is not None,
            "drawing": lambda: w.drawings.express is not None and not w.drawings.express.finished,
        }.get(action)
        return WAITING[action] if busy is not None and busy() else None

    def _shown(self, path: str) -> bool:
        """Whether the details panel shows the file at ``path`` itself, as a row of the list."""
        w = self.window
        source = w._source
        if w._entry is None or source is None or w._apart is not None or source.nested:
            return False
        same = os.path.normcase(os.path.abspath(source.path)) == os.path.normcase(os.path.abspath(path))
        return same

    # -- the commands --------------------------------------------------------------------
    def _run(self, r: Request) -> None:
        """Run ``r`` on the document shown, through its command's own code."""
        w = self.window
        entry = w._entry
        name = os.path.basename(r.path)

        def target() -> Any:
            got = w.entry_print_target(entry)
            return got if got is not None else f"{name} is not a part or an assembly SolidSeas can read."

        if r.action == "print":
            w.printer.print_resolved(target)
        elif r.action == "export-step":
            got = target()
            if isinstance(got, str):
                self.message(QMessageBox.Icon.Information, got)
            elif (why := w.step_unavailable(got)) is not None:
                self.message(QMessageBox.Icon.Information, f"{name} cannot be exported as STEP: {why}.")
            else:
                w.export_step()
        elif r.action == "export-stl":
            got = target()
            if isinstance(got, str):
                self.message(QMessageBox.Icon.Information, got)
            else:
                w._export_for_printing(got, "stl")
        elif r.action == "drawing":
            if not w.drawings.enabled:
                self.message(QMessageBox.Icon.Information, DRAWINGS_OFF.format(name=name))
            else:
                w.drawings.draw_resolved(target, mode="express")
        elif r.action == "copy-bom":
            if not w.copy_bom():
                self.message(
                    QMessageBox.Icon.Information,
                    f"{name} has no BOM to copy. The BOM tab says why.",
                )
