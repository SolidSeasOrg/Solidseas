"""The Windows installer and the one-folder build it installs, checked on any platform: the
viewer's spec makes the one-folder build when asked (run here with PyInstaller's parts
stood in for, so nothing is built), packaging/SolidSeas.iss has what a per-user installer
needs and nothing that needs an administrator, scripts/build-installer.ps1 builds and checks
what it says, and .github/workflows/release.yml runs only for a release, on GitHub's Windows
runner, with every action pinned to a commit."""

import ast
import hashlib
import importlib.metadata
import os
import re
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "packaging" / "SolidSeasViewer.spec"
ISS = ROOT / "packaging" / "SolidSeas.iss"
BUILD_VIEWER = ROOT / "scripts" / "build-viewer.ps1"
BUILD_INSTALLER = ROOT / "scripts" / "build-installer.ps1"
RELEASE = ROOT / ".github" / "workflows" / "release.yml"
FFMPEG_WORKFLOW = ROOT / ".github" / "workflows" / "ffmpeg.yml"
BUILD_SH = ROOT / "packaging" / "ffmpeg" / "build.sh"
BUILD_EXTENSIONS = ROOT / "scripts" / "build-extensions.ps1"
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
PWSH = shutil.which("pwsh") or shutil.which("pwsh", path=os.path.expanduser("~/.local/bin"))


# -- the spec, run with stand-ins for PyInstaller -------------------------------------------


class _Analysis:
    def __init__(self, scripts, **options):
        self.options = options
        self.pure = [("solidseas", "x.py", "PYMODULE"), ("os", "x.py", "PYMODULE")]
        self.scripts = [("pyi_rth_inspect", "x.py", "PYSOURCE"), ("__main__", "x.py", "PYSOURCE")]
        self.binaries = [
            ("PySide6/Qt6Core.dll", "x.dll", "BINARY"),
            ("PySide6/QtCore.pyd", "x.pyd", "EXTENSION"),
            ("PySide6/plugins/platforms/qwindows.dll", "x.dll", "BINARY"),
            ("PySide6/plugins/imageformats/qjpeg.dll", "x.dll", "BINARY"),
            ("PySide6/opengl32sw.dll", "x.dll", "BINARY"),
            ("shiboken6/shiboken6.abi3.dll", "x.dll", "BINARY"),
            ("python312.dll", "x.dll", "BINARY"),
            ("libcrypto-3.dll", "x.dll", "BINARY"),
            ("vcruntime140.dll", "x.dll", "BINARY"),
        ]
        self.datas = [("PySide6/translations/qt_de.qm", "x.qm", "DATA")]


def run_spec(tmp_path, monkeypatch, one_folder: bool, collect=lambda name: []) -> dict:
    """Execute the spec as PyInstaller would, with its classes recorded instead of building.
    ``collect`` stands in for PyInstaller's ``collect_submodules``."""
    calls: dict = {"EXE": [], "COLLECT": [], "Analysis": []}
    base = tmp_path / "python"
    base.mkdir()
    # A Python licence naming every library the stand-in build carries.
    (base / "LICENSE.txt").write_text("PSF openssl libffi sqlite bzip2 xz mpdec microsoft", encoding="utf-8")
    work = tmp_path / "work"
    hooks = types.ModuleType("PyInstaller.utils.hooks")
    hooks.collect_submodules = collect
    versioninfo = types.ModuleType("PyInstaller.utils.win32.versioninfo")
    for name in ("FixedFileInfo", "StringFileInfo", "StringStruct", "StringTable", "VarFileInfo"):
        setattr(versioninfo, name, lambda *a, **k: (a, k))
    versioninfo.VarStruct = versioninfo.VSVersionInfo = lambda *a, **k: (a, k)
    icon = types.ModuleType("solidseas_app.viewer.icon")
    icon.write_ico = lambda path: Path(path).write_bytes(b"\0\0\1\0")
    for name, module in {
        "PyInstaller": types.ModuleType("PyInstaller"),
        "PyInstaller.utils": types.ModuleType("PyInstaller.utils"),
        "PyInstaller.utils.hooks": hooks,
        "PyInstaller.utils.win32": types.ModuleType("PyInstaller.utils.win32"),
        "PyInstaller.utils.win32.versioninfo": versioninfo,
        "solidseas_app.viewer.icon": icon,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "base_prefix", str(base))
    monkeypatch.setattr(importlib.metadata, "version", lambda dist: "6.12.0")
    if one_folder:
        monkeypatch.setenv("SOLIDSEAS_ONE_FOLDER", "1")
    else:
        monkeypatch.delenv("SOLIDSEAS_ONE_FOLDER", raising=False)

    def record(kind):
        def make(*args, **kwargs):
            calls[kind].append((args, kwargs))
            return kind

        return make

    def analysis(scripts, **options):
        a = _Analysis(scripts, **options)
        calls["Analysis"].append(a)
        return a

    spec_globals = {
        "__name__": "__main__",
        "SPECPATH": str(SPEC.parent),
        "workpath": str(work),
        "Analysis": analysis,
        "PYZ": lambda pure: "PYZ",
        "EXE": record("EXE"),
        "COLLECT": record("COLLECT"),
    }
    exec(compile(SPEC.read_text(encoding="utf-8"), str(SPEC), "exec"), spec_globals)
    calls["bundled"] = (work / "BUNDLED-FILES.txt").read_text(encoding="utf-8")
    calls["globals"] = spec_globals
    return calls


def _dests(entries) -> set[str]:
    return {e[0] for e in entries}


def test_the_spec_makes_one_file_by_default(tmp_path, monkeypatch):
    calls = run_spec(tmp_path, monkeypatch, one_folder=False)
    assert calls["COLLECT"] == []
    [(args, kwargs)] = calls["EXE"]
    assert kwargs["name"] == "SolidSeasViewer" and kwargs["console"] is False
    assert "exclude_binaries" not in kwargs and kwargs["runtime_tmpdir"] is None
    pyz, scripts, binaries, datas, *_ = args
    assert pyz == "PYZ"
    assert "PySide6/Qt6Core.dll" in _dests(binaries)
    assert {"licenses/BUNDLED-FILES.txt", "licenses/LGPL-3.0.txt", "licenses/LICENSE"} <= _dests(datas)
    assert "_MEI" in calls["bundled"] and "_internal" not in calls["bundled"]


