"""SolidCraft as an extension (``solidseas_app.extensions.solidcraft``), and the MCP helper it
runs on (:class:`solidseas.helpers.McpHelper`), against a stand-in MCP server
(``tests/mcp_fake.py``). ``SOLIDSEAS_SOLIDCRAFT_CLI`` naming a real ``solidcraft-cli`` adds a
check against it."""

import json
import os
import sys
from pathlib import Path

import pytest

from solidseas.helpers import HelperError, HelperRequestError, McpHelper
from solidseas_app.assistant.mcp_server import McpServer
from solidseas_app.extensions import solidcraft as S

FAKE = Path(__file__).resolve().parent / "mcp_fake.py"


def fake(*extra: str) -> McpHelper:
    return McpHelper([sys.executable, str(FAKE), *extra], label="the stand-in")


def test_an_mcp_server_starts_lists_its_tools_page_by_page_and_answers():
    with fake() as h:
        assert h.ready["protocol"] == "2025-03-26" and h.ready["server"]["name"] == "fake-mcp"
        assert [t["name"] for t in h.tools()] == ["echo", "broken", "crash_reports"]
        got = h.call("echo", {"a": 1})
        said = json.loads(got["content"][0]["text"])
        assert said["args"] == {"a": 1} and said["initialized"], "initialize is followed by its notification"
        assert got["content"][1]["type"] == "image"
        assert h.call("broken")["isError"] is True
        with pytest.raises(HelperRequestError) as caught:
            h.request("no/such", {})
        assert caught.value.code == "-32601"


def test_an_mcp_server_of_another_revision_is_refused():
    with pytest.raises(HelperError) as caught:
        fake("--version", "1999-01-01")
    assert caught.value.code == "protocol_mismatch"


def test_a_program_that_is_not_an_mcp_server_does_not_start():
    with pytest.raises(HelperError) as caught:
        McpHelper([sys.executable, "-c", "import sys; sys.stdin.read()"], ready_timeout=2)
    assert caught.value.code == "start_failed"


def test_paths_outside_the_folder_are_refused(tmp_path):
    folder = tmp_path / "SolidCraft"
    folder.mkdir()
    (tmp_path / "elsewhere").mkdir()
    S.check_paths({"path": str(folder / "part.step"), "params": {"text": "../not a path"}}, str(folder))
    link = folder / "out"
    try:
        link.symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    except OSError:  # no right to make links here
        link = None
    bad = [
        {"path": "part.step"},
        {"path": str(tmp_path / "elsewhere" / "x.step")},
        {"path": str(folder / ".." / "elsewhere" / "x.step")},
        {"path": "\\\\server\\share\\x.step"},
        {"params": {"file": str(tmp_path / "x.ttf")}},
        {"commands": [{"command": "doc.open", "params": {"path": "/etc/passwd"}}]},
    ]
    if link is not None:
        bad.append({"path": str(link / "x.step")})
    for args in bad:
        with pytest.raises(S.Refused):
            S.check_paths(args, str(folder))


def test_a_share_in_any_spelling_is_refused_before_anything_looks_at_it(tmp_path, monkeypatch):
    """A path from the chat that is not in the folder is refused by its text alone: Windows
    reads ``/\\host``, ``\\/host`` and ``\\??\\UNC\\host`` as a share too, and ``realpath`` would
    open it, sending the person's credentials to that host."""
    folder = tmp_path / "SolidCraft"
    folder.mkdir()
    touched = []

    def trap(real):
        def call(path, *a, **k):
            if "evilhost" in os.fspath(path):
                touched.append(os.fspath(path))
                raise AssertionError(f"looked at {path!r}")
            return real(path, *a, **k)

        return call

    for name in ("realpath", "exists", "lexists", "isdir", "islink"):
        monkeypatch.setattr(S.os.path, name, trap(getattr(os.path, name)))
    for name in ("stat", "lstat"):
        monkeypatch.setattr(S.os, name, trap(getattr(os, name)))
    spellings = [
        "\\\\evilhost\\share\\x.step",
        "//evilhost/share/x.step",
        "/\\evilhost\\share\\x.step",
        "\\/evilhost/share/x.step",
        "\\??\\UNC\\evilhost\\share\\x.step",
        "\\\\?\\UNC\\evilhost\\share\\x.step",
        "/evilhost/share/x.step",
    ]
    for value in spellings:
        with pytest.raises(S.Refused):
            S.check_paths({"commands": [{"params": {"out": value}}]}, str(folder))
    assert touched == []
    S.check_paths({"path": str(folder / "part.step")}, str(folder))  # the folder's own still passes


