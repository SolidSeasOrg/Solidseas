"""scripts/check-release-assets.py, the check a maintainer runs on a release's files before
publishing it and the release workflow runs again before it builds anything: the LGPL source
that licenses/SOURCE.txt promises beside every release is attached."""

import importlib.util
from pathlib import Path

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
    attached = tmp_path / "attached.txt"
    attached.write_text("﻿" + "\n".join(_source()) + "\n", encoding="utf-8")  # pwsh may write a BOM
    assert R.main([str(folder), "--attached", str(attached)]) == 1
    out = capsys.readouterr().out
    assert f"ffmpeg-{FFMPEG}.tar.xz" in out and "pyside" not in out
    for name in (f"ffmpeg-{FFMPEG}.tar.xz", f"ffmpeg-{FFMPEG}.tar.xz.asc"):
        (folder / name).write_bytes(b"x")
    assert R.main([str(folder), "--attached", str(attached)]) == 0
    assert R.main([str(tmp_path / "nowhere")]) == 2


def test_the_release_workflow_runs_the_check_before_it_builds():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    at = workflow.index("- name: Check the release's files")
    assert at < workflow.index("- name: Build the installer")
    body = workflow[at : workflow.index("- name:", at + 1)]
    assert (
        "scripts\\check-release-assets.py" in body
        and "--attached" in body
        and "--version $env:VERSION" in body
    )