def test_the_spec_makes_the_one_folder_build_when_asked(tmp_path, monkeypatch):
    calls = run_spec(tmp_path, monkeypatch, one_folder=True)
    [(args, kwargs)] = calls["EXE"]
    assert args[0] == "PYZ" and args[2] == []
    assert kwargs["exclude_binaries"] is True and kwargs["contents_directory"] == "_internal"
    assert kwargs["name"] == "SolidSeasViewer" and kwargs["upx"] is False
    [(cargs, ckwargs)] = calls["COLLECT"]
    exe, binaries, datas = cargs
    assert exe == "EXE" and ckwargs["name"] == "SolidSeasViewer" and ckwargs["upx"] is False
    # The same filtered libraries and the same licence texts as the one-file build.
    assert "PySide6/Qt6Core.dll" in _dests(binaries) and "shiboken6/shiboken6.abi3.dll" in _dests(binaries)
    assert not {"PySide6/opengl32sw.dll", "PySide6/plugins/imageformats/qjpeg.dll"} & _dests(binaries)
    assert "PySide6/translations/qt_de.qm" not in _dests(datas)
    licences = {d for d in _dests(datas) if d.startswith("licenses/")}
    # every text in licenses/ but those only an extension package or the library carries
    not_in_viewer = {"LGPL-2.1.txt", "OCCT_LGPL_EXCEPTION.txt", "OCP-LICENSE.txt", "OCP-third-party.txt"}
    not_in_viewer.add("three.js-LICENSE.txt")
    expected = {f"licenses/{p.name}" for p in (ROOT / "licenses").iterdir() if p.name not in not_in_viewer}
    expected |= {f"licenses/{n}" for n in ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.txt")}
    expected |= {"licenses/Python-LICENSE.txt", "licenses/BUNDLED-FILES.txt"}
    assert licences == expected


def test_bundled_files_describe_the_one_folder_layout(tmp_path, monkeypatch):
    text = run_spec(tmp_path, monkeypatch, one_folder=True)["bundled"]
    head = text.split("\n\n", 1)[0]
    assert "one-folder build" in head and "_internal folder beside SolidSeasViewer.exe" in head
    assert "may be replaced" in head and "_MEI" not in text and "unpacked" not in head
    assert "  PySide6/Qt6Core.dll" in text
    assert "Qt, Qt for Python and shiboken6, under the LGPL version 3: these may be replaced" in text


def test_the_spec_still_refuses_a_package_the_notices_do_not_cover(tmp_path, monkeypatch):
    monkeypatch.setattr(
        _Analysis, "__init__", _wrap_init(lambda a: a.pure.append(("requests", "x.py", "PYMODULE")))
    )
    with pytest.raises(SystemExit, match="requests"):
        run_spec(tmp_path, monkeypatch, one_folder=True)


def _source_submodules(name: str) -> list[str]:
    """What ``collect_submodules(name)`` finds, read from src/ without importing anything."""
    folder = ROOT / "src" / Path(*name.split("."))
    found = [name]
    for path in sorted(folder.rglob("*.py")):
        parts = path.relative_to(folder).with_suffix("").parts
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if parts:
            found.append(".".join((name, *parts)))
    return found


def test_the_spec_carries_the_command_line_the_service_and_every_module_named_in_a_string(
    tmp_path, monkeypatch
):
    """The executable runs the library's command line (--cli), with the REST service, its
    OpenAPI description and the MCP connector, and imports some modules by name only, from
    "module:function" strings PyInstaller's analysis cannot follow: each must be a hidden
    import, or the executable fails only when that path runs."""
    calls = run_spec(tmp_path, monkeypatch, one_folder=True, collect=_source_submodules)
    [analysis] = calls["Analysis"]
    hidden = set(analysis.options["hiddenimports"])
    needed = {
        "solidseas.cli",
        "solidseas.mcpwire",
        "solidseas.serve",
        "solidseas.serve.server",
        "solidseas.serve.openapi",
        "solidseas.serve.mcp",
        "solidseas.serve.config",
        "solidseas.catalog",
        "solidseas.jobs",
    }
    by_name = set()
    for path in (ROOT / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                m = re.fullmatch(r"(solidseas(?:_app)?(?:\.\w+)+):\w+", node.value)
                if m:
                    by_name.add(m.group(1))
    assert {"solidseas.jobs", "solidseas.formats.stl", "solidseas.drawing.pdf"} <= by_name
    excluded = set(analysis.options["excludes"])
    assert not (needed | by_name) - hidden, sorted((needed | by_name) - hidden)
    assert not (needed | by_name) & excluded


def _wrap_init(change):
    original = _Analysis.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        change(self)

    return init


def test_the_spec_parses_and_builds_both_forms_from_one_branch():
    tree = ast.parse(SPEC.read_text(encoding="utf-8"))
    branches = [n for n in tree.body if isinstance(n, ast.If) and getattr(n.test, "id", None) == "ONE_FOLDER"]
    assert len(branches) == 2, "ONE_FOLDER chooses the BUNDLED-FILES text and the build"
    build = branches[-1]
    called = {n.func.id for n in ast.walk(build) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert {"EXE", "COLLECT"} <= called


def test_build_viewer_passes_one_folder_to_the_spec():
    script = BUILD_VIEWER.read_text(encoding="utf-8")
    assert "[switch]$OneFolder" in script
    assert "$env:SOLIDSEAS_ONE_FOLDER = '1'" in script
    assert "SOLIDSEAS_ONE_FOLDER" in SPEC.read_text(encoding="utf-8")
    assert "_internal\\licenses\\BUNDLED-FILES.txt" in script


# -- the Inno Setup script ------------------------------------------------------------------


CONTEXT_MENU = ROOT / "packaging" / "ContextMenu.iss"
SUBSTITUTED = ("AppDir", "SetupName", "MenuVerb", "MenuName", "MenuKey")


def iss_lines(path: Path = ISS) -> list[str]:
    """The script's lines with each ``#include "file"`` replaced by that file's, as ISPP
    reads them (from the folder of the script that includes it)."""
    out: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        include = re.fullmatch(r'\s*#include\s+"([^"]+)"\s*', raw)
        out += iss_lines(path.parent / include.group(1)) if include else [raw]
    return out


def iss_sections(*, lite: bool = False) -> dict[str, list[str]]:
    """The script's sections as ISPP leaves them for one edition, its includes read: the
    lines of the ``#ifdef``/``#ifndef`` branches not taken are dropped, and so are the
    directives themselves; ``{#Name}`` is replaced, for the names of :data:`SUBSTITUTED`, by
    each ``#define Name "text"`` it meets."""
    defined = {"Lite"} if lite else set()
    values: dict[str, str] = {}
    sections: dict[str, list[str]] = {}
    current = ""
    stack: list[bool] = []  # whether each open branch is taken
    for raw in iss_lines():
        line = raw.strip()
        if not line or line.startswith(";"):
            continue
        cond = re.fullmatch(r"#(ifdef|ifndef)\s+(\w+)", line)
        if cond:
            taken = (cond.group(2) in defined) == (cond.group(1) == "ifdef")
            stack.append(taken and all(stack))
            continue
        if line == "#else":
            outer = all(stack[:-1])
            stack[-1] = outer and not stack[-1]
            continue
        if line == "#endif":
            stack.pop()
            continue
        if not all(stack):
            continue
        define = re.fullmatch(r'#define\s+(\w+)\s+"([^"]*)"', line)
        if define:
            values[define.group(1)] = define.group(2)
        names = "|".join(SUBSTITUTED)
        line = re.sub(rf"\{{#({names})\}}", lambda m: values.get(m.group(1), m.group(0)), line)
        heading = re.fullmatch(r"\[(\w+)\]", line)
        if heading:
            current = heading.group(1)
            sections.setdefault(current, [])
        else:
            sections.setdefault(current, []).append(line)
    assert not stack, "an #ifdef without its #endif"
    return sections


def iss_setup(*, lite: bool = False) -> dict[str, str]:
    setup = {}
    for line in iss_sections(lite=lite)["Setup"]:
        if line.startswith("#"):
            continue
        key, _, value = line.partition("=")
        setup[key.strip()] = value.strip()
    return setup


def test_the_installer_script_is_ascii():
    ISS.read_text(encoding="ascii")


def test_the_installer_has_the_required_setup_keys():
    setup = iss_setup()
    assert re.fullmatch(r"\{\{[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}\}", setup["AppId"])
    expected = {
        "AppName": "{#AppName}",
        "AppVersion": "{#AppVersion}",
        "AppPublisher": "SolidSeas",
        "DefaultDirName": "{autopf}\\SolidSeas",
        "PrivilegesRequired": "lowest",
        "PrivilegesRequiredOverridesAllowed": "dialog",
        "LicenseFile": "..\\LICENSE",
        "OutputBaseFilename": "SolidSeas-Setup-{#AppVersion}",
        "UninstallDisplayIcon": "{app}\\{#AppExe}",
        "CloseApplications": "yes",
        "ChangesAssociations": "no",
        "ChangesEnvironment": "no",
    }
    for key, value in expected.items():
        assert setup.get(key) == value, key
    text = ISS.read_text(encoding="utf-8")
    assert '#define AppName "SolidSeas Viewer"' in text
    assert '#define AppProcess "SolidSeasViewer"' in text
    assert '#define AppExe AppProcess + ".exe"' in text
    assert "SetupIconFile={#IconFile}" in text
    assert (ROOT / "LICENSE").is_file()


def test_the_installer_needs_no_administrator_and_keeps_user_data():
    text = ISS.read_text(encoding="utf-8")
    sections = iss_sections()
    # Nothing an administrator would have to allow, nothing outside the program's folder. The
    # one [Code] section only closes the viewer it installed (see the test below).
    for section in ("UninstallDelete", "UninstallRun", "Dirs", "INI"):
        assert section not in sections, f"[{section}] is not wanted"
    # The registry: the right-click menu's keys alone, under HKA (the test below)
    assert all(line.startswith(("Root: HKA;", "#")) for line in sections["Registry"])
    # The full edition: no administrator. Only SolidSeas Viewer Lite's installer needs one
    # (tests/test_lite.py), in its own branch of the script.
    assert iss_setup()["PrivilegesRequired"] == "lowest"
    assert iss_setup(lite=True)["PrivilegesRequired"] == "admin"
    assert len(re.findall(r"PrivilegesRequired\s*=\s*admin", text, re.I)) == 1
    # [Code] reads {sys} only to start Windows PowerShell; no file goes there.
    outside_code = text.split("\n[Code]\n")[0]
    assert not re.search(
        r"\{(sys|syswow64|win|commonpf\w*|commonappdata|userappdata|localappdata)\}", outside_code
    )
    assert "{sys}\\WindowsPowerShell\\v1.0\\powershell.exe" in text.split("\n[Code]\n")[1]
    assert not re.search(r"\b(netsh|sc\.exe|regsvr32|icacls|HKLM|HKEY_LOCAL_MACHINE)\b", text, re.I)
    assert not re.search(r"ChangesAssociations\s*=\s*yes", text, re.I)
    assert not re.search(r"Flags:[^\n]*\b(regserver|sharedfile|restartreplace|uninsneveruninstall)\b", text)
    # Install deletes only the program's own files from the version before.
    for line in sections["InstallDelete"]:
        if not line.startswith("#"):
            assert re.search(r'Name: "\{app\}\\(_internal|SolidSeas extensions\\\*\.zip)"', line), line
    assert all(not line.startswith("Source:") or 'DestDir: "{app}' in line for line in sections["Files"])


def test_the_installer_adds_a_start_menu_entry_and_an_optional_desktop_icon():
    sections = iss_sections()
    icons = sections["Icons"]
    assert any(i.startswith('Name: "{autoprograms}\\{#AppName}"') for i in icons)
    desktop = [i for i in icons if "{autodesktop}" in i]
    assert desktop and all("Tasks: desktopicon" in i for i in desktop)
    assert any(t.startswith('Name: "desktopicon"') and "Flags: unchecked" in t for t in sections["Tasks"])


def test_the_installer_carries_extension_packages_only_when_given_some():
    text = ISS.read_text(encoding="utf-8")
    from solidseas_app.extensions import BESIDE_FOLDERS

    folder = BESIDE_FOLDERS[0]
    block = text[text.index("[Files]") :]
    extensions = re.search(r"#ifdef ExtensionsDir\n(.*?)#endif", block, re.S).group(1)
    assert f'DestDir: "{{app}}\\{folder}"' in extensions and "{#ExtensionsDir}\\*.zip" in extensions


# -- the build script -----------------------------------------------------------------------


def test_build_installer_builds_the_one_folder_viewer_and_checks_iscc():
    script = BUILD_INSTALLER.read_text(encoding="utf-8")
    assert "build-viewer.ps1" in script and "OneFolder = $true" in script
    assert "Inno Setup 6" in script and "${env:ProgramFiles(x86)}" in script and "ISCC.exe" in script
    assert "$compiled = $LASTEXITCODE" in script and "if ($compiled -ne 0)" in script
    assert "SolidSeas-Setup-$version.exe" in script and "Get-FileHash -Algorithm SHA256" in script
    assert '.sha256"' in script
    for define in ("/DAppVersion=", "/DViewerDir=", "/DIconFile=", "/DOutputDir=", "/DExtensionsDir="):
        assert define in script, define
        assert define[2:-1] in ISS.read_text(encoding="utf-8"), define
    # No package is installed outside the hash-locked list build-viewer.ps1 installs.
    assert "pip install" not in script


def test_build_installer_runs_on_windows_powershell_5():
    script = BUILD_INSTALLER.read_text(encoding="utf-8")
    script.encode("ascii")
    # PowerShell 7 only: the ternary, the null-coalescing operators and pipeline chains.
    code = "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))
    assert not re.search(r"\?\?|\?\.|&&|\|\|", code)
    assert not re.search(r"\s\?\s[^:]+\s:\s", code)


def test_build_installer_refuses_a_python_without_libffi_s_terms_before_making_the_environment():
    """uv's own Python 3.12 has a shorter LICENSE.txt with no terms for libffi, which the
    viewer carries, so the spec stops the build late. The installer script checks the -Python
    it is given first, and says which Python to use."""
    script = BUILD_INSTALLER.read_text(encoding="utf-8")
    check = script.index("Select-String -LiteralPath $pythonLicence -Pattern 'libffi' -SimpleMatch -Quiet")
    assert script.index("-c 'import sys; print(sys.base_prefix)'") < check < script.index("-m venv $venvPath")
    refusal = script[check : script.index("}", check)]
    for words in ("python.org", "nuget install python", "-Version 3.12.10", "py -3.12", "uv"):
        assert words in refusal, words


def _stand_in_venv(tmp_path: Path, licence: str | None) -> tuple[Path, Path]:
    """A build environment whose python.exe is a stand-in: asked for sys.base_prefix it names a
    folder holding ``licence`` as LICENSE.txt (none when None); asked to run pip it writes its
    arguments down and fails, so the build stops there."""
    base = tmp_path / "base"
    base.mkdir(exist_ok=True)
    (base / "LICENSE.txt").unlink(missing_ok=True)
    if licence is not None:
        (base / "LICENSE.txt").write_text(licence, encoding="utf-8")
    said = tmp_path / "pip-args.txt"
    said.unlink(missing_ok=True)
    python = tmp_path / "venv" / "Scripts" / "python.exe"
    python.parent.mkdir(parents=True, exist_ok=True)
    body = (
        "import sys\n"
        f"if sys.argv[1:2] == ['-c']:\n    print({str(base)!r})\n    sys.exit(0)\n"
        f"open({str(said)!r}, 'w').write(' '.join(sys.argv[1:]))\nsys.exit(1)\n"
    )
    python.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    python.chmod(0o755)
    return tmp_path / "venv", said


@pytest.mark.skipif(PWSH is None or os.name == "nt", reason="needs pwsh and a stand-in python here")
def test_build_viewer_says_which_python_to_use_when_libffi_s_terms_are_missing(tmp_path):
    (tmp_path / "scripts").mkdir()
    shutil.copyfile(BUILD_VIEWER, tmp_path / "scripts" / "build-viewer.ps1")

    def build(licence: str | None) -> tuple[str, str]:
        venv, said = _stand_in_venv(tmp_path, licence)
        script = str(tmp_path / "scripts" / "build-viewer.ps1")
        command = [PWSH, "-NoProfile", "-NonInteractive", "-File", script, "-Venv", str(venv)]
        done = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
        assert done.returncode != 0
        return " ".join((done.stdout + done.stderr).split()), (said.read_text() if said.exists() else "")

    for licence in ("PSF LICENSE AGREEMENT FOR PYTHON\nOpenSSL\n", None):  # uv's, or none at all
        out, pip = build(licence)
        assert pip == "", "nothing is installed"
        assert "has no terms for libffi" in out and "python.org" in out and "3.12.10" in out
    out, pip = build("Python's LICENSE.txt\n\nLIBFFI\nlibffi - Copyright (c) 1996-2022\n")
    assert pip.startswith("-m pip install") and "--require-hashes" in pip
    assert "has no terms for libffi" not in out and "pip could not install the locked requirements" in out


# -- the release workflow -------------------------------------------------------------------


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda p: p.name)
def test_every_workflow_action_is_pinned_to_a_commit(workflow):
    text = workflow.read_text(encoding="utf-8")
    uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)(.*)$", text, re.M)
    assert uses
    for action, rest in uses:
        if action.startswith("./"):
            # a reusable workflow of this repository, read from the same commit as the caller
            assert re.fullmatch(r"\./\.github/workflows/[\w-]+\.yml", action), action
            assert (ROOT / action).is_file(), action
            continue
        assert re.fullmatch(r"[\w.-]+/[\w.-]+(/[\w./-]+)?@[0-9a-f]{40}", action), action
        assert re.search(r"#\s*v\d+\.\d+\.\d+", rest), f"{action} has no version comment"


def test_the_workflows_pin_each_action_to_the_same_commit():
    pins: dict[str, set[str]] = {}
    for workflow in WORKFLOWS:
        for action in re.findall(r"^\s*-?\s*uses:\s*(\S+)", workflow.read_text(encoding="utf-8"), re.M):
            name, _, commit = action.partition("@")
            if not name.startswith("./"):
                pins.setdefault(name, set()).add(commit)
    assert {"actions/checkout", "actions/setup-python"} <= set(pins)
    for name, commits in pins.items():
        assert len(commits) == 1, f"{name} is pinned to {sorted(commits)}"


def without_comments(text: str) -> str:
    """A workflow's YAML without its comments, whose prose may name what the code must not."""
    return "\n".join(re.sub(r"(^|\s)#.*$", "", line) for line in text.splitlines())


def test_the_release_workflow_runs_only_for_releases_on_a_hosted_windows_runner():
    text = RELEASE.read_text(encoding="utf-8")
    code = without_comments(text)
    assert "pull_request" not in code and "self-hosted" not in code and "solidseas-vm" not in code
    assert re.search(r"^\s*runs-on: windows-latest$", text, re.M)
    assert re.search(r"^permissions:\n  contents: write\n\n", text, re.M)
    assert "types: [published]" in text and "workflow_dispatch:" in text
    assert re.search(r"choco install innosetup --version \$env:INNO_SETUP_VERSION", text)
    assert re.search(r'INNO_SETUP_VERSION: "6\.\d+\.\d+"', text)
    assert "scripts\\build-installer.ps1" in text
    assert "gh release upload $env:TAG $setup \"$setup.sha256\" 'dist\\SolidSeas-Setup.exe' `" in text
    assert "'dist\\SolidSeasViewer.exe.sha256' 'dist\\BUNDLED-FILES.txt' `" in text
    assert "QT_QPA_PLATFORM: offscreen" in text and "--self-test" in text
    # The tag reaches commands only through the environment, never pasted into a script: the
    # FFmpeg workflow takes it as an input and puts it in its own environment the same way.
    for workflow in (RELEASE, FFMPEG_WORKFLOW):
        for line in workflow.read_text(encoding="utf-8").splitlines():
            if "${{" in line and "inputs.tag" in line:
                assert re.match(r"\s*(TAG|tag|group):", line), line


def test_the_release_workflow_loads_as_yaml():
    yaml = pytest.importorskip("yaml")
    data = yaml.safe_load(RELEASE.read_text(encoding="utf-8"))
    triggers = data.get("on", data.get(True))
    assert set(triggers) == {"release", "workflow_dispatch"}
    assert triggers["release"] == {"types": ["published"]}
    assert data["permissions"] == {"contents": "write"}
    assert set(data["jobs"]) == {"ffmpeg", "installer"}
    ffmpeg, job = data["jobs"]["ffmpeg"], data["jobs"]["installer"]
    # ffmpeg.exe is built on GitHub's Linux runner by a workflow of its own, which may only read
    assert ffmpeg["uses"] == "./.github/workflows/ffmpeg.yml"
    assert ffmpeg["permissions"] == {"contents": "read"}
    assert "secrets" not in ffmpeg
    assert job["runs-on"] == "windows-latest" and "permissions" not in job and job["needs"] == "ffmpeg"
    for each in (ffmpeg, job):
        assert "github.repository == 'SolidSeasOrg/Solidseas'" in each["if"]
    # The packages built here; the CAD Bridge needs SOLIDWORKS' interop assemblies, so it is not one.
    assert job["env"]["OWN_PACKAGES"].split() == ["video", "solidcraft"]
    assert job["env"]["FFMPEG_VERSION"] == "${{ needs.ffmpeg.outputs.version }}"
    for step in job["steps"]:
        if "uses" in step:
            assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", step["uses"]), step["uses"]


def _release_steps() -> list[tuple[str, str]]:
    """The release job's steps as (name, script), read as text so that no YAML library is
    needed: each step starts at a line "      - " and its name is on its "name:" line."""
    job = RELEASE.read_text(encoding="utf-8").split("\n    steps:\n", 1)[1]
    steps = re.split(r"^      - ", job, flags=re.M)
    out = []
    for step in steps[1:]:
        name = re.search(r"^(?:name|uses): (.+)$", step, re.M)
        out.append((name.group(1).strip() if name else "", step))
    return out


def _step(name: str) -> str:
    [found] = [script for n, script in _release_steps() if n == name]
    return found


def test_the_release_accepts_its_own_extension_packages_before_it_builds_the_viewer():
    names = [n for n, _ in _release_steps()]
    venv, fetch, ffmpeg, packages_built, check, accept = (
        "Make the build environment",
        "Fetch the release's extension packages",
        "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333  # v8.0.2",
        "Build the extension packages",
        "Check the release's files",
        "Accept the extension packages",
    )
    build = "Build the installer"
    order = [venv, fetch, ffmpeg, packages_built, check, accept, build]
    assert [names.index(n) for n in order] == sorted(names.index(n) for n in order)
    assert names.index(build) < names.index("Build the single-file viewer and run its self-test")
    # Only this version's packages: a list attached beside them is the same hand's, so it
    # decides nothing, and the Qt for Python source every release carries
    # (pyside-setup-everywhere-src-<Qt>.zip) is a zip but no package. Of the packages this
    # workflow builds, an attached copy is fetched only when the committed list pins it.
    packages = '"*-$env:VERSION.zip"'
    assert "gh release download $env:TAG --pattern $name --dir dist\\extensions" in _step(fetch)
    assert f"Where-Object {{ $_ -like {packages} }}" in _step(fetch)
    assert "Where-Object { $_ -notin $own -or $_ -in $pinned }" in _step(fetch)
    assert "'*.zip'" not in _step(fetch)
    assert without_comments(_step(fetch)).count("SHA256SUMS") == 1
    assert "$list = 'packaging\\extensions\\SHA256SUMS.txt'" in _step(fetch)
    # the FFmpeg job's ffmpeg.exe, only when that job built one
    assert "if: needs.ffmpeg.result == 'success'" in _step(ffmpeg) and "name: ffmpeg" in _step(ffmpeg)
    # a release with no packages still builds, and says so in the job summary
    assert "GITHUB_STEP_SUMMARY" in _step(packages_built) and "EXTENSIONS=false" in _step(packages_built)
    # every release is checked, with packages or without: the zips against the tagged
    # source's packaging/extensions/SHA256SUMS.txt (tests/test_release_assets.py), and what
    # this run built as built
    assert "if:" not in _step(check) and "if: env.EXTENSIONS == 'true'" in _step(accept)
    assert "python scripts\\check-release-assets.py dist\\extensions --attached" in _step(check)
    assert "$options = @('--built', $built)" in _step(check)
    assert "-m solidseas_app.extensions.package accept @zips --out $accepted" in _step(accept)
    assert "$accepted = 'src\\solidseas_app\\extensions\\accepted.json'" in _step(accept)
    assert "PYTHONPATH: src" in _step(accept)
    assert "$options.ExtensionsFolder = 'dist\\extensions'" in _step(build)
    # only the packages this run built are uploaded, with FFmpeg's source beside the video
    # package; the hand-attached ones are never uploaded over, and the list is the release's own
    upload = without_comments(_step("Attach the installers and the single-file viewer to the release"))
    assert "@built 'dist\\SHA256SUMS.txt' 'licenses\\SOURCE.txt' --clobber" in upload
    assert "Join-Path $env:RUNNER_TEMP 'built.txt'" in upload and "-Filter '*.zip'" not in upload
    assert '"dist\\extensions\\ffmpeg-$env:FFMPEG_VERSION.tar.xz"' in upload


def test_the_release_s_package_check_runs_against_a_real_package(tmp_path):
    """The Python the accept step writes to a file and runs, run here on a package built
    the way scripts/build-extensions.ps1 builds one."""
    from solidseas_app.extensions import package

    script = _step("Accept the extension packages")
    body = script.split("-Value @'\n", 1)[1].split("\n          '@\n", 1)[0]
    code = "\n".join(line[10:] for line in body.splitlines())
    (tmp_path / "check.py").write_text(code, encoding="utf-8")
    folder = tmp_path / "bridge"
    folder.mkdir()
    (folder / "SolidSeas.SwBridge.exe").write_bytes(b"MZ the bridge")
    zip_path = package.build_package("cad-bridge", str(folder), str(tmp_path / "out"))
    accepted = tmp_path / "accepted.json"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), os.environ.get("PYTHONPATH", "")])}

    def run(*args):
        return subprocess.run([sys.executable, *args], env=env, capture_output=True, text=True)

    made = run("-m", "solidseas_app.extensions.package", "accept", zip_path, "--out", str(accepted))
    assert made.returncode == 0, made.stderr
    done = run(str(tmp_path / "check.py"), str(accepted), zip_path)
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["cad-bridge", "accepted"]
    accepted.write_text('{"version": 1, "accepted": {}}', encoding="utf-8")
    refused = run(str(tmp_path / "check.py"), str(accepted), zip_path)
    assert refused.returncode != 0 and "not one this version of SolidSeas accepts" in refused.stderr


