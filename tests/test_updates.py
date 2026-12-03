"""The update check, the updater's downloads and the Extensions page's package downloads
(``solidseas_app.online``, ``solidseas_app.update``, ``solidseas_app.extensions.download``),
against a local stand-in for GitHub (``release_server``). Nothing here reaches a network:
the stand-in is on 127.0.0.1, and plain HTTP to it is allowed only through the tests' hook."""

import hashlib
import os
import time

import pytest

from release_server import FakeGitHub, loopback, sums_text
from solidseas import __version__, policy
from solidseas_app import extensions as X
from solidseas_app import online, update
from solidseas_app.extensions import download
from test_extensions import _accept, _package

NEWER = "99.0.0"
SETUP = f"SolidSeas-Setup-{NEWER}.exe"
INSTALLER = b"MZ the new installer"


@pytest.fixture
def github():
    fake = FakeGitHub()
    with loopback():
        yield fake
    fake.close()


def _release(github, version=NEWER, **kw):
    github.publish(version, {f"SolidSeas-Setup-{version}.exe": INSTALLER, "SolidSeasViewer.exe": b"MZ"}, **kw)
    return update.latest_release(endpoints=github.endpoints)


# --------------------------------------------------------------------------- the check
def test_a_newer_release_is_found_with_its_notes_and_a_plain_user_agent(github):
    github.publish(NEWER, {SETUP: INSTALLER}, notes="New:\r\n- a thing\x07\n")
    found = update.newer_release(endpoints=github.endpoints)
    assert found is not None and found.version == NEWER and found.signed
    assert found.notes == "New:\n- a thing\n" and found.installer == SETUP
    path, headers = github.requests[0]
    assert path == "/api/latest"
    assert headers["User-Agent"] == f"SolidSeas/{__version__}"
    assert not {"Cookie", "Authorization"} & set(headers), headers


@pytest.mark.parametrize("version", [__version__, "0.0.1"])
def test_the_same_or_an_older_version_is_never_offered(github, version):
    github.publish(version, {f"SolidSeas-Setup-{version}.exe": INSTALLER})
    assert update.newer_release(endpoints=github.endpoints) is None
    release = update.latest_release(endpoints=github.endpoints)
    with pytest.raises(update.UpdateError, match="not newer"):
        update.download_installer(release, "unused", endpoints=github.endpoints, key=github.key)


def test_versions_compare_as_numbers():
    assert update.parse_version("v0.2.10") == (0, 2, 10) and update.parse_version("1.2.3-rc1") is None
    assert update.is_newer("0.2.10", "0.2.9") and not update.is_newer("0.2.9", "0.2.10")
    assert not update.is_newer("garbage", "0.2.9") and not update.is_newer("1.0.0", "garbage")


def test_a_release_that_is_not_one_is_refused(github):
    github.files["/api/latest"] = b'{"tag_name": "nightly", "assets": []}'
    with pytest.raises(update.UpdateError, match="not a version"):
        update.newer_release(endpoints=github.endpoints)
    github.files["/api/latest"] = b"not json"
    with pytest.raises(online.OnlineError, match="not the JSON"):
        update.newer_release(endpoints=github.endpoints)
    github.statuses["/api/latest"] = 500
    with pytest.raises(online.OnlineError, match="error 500"):
        update.newer_release(endpoints=github.endpoints)


# --------------------------------------------------------------------------- the updater's download
def test_a_signed_release_s_installer_is_downloaded_and_checked(github, tmp_path):
    release = _release(github)
    progress = []
    path = update.download_installer(
        release,
        str(tmp_path),
        endpoints=github.endpoints,
        key=github.key,
        progress=lambda *p: progress.append(p),
    )
    assert path == str(tmp_path / SETUP) and (tmp_path / SETUP).read_bytes() == INSTALLER
    assert sorted(os.listdir(tmp_path)) == [SETUP], (
        "nothing but the installer, written through a temporary name"
    )
    assert progress and progress[-1] == (len(INSTALLER), len(INSTALLER))


def test_a_bad_signature_is_refused_before_the_installer_is_downloaded(github, tmp_path):
    release = _release(github)
    sums_path = github.path(NEWER, update.SUMS)
    github.files[sums_path] = github.files[sums_path].replace(b"SolidSeasViewer", b"SolidSeasVIEWER")
    with pytest.raises(update.UpdateError, match="does not match the file"):
        update.download_installer(release, str(tmp_path), endpoints=github.endpoints, key=github.key)
    assert not github.asked(github.path(NEWER, SETUP)) and os.listdir(tmp_path) == []


