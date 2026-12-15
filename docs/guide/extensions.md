# Extensions

Extensions add what not everyone needs: driving your own SOLIDWORKS, saving
animations, Gridfinity bins, SolidCraft in the chat and more file formats. One
is built in; the others come as extension packages, zip files attached to each
release. Every extension is experimental or still in development, and may
change from one release to the next.

## The Extensions page

Tools > Extensions opens the Extensions page of the Settings window. Each
extension has a row with:

- its name and what it does;
- its status: Built in, Not added, or Added with the package's version;
- **On**, to switch it on or off. A packaged extension can be switched on once
  its package is added;
- **Details**: what it adds, what it needs, what it reaches (no network, only
  programs on this PC, or a server of yours) and the licences of what it
  carries;
- **Remove**, for an added package: it deletes that extension's folder, after
  asking;
- **Install** or **Update**, for a packaged extension, as below.

Switching an extension on or off takes effect in the viewer at once. A chat app
that uses SolidSeas (Claude Desktop, say) sees the change the next time it
starts SolidSeas.

## Installing an extension

**Install** downloads the extension's package for your version of SolidSeas
from its release on GitHub, adds it and asks whether to switch it on. A window
shows the download's progress, and Cancel stops it.

Before anything is added, SolidSeas checks the package:

- its SHA-256 must be one your copy of SolidSeas accepts. Each release lists
  the packages built with it inside the viewer, so a package from another
  release, or a changed one, is refused;
- when the release's list of files, `SHA256SUMS.txt`, is signed, the signature
  must be good and the list must give the package the same SHA-256.
  [UPDATES.md](../UPDATES.md) says how the release signature works;
- the files inside the package are checked as Add from file checks them.

When Install is greyed out, its tooltip says why: your administrator turned
downloads or that extension off, the release has no package for it (the OCCT
backend is not offered yet), or another package is being downloaded.

A copy of SolidSeas run from a source checkout accepts no packages, and the page
says so instead of offering downloads.

## Adding a package from a file

On a PC without an internet connection, or to keep a copy of a package:

1. Choose **Get extensions...** on the page, or open the
   [releases page](https://github.com/SolidSeasOrg/Solidseas/releases), and
   find the release of your SolidSeas Viewer (Help > About shows its version).
2. Download the package, named `<extension>-<version>.zip`, for instance
   `video-0.2.620.zip`, and copy it to the PC.
3. Choose **Add from file...**, pick the zip, and answer whether to switch the
   extension on.

SolidSeas checks the package exactly as Install does. When the installer you
ran carried packages, they are already listed on the page, switched off.

## Updating

A package belongs to one version of SolidSeas. After you update SolidSeas
Viewer, an extension whose package came from the older version shows
**Update**: it downloads the package for your new version and replaces the old
one. An extension that was on stays on. Without an internet connection, add
the new release's package with Add from file instead.

## The extensions

### CAD Bridge

Connects SolidSeas to your own SOLIDWORKS on this PC, through its published
API, for the modeling assistant's live and Automatic modes and its tools in a
chat app, and for making SOLIDWORKS parts of STEP, Parasolid and IGES files with
File > Convert and `solidseas convert --format sldprt`
([Every 3D format](formats.md#solidworks-parts-from-other-formats); SolidSeas
makes a part of a STEP file's solid without it). It needs
Windows and SOLIDWORKS 2024 or later. Without it, the assistant still drafts code
but cannot run it in SOLIDWORKS.
[The modeling assistant](assistant.md) and [MCP.md](../MCP.md) have more.

### Video export

Adds Save Animation... to the 3D view's menu: a clip of the model turning,
exploding and collapsing, saved as an animated GIF or an MP4. You choose the
length, size, frame rate, camera path, background, and when and how far it
explodes. The package carries its own copy of FFmpeg.

### Gridfinity

Built in. Makes Gridfinity bins for your tools from photos of them, as STL files
to print, through the assistant's tools in a chat app. It needs Tracefinity on
this PC or on a server of yours. **Settings...** on its row sets the photos and
bins folders and where Tracefinity runs. [GRIDFINITY.md](../GRIDFINITY.md) is its
guide.

### SolidCraft

SolidCraft is a free parametric CAD program. With this extension on, the
assistant in a chat app can model, measure and export new parts with SolidCraft,
without SOLIDWORKS. SolidCraft works in a folder of SolidSeas' own and never
reads or writes beside your SOLIDWORKS files.

### OCCT backend

Reads IGES and BREP files and writes IGES, BREP and STEP through Open CASCADE.
It is in development and not yet offered in a release.
[IGES and BREP files](formats.md#iges-and-brep-files) says what it does.

## For administrators

Three machine policy values decide what the page offers on a managed PC
([For administrators](assistant.md#for-administrators-restricting-solidseas-on-a-pc)
has how to set them):

| Value | What it does |
|---|---|
| `DisableExtensions` | 1 switches every extension off; nothing is added |
| `AllowedExtensions` | only the extensions listed may be added or switched on |
| `DisableUpdates` | 1 turns Install and Update off, with the update check; Add from file still works |

Each switch, Install and Update the policy turns off says "Set by your
administrator".
