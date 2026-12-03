"""Updates: whether a newer SolidSeas release is out, and the signed files of a release
(``docs/UPDATES.md``). It imports no Qt; the viewer's Help > Check for Updates, its daily
check and its updater are :mod:`solidseas_app.viewer.updates`, and the Extensions page's
downloads :mod:`.extensions.download`. Every request goes through :mod:`.online`, which
applies the machine policy's ``DisableUpdates`` first.

* :func:`newer_release` asks GitHub for the latest release of SolidSeasOrg/Solidseas and
  returns it only when its version is above the one running: never the same version and
  never an older one.
* :func:`signed_sums` downloads a release's ``SHA256SUMS.txt`` and its minisign signature,
  ``SHA256SUMS.txt.minisig``, checks the signature with the release key SolidSeas carries
  (:data:`RELEASE_KEY`), and that the signature's trusted comment names that same release
  (``version:X.Y.Z``), so a list signed for an older release cannot be passed off as a
  newer one's. A release without a signature, a signature by another key, a list changed
  after signing or a comment for another version is refused.
* :func:`download_installer` downloads ``SolidSeas-Setup-<version>.exe`` into a folder the
  caller made for it, at most :data:`MAX_INSTALLER` bytes, and keeps it only when its
  SHA-256 is the one the signed list gives.
* :func:`how_installed` tells an installed copy (one the installer put there, with its
  uninstaller beside it) from a copy that runs on its own (``SolidSeasViewer.exe``) and from
  a source checkout; only an installed copy is updated in place.
  :func:`installer_command` is how the updater runs the installer: silently, in the same
  install mode as the copy running (:func:`install_mode`), starting the viewer again once
  it has finished.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass

from solidseas import __version__

from . import minisign, online

REPOSITORY = "SolidSeasOrg/Solidseas"
# The release signing key, in minisign's format, and its key id as minisign shows it. Each
# release's SHA256SUMS.txt is signed with the matching private key, which never leaves the
# release maintainer's keeping.
RELEASE_KEY = "RWR1Ur6NPuYZuINMPMkC7yvJ4inX2oRGKVUF+neRziUXtMt6eQyDYpYG"
RELEASE_KEY_ID = "B819E63E8DBE5275"
SUMS = "SHA256SUMS.txt"
SUMS_SIGNATURE = SUMS + ".minisig"
MAX_RELEASE_JSON = 4 * 1024 * 1024
MAX_SUMS = 64 * 1024
MAX_INSTALLER = 1024**3
MAX_NOTES = 20_000  # characters of release notes shown
APP_ID = "{E5DE8A19-905E-4947-9398-EB4442E16FAE}"  # packaging/SolidSeas.iss
UNINSTALL_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}_is1"
DOWNLOAD_PREFIX = "SolidSeas-update-"
RESTART_PARAMETER = "/RestartViewer=1"  # read by packaging/SolidSeas.iss's RestartAfterUpdate

INSTALLED, PORTABLE, SOURCE = "installed", "portable", "source"
_VERSION = re.compile(r"v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})")
_SUM_LINE = re.compile(r"([0-9a-fA-F]{64}) [ *]([^\s/\\][^/\\]{0,199})")


class UpdateError(Exception):
    """An update refused or failed, with what to tell the person."""


class NotSigned(UpdateError):
    """The release carries no ``SHA256SUMS.txt.minisig``."""


@dataclass(frozen=True)
class Endpoints:
    """Where releases are: GitHub's API for the latest release, and the addresses of a
    release's files and page. Tests give a local stand-in."""

    latest: str = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
    downloads: str = f"https://github.com/{REPOSITORY}/releases/download"
    pages: str = f"https://github.com/{REPOSITORY}/releases/tag"

    def asset(self, version: str, name: str) -> str:
        return f"{self.downloads}/v{version}/{urllib.parse.quote(name)}"

    def page(self, version: str) -> str:
        return f"{self.pages}/v{version}"


GITHUB = Endpoints()


def parse_version(text: str) -> tuple[int, int, int] | None:
    """``X.Y.Z`` (or a tag ``vX.Y.Z``) as numbers; None for anything else, a pre-release
    included."""
    m = _VERSION.fullmatch(text.strip()) if isinstance(text, str) else None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


@dataclass(frozen=True)
class Release:
    """A release: its version (``0.2.620``), its notes as GitHub has them (plain text to
    show, never markup to run), and the names of the files attached to it."""

    version: str
    notes: str
    assets: frozenset[str]

    @property
    def installer(self) -> str:
        return f"SolidSeas-Setup-{self.version}.exe"

    @property
    def signed(self) -> bool:
        return SUMS_SIGNATURE in self.assets


def _notes(raw: object) -> str:
    text = raw if isinstance(raw, str) else ""
    text = "".join(c for c in text if c in "\n\t" or ord(c) >= 32).replace("\r", "")
    return text if len(text) <= MAX_NOTES else text[:MAX_NOTES] + "\n..."


