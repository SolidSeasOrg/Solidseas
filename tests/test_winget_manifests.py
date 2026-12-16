"""scripts/write-winget-manifests.py, which writes the winget manifests of a published release
for a pull request to microsoft/winget-pkgs (docs/guide/building.md, Making a release): what
each manifest says of an installer is what packaging/SolidSeas.iss builds, the SHA-256s are
the release's own, and the files are YAML that reads back as the text that went in."""

import datetime
import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "write_winget_manifests", ROOT / "scripts" / "write-winget-manifests.py"
)
W = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(W)

ISS = (ROOT / "packaging" / "SolidSeas.iss").read_text(encoding="utf-8")
VERSION = "0.2.900"
DATE = datetime.date(2026, 12, 24)
FULL = "1a494339ed1b767b62c61320c73d8546f8d88737070fbe0e7e82fe14cf4ff16c"
LITE = "2795b25a732a8a2f7446b2d38d8435939961833608cdec5f8c84211213eb0fc0"


def _list(version: str = VERSION, *, full: bool = True, lite: bool = True) -> str:
    """A release's SHA256SUMS.txt: each installer under both its names, and the other files."""
    lines = []
    if full:
        lines += [f"{FULL}  SolidSeas-Setup-{version}.exe", f"{FULL}  SolidSeas-Setup.exe"]
    if lite:
        lines += [f"{LITE}  SolidSeas-Lite-Setup-{version}.exe", f"{LITE}  SolidSeas-Lite-Setup.exe"]
    lines += [f"{'ab' * 32}  SolidSeasViewer.exe", f"{'cd' * 32}  video-{version}.zip"]
    return "".join(f"{line}\n" for line in lines)


def _iss(edition: str) -> dict[str, str]:
    """What packaging/SolidSeas.iss sets for one edition: the Lite branch of each #ifdef Lite,
    or the other one."""
    found: dict[str, str] = {}
    for lite, full in re.findall(r"^#ifdef Lite\n(.*?)^#else\n(.*?)^#endif", ISS, re.M | re.S):
        branch = lite if edition == "lite" else full
        for name, value in re.findall(r'^\s*#define (\w+) "([^"]*)"', branch, re.M):
            found[name] = value
        for name, value in re.findall(r"^(\w+)=(.*)$", branch, re.M):
            found[name] = value.strip()
    return found


@pytest.mark.parametrize(("edition", "which"), [(W.VIEWER, "full"), (W.LITE, "lite")])
def test_a_package_is_the_installer_the_script_builds(edition, which):
    iss = _iss(which)
    assert edition.name == iss["AppName"]
    assert edition.setup == iss["SetupName"]
    # Inno Setup writes "{{" for a brace in AppId
    assert edition.app_id == iss["AppId"].replace("{{", "{")
    assert re.search(r"^AppPublisher=(.*)$", ISS, re.M).group(1) == W.PUBLISHER
    assert re.search(r'^#define AppUrl "(.*)"$', ISS, re.M).group(1) == W.REPOSITORY
    # the uninstaller shows under the package's name, which is how winget finds it installed
    assert "UninstallDisplayName={#AppName}" in ISS
    scopes = [scope for scope, _ in edition.scopes]
    if iss["PrivilegesRequired"] == "admin":
        assert scopes == ["machine"]
    else:
        # per user unless asked: both ways, each chosen on the command line without the dialog
        assert iss["PrivilegesRequired"] == "lowest"
        assert iss["PrivilegesRequiredOverridesAllowed"] == "dialog"
        assert edition.scopes == (("user", "/CURRENTUSER"), ("machine", "/ALLUSERS"))
    assert "ArchitecturesAllowed=x64compatible" in ISS


def test_the_two_packages_are_told_apart():
    assert W.VIEWER.identifier == "SolidSeas.Viewer"
    assert W.LITE.identifier == "SolidSeas.Viewer.Lite"
    for field in ("identifier", "name", "setup", "app_id", "moniker", "short_description"):
        assert getattr(W.VIEWER, field) != getattr(W.LITE, field), field
    assert W.VIEWER.folder(VERSION) == Path("manifests/s/SolidSeas/Viewer", VERSION)
    assert W.LITE.folder(VERSION) == Path("manifests/s/SolidSeas/Viewer/Lite", VERSION)


