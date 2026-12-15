"""SolidSeas Viewer Lite (``docs/LITE.md``, :mod:`solidseas.edition`): how a program knows
it is Lite, the closed machine policy, the refused internet sockets, the entry point's
refused flags, and the viewer with every module the Lite build leaves out made impossible
to import, as the build makes them.

The viewer's test runs in a process of its own, offscreen, with an import hook that refuses
each module ``LITE_LEFT_OUT`` in ``packaging/SolidSeasViewer.spec`` names: what would fail in
the built program fails here first, on any platform. Nothing here reaches a network.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from solidseas import edition, policy

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SPEC = ROOT / "packaging" / "SolidSeasViewer.spec"
ISS = ROOT / "packaging" / "SolidSeas.iss"

try:
    import PySide6.QtWidgets  # noqa: F401

    HAVE_QT = True
except ImportError:  # pragma: no cover - CI installs no PySide6
    HAVE_QT = False

needs_qt = pytest.mark.skipif(not HAVE_QT, reason="PySide6 is not installed")


def left_out() -> list[str]:
    """``LITE_LEFT_OUT`` as the spec has it."""
    text = SPEC.read_text(encoding="utf-8")
    m = re.search(r"^LITE_LEFT_OUT = (\[.*?^\])", text, re.S | re.M)
    assert m, "the spec has no LITE_LEFT_OUT"
    return ast.literal_eval(m.group(1))


def run(code: str, tmp_path: Path, *, lite: bool = True, timeout: float = 120) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "SOLIDSEAS_"))}
    env["PYTHONPATH"] = str(SRC)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["HOME"] = env["APPDATA"] = env["LOCALAPPDATA"] = str(tmp_path)
    env["XDG_CONFIG_HOME"] = env["XDG_CACHE_HOME"] = str(tmp_path)
    if lite:
        env["SOLIDSEAS_EDITION"] = "lite"
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


@pytest.fixture
def full_edition():
    yield
    edition.set_for_tests(False)


# --------------------------------------------------------------------------- the edition
def test_a_source_checkout_is_the_full_edition_unless_the_variable_says_lite(tmp_path):
    say = "from solidseas import edition; print(edition.EDITION, edition.product_name())"
    full = run(say, tmp_path, lite=False)
    lite = run(say, tmp_path)
    assert full.stdout.split()[0] == "full", full.stderr
    assert lite.stdout.strip() == "lite SolidSeas Viewer Lite", lite.stderr


def test_a_frozen_build_ignores_the_variable_and_reads_only_its_marker(tmp_path):
    code = """
        import sys
        sys.frozen = True
        from solidseas import edition
        print(edition.EDITION)
    """
    assert run(code, tmp_path).stdout.strip() == "full"


def test_the_marker_file_makes_a_build_lite_whatever_the_variable_says(tmp_path):
    pkg = tmp_path / "pkg" / "solidseas"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "edition.py").write_text((SRC / "solidseas" / "edition.py").read_text(encoding="utf-8"))
    (pkg / "EDITION").write_text("lite\n", encoding="ascii")
    code = f"""
        import sys
        sys.frozen = True
        sys.path.insert(0, {str(tmp_path / "pkg")!r})
        from solidseas import edition
        print(edition.EDITION)
    """
    assert run(code, tmp_path, lite=False).stdout.strip() == "lite"
    (pkg / "EDITION").write_text("something else\n", encoding="ascii")
    assert run(code, tmp_path).stdout.strip() == "full"


def test_lite_reads_the_policy_as_closed_whatever_the_reader_says(full_edition):
    policy.set_reader(lambda: policy.NO_POLICY)
    try:
        assert policy.current() == policy.NO_POLICY
        edition.set_for_tests(True)
        p = policy.current()
        assert p is policy.LITE_POLICY
        assert p.automatic_disabled and p.local_only and p.images_disabled
        assert p.extensions_disabled and p.allowed_extensions == () and p.updates_disabled
        assert p.locked and p.error is None
    finally:
        policy.set_reader(None)


# --------------------------------------------------------------------------- no internet socket
def test_lite_refuses_internet_sockets_and_name_lookups_but_not_pipes(tmp_path):
    code = """
        import json, os, socket
        from solidseas import edition
        edition.forbid_network()
        edition.forbid_network()  # a second call does nothing
        out = {}
        for name, call in [
            ("inet", lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM)),
            ("inet6", lambda: socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)),
            ("getaddrinfo", lambda: socket.getaddrinfo("localhost", 80)),
            ("gethostbyname", lambda: socket.gethostbyname("localhost")),
            ("create_connection", lambda: socket.create_connection(("127.0.0.1", 9))),
        ]:
            try:
                call()
                out[name] = "allowed"
            except edition.NetworkRefused as exc:
                out[name] = "refused: " + str(exc)
        r, w = os.pipe()
        os.write(w, b"x")
        out["pipe"] = os.read(r, 1).decode()
        if hasattr(socket, "AF_UNIX"):
            a, b = socket.socketpair(socket.AF_UNIX)
            a.sendall(b"y")
            out["unix"] = b.recv(1).decode()
        print(json.dumps(out))
    """
    done = run(code, tmp_path)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    for name in ("inet", "inet6", "getaddrinfo", "gethostbyname", "create_connection"):
        assert out[name] == "refused: SolidSeas Viewer Lite opens no network connection", name
    assert out["pipe"] == "x"
    assert out.get("unix", "y") == "y"


def test_the_entry_point_guards_every_process_before_freeze_support():
    text = (SRC / "solidseas_app" / "__main__.py").read_text(encoding="utf-8")
    main_block = text.split('if __name__ == "__main__":', 1)[1]
    assert main_block.index("guard()") < main_block.index("freeze_support()")


@pytest.mark.parametrize("flag", ["--assistant", "--assistant-child", "--mcp", "--cli", "--set-policy"])
def test_lite_refuses_the_flags_whose_code_it_does_not_carry(tmp_path, flag):
    code = f"""
        import sys
        sys.argv = ["SolidSeasViewerLite", {flag!r}, "anything"]
        import runpy
        runpy.run_path({str(SRC / "solidseas_app" / "__main__.py")!r}, run_name="__main__")
    """
    done = run(code, tmp_path)
    assert done.returncode == 2
    assert done.stderr.strip() == f"{flag} is not in SolidSeas Viewer Lite."


# --------------------------------------------------------------------------- the build
def test_the_spec_leaves_out_the_parts_lite_does_not_carry():
    names = left_out()
    for needed in (
        "solidseas_app.assistant",
        "solidseas_app.gridfinity",
        "solidseas_app.online",
        "solidseas_app.update",
        "solidseas_app.viewer.updates",
        "solidseas_app.viewer.connectorsvc",
        "solidseas_app.viewer.connectorpage",
        "solidseas_app.viewer.extensionsdialog",
        "solidseas_app.extensions.download",
        "solidseas.ai",
        "solidseas.serve",
        "solidseas.mcpwire",
        "ssl",
        "truststore",
        "http.client",
        "urllib.request",
    ):
        assert needed in names, needed
    text = SPEC.read_text(encoding="utf-8")
    assert 'excludes=EXCLUDES + (LITE_LEFT_OUT if LITE else [])' in text
    assert 'raise SystemExit(f"Not built: SolidSeas Viewer Lite would carry' in text
    assert '("solidseas/EDITION", MARKER, "DATA")' in text


def test_the_lite_installer_is_a_product_of_its_own_for_all_users():
    text = ISS.read_text(encoding="utf-8")
    lite = text.split("#ifdef Lite", 2)
    assert '#define AppName "SolidSeas Viewer Lite"' in text
    assert "AppId={{CE7F96DE-4618-4D58-A3A5-4A35F049F704}" in text
    assert "AppId={{E5DE8A19-905E-4947-9398-EB4442E16FAE}" in text  # the full edition's, unchanged
    block = text.split("#ifdef Lite\n; For all users", 1)[1].split("#else", 1)[0]
    assert "PrivilegesRequired=admin" in block
    assert "PrivilegesRequiredOverridesAllowed" not in block
    assert len(lite) == 3


# --------------------------------------------------------------------------- the viewer
@needs_qt
def test_the_lite_viewer_runs_without_any_module_the_build_leaves_out(tmp_path):
    folder = tmp_path / "Parts"
    folder.mkdir()
    (folder / "box.stl").write_text(
        "solid box\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\n"
        "endloop\nendfacet\nendsolid box\n",
        encoding="ascii",
    )
    code = f"""
        import importlib.abc, json, sys, time
        LEFT_OUT = {left_out()!r}

        class Refuse(importlib.abc.MetaPathFinder):
            def find_spec(self, name, path=None, target=None):
                if any(name == m or name.startswith(m + ".") for m in LEFT_OUT):
                    raise ModuleNotFoundError(f"No module named {{name!r}} (left out of Lite)", name=name)
                return None

        sys.meta_path.insert(0, Refuse())
        from solidseas import edition
        edition.forbid_network()
        from PySide6.QtWidgets import QApplication
        app = QApplication([])
        from solidseas_app.viewer.settings import SettingsStore
        from solidseas_app.viewer.window import MainWindow, NETWORK_LITE, TITLE

        w = MainWindow(SettingsStore({str(tmp_path / "SolidSeas" / "Viewer.ini")!r}))
        w.show()
        w.open_path({str(folder)!r})
        end = time.monotonic() + 60
        while w.model.rowCount() < 1 and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        settings = w.open_settings()
        app.processEvents()
        pages = [settings.nav.topLevelItem(i).text(0) for i in range(settings.nav.topLevelItemCount())]
        settings.apply()
        out = dict(
            title=TITLE,
            menus=[a.text() for a in w.menuBar().actions()],
            toolbar=[a.iconText() for a in w.toolbar.actions() if a.iconText()],
            settings_menu=[a.text() for a in w.settings_menu.actions() if a.text()],
            help=[a.text() for a in w.help_menu.actions() if a.text()],
            pages=pages,
            updates=w.updates is None,
            connector=w.connector is None,
            assistant=w.open_assistant() is None,
            ai=w.open_ai_settings() is None,
            rows=w.model.rowCount(),
            network=NETWORK_LITE,
            imported=sorted(n for n in sys.modules if any(n == m or n.startswith(m + ".") for m in LEFT_OUT)),
        )
        settings.close()
        w.shutdown()
        print("RESULT " + json.dumps(out))
    """
    done = run(code, tmp_path, timeout=180)
    lines = [ln for ln in done.stdout.splitlines() if ln.startswith("RESULT ")]
    assert lines, done.stdout + done.stderr
    out = json.loads(lines[-1][len("RESULT ") :])
    assert out["title"].startswith("SolidSeas Viewer Lite (preview ")
    assert "&Tools" not in out["menus"]
    assert "Assistant" not in out["toolbar"]
    assert not any("AI" in t for t in out["settings_menu"])
    assert not any("Update" in t for t in out["help"])
    assert "&About SolidSeas Viewer Lite" in out["help"]
    assert not {"AI Assistant", "Extensions", "Connector"} & set(out["pages"])
    assert {"General", "3D View"} <= set(out["pages"])
    assert out["updates"] and out["connector"] and out["assistant"] and out["ai"]
    assert out["rows"] >= 1
    assert out["imported"] == []
    assert "never contacts the network" in out["network"]


@needs_qt
def test_the_full_viewer_still_has_everything_lite_leaves_out(tmp_path):
    code = f"""
        import json
        from PySide6.QtWidgets import QApplication
        app = QApplication([])
        from solidseas_app.viewer.settings import SettingsStore
        from solidseas_app.viewer.window import MainWindow, TITLE

        w = MainWindow(SettingsStore({str(tmp_path / "SolidSeas" / "Viewer.ini")!r}))
        settings = w.open_settings()
        pages = [settings.nav.topLevelItem(i).text(0) for i in range(settings.nav.topLevelItemCount())]
        out = dict(
            title=TITLE,
            menus=[a.text() for a in w.menuBar().actions()],
            pages=pages,
            updates=w.updates is not None,
            connector=w.connector is not None,
        )
        settings.close()
        w.shutdown()
        print("RESULT " + json.dumps(out))
    """
    done = run(code, tmp_path, lite=False, timeout=180)
    lines = [ln for ln in done.stdout.splitlines() if ln.startswith("RESULT ")]
    assert lines, done.stdout + done.stderr
    out = json.loads(lines[-1][len("RESULT ") :])
    assert out["title"].startswith("SolidSeas Viewer (preview ")
    assert "&Tools" in out["menus"]
    assert {"AI Assistant", "Extensions", "Connector"} <= set(out["pages"])
    assert out["updates"] and out["connector"]