def _run_block(step: str) -> str:
    """The PowerShell a release step runs, its "run: |" block without the indent."""
    lines = []
    for line in step.split("        run: |\n", 1)[1].splitlines():
        if line.strip() and not line.startswith(" " * 10):
            break
        lines.append(line[10:])
    return "\n".join(lines) + "\n"


def _run_step(tmp_path, name: str, **env) -> subprocess.CompletedProcess:
    """Run the release step ``name`` in ``tmp_path`` as the runner's pwsh shell does, stopping
    at the first error. PowerShell on Linux reads the step's backslash paths as folders."""
    script = tmp_path / "step.ps1"
    script.write_text("$ErrorActionPreference = 'Stop'\n" + _run_block(_step(name)), encoding="utf-8")
    return subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-File", str(script)],
        cwd=tmp_path,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.skipif(PWSH is None, reason="no pwsh (PowerShell 7) here")
@pytest.mark.parametrize("extensions", [True, False], ids=["with-packages", "without-packages"])
def test_the_release_writes_one_sha256sums_for_everything_it_attaches(tmp_path, extensions):
    write = "Write SHA256SUMS.txt for the release"
    names = [n for n, _ in _release_steps()]
    assert names.index("Build the single-file viewer and run its self-test") < names.index(write)
    assert names.index(write) < names.index("Attach the installers and the single-file viewer to the release")
    dist = tmp_path / "dist"
    (dist / "extensions").mkdir(parents=True)
    built = {
        "SolidSeas-Setup-1.2.3.exe": b"MZ the installer",
        "SolidSeas-Lite-Setup-1.2.3.exe": b"MZ the Lite installer",
        "SolidSeasViewer.exe": b"MZ the viewer",
    }
    packages = {"cad-bridge-1.2.3.zip": b"PK the bridge", "video-1.2.3.zip": b"PK the video"}
    for name, data in built.items():
        (dist / name).write_bytes(data)
    for name, data in packages.items():
        (dist / "extensions" / name).write_bytes(data)
    # an earlier run's list, or one attached by hand, is not read
    (dist / "extensions" / "SHA256SUMS.txt").write_bytes(b"0" * 64 + b"  video-1.2.3.zip\n")

    done = _run_step(tmp_path, write, VERSION="1.2.3", EXTENSIONS="true" if extensions else "false")
    assert done.returncode == 0, done.stderr
    listed = {
        "SolidSeas-Setup-1.2.3.exe": built["SolidSeas-Setup-1.2.3.exe"],
        "SolidSeas-Setup.exe": built["SolidSeas-Setup-1.2.3.exe"],
        "SolidSeas-Lite-Setup-1.2.3.exe": built["SolidSeas-Lite-Setup-1.2.3.exe"],
        "SolidSeas-Lite-Setup.exe": built["SolidSeas-Lite-Setup-1.2.3.exe"],
        "SolidSeasViewer.exe": built["SolidSeasViewer.exe"],
        **(packages if extensions else {}),
    }
    # the form sha256sum -c reads: ASCII, two spaces, LF line ends, a newline after the last
    want = "".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in listed.items())
    assert (dist / "SHA256SUMS.txt").read_bytes() == want.encode("ascii")
    assert (dist / "SolidSeas-Setup.exe").read_bytes() == built["SolidSeas-Setup-1.2.3.exe"]


