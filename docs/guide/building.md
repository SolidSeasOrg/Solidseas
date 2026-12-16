# Building SolidSeas

This page is for people working on SolidSeas itself: setting up a checkout,
running the checks, building and checking the Python package, building the
Windows executable and installer, keeping the build's lock file current,
running the viewer's self-test, and copying this guide to the GitHub wiki. Contributors and agents should read
[AGENTS.md](../../AGENTS.md) first, and [CONTRIBUTING.md](../../CONTRIBUTING.md)
says what helps a pull request.

## Setting up a checkout

Requires Python 3.11 or newer.

```bash
python -m venv .venv
.venv\Scripts\activate          # on Linux: source .venv/bin/activate
pip install -e ".[dev]"
scripts/install-git-hooks.sh    # once per clone, from Git Bash on Windows
python -m pytest -q
python -m ruff check .
```

[tests/README.md](../../tests/README.md) describes the opt-in tests, such as the
private corpus sweeps and the OCCT oracle that checks STEP files against Open
CASCADE. [OCCT.md](../OCCT.md) records how SolidSeas uses Open CASCADE: as a
test oracle, and in the OCCT backend extension, whose helper program reads and
writes IGES and BREP, never inside the library
or the viewer.

## Building and checking the Python package

The library is packaged as a source archive (sdist) and a wheel. To build both
into a folder outside the checkout, with [uv](https://docs.astral.sh/uv/):

```bash
uv build --out-dir /tmp/solidseas-dist
```

(`python -m build --outdir /tmp/solidseas-dist` does the same with the `build`
package.) The wheel holds the `solidseas` and `solidseas_app` packages, the REST
service's reference viewer with three.js, and the licence files
(`LICENSE`, `NOTICE`, `THIRD_PARTY_NOTICES.txt` and three.js's `LICENSE`) in
its metadata. Its long description is `README.md`, which therefore links into
the repository by full URL: a relative link leads nowhere on a package index,
and `tests/test_user_guide.py` fails on one. The sdist holds what builds the
wheel and leaves out the tests (`MANIFEST.in`).

Then check the wheel as someone installing it meets it:

```bash
scripts/smoke-wheel.sh /tmp/solidseas-dist/solidseas-<version>-py3-none-any.whl
scripts/smoke-wheel.sh /tmp/solidseas-dist/solidseas-<version>-py3-none-any.whl 3.12   # one Python
```

For Python 3.11, 3.12 and 3.13 (uv fetches any it does not have), it installs
the wheel and its dependencies from PyPI into a new virtual environment, away
from the checkout, runs `pip check`, and runs the installed `solidseas` command:
`version`, `info` and `list` on `tests/fixtures/o02_boxA.STL`, `openapi`,
`serve` on a free port (asking it for `/v1/health` and the reference viewer,
then stopping it with Ctrl+C) and an MCP handshake with `solidseas mcp`. It
prints PASS or FAIL for each Python and leaves nothing behind.
`uvx twine check /tmp/solidseas-dist/*` checks that the description renders.

## Building the Windows executable

To build `dist\SolidSeasViewer.exe` (one file, about 25 MB, no console window),
from PowerShell:

```powershell
scripts\build-viewer.ps1 -Venv .venv
```

Make that environment from a 64-bit Python 3.12 installed from python.org (or by
`actions/setup-python`). The executable bundles Python's libffi, and libffi's
terms are in python.org's `LICENSE.txt`. A Python installed by uv
(python-build-standalone) carries a shorter `LICENSE.txt` without them, so
`build-viewer.ps1` and `build-installer.ps1` stop before installing anything and
say which Python to use; the spec itself would stop with "Not built: it carries
libffi-8.dll but ... has no terms for libffi".

Where neither the python.org installer nor `actions/setup-python` is at hand, for
example on a test machine, python.org's NuGet package works. Python 3.12.10 is
the one checked:

```powershell
nuget install python -Version 3.12.10 -OutputDirectory C:\build\python
C:\build\python\python.3.12.10\tools\python.exe -m venv .venv
scripts\build-viewer.ps1 -Venv .venv
```

For the installer, give the same Python as `-Python`
(`scripts\build-installer.ps1 -Python C:\build\python\python.3.12.10\tools\python.exe`).

The script installs the library's dependencies and the `build` extra
(PySide6-Essentials, PyInstaller and truststore) into that environment, then
runs `packaging\SolidSeasViewer.spec`. It installs them from
`requirements\build-windows.txt`, which pins every package the executable
bundles, their own dependencies included, to one version and lists the SHA-256
hash of each of its files. pip installs with `--require-hashes`, so a download
that does not match is refused and two builds from the same commit bundle the
same code. A development install (`pip install -e ".[dev]"`) does not use the
list.

By default the script builds one file, `dist\SolidSeasViewer.exe`, which unpacks
itself into a temporary folder each time it starts. With `-OneFolder` it builds
the one-folder form instead, `dist\SolidSeasViewer\`, with `SolidSeasViewer.exe`
beside an `_internal` folder that holds its libraries and licence texts as plain
files. That form starts faster, and its Qt and Qt for Python libraries can be
replaced in place, as `THIRD_PARTY_NOTICES.txt` section 2.2 explains.

## Updating the lock file

To move the build to newer releases, or after changing the dependencies or the
`build` extra in `pyproject.toml`, write the list again with
[uv](https://docs.astral.sh/uv/), from a Bash shell on Linux or Windows:

```bash
scripts/lock-build-deps.sh             # add what pyproject.toml now asks for, keep the rest
scripts/lock-build-deps.sh --upgrade-package pyside6-essentials   # one package to its newest release
scripts/lock-build-deps.sh --upgrade   # everything to its newest release
```

It resolves for 64-bit Windows and Python 3.12; every package in the list is a
wheel that also installs on Python 3.11 and later. Commit the new list with the
change that needed it, and build once on Windows before releasing.
`tests/test_build_lock.py` fails when the list is missing a dependency
`pyproject.toml` names, or a hash.

## Building the installer

Each release on GitHub carries `SolidSeas-Setup-<version>.exe`, an installer for
the one-folder build, with its SHA-256 in a `.sha256` file beside it.
[Installing SolidSeas](installing.md) says what it does on a user's PC.

To build the installer yourself, install
[Inno Setup 6](https://jrsoftware.org/isinfo.php) and run, from the repository
root:

```powershell
scripts\build-installer.ps1
```

It makes a build environment (`.venv-installer`, or the one you name with
`-Venv`) from `requirements\build-windows.txt` as above, builds the one-folder
viewer, and compiles `packaging\SolidSeas.iss` into
`dist\SolidSeas-Setup-<version>.exe` and its `.sha256` file. With
`-ExtensionsFolder dist\extensions` the installer also carries the extension
packages in that folder, which the viewer adds, switched off, the first time it
starts (see [EXTENSIONS.md](../EXTENSIONS.md)).

The installer's task "Add SolidSeas to the right-click menu", on by default,
adds the SolidSeas submenu to File Explorer's right-click menu
([The right-click menu](viewer.md#the-right-click-menu)). Its registry entries
are in `packaging\ContextMenu.iss`, which `SolidSeas.iss` includes and which is
written from the viewer's own code: `src/solidseas_app/viewer/contextmenu.py`
decides which entries each file type has from what the viewer's commands
accept. After changing which formats the viewer reads, or what a command
accepts, write it again and commit it with the change:

```bash
PYTHONPATH=src python scripts/write-context-menu.py
```

`tests/test_installer.py` fails while the file and the code disagree. Every key
is under `HKA` (the current user's `Software\Classes` for a per-user install, the
machine's for an install for all users), is removed by the uninstaller, and
names neither a ProgID nor a default verb, so file associations stay as they
were. An administrator leaves the menu out of a silent install with
`/MERGETASKS="!contextmenu"`; installing again without the task removes the
keys an earlier install wrote.

`.github/workflows/release.yml` runs the same script on GitHub's Windows runner
when a release is published. It first builds the video and SolidCraft extension
packages from the tagged source with `scripts\build-extensions.ps1`: the video
package with the ffmpeg.exe that `.github/workflows/ffmpeg.yml` builds on
GitHub's Linux runner with `packaging/ffmpeg/build.sh`, and the SolidCraft
package from the upstream zip that script pins by its SHA-256. A package that
`packaging/extensions/SHA256SUMS.txt` in the tagged source pins for the
release's version is taken from the release instead and checked against that
line, which is how a package built by hand, such as the CAD Bridge, joins a
release. It checks that the source archives `licenses/SOURCE.txt` promises are
attached, and builds the viewer and the installer to accept exactly those
packages. It then installs the result, checks the right-click menu's keys under
`HKCU` with `scripts/check-context-menu.py` (each command naming the installed
program, nothing under `HKLM`), runs the self-test below on the installed
viewer, uninstalls it and checks that the keys are gone. It builds the Lite
installer from the same environment, installs it, checks its edition marker and
that it carries no TLS library and no extension package, checks Lite's
right-click menu under `HKLM` in the same way, runs the same self-test on the
installed Lite viewer, checks that it refuses `--cli`, `--mcp` and
`--assistant`, uninstalls it and checks that its keys are gone. Last it attaches both installers, the single-file viewer,
`BUNDLED-FILES.txt`, the packages it built and FFmpeg's source beside the video
package to the release, with one `SHA256SUMS.txt` for the whole release: it
names both installers under both their names (`SolidSeas-Setup-<version>.exe`
and `SolidSeas-Setup.exe`, `SolidSeas-Lite-Setup-<version>.exe` and
`SolidSeas-Lite-Setup.exe`), the single-file viewer and the packages. The CAD
Bridge package is not built there: it is compiled against SOLIDWORKS' interop
assemblies, which only a PC with SOLIDWORKS has. The OCCT backend's package is
not offered yet.

The FFmpeg build is kept in the Actions cache under the FFmpeg version, the
source's pinned SHA-256, the SHA-256 of `build.sh` and the Debian image's
digest, so a release builds ffmpeg.exe again only when one of them changes.
Every run checks the tarball against the pinned SHA-256, that the recorded
configuration has no `--enable-gpl` or `--enable-nonfree`, and that ffmpeg.exe
is the one `BUILD.txt` records. A run for a tag can read only the caches of its
own tag and of `main`, so `ffmpeg.yml` also runs for a push to `main` that
changes `build.sh` or the workflow, and once a week to keep that cache from
expiring.

## Building SolidSeas Viewer Lite

SolidSeas Viewer Lite ([LITE.md](../LITE.md)) is built from the same checkout
and the same environment as the full edition, with `-Lite`:

```powershell
scripts\build-installer.ps1 -Lite            # the folder and the installer
scripts\build-viewer.ps1 -Venv .venv -Lite   # the folder alone
```

The first writes `dist\SolidSeasViewerLite\`, with `SolidSeasViewerLite.exe`,
and `dist\SolidSeas-Lite-Setup-<version>.exe` with its `.sha256` file; the
second writes only the folder. Both set `SOLIDSEAS_EDITION=lite` for
`packaging\SolidSeasViewer.spec`, which then leaves out every module
`LITE_LEFT_OUT` names, writes the edition marker `_internal\solidseas\EDITION`,
and stops with "Not built: SolidSeas Viewer Lite would carry ..." when a
left-out module, `libssl` or `_ssl` would still be in the build. Lite is built
as one folder only, with no extension packages and no bridge, so `-Lite` cannot
be combined with `-ExtensionsFolder`, `-WithExtensions` or `-WithBridge`.
`packaging\SolidSeas.iss` compiled with `/DLite` gives the installer its own
AppId and installs for all users only, with administrator rights.

`tests/test_lite.py` runs on any platform and checks the edition's behaviour
from source: it sets `SOLIDSEAS_EDITION=lite` (a source checkout honours the
variable, a built program reads only its marker) and runs the viewer with every
left-out module made impossible to import and the socket guard on.

## Making a release

A release is named after the version in `src/solidseas/__init__.py`, and its
tag is that version with a `v` in front (`v0.2.600`): the release workflow
stops when the tag and the version differ.

1. Make the release's commit. Set the version with
   `scripts/bump-version.sh --set X.Y.Z`, move the entries under
   `## [Unreleased]` in `CHANGELOG.md` to a new section below it,
   `## [X.Y.Z] - YYYY-MM-DD`, and leave `## [Unreleased]` empty above it.
   Commit both files together: the pre-commit hook leaves the version alone in
   a commit that changes it. When the version is already X.Y.Z, the commit
   changes only `CHANGELOG.md` and the hook would move the version on, so make
   it with `git commit --no-verify`. Run the checks, build the Python package and run
   `scripts/smoke-wheel.sh` on it as above.
2. Tag that commit `vX.Y.Z` and push the commit and the tag. Every later commit
   moves the version on, so tag this commit and no other. The release workflow
   builds the video and SolidCraft packages from the tag, so nothing is built
   by hand and `packaging/extensions/SHA256SUMS.txt` stays as it is: its lines
   name an earlier version and are ignored.
3. Gather in one folder the source archives that `licenses/SOURCE.txt` lists
   for every release: the Qt source (`qt-everywhere-src-<Qt>.tar.xz`, or
   `qtbase-everywhere-src-<Qt>.tar.xz`) and the Qt for Python source
   (`pyside-setup-everywhere-src-<Qt>.zip`). The LGPL asks for the source in
   the same place as the program, so every release carries them, wherever it is
   published. FFmpeg's source and signature are attached by the workflow beside
   the video package it builds. Then, in the tagged checkout, run
   `python scripts\check-release-assets.py <folder>`: it names any archive that
   is missing for the Qt version this checkout builds. The whole repository at
   the tag is the rest of the source: GitHub adds it to every release as its
   "Source code" archives; elsewhere attach
   `git archive --format=tar.gz --prefix=SolidSeas-<version>/ -o
   SolidSeas-<version>-source.tar.gz v<version>` too (the sdist leaves out the
   build scripts and the spec, so it is not enough).
4. Draft the release on GitHub for the tag, and attach the files of that
   folder. No `SHA256SUMS.txt` is needed: the workflow writes the release's.
5. Publish the release. The release workflow builds ffmpeg.exe (or takes it
   from the cache), builds the video and SolidCraft packages, checks the
   release's files with the same script, and stops, building no viewer, when a
   file is missing or a package is not the one the list at the tag pins:
   attach the right file and run the workflow again by hand (Actions > Release
   installer > Run workflow). It then builds the viewer and the installer to
   accept the packages, builds the Lite installer, tests both installed viewers
   and attaches both installers, `SolidSeasViewer.exe`, `BUNDLED-FILES.txt`,
   `SOURCE.txt`, the packages, `ffmpeg-<FFmpeg>.tar.xz` with its `.asc`, and one
   `SHA256SUMS.txt` for the whole release: each installer under both its names,
   `SolidSeasViewer.exe` and the zips.
6. Record the packages. The run's summary lists the zips' lines of the
   release's `SHA256SUMS.txt`; put them in `packaging/extensions/SHA256SUMS.txt`
   on `main`, replacing the earlier version's, commit that file alone with the
   subject "Pin the extension packages of X.Y.Z" and push it. The pre-commit
   hook leaves the version alone in a commit that changes only that file. The
   list is the reviewable record of the packages each release shipped, which
   anyone can check a download against. It is written after the tag because the
   packages' SHA-256s are known only once the workflow has built them: the
   builds are not reproducible byte for byte (ffmpeg.exe, for one, carries the
   time it was linked).
7. Sign the list. Download the release's `SHA256SUMS.txt` once the workflow
   has finished, check that it names both installers
   (`SolidSeas-Setup-X.Y.Z.exe` and `SolidSeas-Lite-Setup-X.Y.Z.exe`, each also
   without its version) and every zip, and sign it with the release signing
   key:

   ```text
   python scripts/sign-release.py SHA256SUMS.txt --key PATH-TO-KEY --version X.Y.Z
   ```

   The key is a PEM file as `openssl genpkey -algorithm ed25519` writes it, or
   the 32 bytes of the key alone. The script refuses a list that does not name
   `SolidSeas-Setup-X.Y.Z.exe` (it does not look for the Lite installer, so
   check that one by eye), writes the version into the signature's
   trusted comment, checks the signature with the public key SolidSeas carries
   and writes `SHA256SUMS.txt.minisig` beside the list. Attach that file to the
   release, and check it as anyone can:
   `minisign -Vm SHA256SUMS.txt -P RWR1Ur6NPuYZuINMPMkC7yvJ4inX2oRGKVUF+neRziUXtMt6eQyDYpYG`
   (key id `B819E63E8DBE5275`; [UPDATES.md](../UPDATES.md) has more). The
   viewer's updater installs no release without it, and the Extensions page
   then relies on the core's own list alone.

   This step stays by hand on purpose, and the key is never stored on GitHub,
   not even as an Actions secret. The signature is the one check of a release
   that does not rest on GitHub: anyone who could change a workflow, or who
   took over the repository or a maintainer's GitHub account, could replace
   the files of a release, but without the key could not make a viewer install
   them. A key that a workflow can read would give them that too.
8. Running the workflow again for a tag, by hand, builds the packages again
   and replaces the ones attached, with the installers that accept them. Their
   SHA-256s may differ from the first run's, so update the record on `main` as
   in step 6, and sign the new `SHA256SUMS.txt` as in step 7, replacing
   `SHA256SUMS.txt.minisig`. A package built by hand joins a release only when
   the list at the tag pins it (below); one it does not pin goes out with the
   next release.
9. List the release on winget, the Windows Package Manager. With the
   published release's `SHA256SUMS.txt`, the one signed in step 7, write the
   manifests:

   ```text
   python scripts/write-winget-manifests.py SHA256SUMS.txt
   ```

   The script writes, below `dist/winget/manifests`, the three files winget
   asks of each package: `SolidSeas.Viewer`, the full edition, which winget
   installs for the current user or for all users, and `SolidSeas.Viewer.Lite`,
   for all users. Each names its installer by the release's versioned file
   name, with the SHA-256 the list gives it. The version comes from the list,
   and the release date from `CHANGELOG.md` unless `--date` gives another.
   On a Windows PC, check each package's folder and try an install from it:

   ```text
   winget validate --manifest <folder>
   winget settings --enable LocalManifestFiles
   winget install --manifest <folder>
   winget uninstall --manifest <folder>
   ```

   `winget settings --enable` needs an administrator's terminal, once on that
   PC, and `--scope machine` on the install line tries the install for all
   users. Run the install at the PC's own desktop, not over SSH: winget treats
   an installer it fetched for a manifest in a folder as a download from the
   internet, so while the installers are not code signed, Windows SmartScreen
   asks about each one ([Installing SolidSeas](installing.md#when-windows-smartscreen-warns-you)),
   and over SSH nobody sees that window and the install waits for good. Then copy the `manifests` folder into a fork of
   [microsoft/winget-pkgs](https://github.com/microsoft/winget-pkgs) and open
   one pull request for each package, each from a branch of its own. A
   package's first is titled `New package: SolidSeas.Viewer version X.Y.Z`,
   and every later one `New version: SolidSeas.Viewer version X.Y.Z`. The
   account that opens it agrees to Microsoft's contributor licence agreement
   once, in a comment the repository's bot asks for. Its checks download each
   installer, compare it with the SHA-256 in the manifest and install it, and
   a moderator merges the pull request; `winget install SolidSeas.Viewer`
   finds the release soon after. When the workflow is run again for the tag
   (step 8), the installers' SHA-256s change: write the manifests again from
   the new list and correct the package with a new pull request.

The manual path is the fallback, for a package the workflow cannot build: the
CAD Bridge, which needs SOLIDWORKS, or any package while the workflow's build
of it is broken. Between steps 1 and 2, build the packages on a Windows PC from
the release's commit with `scripts\build-extensions.ps1 -Venv .venv` (with
`-Only`, and for the video package `-FfmpegFolder packaging\ffmpeg\out`, made
by `packaging/ffmpeg/build.sh` as its header says, and `-FfmpegSource`), copy
`dist\extensions\SHA256SUMS.txt` to `packaging\extensions\SHA256SUMS.txt`,
commit that file alone and tag that commit instead. Attach those zips, and
FFmpeg's source and `.asc` from `packaging\ffmpeg\out` with a video package, to
the draft in step 4, and pass the folder holding them to
`check-release-assets.py` in step 3. The workflow takes each package the list
at the tag pins from the release, checked against its line, and builds only
the others. A package built this way was not built by the workflow from the
tagged source, so a code-signing service that signs only such builds will not
sign it.

When the bundled Qt or FFmpeg version changes, update `SOURCE.txt` and the
notices to match. A new FFmpeg is taken by changing `FFMPEG_VERSION` and
`FFMPEG_SHA256` in `packaging/ffmpeg/build.sh` together; the script checks the
tarball against that SHA-256 and against FFmpeg's release signature. The workflow, run by hand for a tag made before
`scripts/check-release-assets.py` existed, stops at that check.

## The viewer's self-test

```text
SolidSeasViewer.exe --self-test FOLDER --screenshot-dir DIR [--select NAME]
```

opens the folder, saves the Settings window's 3D Print page, the window with
each details tab showing and the preview zoomed in, and writes
`DIR\selftest.json`. From a checkout, `python -m solidseas_app` takes the same
options.

The self-test never reads or changes your settings: it runs with its own
`selftest-settings.ini` next to the report. Nor does it write to your cache
folder: the index it makes of `FOLDER` and the thumbnails it draws go to a
temporary folder of its own, removed when it ends, so an extension you added is
not used in the run either. Set `QT_QPA_PLATFORM=offscreen` to
run it without a screen (there is no OpenGL offscreen, so the 3D view then shows
its message). Its outputs pass the same write guards as the exports: `DIR` and a
`--report FILE` must lie outside `FOLDER`, and earlier screenshots, a report or
the settings file are replaced only with `--force`.

### The 3D view

| Option | What it does and checks |
|---|---|
| `--3d` | turns the 3D view on for the run and saves it too. Each document's 3D view is also turned 100 degrees over the top with a drag and saved, and the run fails unless free rotation went past straight above with the model still drawn, or the turntable stopped at straight above |
| `--configuration NAME` | after an assembly's `--select`, draws it in that configuration as well. It turns and zooms the view before choosing NAME, and `--configuration NAME,fitted` clicks a fitted corner view first; either way the run fails unless the camera stays, or is fitted from the same direction where the camera as it was would show none of NAME or be zoomed out to more than 50 times its size |
| `--explode PERCENT` | after an assembly's `--select` (or its `--configuration`), explodes it that far (at the level the Explode bar shows, or as `--explode PERCENT,top` or `--explode PERCENT,parts` says) and saves the view |
| `--pick NAME` | clicks the instance NAME (its component tree id, such as `o15_sub_asm-1/o07_boxB_h31-1`) where the view draws it, saves the view and the Components tab, turns the view and zooms in toward it, double-clicks it, saves the file it opens, goes Back and saves that, failing the run when it did not pick, open or come back as it should (the camera included); then it turns the camera back, so each pick starts from the same view. A part read from a sub-assembly's own file is picked with its row selected, the row the read gave it under the sub-assembly's; one past the rows the tab shows is picked with no row selected, and the report names the sub-assembly's row that stands for it |
| `--boxes` | checks, in every 3D view of an assembly and every explode, that each instance with no mesh but a stored box is drawn as that box where it belongs (a box too small to cover a pixel is counted, not failed), saves the view with the boxes picked and with them turned off, and fails the run when one is missing |
| `--open-component NAME` | after a `--select`, opens the file of that row of the document's Components tab, saves it (or the message saying why it cannot be opened), goes Back and saves that, and fails the run when Back did not return to the same row |
| `--rotation free` or `--rotation turntable` | sets how the 3D view turns for the run; free is the default |
| `--view-cube off`, `--pivot-at centre` | set those two settings for the run |

Each 3D view's record says where a fit may put the model, and the run fails when
the model is drawn under the legend.

### Appearance: transparency, hide, isolate, explode a sub-assembly

`--transparent NAME[,PERCENT]` (75 by default), `--hide NAME`, `--isolate NAME`
and `--explode-sub NAME,on|off`, after an assembly's `--select`, change how the
instance or sub-assembly NAME looks in its 3D view, or whether it explodes, in
the order given after the picks and with nothing picked. Each saves the window
and checks what is drawn by reading pixels back, failing the run when it does
not match. Edge pixels are blended by multisampling, so each check counts
shares:

- **Made transparent:** at least 90 percent of NAME's pixels must change, toward
  what is behind it where that differs (75 percent of those for a NAME of
  several instances, which is seen through several of its own layers where its
  parts overlap); at least 99 percent of the other pixels more than two pixels
  from NAME must stay exactly as they were; and a click must still pick it at 90
  percent of its pixels with nothing behind them.
- **Made 0 percent transparent:** 99 percent of all the pixels must be as they
  are with NAME opaque.
- **Hidden:** nothing of it may be picked.
- **Isolated:** nothing else may be picked.
- **Switched** (NAME must be a sub-assembly): the view is exploded (fully, if it
  was collapsed) and its parts must move as one or as their groups say, each
  drawn inside the box its offset moves it to.

After the last of them it saves the Components tab with its marks, and Reset
appearance must give back the picture from before the first, pixel for pixel.

### The view cube, the pivot and input

`--viewcube REGION` after a `--select` clicks that document's view cube (before
any `--select`, every document's) on REGION: a face (`front`), an edge
(`top-front`) or a corner (`front-top-right`), or `all` for the 26 in turn,
reaching the hidden half through what is drawn. It fails the run unless the view
ends looking from there, upright and fitted, on exactly the frame it draws when
set there at once, with nothing picked and no menu asked for, the legend's
column clear and the cube showing the region in its middle (a part whose mesh is
a box must also be drawn as large as its box from there). `home`, `set-home` and
`reset-home` (chosen from the cube's menu), the arrows `step-up`, `step-down`,
`step-left`, `step-right`, `roll-cw` and `roll-ccw`, and `drag` are checked the
same way.

`--pivot NAME` turns the model with a drag of the rotate button from where the
instance NAME is drawn (for a part, any NAME) and fails unless the point under
the pointer kept its pixel, or with `--pivot-at centre` unless it moved, which
shows the setting acts. `--pivot .` does it from empty space and fails unless
the model turned about the middle of the free area.

`--input-checks` checks, on every selected document, that a sideways scroll
turns the model as the arrow key does, that Ctrl and Shift pressed during a
SOLIDWORKS middle-drag switch it to panning and zooming, and that Page Up and
Page Down roll the view.

These run on the document's first 3D view, after the turn over the top, from
Home and back to it, with every click routed to the cube or the view as Qt
routes a real one.

### 3D Print and STEP export

`--print-dry-run` presses 3D Print twice for each selected part or assembly,
exporting as the button does but starting no program, and fails the run unless
each file is next to its model (or in the temporary folder with the reason
said), named after the document and today's date, with its full path in the
result, and the second numbered one higher than the first, `(2)` after the day's
first. It writes those files next to the models in `FOLDER`, so point it at a
copy. A model outside `FOLDER` (a component found elsewhere) gets its files in
the temporary folder instead, with that reason.

- `--print-row NAME` after an assembly's `--select` prints, twice and checked
  the same way, the file of that row of the Components or BOM tab through its
  context menu.
- `--print-view NAME` prints the part of the instance NAME through the 3D view's
  menu (`NAME,sub` the nearest sub-assembly it is in, and `--print-view .` the
  assembly itself, from empty space); with `--3d` and the view drawn, the view
  itself is right-clicked.
- `--print-format 3mf|stl|step` sends every print of the run in that format,
  chosen for the run's program as Settings > 3D Print Program chooses it. It
  fails the run when no 3D print program is found (the window would ask, so
  nothing is sent), the program does not take it, a file's extension is not its
  format's, a STEP fails the tests' own STEP checker (`tests/step_support.py`:
  its syntax, its topology, and its vertices and edges on their curves and
  surfaces), or a print asked for as STEP went as 3MF without saying why; an
  assembly must go as 3MF, for being one.
- `--export-step` exports each selected part with File > Export STEP, its save
  dialog answered with a folder the run makes in the system's temporary folder,
  checks the file with the same checker and removes the folder. A drawing must
  find the entry off, and an assembly, or a part of a 3D file the STEP export
  does not write (an STL or a STEP, say), off with its tooltip saying why. The
  packaged viewer carries the checker for this, so its STEP export is checked
  without driving its window from outside.

### The quick filter

`--quick-filter TYPES` (`sldprt,step`, repeatable, with or without `--select` but
not with `--select-all`) turns those types on in the list's
[quick filter](viewer.md#the-file-list-and-its-quick-filter) once the folder is
listed, checks that the list shows exactly their rows and that each tooltip
counts the rows of its type the list shows, saves the window in both views, and
turns them off again.

### Checking every format

```bash
python -m solidseas_app --self-test-formats --3d --screenshot-dir DIR
```

writes a synthetic file of every [3D format](formats.md) into a temporary folder
and checks that each lists, previews, shows its details, draws in 3D (its pixels
read back, an assembly picked, exploded and hidden, the view cube clicked and
Home pressed) and exports to STL and 3MF, and that 3D Print sends it as 3MF, STL
and STEP (a STEP from a Parasolid file's part, read back; 3MF with the reason for
any other), saving the window at each step and a report in `DIR`.

## Publishing this guide to the wiki

The pages in `docs/guide` are the source of the project's GitHub wiki.
`scripts/sync-wiki.sh` copies them into a checkout of the wiki and commits them
there.

Before the first sync, create the wiki's first page by hand in GitHub's web
interface: open the repository's Wiki tab (turn on Wikis under Settings >
General > Features if there is no tab), choose Create the first page and save
it as it is. GitHub makes the wiki's own repository only then, so until that
page exists there is nothing to clone or push to, and the sync stops at its
clone. The first sync replaces that page, `Home`, with the guide's own. Then:

```bash
scripts/sync-wiki.sh ../SolidSeas.wiki          # clone if needed, write, commit; no push
scripts/sync-wiki.sh ../SolidSeas.wiki --push   # the same, then push to the wiki
```

What it does:

- clones https://github.com/SolidSeasOrg/Solidseas.wiki.git into the
  folder you name when it does not exist yet, and refuses a checkout with
  uncommitted changes;
- writes each guide page under a wiki name made from its file name
  (`where-used-and-bom.md` becomes `Where-Used-and-BOM`, `3d-print.md` becomes
  `3D-Print`), with `index.md` as `Home`, and makes `_Sidebar.md` from the
  links in `index.md`;
- rewrites relative links for the wiki's flat page names: a link to another
  guide page goes to its wiki page, keeping its `#anchor`, and a link to any
  other file goes to it in the repository, as `blob/main/...` (`tree/main/...`
  for a folder); URLs, anchors on the same page and anything inside code stay as
  they are, and a link that leaves the repository stops the run;
- marks every page it writes with a comment naming its source, removes a marked
  page whose source is gone, and never touches a page made by hand on the wiki;
- commits only when something changed, as the repository's configured author,
  and pushes only with `--push` (pulling first, fast-forward only).

Running it again with an unchanged guide makes no commit. `scripts/wiki_sync.py`
does the work, with `--wiki-url`, `--repository` and `--branch` to point it
elsewhere, and `tests/test_wiki_sync.py` checks the link rewriting and that a
second run changes nothing.

Edit the pages here, not on the wiki: the next sync writes over a changed page.
