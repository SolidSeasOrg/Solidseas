"""One viewer for many files: a launch of Open from File Explorer's right-click menu hands
its request to the viewer already running, and exits.

File Explorer starts the program once for each file chosen, so five parts and Open start
five viewers. The first becomes the one viewer, listening on a local server of Qt's
(:class:`QLocalServer`: a named pipe on Windows, a socket file elsewhere); each of the
others connects, hands over its request and exits, so the five files open in one window.
The menu's other entries never come here: each launch runs its own job with no viewer
window (:mod:`.quickjob`). A request of another action is still taken, as a launch of an
earlier version sends one, and the window runs it as that job.

* **One server per person and edition.** :func:`server_name` is made of the edition (the
  full viewer and Lite are separate programs and may both run) and a hash of the user and
  the Windows session, so another account's viewer, or the same account's in another
  session, is never reached. The server is made with ``UserAccessOption``: on Windows its
  pipe's access list lets in the account that made it and nobody else (an elevated viewer
  included, as Qt's documentation says); elsewhere the socket file is the user's alone.
* **The message is untrusted input.** Whatever connects may send anything, so a request is
  one line of JSON of at most :data:`MAX_MESSAGE` bytes, ``{"v": 1, "action": ..., "path":
  ...}`` with exactly those keys, an action of :data:`.contextmenu.ACTIONS` and an absolute
  path of at most :data:`MAX_PATH` characters with no control characters and no device
  prefix (:func:`parse_request`). A connection gets :data:`SERVER_MS` to send it. Anything
  else is dropped and logged, and the connection closed. A request that passes is still
  only a request: the window checks the file and its type before it does anything
  (:func:`.contextmenu.refusal`).
* **The race.** On Windows two servers may listen on one pipe name at once (Qt's
  documentation: each connection then goes to either), so listening cannot be what
  decides who serves. A lock file of Qt's (:class:`QLockFile`, in the user's temporary
  folder) is held while a launch checks for a server and starts its own: of launches at
  the same instant one takes the lock, finds no server and listens; the others wait for
  the lock, then find that one and hand over (:func:`claim`). A lock left by a viewer that
  ended is taken over at once (:meth:`QLockFile.setStaleLockTime` 0: only a lock whose
  process is gone is stale).
* **No server, or a stale one.** A launch that cannot connect (no viewer running, or a
  socket file left by one that crashed, removed under the lock) becomes the viewer. One
  that connects but gets no answer in :data:`ANSWER_MS` (a viewer that hangs) opens a
  window of its own, without serving.
* **The window comes forward.** Windows lets a program bring its window forward only when
  the person is using it, or when the program in front allows it. The launch File
  Explorer just started is allowed, so before it hands over it allows the viewer's
  process (``AllowSetForegroundWindow``, with the process id the viewer sends when the
  connection opens), and the viewer then raises its window and activates it. When that
  is refused, Windows flashes the viewer's taskbar button instead.

The self-test never uses any of this (:mod:`.app`). The Lite edition's socket guard
(:func:`solidseas.edition.forbid_network`) refuses Python's internet sockets only: Qt's
pipes and local sockets are not Python sockets and pass, which ``tests/test_handoff.py``
checks with the guard on. Of QtNetwork, this module uses :class:`QLocalServer` and
:class:`QLocalSocket` alone (and :class:`QAbstractSocket` for an error's name).
"""

from __future__ import annotations

import getpass
import hashlib
import json
import logging
import os
import sys
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import (
    QCoreApplication,
    QDir,
    QElapsedTimer,
    QEventLoop,
    QLockFile,
    QObject,
    QTimer,
    Signal,
)
from PySide6.QtNetwork import QAbstractSocket, QLocalServer, QLocalSocket

from . import contextmenu
from .contextmenu import Request  # noqa: F401  (the request the pipe carries)

VERSION = contextmenu.REQUEST_VERSION
MAX_MESSAGE = 8192  # bytes of one message, its newline included
MAX_PATH = 4096  # characters of a path in a request
CONNECT_MS = 1000  # to connect to a server
ANSWER_MS = 20000  # for a server to answer: a viewer still starting answers once its window is up
SERVER_MS = 5000  # for a connection to send its request
CLAIM_MS = 10000  # for a launch to find a server or become one, waiting on another launch
PAUSE_MS = 50