# -- the extension packages the release builds ----------------------------------------------


def test_the_ffmpeg_build_pins_its_source_and_stays_lgpl():
    """packaging/ffmpeg/build.sh checks the tarball against the SHA-256 it pins before it
    checks FFmpeg's signature or unpacks anything, and configures an LGPL ffmpeg with no
    external library."""
    text = BUILD_SH.read_text(encoding="utf-8")
    assert re.search(r"^FFMPEG_VERSION=\d+\.\d+(\.\d+)?$", text, re.M)
    assert re.search(r"^FFMPEG_SHA256=[0-9a-f]{64}$", text, re.M)
    pinned = text.index('echo "$FFMPEG_SHA256  ffmpeg-$FFMPEG_VERSION.tar.xz" | sha256sum -c')
    assert text.index("curl -fsSLO") < pinned < text.index("gpg --batch --status-fd 1 --verify")
    assert pinned < text.index('tar xJf "ffmpeg-$FFMPEG_VERSION.tar.xz"')
    assert re.search(r"^FFMPEG_KEY=[0-9A-F]{40}$", text, re.M) and 'grep -q "VALIDSIG $FFMPEG_KEY"' in text
    flags = text.split('FLAGS="', 1)[1].split('"', 1)[0].split()
    assert "--disable-autodetect" in flags and "--disable-everything" in flags
    for flag in flags:
        assert not re.match(r"--enable-(gpl|nonfree|version3|lib)", flag), flag


