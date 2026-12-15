"""scripts/check-release-assets.py, the check a maintainer runs on a release's files before
publishing it and the release workflow runs again before it builds anything: the LGPL source
that licenses/SOURCE.txt promises beside every release is attached, and every extension
package attached is the one whose SHA-256 the release's tagged source lists."""

import hashlib
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "check_release_assets", ROOT / "scripts" / "check-release-assets.py"
)
R = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(R)

VERSION = R.release_version()
QT = R.qt_version()
FFMPEG = R.ffmpeg_version()


def _folder(tmp_path: Path, *names: str) -> Path:
    folder = tmp_path / "release"
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_bytes(b"not empty")
    return folder


def _source(qt: str = "qt-everywhere") -> list[str]:
    return [f"{qt}-src-{QT}.tar.xz", f"pyside-setup-everywhere-src-{QT}.zip"]


@pytest.fixture(autouse=True)
def no_list_committed(tmp_path, monkeypatch):
    """Each test says what the release's commit lists, not this checkout's own file."""
    monkeypatch.setattr(R, "PACKAGE_LIST", tmp_path / "committed" / "SHA256SUMS.txt")


def _commit(*lines: str) -> None:
    R.PACKAGE_LIST.parent.mkdir(parents=True, exist_ok=True)
    R.PACKAGE_LIST.write_text("".join(f"{line}\n" for line in lines), encoding="ascii")


def _sum(data: bytes, name: str) -> str:
    return f"{hashlib.sha256(data).hexdigest()}  {name}"


def test_the_versions_are_the_ones_this_checkout_builds():
    from test_build_lock import locked

    assert QT == locked()["pyside6-essentials"][0]
    source = (ROOT / "licenses" / "SOURCE.txt").read_text(encoding="utf-8")
    for name in (*_source(), f"qtbase-everywhere-src-{QT}.tar.xz", f"ffmpeg-{FFMPEG}.tar.xz"):
        assert name in source, f"SOURCE.txt does not promise {name}"
    assert VERSION.count(".") == 2


def test_a_release_without_the_qt_source_is_refused(tmp_path):
    problems = R.check(_folder(tmp_path, "SolidSeas-Setup.exe"))
    assert len(problems) == 2
    assert (
        f"qt-everywhere-src-{QT}.tar.xz" in problems[0]
        and f"pyside-setup-everywhere-src-{QT}.zip" in problems[1]
    )
    assert R.check(_folder(tmp_path, *_source())) == []
    assert R.check(_folder(tmp_path / "b", *_source("qtbase-everywhere"))) == [], (
        "qtbase alone is the Qt it carries"
    )


def test_the_video_package_needs_ffmpeg_s_source_and_its_signature(tmp_path):
    folder = _folder(tmp_path, *_source(), f"video-{VERSION}.zip")
    _commit(_sum(b"not empty", f"video-{VERSION}.zip"))
    problems = R.check(folder)
    assert [p for p in problems if "FFmpeg" in p] == problems and len(problems) == 2
    (folder / f"ffmpeg-{FFMPEG}.tar.xz").write_bytes(b"source")
    (folder / f"ffmpeg-{FFMPEG}.tar.xz.asc").write_bytes(b"signature")
    assert R.check(folder) == []


def test_files_already_attached_count_and_an_empty_file_does_not(tmp_path):
    folder = _folder(tmp_path)
    assert R.check(folder, set(_source())) == []
    (folder / f"pyside-setup-everywhere-src-{QT}.zip").write_bytes(b"")
    assert R.check(folder, {_source()[0]}) == [f"pyside-setup-everywhere-src-{QT}.zip is empty"]


def test_the_command_line_says_what_is_missing(tmp_path, capsys):
    folder = _folder(tmp_path, f"video-{VERSION}.zip")
    _commit(_sum(b"not empty", f"video-{VERSION}.zip"))
    attached = tmp_path / "attached.txt"
    attached.write_text("\ufeff" + "\n".join(_source()) + "\n", encoding="utf-8")  # pwsh may write a BOM
    assert R.main([str(folder), "--attached", str(attached)]) == 1
    out = capsys.readouterr().out
    assert f"ffmpeg-{FFMPEG}.tar.xz" in out and "pyside" not in out
    for name in (f"ffmpeg-{FFMPEG}.tar.xz", f"ffmpeg-{FFMPEG}.tar.xz.asc"):
        (folder / name).write_bytes(b"x")
    assert R.main([str(folder), "--attached", str(attached)]) == 0
    assert R.main([str(tmp_path / "nowhere")]) == 2


def test_an_attached_package_is_the_one_the_release_s_commit_lists(tmp_path):
    """Security audit A3: the workflow took whatever zips were attached, checked only against
    a SHA256SUMS.txt attached by the same hand. A package is now accepted only when the
    release's tagged source lists its SHA-256 under its name, for this version, so a zip
    swapped on the release page is refused."""
    video, bridge = b"MZ the video package", b"MZ the bridge package"
    folder = _folder(tmp_path, *_source())
    (folder / f"video-{VERSION}.zip").write_bytes(video)
    (folder / f"cad-bridge-{VERSION}.zip").write_bytes(bridge)
    for name in (f"ffmpeg-{FFMPEG}.tar.xz", f"ffmpeg-{FFMPEG}.tar.xz.asc"):
        (folder / name).write_bytes(b"source")
    _commit(_sum(video, f"video-{VERSION}.zip"), _sum(bridge, f"cad-bridge-{VERSION}.zip"))
    assert R.check(folder) == []
    (folder / f"video-{VERSION}.zip").write_bytes(b"MZ another program")  # swapped after the commit
    (problem,) = R.check(folder)
    assert f"video-{VERSION}.zip" in problem and "not the package" in problem
    (folder / f"video-{VERSION}.zip").write_bytes(video)
    (folder / f"solidcraft-{VERSION}.zip").write_bytes(b"MZ not listed")
    (folder / "video-0.0.1.zip").write_bytes(video)
    problems = R.check(folder)
    assert len(problems) == 2
    assert f"solidcraft-{VERSION}.zip is not listed" in problems[0]
    assert "video-0.0.1.zip is not a package of" in problems[1]