def _client(tmp_path, started=None):
    started = [] if started is None else started

    def start(folder):
        h = fake("mcp", "--allow-path", folder)
        started.append(h)
        return h

    return S.SolidCraft(start=start, folder=str(tmp_path)), started


def test_its_tools_are_named_as_solidcraft_s_and_passed_on(tmp_path):
    client, started = _client(tmp_path)
    try:
        names = [t["name"] for t in client.tools()]
        assert names == ["solidcraft_echo", "solidcraft_broken"], "crash_reports is left out"
        assert client.tools()[0]["description"] == "SolidCraft: Say it back"
        got = client.call("solidcraft_echo", {"path": str(tmp_path / "a.step")})
        said = json.loads(got["content"][0]["text"])
        # what SolidCraft says comes back with its folder as the placeholder
        assert said["args"] == {"path": os.path.join(S.PLACEHOLDER, "a.step")}
        assert said["argv"] == ["mcp", "--allow-path", S.PLACEHOLDER]
        assert got["isError"] is False and got["content"][1]["type"] == "image"
        assert client.call("solidcraft_broken", {})["isError"] is True
        for name, args in (("solidcraft_crash_reports", {}), ("solidcraft_echo", {"path": "/etc/x"})):
            with pytest.raises(S.Refused):
                client.call(name, args)
        started[0].kill("test")
        client.call("solidcraft_echo", {})
        assert len(started) == 2, "a server that ended is started again"
    finally:
        client.close()


def test_the_chat_server_lists_and_passes_on_solidcraft_s_tools_only_while_it_is_on(tmp_path):
    client, _started = _client(tmp_path)
    on = McpServer(
        lambda: None, extensions_on=lambda: frozenset({"solidcraft"}), solidcraft_factory=lambda: client
    )
    off = McpServer(lambda: None, extensions_on=lambda: frozenset(), solidcraft_factory=pytest.fail)
    try:
        listed = {
            t["name"]
            for t in on.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        }
        assert {"solidcraft_echo", "solidcraft_broken"} <= listed
        call = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "solidcraft_echo", "arguments": {}},
        }
        got = on.handle(call)["result"]
        assert got["isError"] is False and got["content"][1]["type"] == "image"
        assert "solidcraft_*" in on.instructions() and S.PLACEHOLDER in on.instructions()
        assert str(tmp_path) not in on.instructions(), "the folder's path, with the user name, stays here"
        assert not any(t["name"].startswith("solidcraft_") for t in off.tools())
        assert off.handle(call)["result"]["isError"] is True
        unknown = dict(call, params={"name": "solidcraft_nope", "arguments": {}})
        assert on.handle(unknown)["error"]["code"] == -32602
    finally:
        on.close()
        off.close()


def test_solidcraft_that_will_not_start_leaves_the_other_tools_listed(tmp_path):
    from solidseas_app.extensions import HelperRefused

    def broken():
        raise HelperRefused("solidcraft-cli.exe in SolidCraft's package is not the file it was added with")

    server = McpServer(
        lambda: None, extensions_on=lambda: frozenset({"solidcraft", "gridfinity"}), solidcraft_factory=broken
    )
    try:
        assert server.tools() and not any(t["name"].startswith("solidcraft_") for t in server.tools())
        assert "is not the file it was added with" in server._solidcraft_why
    finally:
        server.close()


class Recorded:
    """A running SolidCraft held in memory: it says the paths it was given and where the
    person's profile is, as a real one may in its answers."""

    alive = True

    def __init__(self, folder: str, home: str) -> None:
        self.folder, self.home, self.calls = folder, home, []

    def tools(self):
        return [{"name": "export", "description": f"Write a file under {self.folder}", "inputSchema": {}}]

    def call(self, name, args, timeout=None):
        self.calls.append((name, args))
        said = f"wrote {args.get('path')}; fonts in {os.path.join(self.home, 'Fonts')}"
        return {
            "content": [
                {"type": "text", "text": said},
                {"type": "text", "text": json.dumps({"file": args.get("path")})},
                {"type": "image", "data": "iVBORw==", "mimeType": "image/png"},
            ]
        }

    def close(self, timeout=None):
        pass