def test_the_ffmpeg_workflow_caches_on_the_source_and_the_script():
    text = FFMPEG_WORKFLOW.read_text(encoding="utf-8")
    code = without_comments(text)
    assert "pull_request" not in code and "self-hosted" not in code and "contents: write" not in code
    assert re.search(r"^permissions:\n  contents: read\n", text, re.M)
    assert re.search(r"^\s*runs-on: ubuntu-latest$", text, re.M)
    # the image is pinned by its digest, as the actions are by their commit
    assert re.search(r"^\s*IMAGE: debian:trixie@sha256:[0-9a-f]{64}$", text, re.M)
    [key] = re.findall(r"^\s*key: (.+)$", text, re.M)
    for part in (
        "${{ steps.pins.outputs.version }}",
        "${{ steps.pins.outputs.sha256 }}",
        "${{ hashFiles('packaging/ffmpeg/build.sh') }}",
        "${{ env.IMAGE }}",
    ):
        assert part in key, part
    assert "path: packaging/ffmpeg/out" in text
    # built only on a cache miss, the same way build.sh's header says to run it
    assert "if: steps.cache.outputs.cache-hit != 'true'" in text
    docker = 'docker run --rm -e OWNER="$(id -u):$(id -g)" -v "$PWD/packaging/ffmpeg:/build"'
    assert f'{docker} "$IMAGE" sh /build/build.sh' in text
    # what build.sh pins is read from it, and refused when it asks for GPL or nonfree code
    assert "s/^FFMPEG_SHA256=\\([0-9a-f]\\{64\\}\\)$/\\1/p" in text
    assert text.count("grep -Eq -- '--enable-(gpl|nonfree)'") == 2
    # checked on every run, a cached build too: the tarball, the configuration and ffmpeg.exe
    check = text.split("- name: Check the build\n", 1)[1].split("\n      - ", 1)[0]
    assert "if:" not in check
    assert 'echo "$SHA256  ffmpeg-$VERSION.tar.xz" | sha256sum -c -' in check
    assert "grep -E '^[0-9a-f]{64}  ffmpeg\\.exe$' BUILD.txt | sha256sum -c -" in check
    # handed over to the release only for a tag
    upload = text.split("actions/upload-artifact@", 1)[1]
    assert "if: env.TAG != ''" in upload and "name: ffmpeg" in upload


