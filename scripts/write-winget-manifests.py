"""Write the winget manifests of a published release, ready for a pull request to
microsoft/winget-pkgs, the repository `winget install` reads (docs/guide/building.md, Making
a release).

    python scripts/write-winget-manifests.py SHA256SUMS.txt [--version X.Y.Z]
        [--date YYYY-MM-DD] [--out FOLDER]

SHA256SUMS.txt is the release's own list, the one that was signed. Both installers must be
in it under their versioned names, SolidSeas-Setup-X.Y.Z.exe and
SolidSeas-Lite-Setup-X.Y.Z.exe: a manifest names the file of one version, never the copy
without a version, which the next release replaces. The version is read from those names,
and --version, when given, must agree. The release date is the one CHANGELOG.md gives that
version, unless --date says otherwise.

It writes, below FOLDER (dist/winget by default), the three files winget asks of each
package, in the folders winget-pkgs keeps them in:

    manifests/s/SolidSeas/Viewer/X.Y.Z/        SolidSeas.Viewer, the full edition
    manifests/s/SolidSeas/Viewer/Lite/X.Y.Z/   SolidSeas.Viewer.Lite

The full edition's installer is listed twice, once for each scope, because one file installs
either way: for the current user with /CURRENTUSER and for all users with /ALLUSERS. Lite
installs for all users only. What a manifest says of an installer (its AppId, its names, who
it installs for) is held to packaging/SolidSeas.iss by tests/test_winget_manifests.py.

It needs only the standard library, and it downloads nothing: winget-pkgs' own checks
download each installer and compare it with the SHA-256 written here.
"""

import argparse
import datetime
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# The manifest schema winget-pkgs takes, and the one every file of a package must name.
MANIFEST_VERSION = "1.28.0"
SCHEMA_URL = "https://aka.ms/winget-manifest.{kind}." + MANIFEST_VERSION + ".schema.json"
PUBLISHER = "SolidSeas"
REPOSITORY = "https://github.com/SolidSeasOrg/Solidseas"
SITE = "https://solidseas.app"
LOCALE = "en-US"
INDEPENDENT = (
    "SolidSeas is an independent project, not affiliated with or endorsed by Dassault Systèmes."
)
# A line as sha256sum writes it; only the file name counts, as in check-release-assets.py.
_SUM_LINE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(\S.*?)\s*$")
_VERSION = r"\d+\.\d+\.\d+"


@dataclass(frozen=True)
class Edition:
    """One installer of a release, and the package winget knows it as."""

    identifier: str
    name: str
    # The installer's file name without its version, SetupName in packaging/SolidSeas.iss.
    setup: str
    # AppId in packaging/SolidSeas.iss. Inno Setup registers the uninstaller under this with
    # _is1 added, which is how winget tells that the package is installed.
    app_id: str
    # Who it installs for, each with the switch that chooses it without asking.
    scopes: tuple[tuple[str, str], ...]
    moniker: str
    short_description: str
    description: str
    tags: tuple[str, ...]
    guide: tuple[str, str]

    def file_name(self, version: str) -> str:
        return f"{self.setup}-{version}.exe"

    def folder(self, version: str) -> Path:
        first, *rest = self.identifier.split(".")
        return Path("manifests", first[0].lower(), first, *rest, version)


VIEWER = Edition(
    identifier="SolidSeas.Viewer",
    name="SolidSeas Viewer",
    setup="SolidSeas-Setup",
    app_id="{E5DE8A19-905E-4947-9398-EB4442E16FAE}",
    scopes=(("user", "/CURRENTUSER"), ("machine", "/ALLUSERS")),
    moniker="solidseas",
    short_description=(
        "Open, preview and manage SOLIDWORKS parts, assemblies and drawings and other 3D files, "
        "with or without SOLIDWORKS."
    ),
    description=(
        "SolidSeas Viewer opens SOLIDWORKS parts, assemblies and drawings without SOLIDWORKS "
        "installed, and STEP, Parasolid, 3MF, STL, OBJ, glTF and other 3D files. It shows a folder "
        "of CAD files with previews, properties, configurations, where-used and BOMs, converts "
        "models to STEP, Parasolid, STL and 3MF, sends a model to your slicer with one click, makes "
        "drawings, and adds a SolidSeas submenu to File Explorer's right-click menu. A modeling "
        "assistant works alongside your own SOLIDWORKS. Free and open source, with no account, no "
        "telemetry and no licence check. " + INDEPENDENT
    ),
    tags=(
        "3d-printing", "3mf", "bom", "cad", "cad-viewer", "parasolid", "sldasm", "slddrw", "sldprt",
        "solidworks", "step", "stl",
    ),
    guide=("User guide", f"{REPOSITORY}/blob/main/docs/guide/index.md"),
)  # fmt: skip