DELIVERED, NOBODY, NO_ANSWER = "delivered", "nobody", "no answer"
HANDED, SERVE, ALONE = "handed", "serve", "alone"

_log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- names
def _session() -> int:
    """The Windows session this process runs in (0 elsewhere, or when it cannot be read)."""
    if sys.platform != "win32":
        return 0
    try:
        import ctypes

        session = ctypes.c_ulong(0)
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        if kernel32.ProcessIdToSessionId(kernel32.GetCurrentProcessId(), ctypes.byref(session)):
            return int(session.value)
    except Exception:
        pass
    return 0


def _user() -> str:
    try:
        who = getpass.getuser()
    except Exception:
        who = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if sys.platform == "win32":
        return f"{os.environ.get('USERDOMAIN', '')}\\{who}".casefold()
    return f"{who}:{os.getuid()}"


def server_name(*, lite: bool | None = None) -> str:
    """The local server's name for this user, session and edition:
    ``SolidSeasViewer-<hash>`` or ``SolidSeasViewerLite-<hash>``."""
    if lite is None:
        from solidseas import edition

        lite = edition.LITE
    digest = hashlib.sha256(f"{_user()}\0{_session()}".encode()).hexdigest()[:16]
    return f"{'SolidSeasViewerLite' if lite else 'SolidSeasViewer'}-{digest}"


def lock_path(name: str) -> str:
    """The lock file held while a launch checks for a server and starts one."""
    return os.path.join(QDir.tempPath(), f"{name}.lock")


