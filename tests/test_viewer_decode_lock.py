"""The viewer decodes images in its worker threads while its UI thread paints.

Qt finds an image's format under a lock of its own, reading the device as it does, and a
``QBuffer`` made in Python takes the interpreter lock on the first call of each of its
methods. With PySide6 6.12.1, a worker decoding from such a buffer deadlocked against the
UI thread loading an image as it painted, which holds the interpreter lock and waits for
Qt's. On the hosted Windows runner the viewer's self-test hung so in its screenshots
(``workers._decode`` now reads a buffer Qt makes). The check runs in a process of its
own, so a deadlock fails it instead of holding the run.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError:
    HAVE_QT = False
else:
    HAVE_QT = True

pytestmark = pytest.mark.skipif(not HAVE_QT, reason="PySide6 is not installed: the viewer is not tested")

SRC = Path(__file__).resolve().parent.parent / "src"
SECONDS = 6.0  # PySide6 6.12.1 deadlocked well within this on a Windows VM

CHILD = r"""
import os, sys, tempfile, threading, time
sys.path.insert(0, sys.argv[1])
from PySide6.QtCore import QBuffer, QIODevice, QSize
from PySide6.QtGui import QIcon, QImage, QPixmap, QPixmapCache
from PySide6.QtWidgets import QApplication, QPushButton
app = QApplication([])
from solidseas_app.viewer import workers

img = QImage(400, 300, QImage.Format.Format_RGB32)
img.fill(0x336699)
buf = QBuffer()
buf.open(QIODevice.OpenModeFlag.WriteOnly)
img.save(buf, "PNG")
data = bytes(buf.data())
folder = tempfile.mkdtemp()
files = []
for i in range(20):
    files.append(os.path.join(folder, f"icon{i}.png"))
    img.save(files[-1], "PNG")
decoded = [0]
stop = threading.Event()

def decode():
    while not stop.is_set():
        workers.thumbnail(data, (96, 72))
        workers.preview_image(data)
        decoded[0] += 1

threads = [threading.Thread(target=decode) for _ in range(3)]
for t in threads:
    t.start()
loads, end = 0, time.monotonic() + float(sys.argv[2])
while time.monotonic() < end:
    path = files[loads % len(files)]
    QPixmapCache.clear()
    if loads % 2:
        QPixmap(path)  # an image loaded on the UI thread
    else:
        button = QPushButton(QIcon(path), "Open")  # an icon painted for the first time
        button.setIconSize(QSize(32, 32))
        button.grab()
    loads += 1
stop.set()
for t in threads:
    t.join()
print(f"ok {decoded[0]} {loads}", flush=True)
"""


def test_decoding_in_workers_never_deadlocks_with_the_ui_thread_loading_images(tmp_path):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    proc = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(SRC), str(SECONDS)],
        env=env,
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        out, err = proc.communicate(timeout=SECONDS + 90)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        pytest.fail("a worker's decode and the UI thread's image load deadlocked")
    lines = out.decode(errors="replace").split()
    assert proc.returncode == 0 and lines[:1] == ["ok"], err.decode(errors="replace")[-2000:]
    decoded, loads = int(lines[1]), int(lines[2])
    assert decoded > 0 and loads > 0
