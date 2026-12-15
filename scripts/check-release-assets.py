"""Check the files of a release before it is published (docs/guide/building.md, Making a
release).

    python scripts/check-release-assets.py FOLDER [--attached NAMES] [--built NAMES] [--version X.Y.Z]

FOLDER holds the files you are about to attach to the release. With --attached, NAMES is a
file listing, one a line, the names of the files already attached to it (the release
workflow writes it from the release), which count as well. With --built, NAMES is a file
listing the packages in FOLDER that the release workflow built itself from the tagged source.

It checks two things. First, that each extension package (<id>-<version>.zip) is the one
the release's commit accepted: packaging/extensions/SHA256SUMS.txt, the list of the packages
committed with the tagged source, lists its SHA-256 under its name, and every package it
lists for this version is attached. A zip swapped on the release page, or one nobody
committed, is refused. A package the workflow built is taken without a line in the list,
since it comes from the tagged source and not from the release page, but when the list has
a line for it, the build must have the SHA-256 that line pins. Lines for another version are
ignored, and a release with no packages needs no list.

Second, the source archives licenses/SOURCE.txt promises beside every release, as the LGPL
asks: the Qt source (qt-everywhere-src-<Qt>.tar.xz or qtbase-everywhere-src-<Qt>.tar.xz)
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
import hashlib
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# The SHA-256s of the release's extension packages, committed with the tagged source.
PACKAGE_LIST_NAME = "packaging/extensions/SHA256SUMS.txt"
PACKAGE_LIST = ROOT / PACKAGE_LIST_NAME
# A line as sha256sum writes it; a name may carry a folder (extensions/<zip>, as
# scripts/build-viewer.ps1 -WithExtensions writes it), and only the file name counts.
_SUM_LINE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(\S.*?)\s*$")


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


def committed_packages(version: str) -> tuple[dict[str, str], list[str]]:
    """The packages of ``version`` the committed list accepts, name to SHA-256, and a problem
    for each line that is not a checksum line. No list means no packages."""
    listed: dict[str, str] = {}
    problems: list[str] = []
    if not PACKAGE_LIST.is_file():
        return listed, problems
    for number, line in enumerate(PACKAGE_LIST.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        found = _SUM_LINE.match(line)
        if found is None:
            problems.append(f"line {number} is not a line of {PACKAGE_LIST_NAME} as sha256sum writes it")
            continue
        name = re.split(r"[\\/]", found.group(2))[-1]
        digest = found.group(1).lower()
        if not name.endswith(f"-{version}.zip"):
            continue  # an earlier release's package, left in the list
        if listed.get(name, digest) != digest:
            problems.append(f"{PACKAGE_LIST_NAME} lists {name} twice with different SHA-256s")
        listed[name] = digest
    return listed, problems


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def package_problems(
    folder: Path, names: set[str], *, version: str, built: frozenset[str] = frozenset()
) -> list[str]:
    """Every attached package that is not the one the committed list accepts, and every
    package the list names that is not attached. A package in ``built`` was built from the
    tagged source by the release workflow: it needs no line in the list, but must match one
    that names it."""
    listed, problems = committed_packages(version)
    for name in sorted(built):
        if not (folder / name).is_file():
            problems.append(f"{name} was built, but is not in {folder}")
    for name in sorted(n for n in names if n.lower().endswith(".zip")):
        if name.startswith("pyside-setup-everywhere-src-"):
            continue  # Qt for Python's source, not a package
        if not name.endswith(f"-{version}.zip"):
            problems.append(f"{name} is not a package of {version} (its name must end in -{version}.zip)")
        elif name in built and name not in listed:
            continue  # built from the tagged source, and nothing pins it
        elif name in built and (folder / name).is_file() and _sha256(folder / name) != listed[name]:
            problems.append(
                f"{name}, built from the tagged source, is not the package {PACKAGE_LIST_NAME} "
                "pins for this version: its SHA-256 differs. Attach the pinned package to the "
                "release and run the workflow again, which then takes it instead of building one"
            )
        elif name not in listed:
            problems.append(
                f"{name} is not listed in {PACKAGE_LIST_NAME} at the release's commit; build the "
                "packages from that commit and commit their SHA256SUMS.txt there before tagging it"
            )
        elif not (folder / name).is_file():
            problems.append(f"{name} is attached but not in {folder}, so its SHA-256 cannot be checked")
        elif _sha256(folder / name) != listed[name]:
            problems.append(f"{name} is not the package {PACKAGE_LIST_NAME} accepted: its SHA-256 differs")
    for name in sorted(set(listed) - names):
        problems.append(f"{PACKAGE_LIST_NAME} lists {name}, which is not attached")
    return problems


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
    folder: Path,
    attached: set[str] = frozenset(),
    *,
    version: str | None = None,
    built: set[str] = frozenset(),
) -> list[str]:
    """Every problem with the release whose files are ``folder``'s and ``attached``, of which
    the packages ``built`` were built by the release workflow."""
    version = version or release_version()
    names, problems = _folder_files(folder)
    names |= set(attached)
    problems += package_problems(folder, names, version=version, built=frozenset(built))
    problems += [
        f"missing {what}"
        for what in missing_source(names, version=version, qt=qt_version(), ffmpeg=ffmpeg_version())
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
    ap.add_argument(
        "--built", type=Path, help="a file naming, one a line, the packages the release workflow built"
    )
    ap.add_argument("--version", help="the release's version (default: this checkout's)")
    args = ap.parse_args(argv)
    if not args.folder.is_dir():
        print(f"{args.folder} is not a folder", file=sys.stderr)
        return 2

    def names(path: Path | None) -> set[str]:
        if path is None:
            return set()
        return {n.strip() for n in path.read_text(encoding="utf-8-sig").splitlines() if n.strip()}

    problems = check(args.folder, names(args.attached), version=args.version, built=names(args.built))
    for problem in problems:
        print(f"release: {problem}")
    if problems:
        print("The release is not complete; attach what is missing before publishing it.")
        return 1
    print("The release has every file it must carry.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