def latest_release(*, endpoints: Endpoints = GITHUB, cancelled: Callable[[], bool] | None = None) -> Release:
    """The latest release GitHub lists (drafts and pre-releases are never "latest")."""
    raw = online.get_json(
        endpoints.latest, limit=MAX_RELEASE_JSON, what="GitHub's answer", cancelled=cancelled
    )
    if not isinstance(raw, dict) or raw.get("draft") or raw.get("prerelease"):
        raise UpdateError("GitHub's answer is not a release.")
    tag = raw.get("tag_name")
    numbers = parse_version(tag) if isinstance(tag, str) and tag.startswith("v") else None
    if numbers is None:
        raise UpdateError(f"The latest release's tag, {str(tag)[:40]!r}, is not a version.")
    assets = raw.get("assets") if isinstance(raw.get("assets"), list) else []
    names = frozenset(
        a["name"] for a in assets[:1000] if isinstance(a, dict) and isinstance(a.get("name"), str)
    )
    return Release(".".join(map(str, numbers)), _notes(raw.get("body")), names)


def is_newer(version: str, current: str = __version__) -> bool:
    """Whether ``version`` is above ``current``; False when either is not a version."""
    mine, theirs = parse_version(current), parse_version(version)
    return mine is not None and theirs is not None and theirs > mine


def newer_release(
    current: str = __version__,
    *,
    endpoints: Endpoints = GITHUB,
    cancelled: Callable[[], bool] | None = None,
) -> Release | None:
    """The latest release when it is newer than ``current``; None when it is not."""
    release = latest_release(endpoints=endpoints, cancelled=cancelled)
    return release if is_newer(release.version, current) else None


def parse_sums(data: bytes) -> dict[str, str]:
    """``SHA256SUMS.txt`` as ``sha256sum`` writes it: file name -> SHA-256 (lower case). A
    line that is not one, a name given twice or a list that is not ASCII refuses it all."""
    if len(data) > MAX_SUMS:
        raise UpdateError("SHA256SUMS.txt is larger than such a list is.")
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise UpdateError("SHA256SUMS.txt is not the list sha256sum writes.") from None
    sums: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        m = _SUM_LINE.fullmatch(line.rstrip())
        if m is None:
            raise UpdateError("SHA256SUMS.txt holds a line that is not a SHA-256 and a file name.")
        name = m.group(2)
        if name.casefold() in {n.casefold() for n in sums}:
            raise UpdateError(f"SHA256SUMS.txt names {name} twice.")
        sums[name] = m.group(1).lower()
    if not sums:
        raise UpdateError("SHA256SUMS.txt lists no files.")
    return sums


def check_signed(data: bytes, signature: bytes, version: str, key: str = RELEASE_KEY) -> dict[str, str]:
    """The list ``data`` once its ``signature`` is checked with ``key`` and its trusted
    comment names ``version`` (module notes)."""
    try:
        comment = minisign.verify(data, signature, key)
        fields = minisign.trusted_fields(comment)
    except minisign.SignatureError as exc:
        raise UpdateError(f"The release's signature is refused: {exc}.") from None
    if fields.get("version") != version:
        said = fields.get("version", "no version")
        raise UpdateError(
            f"The release's signature is for {said}, not for {version}, so its list is not this release's."
        )
    return parse_sums(data)


def signed_sums(
    version: str,
    *,
    endpoints: Endpoints = GITHUB,
    key: str = RELEASE_KEY,
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, str]:
    """Release ``version``'s ``SHA256SUMS.txt``, checked against its signature (module
    notes). :class:`UpdateError` when the release is not signed or the check fails."""
    data = online.get_bytes(endpoints.asset(version, SUMS), limit=MAX_SUMS, what=SUMS, cancelled=cancelled)
    try:
        signature = online.get_bytes(
            endpoints.asset(version, SUMS_SIGNATURE),
            limit=minisign.MAX_SIGNATURE_FILE,
            what=SUMS_SIGNATURE,
            cancelled=cancelled,
        )
    except online.NotFound:
        raise NotSigned(
            f"Release {version} is not signed ({SUMS_SIGNATURE} is missing), "
            "so SolidSeas does not install it."
        ) from None
    return check_signed(data, signature, version, key)


def new_download_folder() -> str:
    """A new folder of this account's own in the temporary folder, for one download."""
    return tempfile.mkdtemp(prefix=DOWNLOAD_PREFIX)


def remove_old_downloads(max_age_hours: float = 24.0, *, folder: str | None = None) -> int:
    """Remove the download folders (:func:`new_download_folder`) older than ``max_age_hours``
    from the temporary folder: an installer the updater started has long finished with its
    copy by then. Only plain folders of that name, never through a link; the number removed."""
    base = folder or tempfile.gettempdir()
    removed = 0
    try:
        names = os.listdir(base)
    except OSError:
        return 0
    cutoff = time.time() - max_age_hours * 3600
    for name in names:
        path = os.path.join(base, name)
        if not name.startswith(DOWNLOAD_PREFIX) or os.path.islink(path) or not os.path.isdir(path):
            continue
        try:
            if os.path.getmtime(path) > cutoff:
                continue
            shutil.rmtree(path)
            removed += 1
        except OSError:
            continue
    return removed