def test_the_ffmpeg_workflow_loads_as_yaml():
    yaml = pytest.importorskip("yaml")
    data = yaml.safe_load(FFMPEG_WORKFLOW.read_text(encoding="utf-8"))
    triggers = data.get("on", data.get(True))
    assert set(triggers) == {"workflow_call", "push", "schedule", "workflow_dispatch"}
    assert triggers["push"]["branches"] == ["main"]
    assert "packaging/ffmpeg/build.sh" in triggers["push"]["paths"]
    assert triggers["workflow_call"]["inputs"]["tag"]["required"] is True
    assert data["permissions"] == {"contents": "read"}
    [job] = data["jobs"].values()
    assert job["runs-on"] == "ubuntu-latest" and "permissions" not in job


def test_the_release_builds_the_video_and_solidcraft_packages_from_pinned_inputs():
    step = _step("Build the extension packages")
    code = without_comments(step)
    assert "scripts\\build-extensions.ps1 @options" in code
    assert '$options = @{ Venv = "$env:RUNNER_TEMP\\venv"; Only = $only }' in code
    # ffmpeg.exe from the FFmpeg job, its source checked again against the tagged build.sh
    assert "$options.FfmpegFolder = $ffmpeg" in code
    assert "'(?m)^FFMPEG_SHA256=([0-9a-f]{64})\\b'" in code and "$hash -ne $pin" in code
    # SolidCraft's zip is never handed in: the script downloads it and checks its pinned SHA-256
    assert "SolidCraftZip" not in code
    build = BUILD_EXTENSIONS.read_text(encoding="utf-8")
    assert re.search(r"^\$solidCraftSha256 = '[0-9a-f]{64}'$", build, re.M)
    upstream = r"https://github\.com/tangency-labs/solidcraft/releases/download/v\$solidCraftVersion/"
    assert re.search(rf"^\$solidCraftUrl = \"{upstream}", build, re.M)
    assert "if ($hash -ne $solidCraftSha256) { throw" in build


FAKE_GH = """#!/bin/sh
# gh for the release steps: lists $FAKE_GH_ASSETS, and downloads a file as a stand-in
if [ "$1 $2" = "release view" ]; then cat "$FAKE_GH_ASSETS"; exit 0; fi
if [ "$1 $2" = "release download" ]; then
    while [ $# -gt 0 ]; do
        case "$1" in --pattern) name=$2; shift ;; --dir) dir=$(printf %s "$2" | tr '\\\\' /); shift ;; esac
        shift
    done
    mkdir -p "$dir" && printf 'PK %s' "$name" > "$dir/$name"; exit 0
fi
exit 1
"""


@pytest.mark.skipif(
    PWSH is None or os.name == "nt", reason="needs pwsh, and a stand-in gh started through its #! line"
)
def test_the_release_fetches_a_package_it_builds_only_when_the_list_pins_it(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(FAKE_GH, encoding="utf-8")
    (bin_dir / "gh").chmod(0o755)
    assets = [
        "video-1.2.3.zip",
        "solidcraft-1.2.3.zip",
        "cad-bridge-1.2.3.zip",
        "video-1.2.2.zip",
        "pyside-setup-everywhere-src-6.12.1.zip",
        "SolidSeas-Setup-1.2.3.exe",
    ]
    (tmp_path / "assets.txt").write_text("\n".join(assets) + "\n", encoding="utf-8")
    listed = tmp_path / "packaging" / "extensions" / "SHA256SUMS.txt"
    listed.parent.mkdir(parents=True)
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "TAG": "v1.2.3",
        "VERSION": "1.2.3",
        "OWN_PACKAGES": "video solidcraft",
        "GITHUB_REPOSITORY": "owner/repo",
        "RUNNER_TEMP": str(tmp_path),
        "FAKE_GH_ASSETS": str(tmp_path / "assets.txt"),
    }
    fetched = tmp_path / "dist" / "extensions"

    # a video package built by hand and pinned is taken; the bridge, built by hand, always is
    listed.write_bytes(
        b"a" * 64
        + b"  video-1.2.3.zip\r\n"
        + b"b" * 64
        + b" *extensions/cad-bridge-1.2.3.zip\n"
        + b"c" * 64
        + b"  solidcraft-1.2.2.zip\n"
    )
    done = _run_step(tmp_path, "Fetch the release's extension packages", **env)
    assert done.returncode == 0, done.stderr
    assert sorted(p.name for p in fetched.iterdir()) == ["cad-bridge-1.2.3.zip", "video-1.2.3.zip"]
    assert (tmp_path / "attached.txt").read_text(encoding="utf-8-sig").split() == assets

    # nothing pinned: a copy an earlier run attached is left for this run's build to replace
    listed.unlink()
    shutil.rmtree(fetched)
    done = _run_step(tmp_path, "Fetch the release's extension packages", **env)
    assert done.returncode == 0, done.stderr
    assert sorted(p.name for p in fetched.iterdir()) == ["cad-bridge-1.2.3.zip"]