LITE = Edition(
    identifier="SolidSeas.Viewer.Lite",
    name="SolidSeas Viewer Lite",
    setup="SolidSeas-Lite-Setup",
    app_id="{CE7F96DE-4618-4D58-A3A5-4A35F049F704}",
    scopes=(("machine", ""),),
    moniker="solidseas-lite",
    short_description=(
        "The edition of SolidSeas Viewer for PCs an IT department manages: it opens SOLIDWORKS and "
        "other 3D files and never contacts the network."
    ),
    description=(
        "SolidSeas Viewer Lite is the edition of SolidSeas Viewer for Windows PCs an IT department "
        "manages. It is the same viewer, built from the same source, with every part that reaches "
        "the network, runs code or adds code left out at build time: the modeling assistant, the "
        "Connector, the extensions, the update check and the command line. It opens SOLIDWORKS "
        "parts, assemblies and drawings without SOLIDWORKS installed, and STEP, Parasolid, 3MF, STL "
        "and other 3D files, with previews, properties, where-used and BOMs, conversion, 3D "
        "printing and drawings. It installs for all users and needs administrator rights. Free and "
        "open source, with no account, no telemetry and no licence check. " + INDEPENDENT
    ),
    tags=(
        "3d-printing", "3mf", "bom", "cad", "cad-viewer", "parasolid", "sldasm", "slddrw", "sldprt",
        "solidworks", "step", "stl",
    ),
    guide=("Guide for administrators", f"{REPOSITORY}/blob/main/docs/LITE.md"),
)  # fmt: skip

EDITIONS = (VIEWER, LITE)


class ManifestError(Exception):
    """The list, the version or the date is not one a manifest can be written from."""


def read_sums(text: str) -> dict[str, str]:
    """The SHA-256 of each file a SHA256SUMS.txt names, by file name."""
    sums: dict[str, str] = {}
    for line in text.splitlines():
        found = _SUM_LINE.match(line)
        if found is None:
            continue
        name = found.group(2).replace("\\", "/").rsplit("/", 1)[-1]
        digest = found.group(1).lower()
        if sums.setdefault(name, digest) != digest:
            raise ManifestError(f"the list gives {name} two different SHA-256s")
    return sums


def release_version(sums: dict[str, str], version: str | None = None) -> str:
    """The version of the installers the list names, which --version must agree with."""
    pattern = re.compile(rf"{re.escape(VIEWER.setup)}-({_VERSION})\.exe")
    found = sorted({m.group(1) for m in map(pattern.fullmatch, sums) if m})
    if not found:
        raise ManifestError(
            f"the list names no {VIEWER.setup}-X.Y.Z.exe: is it the release's SHA256SUMS.txt?"
        )
    if len(found) > 1:
        raise ManifestError(f"the list names installers of several versions: {', '.join(found)}")
    if version is not None and version != found[0]:
        raise ManifestError(f"the list is of version {found[0]}, not {version}")
    return found[0]


def release_date(version: str, changelog: Path | None = None) -> datetime.date:
    """The day CHANGELOG.md gives the version."""
    path = ROOT / "CHANGELOG.md" if changelog is None else changelog
    found = re.search(
        rf"^## \[{re.escape(version)}\] - (\d{{4}}-\d\d-\d\d)\s*$", path.read_text(encoding="utf-8"), re.M
    )
    if found is None:
        raise ManifestError(f"CHANGELOG.md has no section for {version}: give its release date with --date")
    return datetime.date.fromisoformat(found.group(1))


def installer_url(edition: Edition, version: str) -> str:
    return f"{REPOSITORY}/releases/download/v{version}/{edition.file_name(version)}"


def _head(edition: Edition, version: str) -> dict:
    return {"PackageIdentifier": edition.identifier, "PackageVersion": version}


def _tail(kind: str) -> dict:
    return {"ManifestType": kind, "ManifestVersion": MANIFEST_VERSION}


def installer_manifest(edition: Edition, version: str, sha256: str, date: datetime.date) -> dict:
    installers = []
    for scope, switch in edition.scopes:
        entry: dict = {
            "Architecture": "x64",
            "Scope": scope,
            "InstallerUrl": installer_url(edition, version),
            "InstallerSha256": sha256.upper(),
        }
        if switch:
            entry["InstallerSwitches"] = {"Custom": switch}
        if scope == "machine":
            # Setup asks for administrator rights itself when it installs for all users.
            entry["ElevationRequirement"] = "elevatesSelf"
        installers.append(entry)
    return {
        **_head(edition, version),
        "InstallerType": "inno",
        "InstallModes": ["interactive", "silent", "silentWithProgress"],
        "UpgradeBehavior": "install",
        "ProductCode": f"{edition.app_id}_is1",
        "ReleaseDate": date,
        "Installers": installers,
        **_tail("installer"),
    }