def test_a_listed_package_must_be_attached_and_one_attached_must_be_at_hand(tmp_path):
    folder = _folder(tmp_path, *_source())
    _commit(_sum(b"MZ", f"cad-bridge-{VERSION}.zip"))
    (problem,) = R.check(folder)
    assert f"cad-bridge-{VERSION}.zip" in problem and "not attached" in problem
    # attached to the release but not in the folder the check was given: its bytes are unknown
    (problem,) = R.check(folder, {f"cad-bridge-{VERSION}.zip"})
    assert "its SHA-256 cannot be checked" in problem


def test_a_package_the_workflow_built_needs_no_line_but_must_match_one(tmp_path):
    """The release workflow builds the video and SolidCraft packages from the tagged source,
    so the list at the tag has no line for them. A package it built is taken without one; a
    line that does name it pins it, and a build with another SHA-256 is refused."""
    video, solidcraft = b"MZ the video package", b"MZ the SolidCraft package"
    folder = _folder(tmp_path, *_source(), f"ffmpeg-{FFMPEG}.tar.xz", f"ffmpeg-{FFMPEG}.tar.xz.asc")
    (folder / f"video-{VERSION}.zip").write_bytes(video)
    (folder / f"solidcraft-{VERSION}.zip").write_bytes(solidcraft)
    built = {f"video-{VERSION}.zip", f"solidcraft-{VERSION}.zip"}
    assert len(R.check(folder)) == 2, "unbuilt and unlisted, both are refused"
    assert R.check(folder, built=built) == []
    # an earlier run's copy attached under the same name is replaced, never refused
    assert R.check(folder, {f"video-{VERSION}.zip"}, built=built) == []
    _commit(_sum(video, f"video-{VERSION}.zip"))
    assert R.check(folder, built=built) == []
    _commit(_sum(b"MZ a package built by hand", f"video-{VERSION}.zip"))
    (problem,) = R.check(folder, built=built)
    assert f"video-{VERSION}.zip, built from the tagged source" in problem and "SHA-256 differs" in problem
    # a package the workflow says it built must be there
    _commit()
    (problem,) = R.check(_folder(tmp_path / "b", *_source()), built={f"solidcraft-{VERSION}.zip"})
    assert "was built, but is not in" in problem
    # a zip attached by hand that nobody pinned is still refused beside the built ones
    (folder / f"cad-bridge-{VERSION}.zip").write_bytes(b"MZ the bridge")
    (problem,) = R.check(folder, built=built)
    assert f"cad-bridge-{VERSION}.zip is not listed" in problem


def test_the_command_line_takes_the_built_packages_from_a_file(tmp_path):
    folder = _folder(tmp_path, *_source(), f"ffmpeg-{FFMPEG}.tar.xz", f"ffmpeg-{FFMPEG}.tar.xz.asc")
    (folder / f"video-{VERSION}.zip").write_bytes(b"MZ")
    built = tmp_path / "built.txt"
    built.write_text(f"\ufeffvideo-{VERSION}.zip\r\n", encoding="utf-8")
    assert R.main([str(folder)]) == 1
    assert R.main([str(folder), "--built", str(built)]) == 0


def test_a_release_without_packages_needs_no_list(tmp_path):
    folder = _folder(tmp_path, *_source())
    assert not R.PACKAGE_LIST.exists() and R.check(folder) == []
    _commit(_sum(b"MZ", "video-0.0.1.zip"))  # an earlier release's list, still committed
    assert R.check(folder) == []
    (folder / f"video-{VERSION}.zip").write_bytes(b"MZ")
    (problem, *_ffmpeg) = R.check(folder)
    assert f"video-{VERSION}.zip is not listed" in problem
    _commit("not a checksum line")
    assert any("is not a line of" in p for p in R.check(_folder(tmp_path / "c", *_source())))


def test_the_release_workflow_runs_the_check_before_it_builds():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    at = workflow.index("- name: Check the release's files")
    assert workflow.index("- name: Fetch the release's extension packages") < at
    assert at < workflow.index("- name: Accept the extension packages")
    assert at < workflow.index("- name: Build the installer")
    body = workflow[at : workflow.index("- name:", at + 1)]
    assert (
        "scripts\\check-release-assets.py" in body
        and "--attached" in body
        and "--version $env:VERSION" in body
    )
    # nothing attached by hand decides which packages are accepted
    assert "--pattern SHA256SUMS.txt" not in workflow
    assert "against SHA256SUMS.txt" not in workflow


def test_the_committed_list_is_where_the_build_writes_its_own():
    assert R.PACKAGE_LIST_NAME == "packaging/extensions/SHA256SUMS.txt"
    hook = (ROOT / "scripts" / "git-hooks" / "pre-commit-version").read_text(encoding="utf-8")
    assert R.PACKAGE_LIST_NAME in hook
    build = (ROOT / "scripts" / "build-extensions.ps1").read_text(encoding="utf-8")
    assert R.PACKAGE_LIST_NAME.replace("/", "\\") in build