def test_the_version_is_read_from_the_installers_the_list_names():
    sums = W.read_sums(_list())
    assert W.release_version(sums) == VERSION
    assert W.release_version(sums, VERSION) == VERSION
    with pytest.raises(W.ManifestError, match="is of version 0.2.900, not 0.2.901"):
        W.release_version(sums, "0.2.901")
    with pytest.raises(W.ManifestError, match="names no SolidSeas-Setup-X.Y.Z.exe"):
        W.release_version(W.read_sums(_list(full=False)))
    with pytest.raises(W.ManifestError, match="several versions: 0.2.900, 0.2.901"):
        W.release_version(W.read_sums(_list() + _list("0.2.901")))


def test_a_list_is_read_as_sha256sum_writes_it():
    sums = W.read_sums(
        f"{FULL.upper()} *extensions\\SolidSeas-Setup-{VERSION}.exe\r\n\r\nnot a line\r\n{LITE}  a b.zip\n"
    )
    assert sums == {f"SolidSeas-Setup-{VERSION}.exe": FULL, "a b.zip": LITE}
    with pytest.raises(W.ManifestError, match="two different SHA-256s"):
        W.read_sums(f"{FULL}  x.exe\n{LITE}  x.exe\n")


def test_the_release_date_is_the_changelogs(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n## [Unreleased]\n\n## [0.2.900] - 2026-12-24\n\n## [0.2.90] - 2026-01-02\n",
        encoding="utf-8",
    )
    assert W.release_date("0.2.900", changelog) == DATE
    assert W.release_date("0.2.90", changelog) == datetime.date(2026, 1, 2)
    with pytest.raises(W.ManifestError, match="no section for 0.2.9: give its release date with --date"):
        W.release_date("0.2.9", changelog)
    # this checkout's own, for a release that was made
    assert W.release_date("0.2.666") == datetime.date(2026, 12, 16)


def test_the_installer_manifest_of_the_full_edition():
    manifest = W.installer_manifest(W.VIEWER, VERSION, FULL, DATE)
    url = f"https://github.com/SolidSeasOrg/Solidseas/releases/download/v{VERSION}/SolidSeas-Setup-{VERSION}.exe"
    assert manifest == {
        "PackageIdentifier": "SolidSeas.Viewer",
        "PackageVersion": VERSION,
        "InstallerType": "inno",
        "InstallModes": ["interactive", "silent", "silentWithProgress"],
        "UpgradeBehavior": "install",
        "ProductCode": "{E5DE8A19-905E-4947-9398-EB4442E16FAE}_is1",
        "ReleaseDate": DATE,
        "Installers": [
            {
                "Architecture": "x64",
                "Scope": "user",
                "InstallerUrl": url,
                "InstallerSha256": FULL.upper(),
                "InstallerSwitches": {"Custom": "/CURRENTUSER"},
            },
            {
                "Architecture": "x64",
                "Scope": "machine",
                "InstallerUrl": url,
                "InstallerSha256": FULL.upper(),
                "InstallerSwitches": {"Custom": "/ALLUSERS"},
                "ElevationRequirement": "elevatesSelf",
            },
        ],
        "ManifestType": "installer",
        "ManifestVersion": W.MANIFEST_VERSION,
    }


def test_the_installer_manifest_of_lite_is_for_all_users_only():
    manifest = W.installer_manifest(W.LITE, VERSION, LITE, DATE)
    assert manifest["ProductCode"] == "{CE7F96DE-4618-4D58-A3A5-4A35F049F704}_is1"
    assert manifest["Installers"] == [
        {
            "Architecture": "x64",
            "Scope": "machine",
            "InstallerUrl": "https://github.com/SolidSeasOrg/Solidseas/releases/download/"
            f"v{VERSION}/SolidSeas-Lite-Setup-{VERSION}.exe",
            "InstallerSha256": LITE.upper(),
            "ElevationRequirement": "elevatesSelf",
        }
    ]


