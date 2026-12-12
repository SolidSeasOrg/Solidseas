"""The Windows guard against a test that hangs past pytest-timeout's limit (``hangguard``).

pytest-timeout's thread cannot run while another thread keeps the interpreter lock,
so the first test keeps it, in kernel32's ``Sleep`` called through ``ctypes.PyDLL``.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="the guard is for Windows, where pytest-timeout has only a thread"
)

SCRIPT = """
import ctypes, sys, time
sys.path.insert(0, {tests!r})
import hangguard
stop = hangguard.watch(0.5, 2.0)
{body}
"""


def _run(tmp_path: Path, body: str) -> tuple[subprocess.CompletedProcess, float]:
    env = dict(os.environ, SOLIDSEAS_TEST_HANG_DIR=str(tmp_path))
    script = SCRIPT.format(tests=str(Path(__file__).parent), body=body)
    t0 = time.monotonic()
    proc = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, timeout=60)
    return proc, time.monotonic() - t0


def test_a_process_that_keeps_the_interpreter_lock_has_its_stacks_written_and_is_ended(tmp_path):
    proc, took = _run(tmp_path, "ctypes.PyDLL('kernel32').Sleep(30000)\nprint('woke')")
    assert proc.returncode != 0 and b"woke" not in proc.stdout and took < 20
    (dump,) = tmp_path.glob("hang-*.txt")
    assert 'File "<string>", line 6' in dump.read_text(encoding="utf-8")


def test_a_process_that_stops_the_watch_in_time_is_left_alone(tmp_path):
    proc, _ = _run(tmp_path, "time.sleep(0.1)\nstop()\ntime.sleep(3)\nprint('done')")
    assert proc.returncode == 0 and b"done" in proc.stdout
    assert all(p.read_text(encoding="utf-8") == "" for p in tmp_path.glob("hang-*.txt"))