def test_the_chat_names_solidcraft_s_folder_by_its_placeholder_and_never_its_path(tmp_path, monkeypatch):
    """The folder is under the person's profile, so its path holds their Windows user name,
    which the chat's model is not sent (docs/MCP.md). The chat writes paths there as
    %SOLIDCRAFT%, which SolidSeas puts the folder in place of before SolidCraft sees them,
    and what SolidCraft says comes back with the folder, and the profile, as placeholders."""
    home = tmp_path / "someone"
    folder = home / "AppData" / "Local" / "SolidSeas" / "SolidCraft"
    folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    craft = Recorded(str(folder), str(home))
    client = S.SolidCraft(start=lambda f: craft, folder=str(folder))
    (tool,) = client.tools()
    assert tool["description"] == "SolidCraft: Write a file under " + S.PLACEHOLDER
    got = client.call("solidcraft_export", {"path": S.PLACEHOLDER + "/box.step"})
    assert craft.calls[-1] == ("export", {"path": str(folder / "box.step")})
    shown = os.path.join(S.PLACEHOLDER, "box.step")
    assert got["content"][0]["text"] == f"wrote {shown}; fonts in {os.path.join('%USERPROFILE%', 'Fonts')}"
    assert json.loads(got["content"][1]["text"]) == {"file": shown}
    assert got["content"][2] == {"type": "image", "data": "iVBORw==", "mimeType": "image/png"}
    assert "someone" not in json.dumps(got)
    # either separator, any case, in any key, nested; a subfolder is still the folder
    client.call("solidcraft_export", {"commands": [{"params": {"out": r"%solidcraft%\parts\a.stl"}}]})
    assert craft.calls[-1][1] == {"commands": [{"params": {"out": str(folder / "parts" / "a.stl")}}]}
    for args in ({"path": S.PLACEHOLDER + "/../elsewhere.step"}, {"script": S.PLACEHOLDER + "/../../x"}):
        with pytest.raises(S.Refused) as caught:
            client.call("solidcraft_export", args)
        assert "someone" not in str(caught.value) and S.PLACEHOLDER in str(caught.value)
    with pytest.raises(S.Refused) as caught:
        S.check_paths({"path": "/etc/passwd"}, str(folder))
    assert "someone" not in str(caught.value)


def test_crash_reports_and_autosaved_designs_stay_out_of_reach_through_execute_and_batch(tmp_path):
    """Security review: leaving the crash_reports tool out did not keep the chat from
    SolidCraft's crash reports, which execute and batch reach as diagnostics.* commands,
    nor from the designs SolidCraft's own window autosaved (doc.recover*). Neither is
    confined to the folders SolidCraft is given: they name paths anywhere on the PC, can
    delete the reports and autosaves, and doc.recover reopens a design at its own path,
    where save writes it back. SolidSeas refuses them before SolidCraft sees the call."""
    craft = Recorded(str(tmp_path), str(tmp_path))
    client = S.SolidCraft(start=lambda f: craft, folder=str(tmp_path))
    refused = [
        ("solidcraft_execute", {"command": "diagnostics.crash_reports"}),
        ("solidcraft_execute", {"command": "diagnostics.crash_report", "params": {"id": "1"}}),
        ("solidcraft_execute", {"command": "Diagnostics.Crash_Reports.Clear"}),
        ("solidcraft_execute", {"command": "doc.recovery_list"}),
        ("solidcraft_execute", {"command": " doc.recover ", "params": {"id": "a"}}),
        (
            "solidcraft_batch",
            {"commands": [{"command": "sketch.create"}, {"command": "doc.recovery_discard"}]},
        ),
    ]
    for name, args in refused:
        with pytest.raises(S.Refused) as caught:
            client.call(name, args)
        assert "outside SolidCraft's folder" in str(caught.value)
    assert craft.calls == []
    for args in (
        {"command": "doc.open", "params": {"path": str(tmp_path / "a.step")}},
        {"command": "file.save"},
    ):
        client.call("solidcraft_execute", args)
    assert [c[1]["command"] for c in craft.calls] == ["doc.open", "file.save"]