@pytest.mark.parametrize("edition", W.EDITIONS, ids=lambda e: e.identifier)
def test_the_locale_manifest_fits_what_winget_takes(edition):
    manifest = W.locale_manifest(edition, VERSION)
    assert manifest["PackageName"] == edition.name
    assert manifest["Publisher"] == "SolidSeas"
    assert manifest["License"] == "Apache-2.0"
    assert manifest["LicenseUrl"].endswith(f"/blob/v{VERSION}/LICENSE")
    assert manifest["ReleaseNotesUrl"].endswith(f"/releases/tag/v{VERSION}")
    # the limits of the manifest schema
    assert 3 <= len(manifest["ShortDescription"]) <= 256
    assert 3 <= len(manifest["Description"]) <= 10000
    assert len(manifest["Tags"]) <= 16 and len(set(manifest["Tags"])) == len(manifest["Tags"])
    for tag in (*manifest["Tags"], manifest["Moniker"]):
        assert re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", tag), tag
    assert manifest["Moniker"] not in manifest["Tags"]
    # who SolidSeas is not, as the README says it
    assert manifest["Description"].endswith(W.INDEPENDENT)
    for text in (manifest["ShortDescription"], manifest["Description"]):
        assert "—" not in text and "–" not in text
        assert "SolidWorks" not in text and "Solidworks" not in text
    for key, value in manifest.items():
        if key.endswith("Url"):
            assert value.startswith("https://"), key
    assert (ROOT / "docs" / edition.guide[1].rsplit("/docs/", 1)[1]).is_file()


def test_every_file_of_both_packages_is_written():
    files = W.manifests(W.read_sums(_list()), VERSION, DATE)
    assert sorted(path.as_posix() for path in files) == [
        f"manifests/s/SolidSeas/Viewer/{VERSION}/SolidSeas.Viewer.installer.yaml",
        f"manifests/s/SolidSeas/Viewer/{VERSION}/SolidSeas.Viewer.locale.en-US.yaml",
        f"manifests/s/SolidSeas/Viewer/{VERSION}/SolidSeas.Viewer.yaml",
        f"manifests/s/SolidSeas/Viewer/Lite/{VERSION}/SolidSeas.Viewer.Lite.installer.yaml",
        f"manifests/s/SolidSeas/Viewer/Lite/{VERSION}/SolidSeas.Viewer.Lite.locale.en-US.yaml",
        f"manifests/s/SolidSeas/Viewer/Lite/{VERSION}/SolidSeas.Viewer.Lite.yaml",
    ]
    for path, text in files.items():
        kind = {"installer": "installer", "en-US": "defaultLocale"}.get(path.suffixes[-2][1:], "version")
        assert text.splitlines()[1] == (
            f"# yaml-language-server: $schema=https://aka.ms/winget-manifest.{kind}.{W.MANIFEST_VERSION}.schema.json"
        )
        assert f"ManifestType: {kind}\nManifestVersion: {W.MANIFEST_VERSION}\n" in text
        assert text.endswith("\n") and "\r" not in text and "\t" not in text
    with pytest.raises(W.ManifestError, match=f"does not name SolidSeas-Lite-Setup-{VERSION}.exe"):
        W.manifests(W.read_sums(_list(lite=False)), VERSION, DATE)


def test_the_version_manifest_is_written_as_winget_pkgs_keeps_one():
    assert W.yaml_text(W.version_manifest(W.LITE, VERSION)) == (
        "# Written by scripts/write-winget-manifests.py of SolidSeas\n"
        f"# yaml-language-server: $schema=https://aka.ms/winget-manifest.version.{W.MANIFEST_VERSION}.schema.json\n"
        "\n"
        "PackageIdentifier: SolidSeas.Viewer.Lite\n"
        f"PackageVersion: {VERSION}\n"
        "DefaultLocale: en-US\n"
        "ManifestType: version\n"
        f"ManifestVersion: {W.MANIFEST_VERSION}\n"
    )


def test_the_files_read_back_as_what_went_in():
    yaml = pytest.importorskip("yaml")
    for edition, digest in ((W.VIEWER, FULL), (W.LITE, LITE)):
        for manifest in (
            W.installer_manifest(edition, VERSION, digest, DATE),
            W.locale_manifest(edition, VERSION),
            W.version_manifest(edition, VERSION),
        ):
            assert yaml.safe_load(W.yaml_text(manifest)) == manifest


