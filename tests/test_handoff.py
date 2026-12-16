"""One viewer for many files (``solidseas_app.viewer.handoff``): a launch hands its request
to the viewer running, over Qt's local server, and exits; a launch that finds none becomes
the viewer; launches at the same instant make one viewer between them; and whatever does
not look like a request is dropped and logged. The servers and clients of a test run in
this process, the race's in processes of their own, all under names of their own."""

import json
import logging
import os
import subprocess
import sys
import textwrap
import time
import uuid
from pathlib import Path

import pytest

try:
    from PySide6.QtCore import QEventLoop, QLockFile, QTimer
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
except ImportError:
    pytest.skip("PySide6 is not installed", allow_module_level=True)

from solidseas_app.viewer import handoff as h

ROOT = Path(__file__).resolve().parent.parent
PART = os.path.abspath(os.path.join(os.sep, "parts", "bracket.sldprt"))


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from solidseas_app.viewer.app import use_system_fonts

    use_system_fonts()
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture
def name(app):
    """A server name of the test's own, and its lock file gone afterwards."""
    made = f"SolidSeasTest-{uuid.uuid4().hex[:12]}"
    yield made
    QLocalServer.removeServer(made)
    try:
        os.remove(h.lock_path(made))
    except FileNotFoundError:
        pass