def test_a_signature_by_another_key_is_refused(github, tmp_path):
    release = _release(github)
    sums = github.files[github.path(NEWER, update.SUMS)]
    github.files[github.path(NEWER, update.SUMS_SIGNATURE)] = github.sign(
        sums, NEWER, seed=os.urandom(32), key_id=os.urandom(8)
    )
    with pytest.raises(update.UpdateError, match="signed with the key"):
        update.download_installer(release, str(tmp_path), endpoints=github.endpoints, key=github.key)
    # and the real release key refuses the stand-in's own signature
    github.files[github.path(NEWER, update.SUMS_SIGNATURE)] = github.sign(sums, NEWER)
    with pytest.raises(update.UpdateError, match="not the release key"):
        update.download_installer(release, str(tmp_path), endpoints=github.endpoints)
    assert os.listdir(tmp_path) == []


def test_an_older_release_s_signed_list_is_refused_under_a_newer_tag(github, tmp_path):
    """A list signed for 98.0.0, replayed as 99.0.0's, with its own valid signature."""
    release = _release(github)
    sums = github.files[github.path(NEWER, update.SUMS)]
    github.files[github.path(NEWER, update.SUMS_SIGNATURE)] = github.sign(sums, "98.0.0")
    with pytest.raises(update.UpdateError, match="for 98.0.0, not for 99.0.0"):
        update.download_installer(release, str(tmp_path), endpoints=github.endpoints, key=github.key)
    assert not github.asked(github.path(NEWER, SETUP))


def test_an_unsigned_release_is_not_installed(github, tmp_path):
    release = _release(github, signed=False)
    assert not release.signed
    with pytest.raises(update.NotSigned, match="not signed"):
        update.download_installer(release, str(tmp_path), endpoints=github.endpoints, key=github.key)


def test_an_installer_that_is_not_the_signed_one_is_deleted(github, tmp_path):
    release = _release(github)
    github.files[github.path(NEWER, SETUP)] = b"MZ something else"
    with pytest.raises(update.UpdateError, match="not the file the release signed"):
        update.download_installer(release, str(tmp_path), endpoints=github.endpoints, key=github.key)
    assert os.listdir(tmp_path) == []
    github.publish(NEWER, {"SolidSeasViewer.exe": b"MZ"})  # a signed list without the installer
    with pytest.raises(update.UpdateError, match="does not name"):
        update.download_installer(release, str(tmp_path), endpoints=github.endpoints, key=github.key)


@pytest.mark.parametrize("with_length", [True, False], ids=["content-length", "streamed"])
def test_a_download_larger_than_its_limit_is_refused_and_removed(github, tmp_path, monkeypatch, with_length):
    release = _release(github)
    path = github.path(NEWER, SETUP)
    github.files[path] = b"MZ" + b"\0" * 300_000
    if not with_length:
        github.no_length.add(path)
    monkeypatch.setattr(update, "MAX_INSTALLER", 100_000)
    with pytest.raises(online.TooLarge, match="larger than SolidSeas downloads"):
        update.download_installer(release, str(tmp_path), endpoints=github.endpoints, key=github.key)
    assert os.listdir(tmp_path) == []
    with pytest.raises(online.TooLarge):
        online.get_bytes(github.endpoints.latest, limit=10)


def test_a_redirect_is_followed_only_to_where_releases_are(github, tmp_path):
    release = _release(github)
    path = github.path(NEWER, SETUP)
    github.files["/objects/setup"] = github.files.pop(path)
    github.redirects[path] = f"{github.base}/objects/setup"
    assert update.download_installer(release, str(tmp_path), endpoints=github.endpoints, key=github.key)
    for target in (
        "https://evil.example/SolidSeas-Setup.exe",
        "http://objects.githubusercontent.com/x",  # GitHub's host, but not over HTTPS
        "https://github.com.evil.example/x",
        "https://user@github.com/x",
        "file:///etc/passwd",
    ):
        github.redirects[path] = target
        with pytest.raises(online.OnlineError):
            update.download_installer(
                release, str(tmp_path / "again"), endpoints=github.endpoints, key=github.key
            )
    assert [p for p, _ in github.requests if p.startswith("/objects")] == ["/objects/setup"]


