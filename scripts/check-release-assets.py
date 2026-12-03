"""Check the files of a release before it is published (docs/guide/building.md, Making a
release).

    python scripts/check-release-assets.py FOLDER [--attached NAMES] [--version X.Y.Z]

FOLDER holds the files you are about to attach to the release. With --attached, NAMES is a
file listing, one a line, the names of the files already attached to it (the release
workflow writes it from the release), which count as well.

It checks the source archives licenses/SOURCE.txt promises beside every release, as the
LGPL asks: the Qt source (qt-everywhere-src-<Qt>.tar.xz or qtbase-everywhere-src-<Qt>.tar.xz)
and the Qt for Python source (pyside-setup-everywhere-src-<Qt>.zip) always, and with the
video package (video-<version>.zip) ffmpeg-<FFmpeg>.tar.xz and its signature. The versions
are the ones this checkout builds: Qt from requirements/build-windows.txt, FFmpeg from
packaging/ffmpeg/build.sh, and the release's from src/solidseas/__init__.py. SolidSeas' own
source is not checked: GitHub attaches it to every release itself.

It prints what is missing and exits 1, or says the release is complete and exits 0. It
needs only the standard library, so the release workflow runs it before anything is built.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _pinned(path: Path, pattern: str, what: str) -> str:
    found = re.search(pattern, path.read_text(encoding="utf-8"), re.M)
    if found is None:
        raise SystemExit(f"{path.relative_to(ROOT) if path.is_relative_to(ROOT) else path} names no {what}")
    return found.group(1)


def release_version(root: Path = ROOT) -> str:
    return _pinned(root / "src" / "solidseas" / "__init__.py", r'^__version__ = "([^"]+)"', "version")


def qt_version(root: Path = ROOT) -> str:
    return _pinned(root / "requirements" / "build-windows.txt", r"^pyside6-essentials==(\S+)", "PySide6")


def ffmpeg_version(root: Path = ROOT) -> str:
    return _pinned(root / "packaging" / "ffmpeg" / "build.sh", r"^FFMPEG_VERSION=(\S+)$", "FFmpeg version")


def missing_source(names: set[str], *, version: str, qt: str, ffmpeg: str) -> list[str]:
    """What the release lacks of the LGPL source licenses/SOURCE.txt promises beside it."""
    missing = []
    qt_archives = (f"qt-everywhere-src-{qt}.tar.xz", f"qtbase-everywhere-src-{qt}.tar.xz")
    if not any(n in names for n in qt_archives):
        missing.append(f"the Qt {qt} source: {qt_archives[0]} or {qt_archives[1]}")
    pyside = f"pyside-setup-everywhere-src-{qt}.zip"
    if pyside not in names:
        missing.append(f"the Qt for Python {qt} source: {pyside}")
    if f"video-{version}.zip" in names:
        for name in (f"ffmpeg-{ffmpeg}.tar.xz", f"ffmpeg-{ffmpeg}.tar.xz.asc"):
            if name not in names:
                missing.append(f"the FFmpeg {ffmpeg} source the video package needs: {name}")
    return missing


def _folder_files(folder: Path) -> tuple[set[str], list[str]]:
    """The names of the plain files in ``folder``, and a problem for each empty one."""
    names, problems = set(), []
    for entry in sorted(os.scandir(folder), key=lambda e: e.name):
        if entry.is_file(follow_symlinks=False):
            names.add(entry.name)
            if entry.stat(follow_symlinks=False).st_size == 0:
                problems.append(f"{entry.name} is empty")
    return names, problems


def check(
    folder: Path, attached: set[str] = frozenset(), *, root: Path = ROOT, version: str | None = None
) -> list[str]:
    """Every problem with the release whose files are ``folder``'s and ``attached``."""
    version = version or release_version(root)
    names, problems = _folder_files(folder)
    names |= set(attached)
    problems += [
        f"missing {what}"
        for what in missing_source(names, version=version, qt=qt_version(root), ffmpeg=ffmpeg_version(root))
    ]
    if f"occt-{version}.zip" in names:
        print(
            "note: the OCCT package's source archives, which occt-build.txt in it names, are not "
            "checked here; check them by hand"
        )
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="scripts/check-release-assets.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("folder", type=Path, help="the files you are about to attach to the release")
    ap.add_argument("--attached", type=Path, help="a file naming, one a line, the files already attached")
    ap.add_argument("--version", help="the release's version (default: this checkout's)")
    args = ap.parse_args(argv)
    if not args.folder.is_dir():
        print(f"{args.folder} is not a folder", file=sys.stderr)
        return 2
    attached: set[str] = set()
    if args.attached is not None:
        attached = {
            n.strip() for n in args.attached.read_text(encoding="utf-8-sig").splitlines() if n.strip()
        }
    problems = check(args.folder, attached, version=args.version)
    for problem in problems:
        print(f"release: {problem}")
    if problems:
        print("The release is not complete; attach what is missing before publishing it.")
        return 1
    print("The release has every file it must carry.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
