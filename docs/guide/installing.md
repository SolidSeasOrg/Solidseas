# Installing SolidSeas

SolidSeas comes two ways: SolidSeas Viewer, the desktop app for Windows, and the
`solidseas` Python library with its command line. This page covers both. To
build the executable or the installer yourself, see [Building SolidSeas](building.md).

SolidSeas Viewer comes in two editions: SolidSeas Viewer, with every feature,
and [SolidSeas Viewer Lite](#solidseas-viewer-lite), for PCs an IT department
manages. Both are free and open source software under the Apache License 2.0,
with no account, no paid tier, no telemetry and no licence check.

## SolidSeas Viewer on Windows

Download the installer from https://solidseas.app/download/windows, or take
`SolidSeas-Setup-<version>.exe` from the
[GitHub Releases](https://github.com/SolidSeasOrg/Solidseas/releases)
page. Each release carries the installer with its SHA-256 in a `.sha256` file
beside it, and the same installer named `SolidSeas-Setup.exe`, so a link to
the latest release's `SolidSeas-Setup.exe` always gets the newest version.
GitHub Releases also has the single-file `SolidSeasViewer.exe`, which runs
without installing anything: look for it among a release's files. Each release
also has `SHA256SUMS.txt`, one list of the SHA-256 of every file you can
download from it, and `SHA256SUMS.txt.minisig`, its signature, which
[UPDATES.md](../UPDATES.md#the-release-key) shows how to check.

### Check your download first

The installer and `SolidSeasViewer.exe` are not code signed yet, so Windows
cannot tell you who made them. Before you run one, check that it is exactly the
file the release published. The SHA-256 is a long code worked out from the
file's contents: any change to the file gives a different code.

1. Open the Start menu, type PowerShell and open Windows PowerShell.
2. Type `Get-FileHash` and a space, drag the downloaded file into the
   PowerShell window, and press Enter.
3. Open `SHA256SUMS.txt` from the same release page and find the line that
   ends with your file's name. The long code at the start of that line must be
   the same as the Hash that PowerShell shows. Capital and small letters do not
   matter.

If the codes differ, do not run the file: delete it and download it again from
the releases page.

### When Windows SmartScreen warns you

The first time you run the installer or `SolidSeasViewer.exe`, Windows may
show a blue window titled "Windows protected your PC", saying that Microsoft
Defender SmartScreen prevented an unrecognized app from starting. It shows
this for programs that are not signed and not yet widely downloaded; it does
not mean anything harmful was found. Once you have checked the file as above:

1. Click More info. The window then shows the file's name and "Unknown
   publisher".
2. Check that the name is the file you downloaded, then click Run anyway.

Windows remembers the choice for that file. Your browser may also say the file
is not commonly downloaded and ask whether to keep it; choose to keep it only
after it came from the releases page or https://solidseas.app.

On a PC where Smart App Control is turned on (in Windows Security, under App &
browser control), Windows blocks programs that are not signed and offers no Run
anyway. SolidSeas cannot be installed there until a signed release is
published, so use another PC, or ask whoever looks after that PC.

### What the installer does

- It installs the one-folder build of SolidSeas Viewer for you alone by
  default, in `%LOCALAPPDATA%\Programs\SolidSeas`, with no administrator
  rights. An administrator can choose to install it for every user of the PC
  instead.
- It adds a Start menu entry and, if you ask, a desktop shortcut.
- It adds a SolidSeas submenu to File Explorer's right-click menu of the 3D
  files the viewer reads (see [The right-click menu](viewer.md#the-right-click-menu)),
  unless you untick "Add SolidSeas to the right-click menu". It changes no file
  association: a double-click still opens a file in the program it opened in
  before, SOLIDWORKS for a SOLIDWORKS document. An administrator installing
  silently leaves the menu out with `/MERGETASKS="!contextmenu"`.
- It adds no services or firewall rules.
- Installing a newer version over an older one closes the viewer if it is
  running and keeps your settings. Help > Check for Updates finds a newer
  version and installs it for you (see
  [Check for Updates](viewer.md#check-for-updates)).

To remove it, use Settings > Apps in Windows. Uninstalling removes the
program's files and the right-click menu, and leaves your settings
(`%APPDATA%\SolidSeas`) and caches alone.

The single-file `SolidSeasViewer.exe` (about 25 MB, no console window) unpacks
itself into a temporary folder each time it starts. The installed one-folder
form starts faster, and its Qt and Qt for Python libraries can be replaced in
place, as `THIRD_PARTY_NOTICES.txt` section 2.2 explains.

## SolidSeas Viewer Lite

SolidSeas Viewer Lite is the same viewer with every part that reaches the
network or adds code left out of the program: the modeling assistant and the
AI connector, Settings > Connector, the extensions (video export, SolidCraft,
the CAD Bridge, the OCCT backend), Gridfinity, the update check and the
`--cli` and `--mcp` command lines. It never contacts the network. Browsing,
previews, the 3D view, Where Used and BOMs, Export STEP, Convert To, 3D Print,
drawings, the History tab and the PDM menu all work as in the full edition.

| Pick | When |
|---|---|
| SolidSeas Viewer | you want every feature, the modeling assistant and extensions included, and to install it yourself |
| SolidSeas Viewer Lite | the PC is managed by an IT department, or nothing on it may reach the network, run scripts or add extensions |

Download it from https://solidseas.app/download/windows-lite, or take
`SolidSeas-Lite-Setup-<version>.exe` from
[GitHub Releases](https://github.com/SolidSeasOrg/Solidseas/releases). Each
release also has it as `SolidSeas-Lite-Setup.exe`, so
`https://github.com/SolidSeasOrg/Solidseas/releases/latest/download/SolidSeas-Lite-Setup.exe`
always gets the newest version. Check it against the release's `SHA256SUMS.txt`
as [above](#check-your-download-first); it is not code signed either, so the
SmartScreen and Smart App Control notes above apply to it too.

The Lite installer needs administrator rights. It installs for every user of
the PC, in `C:\Program Files\SolidSeas Lite`, where its users cannot change the
program, and adds a Start menu entry, SolidSeas Viewer Lite, and a SolidSeas
Lite submenu to File Explorer's right-click menu. There is no
single-file Lite program. Lite has no Check for Updates: a newer version is
installed by running the newer installer, which upgrades it in place. It has
its own place in Settings > Apps and never upgrades or removes the full
edition, so both can be installed on one PC. It shares the full edition's
settings and caches, and uninstalling it leaves them alone.

[LITE.md](../LITE.md) has the details for administrators: what is left out and
how that is checked, silent installs and uninstalls, detection rules for
Intune and SCCM, and the limits.

## Extension packages

Some features, such as video export and the CAD Bridge, come as extension
packages: zip files attached to each release beside the installer. Open Tools >
Extensions and choose Install beside the one you want: SolidSeas downloads the
package of its own release, checks it and adds it. Without an internet
connection, download the zip from the same release as your SolidSeas Viewer
and choose Add from file instead. SolidSeas accepts only the packages of its
own release, so after you upgrade, choose Update beside each one. When the
installer carries packages, they are already listed there, switched off. The
OCCT backend's package is not offered yet. [Extensions](extensions.md) has the
details.

## The library and command line, from source

The library needs Python 3.11 or newer, on Linux or Windows. SOLIDWORKS is not
needed. SolidSeas is not on PyPI yet, so install it from a checkout:

```bash
python -m pip install /path/to/SolidSeas
```

That gives you the `solidseas` command and the `solidseas` package. See
[The command line](command-line.md) and [The Python library](python-library.md)
for what to do next.

## The viewer, from source

From a checkout, with PySide6 installed through the `app` extra:

```bash
pip install -e ".[app]"
python -m solidseas_app [FOLDER]
```

`pyproject.toml` lists the other extras, such as `image` for Pillow. For a
development setup with the tests and the linter, see
[Building SolidSeas](building.md).

## Where SolidSeas keeps its files

| What | Where |
|---|---|
| SolidSeas Viewer, installed | `%LOCALAPPDATA%\Programs\SolidSeas`, or `C:\Program Files\SolidSeas` when installed for all users |
| SolidSeas Viewer Lite, installed | `C:\Program Files\SolidSeas Lite` |
| Viewer settings, for both editions | `%APPDATA%\SolidSeas\Viewer.ini` |
| AI assistant settings (never the key) | `AI.json`, beside `Viewer.ini` |
| AI provider key | Windows Credential Manager |
| Folder indexes | `%LOCALAPPDATA%\SolidSeas\catalogs`, in your cache folder |
| 3D print files that cannot go next to the model | a `SolidSeas Print` folder in the system's temporary folder |

SolidSeas never keeps settings or indexes next to your files. SolidSeas
Viewer Lite keeps no AI settings or key: it has no AI connector.