def test_only_https_to_github_is_reached_and_plain_http_only_under_the_tests_hook():
    for url in (
        "https://api.github.com/repos/SolidSeasOrg/Solidseas/releases/latest",
        "https://github.com/SolidSeasOrg/Solidseas/releases/download/v1.2.3/SHA256SUMS.txt",
        "https://objects.githubusercontent.com/x",
        "https://release-assets.githubusercontent.com/x",
    ):
        assert online.check_url(url) == url
    with pytest.raises(online.OnlineError):
        online.check_url("http://127.0.0.1:8000/api/latest")  # the hook is off here
    for url in ("https://github.com:8443/x", "https://example.com/x", "ftp://github.com/x", "not a url"):
        with pytest.raises(online.OnlineError):
            online.check_url(url)
    with loopback():
        assert online.check_url("http://127.0.0.1:8000/x")
        for url in ("http://localhost:8000/x", "http://10.0.0.1/x", "http://github.com/x"):
            with pytest.raises(online.OnlineError):
                online.check_url(url)


def test_cancel_stops_a_download_and_leaves_nothing(github, tmp_path):
    release = _release(github)
    with pytest.raises(online.Cancelled):
        update.download_installer(
            release, str(tmp_path), endpoints=github.endpoints, key=github.key, cancelled=lambda: True
        )
    assert os.listdir(tmp_path) == []


def test_the_machine_policy_stops_every_request_before_anything_is_reached(github, tmp_path, policy_reader):
    _release(github)
    github.requests.clear()
    policy_reader(policy.Policy(updates_disabled=True, locked=True))
    with pytest.raises(online.PolicyOff, match="Set by your administrator"):
        update.newer_release(endpoints=github.endpoints)
    with pytest.raises(online.PolicyOff):
        download.fetch_package(
            "video", str(tmp_path), accepted={"video": ["0" * 64]}, endpoints=github.endpoints
        )
    policy_reader(lambda: (_ for _ in ()).throw(OSError("unreadable")))  # a reader that fails: off too
    with pytest.raises(online.PolicyOff):
        update.newer_release(endpoints=github.endpoints)
    assert github.requests == []


def test_sha256sums_is_read_as_sha256sum_writes_it():
    a, b = "a" * 64, "B" * 64
    assert update.parse_sums(f"{a}  one.exe\n{b} *two words.zip\n\n".encode()) == {
        "one.exe": a,
        "two words.zip": b.lower(),
    }
    for bad in (
        b"",
        f"{a}  x\n{a}  X\n".encode(),  # the same name twice, without regard to case
        f"{a}  ../x\n".encode(),
        f"{a[:-1]}  x\n".encode(),
        "é".encode(),
        b"x" * 70_000,
    ):
        with pytest.raises(update.UpdateError):
            update.parse_sums(bad)


# --------------------------------------------------------------------------- this copy
def test_an_installed_copy_is_told_from_a_portable_one_and_a_checkout(tmp_path):
    exe = tmp_path / "SolidSeasViewer.exe"
    assert update.how_installed(str(exe), frozen=False) == update.SOURCE
    assert update.how_installed(str(exe), frozen=True) == update.PORTABLE
    (tmp_path / "unins000.exe").write_bytes(b"MZ")
    assert update.how_installed(str(exe), frozen=True) == update.PORTABLE, "the uninstaller's data file too"
    (tmp_path / "unins000.dat").write_bytes(b"data")
    assert update.how_installed(str(exe), frozen=True) == update.INSTALLED


def test_the_installer_runs_silently_in_the_copy_s_own_install_mode(tmp_path):
    here = str(tmp_path / "SolidSeas")
    entries = {"HKCU": here + "\\", "HKLM": None}
    assert update.install_mode(here, entries.get) == "/CURRENTUSER"
    assert update.install_mode(here, {"HKCU": None, "HKLM": here}.get) == "/ALLUSERS"
    assert update.install_mode(here, {"HKCU": str(tmp_path / "other"), "HKLM": None}.get) is None
    command = update.installer_command("setup.exe", here, mode="/ALLUSERS", log="setup.log")
    assert command == [
        "setup.exe",
        "/SILENT",
        "/NORESTART",
        "/CLOSEAPPLICATIONS",
        "/RestartViewer=1",
        "/ALLUSERS",
        "/LOG=setup.log",
    ]
    assert "/CURRENTUSER" not in update.installer_command("setup.exe", here, mode="")
    iss = (os.path.dirname(__file__) + "/../packaging/SolidSeas.iss").replace("/", os.sep)
    text = open(iss, encoding="utf-8").read()
    assert update.APP_ID[1:-1] in text and "RestartViewer" in text