STUB_BUILD_EXTENSIONS = r"""param(
    [string]$Venv, [string[]]$Only, [string]$FfmpegFolder = '', [string]$FfmpegSource = '')
@{ Venv = $Venv; Only = @($Only); FfmpegFolder = $FfmpegFolder; FfmpegSource = $FfmpegSource } |
    ConvertTo-Json | Set-Content -LiteralPath (Join-Path $env:RUNNER_TEMP 'called.json')
foreach ($id in $Only) { Set-Content -LiteralPath "dist/extensions/$id-$env:VERSION.zip" -Value 'PK' }
"""


@pytest.mark.skipif(PWSH is None, reason="no pwsh (PowerShell 7) here")
def test_the_release_builds_each_of_its_packages_not_taken_from_the_release(tmp_path):
    import json

    name = "Build the extension packages"
    call = "scripts\\build-extensions.ps1 @options"
    script = _run_block(_step(name))
    assert call in script
    # PowerShell on Linux reads scripts\x.ps1 as a command of a module named scripts
    script = script.replace(call, "& ./scripts/build-extensions.ps1 @options")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "build-extensions.ps1").write_text(STUB_BUILD_EXTENSIONS, encoding="utf-8")
    source = b"the FFmpeg source"
    (tmp_path / "packaging" / "ffmpeg").mkdir(parents=True)
    (tmp_path / "packaging" / "ffmpeg" / "build.sh").write_text(
        f"FFMPEG_VERSION=9.1\nFFMPEG_SHA256={hashlib.sha256(source).hexdigest()}\n", encoding="utf-8"
    )
    ffmpeg = tmp_path / "ffmpeg"
    dist = tmp_path / "dist" / "extensions"
    called, built = tmp_path / "called.json", tmp_path / "built.txt"
    github_env, summary = tmp_path / "github-env.txt", tmp_path / "summary.md"

    def run(own="video solidcraft", present=(), tarball=source):
        for path in (called, github_env, summary):
            path.unlink(missing_ok=True)
        shutil.rmtree(tmp_path / "dist", ignore_errors=True)
        shutil.rmtree(ffmpeg, ignore_errors=True)
        dist.mkdir(parents=True)
        for n in present:
            (dist / n).write_bytes(b"PK pinned")
        if tarball is not None:
            ffmpeg.mkdir()
            (ffmpeg / "ffmpeg.exe").write_bytes(b"MZ")
            (ffmpeg / "ffmpeg-9.1.tar.xz").write_bytes(tarball)
            (ffmpeg / "ffmpeg-9.1.tar.xz.asc").write_bytes(b"sig")
        (tmp_path / "step.ps1").write_text("$ErrorActionPreference = 'Stop'\n" + script, encoding="utf-8")
        env = {
            "VERSION": "1.2.3",
            "OWN_PACKAGES": own,
            "FFMPEG_VERSION": "9.1",
            "RUNNER_TEMP": str(tmp_path),
            "GITHUB_ENV": str(github_env),
            "GITHUB_STEP_SUMMARY": str(summary),
        }
        return subprocess.run(
            [PWSH, "-NoProfile", "-NonInteractive", "-File", str(tmp_path / "step.ps1")],
            cwd=tmp_path,
            env={**os.environ, **env},
            capture_output=True,
            text=True,
            timeout=120,
        )

    def built_names():
        return built.read_text(encoding="utf-8-sig").split()

    # both built, the video package with the FFmpeg job's ffmpeg.exe and its source beside it
    done = run()
    assert done.returncode == 0, done.stderr
    args = json.loads(called.read_text(encoding="utf-8-sig"))
    assert args["Only"] == ["video", "solidcraft"] and args["FfmpegFolder"] == str(ffmpeg)
    assert "ffmpeg-9.1.tar.xz and its signature ffmpeg-9.1.tar.xz.asc" in args["FfmpegSource"]
    assert "SolidSeas 1.2.3" in args["FfmpegSource"]
    assert {"ffmpeg-9.1.tar.xz", "ffmpeg-9.1.tar.xz.asc"} <= {p.name for p in dist.iterdir()}
    assert built_names() == ["video-1.2.3.zip", "solidcraft-1.2.3.zip"]
    assert "EXTENSIONS=true" in github_env.read_text(encoding="utf-8-sig")

    # a pinned video package taken from the release: only SolidCraft is built, with no ffmpeg
    done = run(present=["video-1.2.3.zip"], tarball=None)
    assert done.returncode == 0, done.stderr
    args = json.loads(called.read_text(encoding="utf-8-sig"))
    assert args["Only"] == ["solidcraft"] and args["FfmpegFolder"] == ""
    assert built_names() == ["solidcraft-1.2.3.zip"]

    # both taken from the release: nothing is built, and built.txt is empty
    done = run(present=["video-1.2.3.zip", "solidcraft-1.2.3.zip"], tarball=None)
    assert done.returncode == 0, done.stderr
    assert not called.exists() and built_names() == []
    assert "EXTENSIONS=true" in github_env.read_text(encoding="utf-8-sig")

    # the video package is not built from another tarball, nor without the FFmpeg job's build
    done = run(tarball=b"another source")
    assert done.returncode != 0 and "is not the source packaging" in done.stderr
    done = run(tarball=None)
    assert done.returncode != 0 and "handed over no ffmpeg.exe" in done.stderr
    assert not called.exists()

    # no packages at all: the viewer is built without any, and the summary says so
    done = run(own="", tarball=None)
    assert done.returncode == 0, done.stderr
    assert "EXTENSIONS=false" in github_env.read_text(encoding="utf-8-sig")
    assert "no extension packages" in summary.read_text(encoding="utf-8-sig")


def test_ci_tests_the_viewer_on_the_hosted_windows_runner_only():
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert re.search(r"- os: windows-latest\n\s+extras: dev,app\n", text)
    assert re.search(r"- os: ubuntu-latest\n\s+extras: dev\n", text)
    assert 'pip install -e ".[${{ matrix.extras }}]"' in text and "QT_QPA_PLATFORM: offscreen" in text
    own = text.split("\n  own-linux:\n", 1)[1].split("\n  hosted:\n", 1)[0]
    assert '-e ".[dev]"' in own, "the self-hosted machine installs no Qt"


def test_no_workflow_gives_a_pull_request_write_access_or_the_release_job():
    for workflow in WORKFLOWS:
        text = without_comments(workflow.read_text(encoding="utf-8"))
        assert "pull_request_target" not in text, workflow.name
        if "contents: write" in text:
            assert "pull_request" not in text, workflow.name


def test_the_installer_closes_only_its_own_running_viewer_through_its_window():
    iss = (ROOT / "packaging" / "SolidSeas.iss").read_text(encoding="utf-8")
    code = iss[iss.index("\n[Code]\n") :]
    for needed in (
        "function PrepareToInstall",
        "function InitializeUninstall",
        "CloseMainWindow",
        "StartsWith(",
    ):
        assert needed in code, needed
    for forbidden in ("Stop-Process", "taskkill", "Kill("):
        assert forbidden not in code, forbidden