def test_solidcraft_keeps_its_autosaves_and_crash_reports_in_its_own_folder(tmp_path, monkeypatch):
    """Security review, findings 75 and 76: ``solidcraft-cli mcp`` always adds its recovery
    folder to the folders it may use, and its diagnostics read its crash folder, both the
    person's own (``%LOCALAPPDATA%\\SolidCraft``) unless its variables move them. Started
    through the extension's helper, SolidCraft gets both inside SolidSeas' folder for it, and
    none of the SolidCraft variables set on the PC, current or former (a control port, or a
    recovery folder of the person's)."""
    import hashlib
    import zipfile
    from functools import partial

    from solidseas import policy
    from solidseas_app import extensions as X

    program = X.CATALOG["solidcraft"].helper["program"]
    stand_in = FAKE.read_bytes()
    manifest = X.CATALOG["solidcraft"].to_json()
    manifest["helper"] = {
        "program": program,
        "protocol": 1,
        "memory_mb": 512,
        "seconds": 60,
        "files": {program: hashlib.sha256(stand_in).hexdigest()},
    }
    pkg = tmp_path / "solidcraft.zip"
    with zipfile.ZipFile(pkg, "w") as z:
        z.writestr("extension.json", json.dumps(manifest))
        z.writestr(program, stand_in)
    root = str(tmp_path / "extensions")
    accepted = {"solidcraft": [hashlib.sha256(pkg.read_bytes()).hexdigest()]}
    X.add_package(X.check_package(str(pkg), accepted=accepted), root=root)
    launch = lambda path: [sys.executable, "-I", path]  # noqa: E731
    start = partial(X.start_helper, pol=policy.Policy(), root=root, launcher=launch)
    monkeypatch.setattr(S, "start_helper", start)
    monkeypatch.setattr(S, "read_state", lambda: X.ExtensionState(frozenset({"solidcraft"})))
    monkeypatch.setenv("SOLIDCRAFT_CONTROL_PORT", "4000")
    monkeypatch.setenv("SOLIDCRAFT_RECOVERY_DIR", str(tmp_path / "the person's autosaves"))
    monkeypatch.setenv("SOLVECRAFT_CRASH_DIR", str(tmp_path / "the person's crash reports"))
    folder = tmp_path / "SolidCraft"
    folder.mkdir()
    client = S.SolidCraft(folder=str(folder))
    try:
        said = json.loads(client.call("solidcraft_echo", {})["content"][0]["text"])
    finally:
        client.close()
    assert said["argv"] == ["mcp", "--allow-path", S.PLACEHOLDER]
    assert said["env"] == {
        "SOLIDCRAFT_RECOVERY_DIR": os.path.join(S.PLACEHOLDER, "recovery"),
        "SOLIDCRAFT_CRASH_DIR": os.path.join(S.PLACEHOLDER, "crashes"),
    }


def test_a_path_under_any_key_is_checked(tmp_path):
    """A value that names a place on a drive or a share is checked whatever its key (a font
    file, the folder of recovery commands), not only under the keys that hold paths."""
    folder = tmp_path / "SolidCraft"
    folder.mkdir()
    for args in (
        {"params": {"font": "C:\\Windows\\Fonts\\arial.ttf"}},
        {"params": {"dir": "/etc"}},
        {"commands": [{"params": {"source": "\\\\host\\share\\x.step"}}]},
        {"params": {"font": " D:x.ttf"}},
    ):
        with pytest.raises(S.Refused):
            S.check_paths(args, str(folder))
    S.check_paths(
        {
            "params": {
                "text": "A-1",
                "value": "d / 2",
                "font": str(folder / "a.ttf"),
                "mesh_prefix": "package://r/",
            }
        },
        str(folder),
    )


def test_no_screenshot_reaches_the_chat_while_pictures_are_off(tmp_path, policy_reader):
    """The machine policy DisableImages stops pictures of a part going to any model; a
    SolidCraft screenshot of a part (a STEP copy of a SOLIDWORKS part, opened in its folder)
    is one. screenshot is refused and any picture in an answer is left out, in words."""
    from solidseas.policy import Policy

    craft = Recorded(str(tmp_path), str(tmp_path))
    client = S.SolidCraft(start=lambda f: craft, folder=str(tmp_path))
    assert client.call("solidcraft_export", {})["content"][2]["type"] == "image"  # no policy
    policy_reader(Policy(images_disabled=True))
    with pytest.raises(S.Refused) as caught:
        client.call("solidcraft_screenshot", {"view": "iso"})
    assert str(caught.value) == S.NO_PICTURES and len(craft.calls) == 1
    content = client.call("solidcraft_export", {})["content"]
    assert [c["type"] for c in content] == ["text", "text", "text"] and content[2]["text"] == S.NO_PICTURES
    assert "data" not in json.dumps(content)