def test_old_download_folders_are_removed_and_nothing_else(tmp_path):
    old = tmp_path / f"{update.DOWNLOAD_PREFIX}old"
    new = tmp_path / f"{update.DOWNLOAD_PREFIX}new"
    other = tmp_path / "someone-else"
    for folder in (old, new, other):
        folder.mkdir()
        (folder / "f").write_bytes(b"x")
    stale = time.time() - 3 * 24 * 3600
    os.utime(old, (stale, stale))
    os.utime(other, (stale, stale))
    assert update.remove_old_downloads(folder=str(tmp_path)) == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([new.name, other.name])


# --------------------------------------------------------------------------- extension packages
def _published_package(github, tmp_path, *, signed=True, version=__version__, sums=None):
    pkg = _package(tmp_path)
    name = download.package_name("video", version)
    github.publish(version, {name: pkg.read_bytes()}, signed=signed, latest=False, sums=sums)
    return pkg, name


def test_a_package_is_downloaded_from_this_core_s_own_release(github, tmp_path):
    pkg, name = _published_package(github, tmp_path)
    folder = tmp_path / "download"
    folder.mkdir()
    path = download.fetch_package(
        "video", str(folder), accepted=_accept(pkg), endpoints=github.endpoints, key=github.key
    )
    assert os.path.basename(path) == name == f"video-{__version__}.zip"
    assert X.check_package(path, accepted=_accept(pkg)).manifest.id == "video"
    assert github.asked(f"/download/v{__version__}/{name}")


def test_a_package_this_core_does_not_accept_is_deleted(github, tmp_path):
    pkg, _name = _published_package(github, tmp_path)
    folder = tmp_path / "download"
    folder.mkdir()
    with pytest.raises(X.ExtensionError, match="not a package this version of SolidSeas accepts"):
        download.fetch_package(
            "video", str(folder), accepted={"video": ["0" * 64]}, endpoints=github.endpoints, key=github.key
        )
    assert os.listdir(folder) == []
    with pytest.raises(X.ExtensionError, match="accepts no Video export package"):
        download.fetch_package("video", str(folder), accepted={}, endpoints=github.endpoints, key=github.key)
    with pytest.raises(X.ExtensionError, match="no package"):
        download.fetch_package("gridfinity", str(folder), accepted=_accept(pkg), endpoints=github.endpoints)


def test_a_package_must_match_the_release_s_signed_list_when_there_is_one(github, tmp_path):
    folder = tmp_path / "download"
    folder.mkdir()
    # signed, but the list gives the zip another SHA-256
    pkg, name = _published_package(github, tmp_path, sums={download.package_name("video"): b"other bytes"})
    with pytest.raises(X.ExtensionError, match="not the file the release signed"):
        download.fetch_package(
            "video", str(folder), accepted=_accept(pkg), endpoints=github.endpoints, key=github.key
        )
    # signed by another key
    with pytest.raises(X.ExtensionError, match="signature is refused"):
        download.fetch_package("video", str(folder), accepted=_accept(pkg), endpoints=github.endpoints)
    # signed, and the list does not name it
    _published_package(github, tmp_path, sums={"something-else.zip": b"x"})
    with pytest.raises(X.ExtensionError, match="does not name"):
        download.fetch_package(
            "video", str(folder), accepted=_accept(pkg), endpoints=github.endpoints, key=github.key
        )
    # a release with no signature: the core's own list decides
    _published_package(github, tmp_path, signed=False)
    assert download.fetch_package(
        "video", str(folder), accepted=_accept(pkg), endpoints=github.endpoints, key=github.key
    ).endswith(name)


def test_a_package_s_name_is_its_id_and_this_core_s_version():
    assert download.package_name("solidworks") == f"cad-bridge-{__version__}.zip"  # a former id
    assert download.offered("video", {"video": ["a" * 64]}) and not download.offered("video", {})
    assert hashlib.sha256(sums_text({"a": b"b"})).hexdigest()