@pytest.mark.parametrize(
    "text",
    [
        "{E5DE8A19-905E-4947-9398-EB4442E16FAE}_is1",
        "1" * 64,  # a SHA-256 of digits alone would read as a number
        "12E" + "3" * 61,
        "0x1F",
        "1.28",
        "2026-12-16",
        "12:30",
        "true",
        "No",
        "null",
        "~",
        "key: value",
        "ends with a colon:",
        "a #comment",
        "- item",
        " padded ",
        "",
        "*star",
        "@at",
        "File Explorer's right-click menu, and more: with a colon",
    ],
)
def test_text_yaml_would_read_as_something_else_is_quoted(text):
    yaml = pytest.importorskip("yaml")
    written = W.yaml_text({"ManifestType": "version", "Value": text, "List": [text]})
    assert yaml.safe_load(written) == {"ManifestType": "version", "Value": text, "List": [text]}
    quoted = text.replace("'", "''")
    assert f"Value: '{quoted}'\n" in written


@pytest.mark.parametrize(
    "text",
    [
        "0.2.666",
        "1.28.0",
        "/CURRENTUSER",
        "https://solidseas.app/privacy/",
        "Apache-2.0",
        FULL.upper(),
        "SolidSeas Viewer",
        "not affiliated with or endorsed by Dassault Systèmes.",
        "3d-printing",
        "File Explorer's right-click menu",
    ],
)
def test_plain_text_is_written_bare(text):
    yaml = pytest.importorskip("yaml")
    written = W.yaml_text({"ManifestType": "version", "Value": text})
    assert f"Value: {text}\n" in written
    assert yaml.safe_load(written)["Value"] == text


def test_the_command_writes_the_release(tmp_path, capsys):
    sums = tmp_path / "SHA256SUMS.txt"
    # Windows PowerShell 5.1 writes a byte order mark
    sums.write_text(_list(), encoding="utf-8-sig")
    out = tmp_path / "out"
    assert W.main([str(sums), "--date", "2026-12-24", "--out", str(out)]) == 0
    folder = out / "manifests" / "s" / "SolidSeas" / "Viewer"
    written = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*.yaml"))
    assert len(written) == 6 and all(VERSION in name for name in written)
    installer = (folder / VERSION / "SolidSeas.Viewer.installer.yaml").read_text(encoding="utf-8")
    assert f"InstallerSha256: {FULL.upper()}\n" in installer
    assert "ReleaseDate: 2026-12-24\n" in installer
    assert f"/v{VERSION}/SolidSeas-Setup-{VERSION}.exe\n" in installer
    assert "SolidSeas-Setup.exe" not in installer
    locale = (folder / "Lite" / VERSION / "SolidSeas.Viewer.Lite.locale.en-US.yaml").read_bytes()
    assert "Dassault Systèmes".encode() in locale and b"\r" not in locale
    assert f"The manifests of SolidSeas {VERSION} are below" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--version", "0.2.901", "--date", "2026-12-24"], "is of version 0.2.900, not 0.2.901"),
        (["--date", "24 December"], "not a date, YYYY-MM-DD: 24 December"),
        ([], "CHANGELOG.md has no section for 0.2.900"),
    ],
)
def test_the_command_refuses_and_writes_nothing(tmp_path, capsys, args, message):
    sums = tmp_path / "SHA256SUMS.txt"
    sums.write_text(_list(), encoding="utf-8")
    out = tmp_path / "out"
    assert W.main([str(sums), "--out", str(out), *args]) == 1
    assert message in capsys.readouterr().err
    assert not out.exists()


def test_the_command_refuses_a_list_that_is_not_there(tmp_path, capsys):
    assert W.main([str(tmp_path / "SHA256SUMS.txt"), "--out", str(tmp_path / "out")]) == 1
    assert "error:" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_the_guide_says_how_to_list_a_release():
    guide = (ROOT / "docs" / "guide" / "building.md").read_text(encoding="utf-8")
    assert "scripts/write-winget-manifests.py SHA256SUMS.txt" in guide
    assert "winget validate" in guide
    assert "microsoft/winget-pkgs" in guide
    for edition in W.EDITIONS:
        assert f"`{edition.identifier}`" in guide
