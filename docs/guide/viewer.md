# The viewer

SolidSeas Viewer is an early, read-only preview of the desktop app. Open a
folder and browse its parts, assemblies and drawings: thumbnails, properties,
configurations, component trees with positions, bills of materials, drawing
sheets, where each referenced file is now, and the paths and user names each
file would reveal. STEP, Parasolid, STL, 3MF, OBJ, PLY, OFF, glTF, AMF, ACIS
and Alibre Design files in the folder are listed and shown too (see
[Every 3D format](formats.md)).

To get it, see [Installing SolidSeas](installing.md). From a checkout, run
`python -m solidseas_app [FOLDER]`.

## What the viewer writes

The viewer never changes a file. It writes only:

- the conversions you ask for (STEP, IGES, BREP, Parasolid, STL, 3MF, and a
  SOLIDWORKS part), by default next to the model as a new
  file with `_SSC` added to its name, never replacing a file there, or in a
  folder you choose (see [Converting a file](#converting-a-file));
- a preview image or a BOM you export, into a folder you pick outside the one
  you opened;
- the files 3D Print sends to your slicer, each a new file next to the model it
  was made from, or in the system's temporary folder (see [3D Print](3d-print.md));
- drawings you make, next to the part or in a folder you choose (see
  [Drawings](drawings.md));
- a BOM you edit, saved as a `.ssbom` file, and its CSV, Excel or PDF export,
  where you choose (see [Bills of materials](where-used-and-bom.md#bills-of-materials));
- an animation you save from the 3D view with the video export extension, where
  you choose;
- the snapshots you take on the History tab, in your own data folder, never
  beside the file (see [A file's history](#a-files-history));
- in a library, what you ask for on the PDM menu: the library's own
  `.solidseas` folder (with its automatic snapshots, when you turn them on),
  the file a restore puts back, and the copies you make from the Library of
  Common Parts window and Check Project's Make Copies, each a new file or a
  library copy kept as a version first (see [The PDM menu](#the-pdm-menu)).

The one way a file of yours can change is a setting you turn on yourself: with
Open 3MF and STL Files As They Are, your slicer opens your own 3MF or STL file,
and saving there replaces it. Open, which hands a file to its own program, is
the other: that program may save over it (see
[Opening a file in its own program](#opening-a-file-in-its-own-program)).

## Experimental features

Some features are on but not finished, and say so with a small Experimental or
In development tag beside their menu entries, with a note on their Settings
page. Their results may be incomplete or wrong, and they may change between
versions. Please report problems at
https://github.com/SolidSeasOrg/Solidseas/issues.

- **Experimental:** drawings (New Drawing, Open Drawing, Make Drawing and
  Drawing Settings, switched on by default; turn them off under Settings >
  Drawings, and check every drawing before you use it; until a drawing is
  released its PDF and DXF carry the PRELIMINARY stamp), the modeling
  assistant, and the Gridfinity, video export, SolidCraft and CAD Bridge
  extensions.
- **In development:** the OCCT backend extension, which reads IGES and BREP
  files ([Every 3D format](formats.md#iges-and-brep-files)).
- **On the command line,** `solidseas drawing`, `history`, `snapshot`,
  `diff`, `sldprt`, `convert`, `mcp`, `openapi` and `export` (with its
  `--check`), and the REST
  service's `/v1/bom`, `/v1/mesh`, the catalog routes (`--catalog`, among them
  `/v1/duplicates`, `/v1/missing` and `/v1/changes`), the other formats
  (`--formats`) and the reference viewer (`serve --viewer`) are provisional and
  may change too.

## The window

The left pane has two views, chosen with the **Projects** and **Folders**
buttons above it or with View > Projects and View > Folders. The window
remembers which one you used last.

- **Folders**: the folder tree chooses which folder, and its subfolders, to show.
- **Projects**: in a PDM library, the library's projects, most recently worked on
  first (see [Projects](#projects) below).

The middle pane lists the folder's documents, as details or as icons (View >
Details or Icons), with a filter box above that narrows them by name, and, once
the folder is indexed, by part number, description or property value (see
[Where Used](where-used-and-bom.md#where-used)). The details panel on the right
shows the selected document on a set of tabs:

| Tab | Shows |
|---|---|
| Overview | the document's preview image, when it has one, and its summary; for another format, its schema, units, writer, counts and size |
| Preview | the stored thumbnail, which pans and zooms, and the 3D view when it is on |
| Properties | the custom properties, each with its value, type and expression; Computed marks a value SOLIDWORKS worked out at the last save from a link to a model value or another property, or from an equation, which can be out of date |
| Components | an assembly's instances with their positions, and its Files table; a drawing's views and models |
| BOM | an assembly's bill of materials (see [Bills of materials](where-used-and-bom.md#bills-of-materials)) |
| References | where each referenced file was found |
| Paths | the paths and user names the file would reveal if sent |
| Where Used | the assemblies and drawings that use the document |
| History | the file's versions, each one's preview and what changed in it (see [A file's history](#a-files-history)) |
| Raw JSON | the document as the library's JSON |

To open a folder, use File > Open Folder... (Ctrl+O), or File > Recent Folders
for one you opened before. A folder opened before shows its last list at once
(see [Folders and their indexes](settings.md#folders-and-their-indexes)). File >
Open File... opens one file of any format SolidSeas reads.

The list fills in two passes. Every file's name, size and date shows as soon as
the folder has been read, with each document's Status saying Reading; its
details and thumbnail then fill in as it is read, several documents at a time,
in worker processes of the viewer's below normal priority. The viewer starts
those processes just after its window opens, so the first folder you open does
not wait for them. You can select, sort and filter while the list fills in.
When you cancel a listing, the documents it had not read yet say "Not read,
listing stopped" and are read when you select one.

The details of the document you select are read in the same processes: the
panel says Reading on each tab until they come. File > Export Parasolid and
Export Preview Image write their files from there too. The viewer never reads a
SOLIDWORKS document in its own process to list, show or export it. If
the worker processes cannot start (a security product that blocks them, say),
each document's Status says "Not read: workers did not start" and the status bar
says why, once. The viewer tries to start them again 30 seconds later: press F5
then, or select a document, to read it. A listing in which they did not start is
not kept as the folder's index. An export then writes nothing and says why.

## The file list and its quick filter

Under the filter box sits a row of small toggle buttons, one for each type of
document the opened folder holds, as the Open Recent dialog in SOLIDWORKS has
for parts, assemblies and drawings. It is the list's one filter by type: turn on
several buttons for a family of formats, the meshes say.

The buttons come in this order:

1. SOLIDWORKS parts, assemblies and drawings.
2. The formats SolidSeas reads: STEP, STL, 3MF, Parasolid text (X_T) and binary
   (X_B), ACIS binary (SAB), OBJ, PLY, OFF, glTF and GLB, AMF, and Alibre Design
   parts and assemblies. ACIS text (SAT) has a grey button beside SAB's:
   SolidSeas does not read those files yet, and lists them as not read.
3. Grey, as the list shows their files, the formats it lists but cannot read
   yet: IGES (`.igs` and `.iges` share a button) and BREP, listed while the OCCT
   backend extension is off and read once it is on (their buttons then take the
   colour of the formats it reads), and, with View > Show > Files SolidSeas
   Cannot Read on, Alibre Design drawings and packages, Inventor, Solid Edge,
   Fusion and eDrawings files by their kind, 3D XML and VRML.
4. Any other type, in alphabetical order, on a grey badge that shows its
   extension (on two lines when it has five or six letters, and its first six
   when it has more; the tooltip names it in full).

Each button is named after its format (Parasolid text, Alibre Design part,
Inventor assembly), in the words the [format list](formats.md) uses. A file
counts as what the folder listing found it to be: a STEP file saved with a
`.SLDPRT` name is under STEP, and the list's Type column calls it STEP too.
[Every 3D format](formats.md) says which files are listed.

How the buttons behave:

- With no button on, every type shows. Turn one on to show only that type; turn
  on several to show all of them. All turns every button off.
- The buttons narrow whatever the folder tree, the name filter and the index's
  search show, and those narrow the buttons' result in turn.
- A button's tooltip names its type and says how many files of it the list
  would show with the other filters as they are, and how many of those could
  not be read (a file that could not be read counts under the type its name
  says; so does one whose geometry turned out unreadable), or that SolidSeas
  cannot read the format yet, or, for IGES and BREP, that the OCCT backend
  extension opens them (Tools > Extensions).
- Tab reaches each button and Space turns it on or off; each has an accessible
  name for screen readers.
- When the pane is too narrow for the row, it wraps onto another line rather
  than widen the pane.
- Opening another folder keeps the types that are on where that folder has them
  and turns the others off; their buttons go. When none of them is there, the
  quick filter is off and the whole folder shows.
- While the folder is being listed (File > Reload included), the row keeps its
  buttons, so it does not jump and a button keeps the keyboard focus, and the
  buttons that are on keep filtering, so you can see why the list is filtered.
  A listing you cancel, or one that fails or stops early, does not show which
  types the folder lacks, so the types that are on stay on.
- A type that is on always has its button. Hiding the lock files (View > Show
  SOLIDWORKS Lock Files), or the files SolidSeas cannot read (View > Show >
  Files SolidSeas Cannot Read, which leaves IGES and BREP files listed), turns
  off a type that only they had, as opening
  a folder without it does; a type whose files are all hidden has no button.
- Opening a file, or a component's file from an assembly, turns its type on
  when the quick filter would hide it, and Back puts the buttons back as they
  were.
- With Settings > Remember Last Folder and Layout on, the types that are on are
  remembered with the layout.

## The preview

When a document has a preview image, the Overview tab shows it above the summary. Click it, or
select it and press Enter or Space, to see it on the Preview tab.

The Preview tab's image pans and zooms:

- roll the wheel to zoom toward the pointer;
- drag with the left or right button to pan;
- double-click or press Fit to fit;
- press 1:1 for one image pixel per screen pixel.

The bar shows the zoom. With Settings > Interactive 3D View on, the tab also
draws parts and assemblies in 3D; [Settings and the 3D view](settings.md#the-3d-view)
covers it.

## Opening a component's file

Double-click a part's instance on an assembly's Components tab (or a row of its
Files table, a drawing's view or model, or a file on the References tab) to go
to that file. A sub-assembly's row opens and closes on a double-click, as in
Explorer, so select it and press Enter to go to its file. Enter works on any of
these rows.

Right-click for:

- **Open** and **Show in File Explorer**, which open the file in its own
  program and show it in its folder (see the next section);
- **Go to file** and **Show in folder list**, which show it here. Show in
  folder list selects the file in the list and keeps the tab you are on.

The viewer goes where reference resolution found the file, searching the folder
you opened and its subfolders, and the stored path when it is on a drive of this
computer (unless Settings > General > Look for referenced files only in the
opened folder is on: see
[Where referenced files are looked for](settings.md#where-referenced-files-are-looked-for)):

- A file in the list is selected there. A part opens on its Preview tab, an
  assembly on its Components tab, in the configuration the instance uses. A
  part shows the configuration it was saved in: the status line says which one
  the instance uses, and when that is another one a note says so and the
  Overview and Properties tabs mark it. When the folder tree or the name filter
  hides the file, they widen just enough to show it.
- A file found outside the folder you opened is shown on its own in the details
  panel, with a note saying so; the list then has no selection.
- A virtual component opens as the document stored inside its assembly, with a
  note. With the 3D view on it opens in 3D, drawn from the mesh SOLIDWORKS
  keeps of it in the assembly. One stored inside a sub-assembly's own file
  offers to open that sub-assembly instead.
- When several files fit equally well, the viewer lists them and asks which one
  to open.
- A file that was not found is not opened: a message gives its stored path and
  why, for example that the path is on a network share, which SolidSeas never
  contacts.

**Back** (Alt+Left, the toolbar's Back button, the mouse's thumb Back button or
a keyboard's Back key) returns to the document you came from, with its tab,
configuration, selected row and list filters as they were, and its 3D view
exploded, turned and zoomed as you left it. Everything opened this way is
read-only, like the rest of the viewer.

## Opening a file in its own program

**Open**, on the toolbar, in the File menu and first on the right-click menu of
a file in the list, opens the file in the program Windows opens it with, as a
double-click in File Explorer does: SOLIDWORKS for a part, an assembly or a
drawing (a SOLIDWORKS already running is handed the document), the default
program for any other format. **Show in File Explorer**, beside it, opens the
folder that holds the file with the file selected (Show in Finder on a Mac).

Both are also on the right-click menu of every row that stands for a file: an
instance or a file on the Components tab, a drawing's views and models, a BOM
row, a reference, a Where Used row in the folder you opened, a file in the 3D
view's legend and a component in the 3D view. A row's file is the one reference
resolution found, as Go to file finds it; Go to file and Show in folder list,
under them, show the file here in the viewer instead.

SolidSeas writes nothing and starts no program for either: Windows does, as you
asked. The program that opens the file can change it, though. A document you
open in SOLIDWORKS and save there is saved over, as it would be from File
Explorer, and a cloud file not yet on this computer is downloaded by its service
as the program opens it.

Open is offered only for a file that is there, of a 3D format SolidSeas lists,
and never for a link or a SOLIDWORKS lock file. A component stored inside its
assembly, or one that was not found, has it greyed with the reason.

## The right-click menu

The installer adds a **SolidSeas** submenu to File Explorer's right-click menu
of the 3D files the viewer reads. On Windows 11 it is under **Show more
options**. Open opens the viewer, or uses the one already open. The other
entries run the viewer's own command on the file without opening the viewer
window: each shows only the dialog it needs, a progress window when it takes
more than a second, and a short confirmation when it is done.

| Entry | Does | For |
|---|---|---|
| Open | lists the file's folder and selects the file | every format the viewer reads |
| 3D Print | sends the file to your slicer, as the 3D Print button does | parts and assemblies, not drawings |
| Export STEP... | File > Export STEP: its save dialog, then the export | SOLIDWORKS parts and assemblies, Parasolid files and mesh files |
| Export STL... | File > Export for 3D Printing, with STL chosen: its folder dialog, then the export | parts and assemblies, not drawings |
| Make Drawing | makes an Express drawing and opens it in the drawing editor | parts and assemblies SolidSeas makes drawings of (see [Drawings](drawings.md)) |
| Copy BOM | copies the BOM to the clipboard, as Edit > Copy BOM does, and says how many rows it copied | SOLIDWORKS assemblies |

Each entry uses the viewer's settings: the slicer and where the 3D print file
goes (next to the model, or the temporary folder with a note saying why),
Drawing Settings, and whether drawings are switched on. The export dialogs
start in the model's own folder, as they do in the viewer. The first Make Drawing asks for the Drawing Settings a drawing needs, as it
does in the viewer. The drawing editor opens as a window of its own and stays
open until you close it. Copy BOM copies the indented BOM of the active
configuration, which is what the BOM tab shows first; the BOM stays on the
clipboard after the confirmation closes.

Each small window has the viewer's icon and a title naming the job and the
file, such as "Exporting STEP - bracket.sldprt", so it is easy to find on the
taskbar. Cancel in a progress window stops the job.

Choosing Open for several files at once (up to 15, File Explorer's limit)
gives one window: the viewer takes the files one after another, and waits
while a dialog is open. Any other entry for several files runs once for each
file, side by side: two 3D prints or drawings of parts with the same name each
get a name of their own. When an entry cannot run on a file (the file has
gone, or the entry is not for that type), it says why.

The menu does not change which program opens a file on a double-click:
SOLIDWORKS documents still open in SOLIDWORKS. To leave the menu out, untick
"Add SolidSeas to the right-click menu" when installing. SolidSeas Viewer Lite
has its own submenu, **SolidSeas Lite**, so a PC with both editions shows both.
Lite's submenu shows when one file is selected, and Open opens a window of its
own.

**Edit > Copy BOM**, in the viewer itself, copies the BOM the BOM tab shows (its
configuration and type) as a table with a tab between columns, which Excel and
other spreadsheets paste into cells. A cell that a spreadsheet would read as a
formula, starting with `=`, `+`, `-` or `@`, starts with an apostrophe.

## Converting a file

Right-click a part or an assembly in the list and choose **Convert To** for the
formats it can be written as. The file's own format is not listed.

| Entry | Writes | Through |
|---|---|---|
| STEP... | the exact faces and edges, or a mesh file's triangles as solids of planar faces | File > Export STEP (see [Exporting STEP](3d-print.md#exporting-step-for-other-cad-systems)) |
| IGES..., BREP... | the model as IGES or BREP | File > Convert, with the OCCT backend extension |
| Parasolid... | a SOLIDWORKS part's own bodies, as `.x_b` (and `.x_t` if you tick it) | File > Export Parasolid |
| Parasolid... | a STEP, ACIS or Alibre Design part's bodies, or a mesh file's triangles as solids of planar faces, as `.x_t` (or `.x_b` if you name it so) | File > Convert, written by SolidSeas; IGES and BREP files need the OCCT backend extension |
| SOLIDWORKS Part... | a STEP file's solid as a new part, its one feature the imported body | File > Convert, written by SolidSeas (by SOLIDWORKS on Windows with SOLIDWORKS and the CAD Bridge) |
| SOLIDWORKS Part... | a new part of a Parasolid, IGES, ACIS, Alibre Design or mesh file | File > Convert, on Windows with SOLIDWORKS and the CAD Bridge; otherwise it says to convert the file to STEP first |
| STL..., 3MF... | the mesh 3D Print makes | File > Export for 3D Printing |

An entry that needs something this computer does not have is greyed out and
says what, for example "IGES (needs the OCCT extension)"; its tooltip says how
to add it. Drawings have no Convert To.

Each entry's dialog starts in the model's own folder, with the file named after
the model and `_SSC` added, so you can tell a SolidSeas conversion from your own
files: `bracket.SLDPRT` becomes `bracket_SSC.step`, or `bracket_SSC (2).step`
when that name is taken. Change the folder or the name as you like. In the
folder you opened and the model's own folder, SolidSeas only adds files: it never
replaces one there, and it does not write in a folder that is a link or a
junction, a cloud placeholder, or a network share outside the folder you opened.
Anywhere else a file of the same name is replaced only when you say so. File >
Export STEP, File > Convert, File > Export Parasolid and File > Export for 3D
Printing work the same way for the document shown.

## A file's history

The History tab (View > History, Ctrl+Shift+H) lists the versions of the
selected file, newest first, with the preview image each one stores, when each
was made, where it comes from, its note and its size. In a library (see
[The PDM menu](#the-pdm-menu)) the versions are the library's, each with the
note of its check-in and the revision and state it was given (an automatic
snapshot is listed as Automatic snapshot, with what took it), and the Git
commits that changed the file are listed with them when the library is also a
Git repository. Elsewhere, in a Git repository the
versions are the commits that changed the file, with their messages, and
anywhere else they are the snapshots you take. When the file on disk differs
from its newest version, it is listed on top as the working copy. A line under
the buttons says when the history could not be read in full, such as a Git
history that was cut short.

Click a version to see its preview image larger and what changed from the
version before it: its custom and configuration properties, its configurations,
document fields such as the material and the units, and for a part or a model
file its geometry, with the volume, area and size that changed. Compare with
Working Copy shows instead what changed from that version to the file as it is
now.

**Take Snapshot** keeps a copy of the file as it is now in your SolidSeas data
folder (`%LOCALAPPDATA%\SolidSeas\history` on Windows), never beside the file,
and adds it to the list. A file that has not changed since its newest snapshot
stores nothing new. For a file in a Git repository the button is off: commit
the file to add a version. For a file in a library it is off too: check the file
in from the PDM menu instead. Snapshots taken on the command line with
`--project` live in that project's own folder; they are listed too, as Project
snapshot.

The tab reads the versions only while it is shown, in the background, and
nothing it does changes the file or the repository. Previews are read for the
versions in view, so a file with hundreds of versions lists at once and fills
in the pictures as you scroll. Each earlier version is opened in a separate
SolidSeas process with a memory limit, as the files of a folder you list are,
so a damaged or oversized version costs that process, never the viewer. The
same history is on the command line as `solidseas history`, `snapshot` and
`diff` (see [A file's versions](command-line.md#a-files-versions)).

## The PDM menu

When the folder you open lies in a library (a folder made one with
`solidseas pdm init`, or with the menu below; see
[A library's history](pdm.md)), the PDM menu keeps its history:

| Entry | What it does |
|---|---|
| Check In... | Keeps a version of each changed file, with your note. Choose the selected file or the folder chosen in the folder tree; the window lists what changed there (new, changed or gone) before you check in. A revision such as B and a state such as released are optional. |
| Changes | Lists the files in the chosen folder that are new, changed since their newest version, or gone. Check In there opens the check-in for the same folder. |
| Check Project | Checks that the project holding the chosen folder holds every file its assemblies, parts and drawings reference. The findings are grouped (not found where SOLIDWORKS looks, another document of that name, found only outside the project, found only by a search SOLIDWORKS may not make, Toolbox hardware, stored inside its assembly, found in the project), and the summary says how many Toolbox parts were found nowhere, each with the document, the path stored in it and where the file was found. Make Copies lists the copies that would make the project self-contained (see below). |
| Library of Common Parts... | Opens the library's common parts in a window of their own (see below). |
| Restore Version... | Puts back the library version chosen on the History tab. The file as it is now is kept as a version in the library first, so nothing is lost. You can also restore it as a new file beside it, which never replaces another file and shows in the file list at once. |
| Deleted Files... | Lists the files deleted from the chosen folder that the library keeps versions of, with the time of each one's newest version and whether a check-in has recorded it as deleted. Choose one and Restore to put its newest version back, after the same confirmation Restore Version shows; its folder is made again if it was deleted too, and the file shows in the file list at once. A folder's right-click menu has the same entry for that folder. |
| Automatic Snapshots... | Whether the library keeps a copy of each changed file on its own, at each catalog scan, when a save is noticed, or both, and the rule that removes old ones: how many of each file to keep, for how many days, and a size limit. Off until you turn it on, since the copies use disk space. Prune Now lists what the rule removes and the space it frees, and asks before removing it. See [Automatic snapshots](pdm.md#automatic-snapshots). |

When the library takes automatic snapshots at a save, the viewer looks at the file
you are viewing every two seconds. Once a save has finished, it keeps a copy, says so
in the status bar and adds it to the History tab, listed as Automatic snapshot.

### Projects

The Projects view lists every project of the library the opened folder is in,
most recently worked on first. Each project shows its name, and under it its
section (such as Projects or Customers), when it was last worked on and, when
there are any, how many of its files have changes not checked in. "Last worked
on" is the newest change to one of the project's CAD files. A check-in does not
count, so checking in the whole library does not make every project look recent.
The project you have open is highlighted, and the pane widens to fit nearly all
the names when you switch to it. The few longest names end in "..." and show in
full when you point at them.

Projects in archive sections are left out unless you tick **Show archived**; a
search always looks in them too, and shows them greyed.

Type in the search box to narrow the list as you type. Words can come in any
order and match the project's name, its customer or its section, and letters can
be left out: "acme brkt" finds the Acme bracket job. Enter opens the best match,
and Down moves into the list. Click a project to open its folder, and its files
fill the list. The button beside the search box looks at the projects' files
again. The view only reads.

Outside a library the menu has one entry, **Make This Folder a Library...**,
shown once SolidSeas has looked for a library around the opened folder. It
asks first, then adds a `.solidseas` folder to the opened folder, where the
versions and check-ins are kept. Nothing else in the folder changes.

The same entries are on the right-click menu of a file in the list and of a
folder in the folder tree, where they apply. A CAD file that is not a library
item yet also has **Add to the Library...** there. The right-click menu opens at
once, even on a slow network share: it uses what SolidSeas has already found out
in the background, and an entry that still waits for an answer, such as Check
Project for a folder whose project is being looked up, is greyed out and says
so. Every check-in, check, restore and copy runs in the background.

### Making a project self-contained

In the Check Project window, **Make Copies...** lists each file found outside
the project with the folder it would be copied to and why: the documents that
use it, where it was found, and its library item number when it comes from the
library. Each copy goes beside the documents that use the file, the only folder
where SOLIDWORKS looks for it by its name alone; a file found only by its name in a
folder above a document (to confirm) is copied beside it the same way. A copy that
cannot be made, because
the folder already has a different file of that name, is listed with the reason,
and files already in place are listed too. Make Copies asks before it copies
anything: each copy is a new file, nothing already in the project is replaced,
and the assemblies themselves are not changed. The window then shows the project
checked again. A file copied from the library is remembered as a copy of that
item, so the Library window can tell you when it falls behind.

### The Library of Common Parts window

**PDM > Library of Common Parts...** lists the library's items: the item
number, the description, the file in the Library folder, how many versions it
has, how many projects use it and whether any copy is behind. The search box
narrows the list by number, description or file name, and an item's earlier
numbers find it too.

| Button | What it does |
|---|---|
| Use in Project... | Copies the chosen item into a project you pick, into its top folder or a folder you name inside it, and says where the copy went. A file of that name already there is never replaced. In SOLIDWORKS, insert the part from the project's copy. |
| Show Copies | Lists the projects that have a copy of the item, and for each copy whether it is unchanged, edited in its project, gone or behind the library's version. |
| Update Copies... | Brings the copies that are behind up to date with the library's version, keeping each as a version first. When a copy was edited in its project, it asks before replacing it; choose No to update only the copies that were not edited. |
| Edit... | Changes the chosen item's number or description. Its old number still finds it, so the copies made under that number stay linked to it, and no other item can take that number. |
| Add to Library... | Makes the file selected in the list a library item, with an optional item number and a description. The file is copied into the Library folder, and the file itself is not changed. |

The **Candidates** tab lists the parts and assemblies whose identical content
sits in two or more projects, the most widely shared first, with the projects
they are in. Add to Library makes the chosen one an item, from its first copy.
Select several (Ctrl or Shift and click) to add them all at once: after one
question, each becomes an item with the next item number.

## Opening a file in F3D

[F3D](https://f3d.app) is a fast, free and open source 3D viewer. When it is
installed on this computer, **Open in F3D** appears in the File menu, under Show
in File Explorer, and on the right-click menu of a file in the list. SolidSeas
finds F3D where its installer puts it (the `F3D` folder in Program Files, or
your own Programs folder), through Windows' App Paths, or in a folder on your
`PATH`. SolidSeas does not include F3D: install it yourself to use this.

It is offered for the formats F3D reads that SolidSeas lists: STEP, IGES, BREP,
STL, 3MF, AMF, OBJ, PLY, OFF, glTF and GLB, and VRML. F3D cannot read SOLIDWORKS
documents, so a part, an assembly or a drawing is never sent to it. To look at
one in F3D, write it as STEP (File > Export STEP) or 3MF (File > Export for 3D
Printing) and open that file instead.

The file is handed to F3D as the one thing on its command line, and F3D only
shows it: nothing is written to the file or its folder. As with Open, it is
offered only for a file that is there, never for a link or a SOLIDWORKS lock
file.

## Check for Updates

Help > Check for Updates... asks GitHub whether a newer version of SolidSeas
Viewer is out. It says what it found: the new version, that yours is the
newest, or why it could not tell (no connection, say).

The viewer also checks by itself once a day at most, shortly after it opens.
That check never holds up the window and says nothing when GitHub cannot be
reached. To turn it off, clear **Check for updates once a day** under Starting
up on the General page of the Settings window. Check for Updates in the Help
menu still works.

When a newer version is out, the status bar shows **Update available** with its
version. Click it to see what changed:

- **Install**, for a copy the installer put on your PC, downloads the new
  installer, checks it against the release's signed list of files, and asks
  you to confirm. It then closes SolidSeas Viewer and its other windows,
  installs the new version for you alone or for every user, as before, and
  starts the viewer again. Your settings are kept. A drawing or BOM with unsaved
  changes asks first, and keeping it open stops the update. Cancel stops the
  download at any time. If anything fails, SolidSeas stays as it was and says
  why.
- **Release Page** opens the release on GitHub in your browser. The single-file
  `SolidSeasViewer.exe` is not updated in place: download the new one, or the
  installer, from there.

Extension packages belong to one version of SolidSeas: after an update, the
Extensions page offers [Update](extensions.md#updating) for each package from
the older version.

Nothing about you, your PC or your files is sent: only a request for the
latest release, naming the viewer's version.
[UPDATES.md](../UPDATES.md) has what is checked, how to check a release
yourself with the release key, and how an administrator turns updates off
(`DisableUpdates`).

## More about the viewer

- [Every 3D format](formats.md): the formats the list shows and how.
- [Where Used and bills of materials](where-used-and-bom.md).
- [3D Print](3d-print.md) and [Drawings](drawings.md).
- [Settings and the 3D view](settings.md): settings, mouse and keyboard
  controls, the view cube and rotation.
- [Extensions](extensions.md): installing and updating extension packages.
