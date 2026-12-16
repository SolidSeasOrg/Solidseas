# SolidSeas Viewer Lite

SolidSeas Viewer Lite is the edition of SolidSeas Viewer for Windows PCs an IT
department manages. It is the same viewer, built from the same source, with
every part that reaches the network, runs code or adds code left out of the
program at build time: the modeling assistant and the AI connector, the
Connector, the extensions, the update check and the command line. What is left
reads, previews, exports and prints your CAD files, and never contacts the
network.

Both editions are free and open source software under the Apache License 2.0.
The third-party parts they carry, such as Qt and Qt for Python, are under their
own licences, listed in `THIRD_PARTY_NOTICES.txt` and shown under Help >
Licences. Neither edition has an account, a paid tier, telemetry or a licence
check, and Lite is not a trial of the full edition: it is the full viewer with
less in it, on purpose.

The user guide's [Installing SolidSeas](guide/installing.md#solidseas-viewer-lite)
says how to get it. This page is the reference for whoever deploys and
approves it; [SECURITY_REVIEW.md](SECURITY_REVIEW.md#4-solidseas-viewer-lite)
has the review.

## Which edition to install

| | SolidSeas Viewer | SolidSeas Viewer Lite |
|---|---|---|
| For | a person who wants every feature, the assistant and extensions included | a PC an IT department manages, where nothing may reach the network or add code |
| Program | `SolidSeasViewer.exe` | `SolidSeasViewerLite.exe` |
| Installer | `SolidSeas-Setup-<version>.exe` | `SolidSeas-Lite-Setup-<version>.exe` |
| Installs for | you alone by default, with no administrator rights; all users if an administrator chooses | all users only, with administrator rights |
| Program folder | `%LOCALAPPDATA%\Programs\SolidSeas` (all users: `C:\Program Files\SolidSeas`) | `C:\Program Files\SolidSeas Lite` |
| Single-file program | `SolidSeasViewer.exe`, runs without installing | none: installed only |
| Network | the AI provider you set up, and GitHub for updates and extension packages | none |
| Updates | Help > Check for Updates, a daily check, and Install | install the next version |
| Machine policy | read from `HKLM\SOFTWARE\Policies\SolidSeas` | every restriction on, whatever the registry holds |

## What Lite keeps

| Feature | In Lite |
|---|---|
| The folder browser, the file list and its quick filter, the details tabs and previews | Yes |
| Properties, configurations and components | Yes |
| The interactive 3D view: exploding, picking, transparency, Hide and Isolate, the view cube | Yes |
| Every 3D format the viewer reads itself (STEP, Parasolid, ACIS, Alibre Design, 3MF, STL, OBJ, PLY, OFF, glTF, AMF) | Yes |
| Where Used, the BOM tab and the BOM editor, with CSV and Excel export | Yes |
| File > Export STEP, Export Parasolid, Export Preview Image and Export for 3D Printing | Yes |
| Convert To: Parasolid and the other conversions SolidSeas does itself | Yes |
| 3D Print, to the slicer you set up | Yes |
| Drawings, with their PDF and DXF, and Email PDF | Yes (Experimental, as in the full edition) |
| The History tab (a file's versions) | Yes |
| The PDM menu: Check In, Changes, Check Project, Restore Version | Yes |
| Open, Show in File Explorer and Open in F3D | Yes |
| The right-click menu in File Explorer: Open, 3D Print, Export STEP, Export STL, Make Drawing and Copy BOM | Yes, as a SolidSeas Lite submenu, for every format Lite reads (not IGES or BREP), when one file is selected |
| Help > Licences and Help > About | Yes |

## What Lite leaves out

None of these is turned off by a setting: the code is not in the program, so
nothing on the PC can turn it on.

| Left out | In the full edition | In Lite |
|---|---|---|
| The modeling assistant | Tools > Modeling Assistant, Review and Automatic modes, and the script runner (`--assistant`, `--assistant-child`) | no Tools menu, no Assistant button; the flags are refused |
| The AI connector | every AI provider, Settings > AI Settings and the AI Assistant page of the Settings window | not in the menus or the Settings window |
| The Connector | Settings > Connector: the local REST API and the MCP connector for AI apps | no Connector page |
| The chat server | `--mcp`, the assistant's tools for Claude Desktop and other MCP apps | refused |
| Gridfinity | Gridfinity bins and the Tracefinity SSH tunnel | not there |
| Extensions | the Extensions page and every extension package: video export (Save Animation), SolidCraft, the CAD Bridge and the OCCT backend | no Extensions page; IGES and BREP files are files it cannot read, listed with View > Show > Files SolidSeas Cannot Read |
| Updates | Help > Check for Updates, the daily check and the updater | updated by installing the next version |
| The command line | `--cli`, which runs any `solidseas` command, the REST service and `solidseas mcp` among them | refused |
| The policy writer | `--set-policy` | refused: Lite's policy is fixed |
| Python's network clients | `ssl`, `http.client`, `http.server`, `urllib.request`, `socketserver`, `smtplib`, `ftplib`, `imaplib`, `poplib`, `xmlrpc` and `truststore` | not carried; no `libssl` or `_ssl` in the program |

Each refused flag (`--assistant`, `--assistant-child`, `--mcp`, `--cli` and
`--set-policy`) prints `<flag> is not in SolidSeas Viewer Lite.` and exits
with code 2.

Because the CAD Bridge is not there, nothing in Lite reaches SOLIDWORKS:
`pdm repath --apply` and `pdm rename --apply`, which have SOLIDWORKS change the
paths inside a document, are command-line commands that need it, and the
command line is not in Lite either.

Lite still carries the library module `solidseas.cli`, because the viewer's
exports share its checks on output files, but nothing in Lite runs it as a
command line, and the REST service and MCP connector its `serve` and `mcp`
commands start are not carried. It also carries OpenSSL's `libcrypto`, which
Python's `hashlib` uses for SHA-256; it is not a TLS library, and nothing in
Lite opens a connection with it.

Some commands hand your file to another program, which is outside Lite and
works as that program always does: Open starts the program Windows opens the
file with (SOLIDWORKS for a SOLIDWORKS document), Show in File Explorer opens
Explorer, 3D Print and Open in F3D start the program you chose, and Email PDF
hands the PDF to your mail program or opens your webmail in the browser.

## How the line is held

1. **The build leaves the code out.** `packaging/SolidSeasViewer.spec` lists
   what Lite leaves out (`LITE_LEFT_OUT`) and excludes it from the build. The
   build then stops if any of those modules, `libssl` or `_ssl` would still be
   carried, whatever imports what, so each Lite build is checked as it is made.
2. **The program knows it is Lite from a file only.** The Lite build carries
   `_internal\solidseas\EDITION`, holding the word `lite`, and only that file
   makes a built program Lite. A built program ignores the `SOLIDSEAS_EDITION`
   variable, so nothing a person sets turns Lite into the full edition or the
   other way round.
3. **The machine policy reads as closed.** In Lite, `solidseas.policy.current()`
   answers `LITE_POLICY`, every restriction on, whatever
   `HKLM\SOFTWARE\Policies\SolidSeas` holds, so every code path the full
   edition guards with the policy refuses in Lite too.
4. **No internet socket.** The first thing every process of the Lite program
   does, before `multiprocessing`'s `freeze_support` turns a worker process
   into what it is, is install an audit hook that refuses to create any IPv4
   or IPv6 socket and to resolve a name. The viewer's worker processes are
   covered as well as its window. Pipes, which the viewer's processes use to
   talk to each other, are unaffected. An audit hook cannot be removed once
   added. Qt's network module (QtNetwork) is not carried, and the build stops
   if it would be. The full edition carries it for the named pipe on which
   Open on the right-click menu hands its file to the viewer already running;
   Lite has no such pipe, so its right-click menu is offered when one file is
   selected, and Open starts the viewer for that file. The other entries never
   use the pipe in either edition: each runs its job in a process of its own,
   with no viewer window.
5. **It is tested on every run and every release.** `tests/test_lite.py` runs
   the viewer with every left-out module made impossible to import and the
   socket guard on, and checks the menus, the Settings window, the refused
   flags and the closed policy. The release workflow builds the Lite
   installer on GitHub's Windows runner, installs it, checks the edition
   marker, that no TLS library and no extension package was installed, that
   the right-click menu's keys are under `HKLM` and name the installed
   program, runs the installed viewer's self-test, checks that `--cli`,
   `--mcp` and `--assistant` are refused with exit code 2, uninstalls it and
   checks that the keys are gone.

## Deploying it

The installer is an Inno Setup installer. It needs administrator rights and
installs for all users, in `C:\Program Files\SolidSeas Lite`, where its users
cannot change the program's files. It adds a Start menu entry, "SolidSeas
Viewer Lite", and, if asked in the wizard, a desktop shortcut. It adds a
SolidSeas Lite submenu to File Explorer's right-click menu of the 3D files Lite
reads, under `HKLM\SOFTWARE\Classes`, unless the task is left out (below). It
changes no file association, default program or default verb, so a
double-click opens a file as before, and it adds no services, firewall rules
or scheduled tasks.

| To | Run, as administrator |
|---|---|
| Install silently (an Intune Win32 app, SCCM, a script) | `SolidSeas-Lite-Setup-<version>.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART` |
| Install somewhere else | add `/DIR="D:\Apps\SolidSeas Lite"` |
| Install without the right-click menu | add `/MERGETASKS="!contextmenu"`; installing again without it removes the menu an earlier install added |
| Keep a log of the install | add `/LOG="C:\Windows\Temp\SolidSeas-Lite-Setup.log"` |
| Uninstall silently | `"C:\Program Files\SolidSeas Lite\unins000.exe" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART` |

Setup and the uninstaller exit with code 0 when they succeed. A silent install
starts nothing afterwards.

Only an administrator-only folder keeps the program's files out of its users'
reach: a folder given with `/DIR=` keeps whatever permissions that folder has.

### Detection

| Detection rule | Value |
|---|---|
| Registry key (64-bit view) | `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{CE7F96DE-4618-4D58-A3A5-4A35F049F704}_is1` |
| Its `DisplayVersion` | the version, for example `0.2.651` |
| File | `C:\Program Files\SolidSeas Lite\SolidSeasViewerLite.exe`, whose file version is the same version |

The key is the form Inno Setup gives every product, its AppId followed by
`_is1`. The AppId stays the same for every release of Lite.

### Upgrading

A newer Lite installer upgrades the installed one in place, with the same
command as the first install. It closes a running Lite viewer first, as a
person closing its window would, and replaces the program's libraries so
none from the version before is left behind. If the viewer does not close
within 20 seconds, Setup stops, installs nothing and says so (in a silent
install, with Inno Setup's exit code 7); run it again once the viewer is
closed. The uninstaller likewise stops if the viewer does not close.

Lite has no update check and no updater, so a new version reaches a PC only
when it is deployed.

### Side by side with the full edition

Lite has its own AppId, so its installer never upgrades or removes the full
edition, and the full edition's installer and updater never touch Lite. Both
can be installed on one PC, each in its own folder and with its own Start
menu entry. Their right-click menus have registry keys of their own
(`SolidSeasLite` and `SolidSeasLite.Menu.*` for Lite), so a PC with both shows a
SolidSeas submenu and a SolidSeas Lite submenu, each starting its own program,
and each uninstaller removes only its own.

### Settings and caches

| What | Where |
|---|---|
| Settings | `%APPDATA%\SolidSeas\Viewer.ini`, the same file as the full edition |
| Folder indexes and other caches | `%LOCALAPPDATA%\SolidSeas`, the same folder as the full edition |

Lite reads and writes the settings of the parts it has and ignores those of
the parts it does not have, such as the update check and the Connector and AI
settings the full edition may have saved: it leaves them as they are, so a PC
with both editions keeps one set of settings. Installing, upgrading and
uninstalling leave both folders alone. To start a person over, delete `Viewer.ini` while the
viewer is closed.

## Checking a download

Each release carries the Lite installer under two names: with its version,
`SolidSeas-Lite-Setup-<version>.exe`, with its SHA-256 in a `.sha256` file
beside it, and as `SolidSeas-Lite-Setup.exe`, so
`https://github.com/SolidSeasOrg/Solidseas/releases/latest/download/SolidSeas-Lite-Setup.exe`
and https://solidseas.app/download/windows-lite always get the newest. Both
names, both editions' installers and every other file of the release are in
the release's `SHA256SUMS.txt`, which is signed with minisign
(`SHA256SUMS.txt.minisig`). [UPDATES.md](UPDATES.md#the-release-key) has the
public key and the commands to check the signature and then each file. On
Windows, `Get-FileHash SolidSeas-Lite-Setup-<version>.exe` gives the SHA-256
to compare with the list.

## Limits

- **Not code signed yet.** Neither edition is code signed, so SmartScreen may
  warn about the installer, and on a PC with Smart App Control on, Windows
  blocks it. The project is applying to the SignPath Foundation, which signs
  open-source projects for free. Until then, allow Lite in AppLocker or WDAC
  by its hash or by its administrator-only folder.
- **No MSI.** The installer is an Inno Setup `.exe`; there is no MSI package
  yet. Intune deploys it as a Win32 app, and SCCM and scripts run it with the
  switches above.
- **Lite does not keep the full edition off the PC.** A person who may install
  programs can still install or run the full edition, or its single-file
  `SolidSeasViewer.exe`. To allow only Lite, use an allowlist: AppLocker or
  WDAC, by Lite's hash or by the path `C:\Program Files\SolidSeas Lite`, which
  only administrators can change.
- **The socket guard covers Python code.** It refuses every socket Python
  makes. A native library that opened a socket itself would not pass through
  it. Of the libraries Lite carries (Qt's core, GUI, widgets, OpenGL and
  network modules, and Python's own; the build's `BUNDLED-FILES.txt` lists each
  file and its kind) only Qt's network module could, and Lite uses it for its
  local pipe alone, which reaches no other machine.
- **Other programs are outside it.** The programs Lite starts on your command
  (a file's own program, Explorer, your slicer, F3D, your mail program or
  browser) run as they always do, with their own network access.

## Building it

On Windows, from the same environment as the full build
([Building SolidSeas](guide/building.md#building-solidseas-viewer-lite)):

```powershell
scripts\build-installer.ps1 -Lite            # the installer
scripts\build-viewer.ps1 -Venv .venv -Lite   # the program folder alone
```

The first writes `dist\SolidSeasViewerLite\` and
`dist\SolidSeas-Lite-Setup-<version>.exe` with its `.sha256`; the second only
the folder. Lite is built as one folder only, and takes no extension packages
or bridge (`-ExtensionsFolder`, `-WithExtensions` and `-WithBridge` are
refused). The release workflow builds both editions for every release.