def locale_manifest(edition: Edition, version: str) -> dict:
    label, url = edition.guide
    return {
        **_head(edition, version),
        "PackageLocale": LOCALE,
        "Publisher": PUBLISHER,
        "PublisherUrl": SITE,
        "PublisherSupportUrl": f"{REPOSITORY}/issues",
        "PrivacyUrl": f"{SITE}/privacy/",
        "PackageName": edition.name,
        "PackageUrl": SITE,
        "License": "Apache-2.0",
        "LicenseUrl": f"{REPOSITORY}/blob/v{version}/LICENSE",
        "Copyright": "Copyright 2026 SolidSeas",
        "ShortDescription": edition.short_description,
        "Description": edition.description,
        "Moniker": edition.moniker,
        "Tags": list(edition.tags),
        "ReleaseNotesUrl": f"{REPOSITORY}/releases/tag/v{version}",
        "Documentations": [{"DocumentLabel": label, "DocumentUrl": url}],
        **_tail("defaultLocale"),
    }


def version_manifest(edition: Edition, version: str) -> dict:
    return {**_head(edition, version), "DefaultLocale": LOCALE, **_tail("version")}


# What YAML reads as something other than text when it is written bare: a number, a date, a
# time, true, false or null. A SHA-256 of digits alone, or of digits around one E, is a number.
_NOT_TEXT = re.compile(
    r"[-+]?(\.\d+|\d[\d_]*(\.[\d_]*)?)([eE][-+]?\d+)?|[-+]?0[xob][0-9a-fA-F_]+|[-+]?\.(inf|nan)"
    r"|\d{4}-\d\d?-\d\d?.*|\d+(:\d+)+(\.\d*)?|true|false|yes|no|on|off|y|n|null|~",
    re.I,
)
_BARE = re.compile(r"[A-Za-z0-9/][^\n\r\t]*")


def _scalar(value: object) -> str:
    if isinstance(value, datetime.date):
        return value.isoformat()
    text = str(value)
    bare = (
        _BARE.fullmatch(text)
        and not _NOT_TEXT.fullmatch(text)
        and ": " not in text
        and " #" not in text
        and not text.endswith((":", " "))
    )
    return text if bare else "'" + text.replace("'", "''") + "'"


def _lines(value: dict, indent: str = "") -> list[str]:
    out: list[str] = []
    for key, item in value.items():
        if isinstance(item, dict):
            out.append(f"{indent}{key}:")
            out += _lines(item, indent + "  ")
        elif isinstance(item, list):
            out.append(f"{indent}{key}:")
            for entry in item:
                if isinstance(entry, dict):
                    first, *rest = _lines(entry, indent + "  ")
                    out += [f"{indent}- {first.strip()}", *rest]
                else:
                    out.append(f"{indent}- {_scalar(entry)}")
        else:
            out.append(f"{indent}{key}: {_scalar(item)}")
    return out


def yaml_text(manifest: dict) -> str:
    """The manifest as winget-pkgs keeps one: block YAML, with the schema named on top."""
    kind = manifest["ManifestType"]
    top = [
        "# Written by scripts/write-winget-manifests.py of SolidSeas",
        "# yaml-language-server: $schema=" + SCHEMA_URL.format(kind=kind),
        "",
    ]
    return "\n".join(top + _lines(manifest)) + "\n"


def manifests(sums: dict[str, str], version: str, date: datetime.date) -> dict[Path, str]:
    """Every file of the release's packages, by its path in winget-pkgs."""
    files: dict[Path, str] = {}
    for edition in EDITIONS:
        name = edition.file_name(version)
        if name not in sums:
            raise ManifestError(f"the list does not name {name}")
        folder = edition.folder(version)
        files[folder / f"{edition.identifier}.installer.yaml"] = yaml_text(
            installer_manifest(edition, version, sums[name], date)
        )
        files[folder / f"{edition.identifier}.locale.{LOCALE}.yaml"] = yaml_text(
            locale_manifest(edition, version)
        )
        files[folder / f"{edition.identifier}.yaml"] = yaml_text(version_manifest(edition, version))
    return files


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].replace("\n", " "))
    ap.add_argument("sums", help="the published release's SHA256SUMS.txt")
    ap.add_argument("--version", help="the release's version, X.Y.Z (its tag without the v)")
    ap.add_argument("--date", help="the release's date, YYYY-MM-DD (default: the one in CHANGELOG.md)")
    ap.add_argument(
        "--out", default=str(ROOT / "dist" / "winget"), help="where to write (default: dist/winget)"
    )
    args = ap.parse_args(argv)
    try:
        sums = read_sums(Path(args.sums).read_text(encoding="utf-8-sig"))
        version = release_version(sums, args.version)
        try:
            date = datetime.date.fromisoformat(args.date) if args.date else release_date(version)
        except ValueError:
            raise ManifestError(f"not a date, YYYY-MM-DD: {args.date}") from None
        files = manifests(sums, version, date)
    except (OSError, ManifestError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    out = Path(args.out)
    for path, text in files.items():
        target = out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {target}")
    print(f"The manifests of SolidSeas {version} are below {out / 'manifests'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