def _spin(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _send_raw(name: str, payload: bytes, *, wait_ms: int = 3000) -> bytes:
    """Connect to ``name``, send ``payload`` as it is, and return what came back before the
    server closed the connection."""
    socket = QLocalSocket()
    got = bytearray()
    loop = QEventLoop()
    socket.readyRead.connect(lambda: got.extend(bytes(socket.readAll().data())))
    socket.disconnected.connect(loop.quit)
    socket.connected.connect(lambda: (socket.write(payload), socket.flush()))
    QTimer.singleShot(wait_ms, loop.quit)
    socket.connectToServer(name)
    loop.exec()
    socket.abort()
    return bytes(got)


def test_a_request_must_be_a_small_json_line_naming_a_known_action_and_an_absolute_path():
    good = h.encode({"v": 1, "action": "print", "path": PART})[:-1]
    request, why = h.parse_request(good)
    assert request == h.Request("print", os.path.normpath(PART)) and why is None
    bad = {
        b"": "not a JSON object",
        b"not json": "not a JSON object",
        b"[1, 2]": "not a JSON object",
        b"[" * 5000: "not a JSON object",
        json.dumps({"v": 1, "action": "print", "path": PART, "x": 1}).encode(): "other keys",
        json.dumps({"v": 2, "action": "print", "path": PART}).encode(): "another version",
        json.dumps({"v": True, "action": "print", "path": PART}).encode(): "another version",
        json.dumps({"v": 1, "action": "delete", "path": PART}).encode(): "an action that is not",
        json.dumps({"v": 1, "action": 3, "path": PART}).encode(): "an action that is not",
        json.dumps({"v": 1, "action": "open", "path": "bracket.sldprt"}).encode(): "not absolute",
        json.dumps({"v": 1, "action": "open", "path": ""}).encode(): "no path",
        json.dumps({"v": 1, "action": "open", "path": 7}).encode(): "no path",
        json.dumps({"v": 1, "action": "open", "path": PART + "\n.stl"}).encode(): "control character",
        json.dumps({"v": 1, "action": "open", "path": "\\\\.\\PhysicalDrive0"}).encode(): "device path",
        json.dumps({"v": 1, "action": "open", "path": "//?/C:/x.stl"}).encode(): "device path",
        json.dumps({"v": 1, "action": "open", "path": "/" + "a" * h.MAX_PATH}).encode(): "too long",
        b"\xff\xfe": "not a JSON object",
        b" " * h.MAX_MESSAGE + b"{}": "not a JSON object",
    }
    for line, words in bad.items():
        request, why = h.parse_request(line)
        assert request is None and words in why, (line[:60], why)


def test_names_are_per_edition_and_stay_the_same():
    full, lite = h.server_name(lite=False), h.server_name(lite=True)
    assert full.startswith("SolidSeasViewer-") and lite.startswith("SolidSeasViewerLite-")
    assert full.split("-")[1] == lite.split("-")[1] and full == h.server_name(lite=False)
    assert h.lock_path(full).endswith(f"{full}.lock") and h.lock_path(full) != h.lock_path(lite)


def test_with_no_viewer_running_the_launch_becomes_the_viewer_for_this_user_alone(name):
    first = h.claim(h.Request("open", PART), name=name)
    assert first.kind == h.SERVE and first.server is not None
    assert first.server.server.socketOptions() == QLocalServer.SocketOption.UserAccessOption
    assert first.server.take() == []  # its own request is its own, not handed to itself
    first.server.close()


def test_a_second_launch_hands_its_request_over_and_a_plain_one_leaves_the_viewer_serving(name):
    viewer = h.claim(None, name=name)
    assert viewer.kind == h.SERVE
    arrived = []
    viewer.server.arrived.connect(lambda: arrived.append(1))
    for action in ("print", "copy-bom"):
        assert h.claim(h.Request(action, PART), name=name).kind == h.HANDED
    assert viewer.server.take() == [h.Request("print", PART), h.Request("copy-bom", PART)]
    assert arrived == [1, 1]
    assert h.claim(None, name=name).kind == h.ALONE  # a second window from the Start menu
    assert viewer.server.take() == [] and viewer.server.dropped == []  # it only looked
    viewer.server.close()
    assert h.exchange(name, None) == h.NOBODY


def test_what_is_not_a_request_is_dropped_logged_and_answered_no(name, caplog):
    server = h.Server(h.listen(name))
    caplog.set_level(logging.WARNING, logger=h.__name__)
    hello = json.loads(_send_raw(name, b"").split(b"\n")[0])
    assert hello["v"] == 1 and hello["pid"] == os.getpid()
    for payload in (
        b"not json\n",
        json.dumps({"v": 1, "action": "format-disk", "path": PART}).encode() + b"\n",
        json.dumps({"v": 1, "action": "open", "path": "relative.stl"}).encode() + b"\n",
    ):
        answer = _send_raw(name, payload).split(b"\n")
        assert json.loads(answer[1]) == {"v": 1, "ok": False}, payload
    _send_raw(name, b"x" * (h.MAX_MESSAGE + 100))  # no line end in sight: cut off
    assert server.take() == []
    assert len(server.dropped) == 4 and "larger than the size allowed" in server.dropped[-1]
    assert sum("was dropped" in r.getMessage() for r in caplog.records) == 4
    server.close()


def test_a_connection_that_sends_nothing_in_time_is_cut_off(name):
    server = h.Server(h.listen(name), request_ms=200)
    socket = QLocalSocket()
    socket.connectToServer(name)
    assert socket.waitForConnected(1000)
    _spin(600)
    assert server.dropped == ["no request in the time allowed"]
    socket.abort()
    server.close()


def test_a_viewer_that_never_answers_is_left_alone(name):
    silent = QLocalServer()
    assert silent.listen(name)  # takes connections and says nothing
    started = time.monotonic()
    assert h.claim(h.Request("open", PART), name=name, answer_ms=300).kind == h.ALONE
    assert time.monotonic() - started < 5
    silent.close()


@pytest.mark.skipif(os.name == "nt", reason="a pipe ends with its process on Windows")
def test_a_socket_file_left_by_a_viewer_that_crashed_is_taken_over(name):
    import socket as pysocket

    path = os.path.join(h.QDir.tempPath(), name)
    stale = pysocket.socket(pysocket.AF_UNIX, pysocket.SOCK_STREAM)
    stale.bind(path)  # bound, never listening: what a crashed viewer leaves
    stale.close()
    assert os.path.exists(path) and h.exchange(name, None) == h.NOBODY
    got = h.claim(h.Request("open", PART), name=name)
    assert got.kind == h.SERVE
    assert h.claim(h.Request("print", PART), name=name).kind == h.HANDED
    assert got.server.take() == [h.Request("print", PART)]
    got.server.close()


def test_a_launch_waiting_on_another_s_lock_hands_over_to_it_rather_than_serving(name):
    """The race in one process: another launch holds the lock while it starts its server;
    this one waits, then finds that server and hands its request to it."""
    other = QLockFile(h.lock_path(name))
    assert other.tryLock(0)
    started = {}

    def become_the_viewer() -> None:
        started["server"] = h.Server(h.listen(name))
        other.unlock()

    QTimer.singleShot(300, become_the_viewer)
    got = h.claim(h.Request("print", PART), name=name)
    assert got.kind == h.HANDED and got.server is None
    assert started["server"].take() == [h.Request("print", PART)]
    started["server"].close()


def test_a_lock_that_is_never_let_go_ends_in_a_window_of_its_own(name):
    other = QLockFile(h.lock_path(name))
    assert other.tryLock(0)
    try:
        assert h.claim(h.Request("open", PART), name=name, claim_ms=300).kind == h.ALONE
    finally:
        other.unlock()


LAUNCH = textwrap.dedent(
    """
    import json, sys, time
    from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
    if sys.argv[4] == "lite":
        from solidseas import edition
        edition.forbid_network()
        import socket
        try:
            socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        except PermissionError:
            pass
        else:
            raise SystemExit("the guard let an internet socket through")
    app = QCoreApplication([])
    from solidseas_app.viewer import handoff as h
    name, path, start = sys.argv[1], sys.argv[2], float(sys.argv[3])
    while time.time() < start:
        time.sleep(0.001)
    got = h.claim(h.Request("open", path), name=name)
    out = {"kind": got.kind}
    if got.server is not None:
        loop = QEventLoop()
        QTimer.singleShot(int(sys.argv[5]), loop.quit)
        loop.exec()
        out["got"] = [r.path for r in got.server.take()]
        got.server.close()
    print(json.dumps(out))
    """
)


def _launch(name: str, path: str, start: float, *, lite: bool = False, serve_ms: int = 4000):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), os.environ.get("PYTHONPATH", "")])}
    env["QT_QPA_PLATFORM"] = "offscreen"
    return subprocess.Popen(
        [sys.executable, "-c", LAUNCH, name, path, repr(start), "lite" if lite else "full", str(serve_ms)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )


def test_launches_at_the_same_instant_make_one_viewer_that_gets_every_request(name):
    """Five files chosen in File Explorer start five launches at once: one becomes the
    viewer, the other four hand their files to it, and no request is lost."""
    start = time.time() + 2.0
    paths = [os.path.abspath(os.path.join(os.sep, "parts", f"p{i}.stl")) for i in range(5)]
    launches = [_launch(name, p, start) for p in paths]
    outs = []
    for launch in launches:
        out, err = launch.communicate(timeout=60)
        assert launch.returncode == 0, err
        outs.append(json.loads(out.strip().splitlines()[-1]))
    servers = [(p, o) for p, o in zip(paths, outs, strict=True) if o["kind"] == h.SERVE]
    assert len(servers) == 1, outs
    own, served = servers[0]
    assert sorted(served["got"]) == sorted(p for p in paths if p != own)
    assert sorted(o["kind"] for o in outs) == [h.HANDED] * 4 + [h.SERVE]


def test_lite_carries_no_qtnetwork_and_its_viewer_never_loads_it():
    """The Lite build leaves QtNetwork and the handoff out and stops if either would be
    carried; the viewer's window and the right-click queue load neither."""
    spec = (ROOT / "packaging" / "SolidSeasViewer.spec").read_text(encoding="utf-8")
    left_out = spec.split("LITE_LEFT_OUT = [", 1)[1].split("\n]", 1)[0]
    assert '"solidseas_app.viewer.handoff"' in left_out and '"PySide6.QtNetwork"' in left_out
    assert 'QT_MODULES_UNUSED.append("QtNetwork")' in spec.split("if LITE:", 1)[1]
    assert "qt6network" in spec.split("    if qt_network:", 1)[0].rsplit("qt_network = sorted(", 1)[1]
    code = (
        "import sys; import solidseas_app.viewer.app, solidseas_app.viewer.window, "
        "solidseas_app.viewer.contextactions; "
        "bad = [m for m in ('PySide6.QtNetwork', 'solidseas_app.viewer.handoff') if m in sys.modules]; "
        "print(bad)"
    )
    env = dict(os.environ, SOLIDSEAS_EDITION="lite", QT_QPA_PLATFORM="offscreen")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().splitlines()[-1] == "[]"


def test_of_qt_s_network_module_only_the_local_server_and_socket_are_used():
    """The full edition carries QtNetwork for the handoff's pipe alone (packaging/SolidSeasViewer.spec
    leaves its TLS and network information plugins out); nothing else of it is used, so
    nothing in the program opens a socket of Qt's to another machine."""
    import re

    used = set()
    for path in (ROOT / "src").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r"from PySide6\.QtNetwork import ([^\n]+)", text):
            used |= {n.strip() for n in m.group(1).split(",")}
        assert not re.search(r"import PySide6\.QtNetwork|QtNetwork\.\w", text), path
    assert used == {"QAbstractSocket", "QLocalServer", "QLocalSocket"}
    spec = (ROOT / "packaging" / "SolidSeasViewer.spec").read_text(encoding="utf-8")
    assert '"QtNetwork",' not in spec.split("QT_MODULES_UNUSED = [", 1)[1].split("]", 1)[0]
    assert "plugins/(tls|networkinformation)/" in spec