def download_installer(
    release: Release,
    folder: str,
    *,
    endpoints: Endpoints = GITHUB,
    key: str = RELEASE_KEY,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int | None], None] | None = None,
) -> str:
    """Download ``release``'s installer into ``folder`` (new, the caller's) and return its
    path, only once the signed list (:func:`signed_sums`) gives its SHA-256 and the file has
    it. A file that does not match is deleted."""
    if not is_newer(release.version):
        raise UpdateError(f"{release.version} is not newer than this SolidSeas ({__version__}).")
    sums = signed_sums(release.version, endpoints=endpoints, key=key, cancelled=cancelled)
    want = sums.get(release.installer)
    if want is None:
        raise UpdateError(f"The release's signed list does not name {release.installer}.")
    path, got = online.download(
        endpoints.asset(release.version, release.installer),
        folder,
        release.installer,
        limit=MAX_INSTALLER,
        cancelled=cancelled,
        progress=progress,
    )
    if got != want:
        try:
            os.remove(path)
        except OSError:
            pass
        raise UpdateError(
            f"The downloaded {release.installer} is not the file the release signed, so it was deleted."
        )
    return path


# --------------------------------------------------------------------------- this copy
def how_installed(
    executable: str | None = None,
    *,
    frozen: bool | None = None,
    exists: Callable[[str], bool] = os.path.isfile,
) -> str:
    """:data:`INSTALLED` for a copy the installer put there (frozen, with Inno Setup's
    uninstaller ``unins000.exe`` and its ``unins000.dat`` beside the program), :data:`PORTABLE`
    for any other frozen copy (``SolidSeasViewer.exe`` on its own), :data:`SOURCE` for a
    source checkout."""
    if not (getattr(sys, "frozen", False) if frozen is None else frozen):
        return SOURCE
    folder = os.path.dirname(os.path.abspath(executable or sys.executable))
    for n in range(10):
        stem = os.path.join(folder, f"unins{n:03d}")
        if exists(stem + ".exe") and exists(stem + ".dat"):
            return INSTALLED
    return PORTABLE


def _same_folder(a: str, b: str) -> bool:
    def norm(p: str) -> str:  # Inno writes InstallLocation with a closing backslash
        return os.path.normcase(os.path.normpath(os.path.abspath(p.strip().strip('"').rstrip("\\/"))))

    return norm(a) == norm(b)


def _read_install_location(hive: str) -> str | None:
    """``InstallLocation`` of SolidSeas' uninstall entry in ``hive`` (``HKCU`` or ``HKLM``,
    the 64-bit view), or None."""
    try:
        import winreg
    except ImportError:
        return None
    root = winreg.HKEY_CURRENT_USER if hive == "HKCU" else winreg.HKEY_LOCAL_MACHINE
    try:
        with winreg.OpenKey(root, UNINSTALL_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            value, kind = winreg.QueryValueEx(key, "InstallLocation")
    except OSError:
        return None
    return value if kind == winreg.REG_SZ and isinstance(value, str) else None


def install_mode(folder: str, read: Callable[[str], str | None] = _read_install_location) -> str | None:
    """How the copy in ``folder`` was installed, as the installer's switch: ``/CURRENTUSER``
    when this account's uninstall entry names that folder, ``/ALLUSERS`` when the machine's
    does, None when neither does (the installer then decides, as for any upgrade)."""
    for hive, switch in (("HKCU", "/CURRENTUSER"), ("HKLM", "/ALLUSERS")):
        location = read(hive)
        if location and _same_folder(location, folder):
            return switch
    return None


def installer_command(
    setup: str, folder: str, *, mode: str | None = None, log: str | None = None
) -> list[str]:
    """The command line that installs ``setup`` over the copy in ``folder``: silent (its
    progress shows, and a message that needs the person still does), no restart of Windows,
    applications using the files closed, in the same install mode (:func:`install_mode`),
    with a log in the download's folder, and the viewer started again once it has finished
    (``packaging/SolidSeas.iss``, ``RestartAfterUpdate``)."""
    args = [setup, "/SILENT", "/NORESTART", "/CLOSEAPPLICATIONS", RESTART_PARAMETER]
    switch = mode if mode is not None else install_mode(folder)
    if switch in ("/CURRENTUSER", "/ALLUSERS"):
        args.append(switch)
    if log:
        args.append(f"/LOG={log}")
    return args


__all__ = [
    "GITHUB",
    "INSTALLED",
    "MAX_INSTALLER",
    "PORTABLE",
    "RELEASE_KEY",
    "RELEASE_KEY_ID",
    "SOURCE",
    "SUMS",
    "SUMS_SIGNATURE",
    "Endpoints",
    "NotSigned",
    "Release",
    "UpdateError",
    "check_signed",
    "download_installer",
    "how_installed",
    "install_mode",
    "installer_command",
    "is_newer",
    "latest_release",
    "new_download_folder",
    "newer_release",
    "parse_sums",
    "parse_version",
    "remove_old_downloads",
    "signed_sums",
]