def test_a_windows_path_is_put_back_however_solidcraft_spells_it():
    folder = r"C:\Users\someone\AppData\Local\SolidSeas\SolidCraft"
    home = r"C:\Users\someone"
    text = (
        r"wrote C:\Users\someone\AppData\Local\SolidSeas\SolidCraft\box.step, "
        + json.dumps({"file": folder + r"\b.step"})
        + r", file:///C:/Users/someone/AppData/Local/SolidSeas/SolidCraft/c.step, "
        + r"c:\users\SOMEONE\Documents\d.step and C:\Users\someoneelse\e.step"
    )
    shown = S.shown(text, folder, home, ignore_case=True)
    assert r"%SOLIDCRAFT%\box.step" in shown and "%SOLIDCRAFT%/c.step" in shown
    assert json.dumps({"file": "%SOLIDCRAFT%" + r"\b.step"}) in shown
    assert r"%USERPROFILE%\Documents\d.step" in shown, "Windows paths are the same in any case"
    assert r"C:\Users\someoneelse\e.step" in shown, "another account's folder is not this one's"


def test_solidcraft_s_errors_reach_the_chat_in_solidseas_own_words(tmp_path):
    """The helper's standard error and its own messages can name any path on the PC: the
    chat is told SolidSeas' fixed words, and SolidSeas' own refusals as they are."""
    from solidseas.helpers import HelperExitedError, HelperRequestError, HelperTimeoutError
    from solidseas_app.extensions import HelperRefused

    secret = str(tmp_path / "Users" / "someone" / "AppData")
    for exc in (
        HelperExitedError(f"the stand-in is not running (exit code 3): {secret}"),
        HelperTimeoutError(f"tools/call timed out: {secret}"),
        HelperRequestError(f"tools/call: no file {secret}", code="-32602"),
        HelperRequestError("tools/call: odd", code=secret),
        OSError(2, "No such file", secret),
        RuntimeError(secret),
    ):
        said = S.said(exc)
        assert "someone" not in said and said.startswith("SolidCraft"), said
    assert "-32602" in S.said(HelperRequestError("x", code="-32602"))
    refusal = "SolidCraft is off; switch it on in Tools > Extensions"
    assert S.said(HelperRefused(refusal)) == refusal
    # a server that writes a path to its standard error and ends never shows it to the chat
    noisy = [sys.executable, "-c", f"import sys; sys.stderr.write({secret!r} + chr(10)); sys.exit(3)"]
    client = S.SolidCraft(
        start=lambda f: McpHelper(noisy, label="the stand-in", ready_timeout=10), folder=str(tmp_path)
    )
    server = McpServer(
        lambda: None, extensions_on=lambda: frozenset({"solidcraft"}), solidcraft_factory=lambda: client
    )
    try:
        call = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "solidcraft_echo", "arguments": {}},
        }
        got = server.handle(call)["result"]
        assert got["isError"] is True and "SolidCraft did not start" in got["content"][0]["text"]
        assert "someone" not in json.dumps(got)
        server.tools()
        assert server._solidcraft_why and "someone" not in server._solidcraft_why
    finally:
        server.close()


REAL = os.environ.get("SOLIDSEAS_SOLIDCRAFT_CLI")


@pytest.mark.skipif(not REAL, reason="SOLIDSEAS_SOLIDCRAFT_CLI names no solidcraft-cli")
def test_the_real_solidcraft_models_measures_and_keeps_to_its_folder(tmp_path):
    client = S.SolidCraft(
        start=lambda folder: McpHelper([REAL, "mcp", "--allow-path", folder]), folder=str(tmp_path)
    )
    try:
        assert "solidcraft_batch" in client.names() and "solidcraft_crash_reports" not in client.names()
        steps = [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [40, 30]}},
            {"command": "solid.extrude", "params": {"distance": 20}},
        ]
        assert not client.call("solidcraft_batch", {"commands": steps, "verbose": False})["isError"]
        measured = json.loads(client.call("solidcraft_measure", {})["content"][0]["text"])
        assert measured["bodies"][0]["volume_mm3"] == pytest.approx(24000.0)
        shot = client.call("solidcraft_screenshot", {"width": 320, "height": 240})
        assert any(c["type"] == "image" for c in shot["content"])
        out = tmp_path / "box.step"
        assert not client.call("solidcraft_export", {"path": str(out)})["isError"] and out.is_file()
    finally:
        client.close()
