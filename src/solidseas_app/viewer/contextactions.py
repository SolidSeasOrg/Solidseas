"""The window's side of File Explorer's right-click menu: Open, from this launch's own
command line or from a later launch (:mod:`.handoff`), the files one after another.

The menu's other entries run without the window, each launch its own job
(:mod:`.quickjob`), and never hand anything over. :class:`ContextActions` keeps the
requests in order:

1. A request waits while a dialog is open, the status line saying so.
2. The file is checked (:func:`.contextmenu.refusal`): it must be there, a file, and of a
   type the entry is offered for. A refusal is said in a message, plain text.
3. The file is shown as opening it does (:meth:`.window.MainWindow.show_file`): its folder
   is listed, unless it is the folder open, and the file selected. The window is brought
   forward for each file handed over (:func:`bring_forward`).

A request of another entry still arrives here when a launch of an earlier version hands it
over: it runs as the job a launch of this version runs, in this process, with its own small
windows and nothing of the main window's (:class:`.quickjob.QuickJob`).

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
WAITING_DIALOG = "Opening {name} waits for the open dialog to be closed..."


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
    """The right-click menu's requests for ``window`` (see the module notes). :attr:`ran`
    has the ``(action, path)`` of each request run, and :attr:`jobs` the jobs of other
    entries still running."""

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self.window = window
        self.queue: deque[Request] = deque()
        self.server: Server | None = None
        self.message: Callable[[QMessageBox.Icon, str], None] = self._message
        self.ran: list[tuple[str, str]] = []
        self.jobs: list[Any] = []
        self._running = False
        self._poll = QTimer(self)
        self._poll.setInterval(POLL_MS)
        self._poll.timeout.connect(self._pump)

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
        """Run ``request`` after those before it; for Open the window comes forward first."""
        if forward and request.action == "open":
            bring_forward(self.window)
        self.queue.append(request)
        self._later()

    def close(self) -> None:
        """The window is closing: no request runs any more, and no other is taken."""
        self.queue.clear()
        self._poll.stop()
        if self.server is not None:
            self.server.close()
        for job in self.jobs:
            job.close()
        self.jobs = []

    # -- the queue -----------------------------------------------------------------------
    def _later(self, what: Callable[[], None] | None = None) -> None:
        QTimer.singleShot(0, what or self._pump)

    def _message(self, icon: QMessageBox.Icon, text: str) -> None:
        from .window import TITLE, show_message

        show_message(self.window, icon, TITLE, text)

    def _pump(self) -> None:
        if self._running or getattr(self.window, "_closing", False):
            return
        self._running = True
        try:
            self._step()
        finally:
            self._running = False

    def _step(self) -> None:
        bar = self.window.statusBar()
        while self.queue:
            request = self.queue[0]
            if QApplication.activeModalWidget() is not None:
                bar.showMessage(WAITING_DIALOG.format(name=os.path.basename(request.path)))
                self._poll.start()
                return
            self.queue.popleft()
            why = contextmenu.refusal(request.action, request.path, lite=edition.LITE)
            if why is not None:
                self.message(QMessageBox.Icon.Warning, why)
                continue
            self.ran.append((request.action, request.path))
            if request.action == "open":
                self.window.show_file(request.path)
            else:
                self._run_job(request)
        if self._poll.isActive():
            self._poll.stop()
            bar.clearMessage()

    def _run_job(self, request: Request) -> None:
        """A request of another entry, handed over by a launch of an earlier version: the
        job a launch runs, in this process."""
        from .quickjob import QuickJob

        job = QuickJob(request, self.window.store, self)
        self.jobs.append(job)

        def ended(_code: int) -> None:
            job.close()
            if job in self.jobs:
                self.jobs.remove(job)
            job.deleteLater()

        job.finished.connect(ended)
        QTimer.singleShot(0, job.start)