def test_the_installer_starts_the_viewer_again_only_after_the_viewer_s_own_update():
    """The updater (solidseas_app.update.installer_command) runs Setup with /SILENT and
    /RestartViewer=1 and closes the viewer; Setup starts it again, as the person who started
    Setup, and only then: a person's own install offers to start it as before, and a silent
    install an administrator runs starts nothing."""
    from solidseas_app import update

    run = iss_sections()["Run"]
    person = [line for line in run if "postinstall" in line]
    assert len(person) == 1 and "skipifsilent" in person[0]
    again = [line for line in run if "RestartAfterUpdate" in line]
    assert again == [
        'Filename: "{app}\\{#AppExe}"; Flags: nowait runasoriginaluser; Check: RestartAfterUpdate'
    ]
    assert len(run) == 2
    iss = ISS.read_text(encoding="utf-8")
    code = iss[iss.index("\n[Code]\n") :]
    check = re.search(r"function RestartAfterUpdate\(\): Boolean;\nbegin\n(.*?)\nend;", code, re.S)
    assert check and check.group(1).strip() == (
        "Result := WizardSilent and (ExpandConstant('{param:RestartViewer|0}') = '1');"
    )
    command = update.installer_command("setup.exe", "folder", mode="")
    assert "/SILENT" in command and "/RestartViewer=1" in command
    # the updater finds the copy's uninstall entry by the installer's AppId
    assert update.APP_ID == iss_setup()["AppId"].replace("{{", "{")


# -- the right-click menu (packaging/ContextMenu.iss) ----------------------------------------
_PARAM = re.compile(r'(\w+): ("(?:[^"]|"")*"|[^;]*)(?:;\s*|$)')


def _params(line: str) -> dict[str, str]:
    """An Inno Setup entry's parameters, each quoted value unquoted."""
    out = {}
    for name, value in _PARAM.findall(line):
        value = value.strip()
        if value.startswith('"'):
            value = value[1:-1].replace('""', '"')
        out[name] = value
    return out


def _registry(*, lite: bool = False) -> list[dict[str, str]]:
    return [_params(line) for line in iss_sections(lite=lite)["Registry"] if not line.startswith("#")]


def test_the_context_menu_include_is_what_the_code_writes():
    """packaging/ContextMenu.iss is written by scripts/write-context-menu.py from the code
    that decides each file type's entries; run it after changing that code."""
    from solidseas_app.viewer import contextmenu

    assert CONTEXT_MENU.read_text(encoding="ascii").replace("\r\n", "\n") == contextmenu.iss_text(), (
        "run: PYTHONPATH=src python scripts/write-context-menu.py"
    )
    assert '#include "ContextMenu.iss"' in ISS.read_text(encoding="utf-8")


def test_the_right_click_menu_is_a_task_on_by_default_that_an_administrator_can_leave_out():
    for lite in (False, True):
        tasks = [t for t in iss_sections(lite=lite)["Tasks"] if t.startswith('Name: "contextmenu"')]
        assert len(tasks) == 1 and "unchecked" not in tasks[0], lite
        assert 'Description: "Add SolidSeas to the right-click menu"' in tasks[0]
        for entry in _registry(lite=lite):
            deletes = "deletekey" in entry["Flags"].split()
            assert entry["Tasks"] == ("not contextmenu" if deletes else "contextmenu"), entry
    for doc in ("docs/guide/building.md", "docs/LITE.md", "docs/guide/installing.md"):
        assert '/MERGETASKS="!contextmenu"' in (ROOT / doc).read_text(encoding="utf-8"), doc


def test_every_right_click_command_starts_the_installed_viewer_with_one_of_its_options_and_the_file():
    from solidseas_app.viewer import contextmenu
    from solidseas_app.viewer.app import build_parser

    options = {o for a in build_parser()._actions for o in a.option_strings}
    for lite in (False, True):
        commands = [e["ValueData"] for e in _registry(lite=lite) if e["Subkey"].endswith("\\command")]
        assert commands
        for command in commands:
            m = re.fullmatch(r'"\{app\}\\\{#AppExe\}" (--[a-z-]+) "%1"', command)
            assert m, command
            assert m.group(1) in options and m.group(1) in {e.option for e in contextmenu.ENTRIES}


def test_the_right_click_menu_writes_its_own_keys_under_hka_and_its_uninstaller_removes_them():
    containers = re.compile(r"Software\\Classes\\SystemFileAssociations\\\.\w+(\\shell)?")
    ours = re.compile(
        r"Software\\Classes\\(SystemFileAssociations\\\.\w+\\shell\\(SolidSeas|SolidSeasLite)"
        r"|(SolidSeas|SolidSeasLite)\.Menu\.[A-Z]\w+(\\shell\\\d\d\w+(\\command)?)?)"
    )
    for lite in (False, True):
        for entry in _registry(lite=lite):
            assert entry["Root"] == "HKA", entry
            flags = entry["Flags"].split()
            if containers.fullmatch(entry["Subkey"]):
                # the two keys above a submenu, which may hold another program's entries
                assert entry["ValueType"] == "none" and flags == ["uninsdeletekeyifempty"], entry
            else:
                assert ours.fullmatch(entry["Subkey"]), entry
                assert flags in (["uninsdeletekey"], ["deletekey"]), entry
                if flags == ["deletekey"]:
                    assert entry["ValueType"] == "none", entry


def test_the_right_click_menu_changes_no_association_or_default_verb():
    for lite in (False, True):
        for entry in _registry(lite=lite):
            subkey = entry["Subkey"]
            assert not re.match(r"Software\\Classes\\\.", subkey), subkey  # a type's own key: its ProgID
            assert "OpenWithProgids" not in subkey and "OpenWithList" not in subkey
            if entry["ValueType"] != "none":
                # the default value of a shell key is the default verb; of a type's key, its ProgID
                assert not (entry["ValueName"] == "" and not subkey.endswith("\\command")), entry
                assert not subkey.endswith("\\shell"), entry
    assert iss_setup()["ChangesAssociations"] == "no"


def test_lite_s_right_click_menu_has_names_of_its_own():
    def keys(lite: bool) -> set[str]:
        out = set()
        for e in _registry(lite=lite):
            if "uninsdeletekeyifempty" not in e["Flags"]:
                out.add(e["Subkey"])
        return out

    full, lite = keys(False), keys(True)
    assert full and lite and not full & lite
    assert all("SolidSeasLite" in k for k in lite) and not any("SolidSeasLite" in k for k in full)
    menus = {e["ValueData"] for e in _registry(lite=True) if e.get("ValueName") == "MUIVerb"}
    assert "SolidSeas Lite" in menus and "SolidSeas" not in menus


def test_the_release_workflow_s_registry_check_passes_on_what_the_installer_writes():
    """scripts/check-context-menu.py's check (contextmenu.registry_problems) on the keys the
    [Registry] entries write, read as Inno Setup writes them: none missing, and every key
    gone once they are removed."""
    from solidseas_app.viewer import contextmenu

    for lite in (False, True):
        app = r"C:\Program Files\SolidSeas Lite" if lite else r"C:\Program Files\SolidSeas"
        exe = f"{app}\\{contextmenu.EXE[lite]}"
        store: dict[tuple[str, str], str] = {}
        for e in _registry(lite=lite):
            if e["ValueType"] == "string":
                data = e["ValueData"].replace("{app}", app).replace("{#AppExe}", contextmenu.EXE[lite])
                store[(e["Subkey"].removeprefix("Software\\Classes\\").casefold(), e["ValueName"])] = data

        def read(subkey: str, value: str, store=store):
            return store.get((subkey.casefold(), value))

        assert contextmenu.registry_problems(read, exe=exe, lite=lite) == [], lite
        assert contextmenu.registry_problems(lambda s, v: None, exe=exe, lite=lite, installed=False) == []
        assert contextmenu.registry_problems(read, exe=exe, lite=lite, installed=False)  # still there
        assert contextmenu.registry_problems(read, exe=exe.replace("Program", "Other"), lite=lite)
        missing = dict(store)
        missing.pop(next(k for k in missing if k[0].endswith("\\command")))

        def read_missing(subkey: str, value: str, missing=missing):
            return missing.get((subkey.casefold(), value))

        assert len(contextmenu.registry_problems(read_missing, exe=exe, lite=lite)) == 1