# --------------------------------------------------------------------------- messages
def encode(message: dict[str, Any]) -> bytes:
    """One message as its line: compact JSON in ASCII and a newline."""
    return json.dumps(message, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n"


def _load(line: bytes) -> Any:
    if len(line) >= MAX_MESSAGE:
        return None
    try:
        return json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None


def _path_problem(path: Any) -> str | None:
    if not isinstance(path, str) or not path:
        return "no path"
    if len(path) > MAX_PATH:
        return "a path that is too long"
    if any(ord(c) < 32 or ord(c) == 127 for c in path):
        return "a control character in the path"
    if path.replace("/", "\\").startswith(("\\\\.\\", "\\\\?\\")):
        return "a device path"
    if not os.path.isabs(path):
        return "a path that is not absolute"
    return None


def parse_request(line: bytes) -> tuple[Request | None, str | None]:
    """A request from one line a client sent, or why it is dropped."""
    message = _load(line)
    if not isinstance(message, dict):
        return None, "not a JSON object of at most the size allowed"
    if set(message) != {"v", "action", "path"}:
        return None, "other keys than v, action and path"
    v = message["v"]
    if isinstance(v, bool) or v != VERSION:
        return None, "another version"
    action = message["action"]
    if not isinstance(action, str) or action not in contextmenu.ACTIONS:
        return None, "an action that is not one of the right-click menu's"
    why = _path_problem(message["path"])
    if why is not None:
        return None, why
    return Request(action, os.path.normpath(message["path"])), None


def _answer(line: bytes) -> dict[str, Any] | None:
    message = _load(line)
    return message if isinstance(message, dict) and message.get("v") == VERSION else None


# --------------------------------------------------------------------------- the server
class Server(QObject):
    """The running viewer's side: takes the requests other launches hand over. Each
    request that passes :func:`parse_request` is kept in :attr:`requests` and
    :attr:`arrived` is emitted; the window takes them from there (:meth:`take`), so a
    request that arrives while the window is still being built waits for it. Call
    :meth:`close` before letting it go: it ends the connections still open."""

    arrived = Signal()

    def __init__(self, server: QLocalServer, *, request_ms: int = SERVER_MS) -> None:
        super().__init__()
        self.server = server
        self.request_ms = request_ms
        self.requests: list[Request] = []
        self.dropped: list[str] = []  # why each message dropped was, for the tests
        self._open: set[_Connection] = set()
        self.closed = False
        server.newConnection.connect(self._connections)

    def take(self) -> list[Request]:
        got, self.requests = self.requests, []
        return got

    def close(self) -> None:
        """Stop listening and end every connection still open; a second call does nothing."""
        if self.closed:
            return
        self.closed = True
        for connection in list(self._open):
            connection.end(None, abort=True)
        self.server.newConnection.disconnect(self._connections)
        self.server.close()

    def _connections(self) -> None:
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            if socket is not None:
                socket.setParent(None)  # its lifetime is its connection's (_Connection.end)
                self._open.add(_Connection(self, socket))

    def _accept(self, request: Request) -> None:
        self.requests.append(request)
        self.arrived.emit()

    def _drop(self, why: str) -> None:
        self.dropped.append(why)
        _log.warning("A request handed to the viewer was dropped: %s", why)


class _Connection:
    """One connection to the :class:`Server`: the hello with the viewer's process id, then
    one request line, read within the server's time, and the answer. :meth:`end` lets go
    of its signals before its socket goes, so nothing is called on a socket being
    destroyed."""

    def __init__(self, owner: Server, socket: QLocalSocket) -> None:
        self.owner = owner
        self.socket = socket
        self.buffer = bytearray()
        self.done = False
        self.timer = QTimer()
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._late)
        socket.readyRead.connect(self._read)
        socket.disconnected.connect(self._gone)
        self.timer.start(owner.request_ms)
        socket.write(encode({"v": VERSION, "pid": os.getpid()}))
        socket.flush()

    def end(self, why: str | None = None, *, ok: bool | None = None, abort: bool = False) -> None:
        """Answer (``ok`` True or False; None: say nothing), close, and with ``why`` log the
        drop."""
        if self.done:
            return
        self.done = True
        self.owner._open.discard(self)
        self.timer.stop()
        socket = self.socket
        for signal, slot in ((socket.readyRead, self._read), (socket.disconnected, self._gone)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        if why is not None:
            self.owner._drop(why)
        if ok is not None:
            socket.write(encode({"v": VERSION, "ok": ok}))
            socket.flush()
        if why is not None or abort:
            socket.abort()
        else:
            socket.disconnectFromServer()
        socket.deleteLater()

    def _late(self) -> None:
        self.end("no request in the time allowed")

    def _read(self) -> None:
        if self.done:
            return
        self.buffer.extend(bytes(self.socket.readAll().data()))
        end = self.buffer.find(b"\n")
        if end < 0:
            if len(self.buffer) >= MAX_MESSAGE:
                self.end("a message larger than the size allowed")
            return
        request, why = parse_request(bytes(self.buffer[:end]))
        if request is None:
            self.end(why or "a message that cannot be read", ok=False)
            return
        self.end(ok=True)
        self.owner._accept(request)

    def _gone(self) -> None:
        """Closed by the other side before a request: a launch that only looked."""
        self.end(None)


def listen(name: str) -> QLocalServer | None:
    """A local server listening on ``name`` for this user alone, or None. A socket file
    left by a viewer that crashed (not on Windows, where a pipe ends with its process) is
    removed first: call it only once no server answered on ``name``."""
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    if server.listen(name):
        return server
    if server.serverError() == QAbstractSocket.SocketError.AddressInUseError:
        QLocalServer.removeServer(name)
        if server.listen(name):
            return server
    _log.warning("The viewer could not listen for requests: %s", server.errorString())
    return None


# --------------------------------------------------------------------------- the launch
def allow_foreground(pid: int) -> None:
    """Let process ``pid`` bring its window forward (Windows; nothing elsewhere)."""
    if sys.platform != "win32" or not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return
    try:
        import ctypes

        ctypes.windll.user32.AllowSetForegroundWindow(pid)  # type: ignore[attr-defined]
    except Exception:
        pass


def exchange(
    name: str, request: Request | None, *, connect_ms: int = CONNECT_MS, answer_ms: int = ANSWER_MS
) -> str:
    """Hand ``request`` to the server ``name``: :data:`DELIVERED` once it said yes,
    :data:`NOBODY` when nothing could be connected to, :data:`NO_ANSWER` when a server
    connected but did not take it in time. With no ``request`` this only looks: DELIVERED
    means a server answered. Events are handled meanwhile, so a server in this process
    (the tests) answers too."""
    socket = QLocalSocket()
    loop = QEventLoop()
    timer = QTimer()
    timer.setSingleShot(True)
    state: dict[str, Any] = {"stage": "connect", "result": NOBODY, "buffer": b"", "done": False}

    def end(result: str | None = None) -> None:
        if result is not None:
            state["result"] = result
        state["done"] = True
        timer.stop()
        loop.quit()

    def connected() -> None:
        state["stage"] = "hello"
        state["result"] = NO_ANSWER
        timer.start(answer_ms)

    def read() -> None:
        state["buffer"] += bytes(socket.readAll().data())
        if len(state["buffer"]) >= MAX_MESSAGE:
            end(NO_ANSWER)
            return
        while b"\n" in state["buffer"] and not state["done"]:
            line, _, state["buffer"] = state["buffer"].partition(b"\n")
            message = _answer(line)
            if message is None:
                end(NO_ANSWER)
            elif state["stage"] == "hello":
                if request is None:
                    end(DELIVERED)
                    return
                allow_foreground(message.get("pid"))
                socket.write(encode(request.message()))
                socket.flush()
                state["stage"] = "answer"
            else:
                end(DELIVERED if message.get("ok") is True else NO_ANSWER)

    socket.connected.connect(connected)
    socket.readyRead.connect(read)
    socket.errorOccurred.connect(lambda _e: end())
    socket.disconnected.connect(lambda: end())
    timer.timeout.connect(lambda: end())
    timer.start(connect_ms)
    socket.connectToServer(name)
    if not state["done"]:
        loop.exec()
    timer.stop()
    for signal in (socket.connected, socket.readyRead, socket.errorOccurred, socket.disconnected):
        try:
            signal.disconnect()
        except (RuntimeError, TypeError):
            pass
    socket.abort()
    return state["result"]


@dataclass
class Claim:
    """What a launch is: :data:`HANDED` (its request is with the running viewer: exit),
    :data:`SERVE` (it is the viewer, and :attr:`server` takes the others' requests) or
    :data:`ALONE` (a window of its own that serves nobody)."""

    kind: str
    server: Server | None = None


def _pause(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def claim(
    request: Request | None,
    *,
    name: str | None = None,
    claim_ms: int = CLAIM_MS,
    answer_ms: int = ANSWER_MS,
) -> Claim:
    """Hand ``request`` to the running viewer, or become the viewer. With no ``request``
    (a launch from the Start menu) a viewer already running is left to serve and this one
    is a window of its own. Needs a :class:`QCoreApplication`."""
    assert QCoreApplication.instance() is not None
    name = name or server_name()
    lock = QLockFile(lock_path(name))
    lock.setStaleLockTime(0)  # stale only once its process has ended
    clock = QElapsedTimer()
    clock.start()
    found = HANDED if request is not None else ALONE
    while True:
        got = exchange(name, request, answer_ms=answer_ms)
        if got == DELIVERED:
            return Claim(found)
        if got == NO_ANSWER:
            return Claim(ALONE)
        if lock.tryLock(0):
            try:
                got = exchange(name, request, answer_ms=answer_ms)  # one may have just started
                if got == DELIVERED:
                    return Claim(found)
                if got == NO_ANSWER:
                    return Claim(ALONE)
                server = listen(name)
                return Claim(SERVE, Server(server)) if server is not None else Claim(ALONE)
            finally:
                lock.unlock()
        if clock.elapsed() > claim_ms:
            _log.warning("No viewer answered and another launch held the lock: opening a window of its own")
            return Claim(ALONE)
        _pause(PAUSE_MS)


__all__ = [
    "ALONE",
    "Claim",
    "DELIVERED",
    "HANDED",
    "MAX_MESSAGE",
    "NOBODY",
    "NO_ANSWER",
    "Request",
    "SERVE",
    "Server",
    "claim",
    "encode",
    "exchange",
    "listen",
    "lock_path",
    "parse_request",
    "server_name",
]
