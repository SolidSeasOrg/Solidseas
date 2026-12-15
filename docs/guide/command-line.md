# The command line and the REST service

The `solidseas` command reads SOLIDWORKS and other 3D files without SOLIDWORKS,
so any system that can run a program can use it, and `solidseas serve` offers
the same over HTTP to another service. [API.md](../API.md) is the reference for
both, and for [the Python library](python-library.md), with recipes in Python,
curl and TypeScript.

To install it, see [Installing SolidSeas](installing.md#the-library-and-command-line-from-source).
The library, the command line and the REST service are stable since 0.2.0: their
public names, JSON, exit codes and routes change only under the stability policy
in [API.md](../API.md) section 9, apart from what it marks provisional.

## Commands

Every command prints JSON with `--json` and has documented exit codes:

```bash
solidseas list D:\Jobs\Example --include properties --json
solidseas components D:\Jobs\Example\frame.SLDASM --json
solidseas bom D:\Jobs\Example\frame.SLDASM --type indented --format csv -o D:\Exports\frame.csv
solidseas paths D:\Jobs\Example\frame.SLDASM      # what the file would reveal if sent
solidseas export D:\Jobs\Example\frame.SLDASM --format 3mf -o D:\Prints\frame.3mf   # for a slicer
solidseas export D:\Jobs\Example\bracket.SLDPRT --format step -o D:\Out\bracket.step  # exact B-rep
solidseas export D:\Jobs\Example\bracket.stl --format step -o D:\Out\bracket.step  # a solid of planar faces
solidseas index D:\Jobs\Example                  # a catalog of the folder, in your cache folder
solidseas where-used D:\Jobs\Example\parts\bracket.SLDPRT   # which assemblies and drawings use it
solidseas search "pn:BR-100" "prop:Vendor=ACME" "desc:steel bracket"   # an argument with spaces is one value
```

`solidseas export` writes the same 3MF, STL and STEP files the viewer's
[3D Print](3d-print.md) does (API.md sections 3.17, 3.19 and 7.1).
`--include-hidden` writes the bodies SOLIDWORKS hides into a STEP, and `--sheets`
writes surface bodies beside solids (see
[Exporting STEP](3d-print.md#exporting-step-for-other-cad-systems)).
A mesh file (STL, 3MF, OBJ, PLY, OFF, glTF or GLB, AMF) is written to STEP as
solids of planar faces, one for each closed shell of its triangles (see
[Mesh files to STEP](3d-print.md#mesh-files-to-step)).
`solidseas drawing new` makes a drawing ([Drawings](drawings.md#from-the-command-line)).

`solidseas --help` lists every command, and `solidseas COMMAND --help` gives its
options. [API.md](../API.md) section 7 is the full list, with what each prints:

| To | Commands |
|---|---|
| read one document | `info`, `props`, `configurations`, `components`, `references`, `bom`, `paths`, `streams`, `dump`, `preview` |
| write files from it | `parasolid`, `export`, `convert`, `sldprt`, `drawing` |
| work on a folder | `list`, `batch` |
| keep a catalog of folders | `index`, `where-used`, `search`, `duplicates`, `missing`, `changes`, `catalog`, `catalogs`, `clear-index` |
| follow a file's versions | `history`, `snapshot`, `diff` |
| serve other programs | `serve`, `mcp`, `openapi` |
| check SolidSeas itself | `version`, `schema` |

With SolidSeas Viewer installed and no Python, `SolidSeasViewer.exe --cli`
followed by a command runs that command, such as
`SolidSeasViewer.exe --cli mcp --root jobs=D:\Jobs`. It is meant for a program
that starts it and reads its output, such as an AI app ([AI apps](#ai-apps-mcp)),
since the viewer's program has no console window of its own. To type commands
yourself, install the `solidseas` command from Python.

### Parasolid files

`solidseas parasolid` writes Parasolid files for another CAD system, with no
SOLIDWORKS needed:

```bash
solidseas parasolid D:\Jobs\Example\bracket.SLDPRT -o D:\Out --text   # each body, per configuration
solidseas parasolid D:\Jobs\Example\frame.SLDASM -o D:\Out --text     # the whole assembly in one file
```

For a part you get one `.x_b` file (and with `--text` an `.x_t` file) for each
body of each configuration the part stores. For an assembly you get one file,
`frame_Default.x_b`, that holds every part of the active configuration (or the
one `--configuration` names) where the assembly places it: each part once,
placed by as many instances as use it, sub-assemblies kept as assemblies of
their own, and every instance named as in the FeatureManager tree, such as
`bracket-2`. Suppressed and hidden components are left out, and so are bodies
SOLIDWORKS hides unless you add `--include-hidden`. A component excluded from
the bill of materials is still written.

The component files are looked for in the assembly's own folder. If one is
missing or cannot be read, or a part does not store the bodies of the
configuration the assembly uses, nothing is written and the message says which
components are the problem. `--allow-partial` writes the rest and lists what was
left out, and `--other-configurations` writes such a part with the bodies it
does store, with a warning that they may not be the configuration the assembly
uses. The files have not yet been opened in a Parasolid kernel such as
SOLIDWORKS itself, so check an important one there before you send it.

`solidseas batch` writes the same files for a whole folder, each assembly as
one file next to its preview, named after the assembly with its extension, such
as `frame.SLDASM_Default.x_b`:

```bash
solidseas batch D:\Jobs\Example -o D:\Exports --text --allow-partial
```

`--configuration`, `--allow-partial`, `--other-configurations` and
`--include-hidden` work as they do for one assembly and apply to every assembly
in the folder; parts are written as before. An assembly that cannot be written,
or that does not have the configuration you named, gets an error row in
`report.csv` that says which components or which configuration, and the rest of
the folder is still done. With `--allow-partial` the `parasolid_left_out` column
says how many components each assembly left out, and `report.jsonl` names them.
Either way the run ends with exit code 4, so a script can tell. A file that is
already in the output folder is never replaced unless you add `--force`.

### SOLIDWORKS parts from a design

`solidseas sldprt` writes a SOLIDWORKS part (`.SLDPRT`) from a SolidCraft design
or a SolidSeas IR file, with no SOLIDWORKS needed (provisional):

```bash
solidseas sldprt D:\Designs\plate.solidcraft -o D:\Parts                  # D:\Parts\plate.SLDPRT
solidseas sldprt D:\Designs\plate.solidcraft -o D:\Parts --allow-partial  # leave out what it cannot write
solidseas sldprt D:\Designs\plate.solidcraft -o D:\Parts --property PartNo=SS-1001 --property "Description=Mounting plate"
```

Today a part can hold corner rectangles on the Front Plane, each extruded blind
away from it: the first makes the part's body and each later one a body of its
own. The features get the names SOLIDWORKS gives them, such as `Sketch1` and
`Boss-Extrude1`, and the command lists each one with its name in your design.
The extrusion depth stays editable in SOLIDWORKS; the sketch's dimensions are
not carried over, so the rectangle is kept as geometry.

A part with a single box can also have one round hole: a circle on the Front
Plane that lies inside the rectangle, cut through all in both directions. It
appears as `Sketch2` and `Cut-Extrude1`, and parts like it open in SOLIDWORKS
2024 as one body with the hole in place.

Such a part can also have rounded edges: one fillet of constant radius on all
four edges along the box's depth, right after the box, and one on the hole's
edge on the far face, as the last feature. They appear as `Fillet1` and
`Fillet2`. Parts with a fillet have not been opened in SOLIDWORKS yet, and the
command says so when it writes one. Other fillets are refused with a reason.

The part also gets the design's file properties, which SOLIDWORKS shows under
File > Properties on the Custom tab: text, numbers, dates and yes or no values.
Each `--property NAME=VALUE` adds a text property, or replaces the design's
property of that name, so you can stamp a part number on the part as you write
it.

If the design needs anything else, such as a fillet on other edges, a second
hole or a sketch on another plane, nothing is written and the message lists every item. With
`--allow-partial` the part is written without them, the command lists what was
left out, and it ends with exit code 4 so a script can tell. A file that is
already there is never replaced, and the part is not written next to the design
unless you add `--allow-source-dir`. SolidSeas reads each part back before it
writes it. Parts like these open in SOLIDWORKS 2024 with their feature tree and
rebuild when you change a depth; other versions have not been tried, so open an
important one there before you rely on it.

#### From CadQuery

A CadQuery model becomes a part the same way, through a recording of how it was
built. In the Python session where you run CadQuery (with `pip install solidseas[cad]`):

```python
import cadquery as cq
from solidseas.nativewrite import cqrecorder

with cqrecorder.Recorder() as rec:
    plate = (cq.Workplane("XY").rect(40, 30, centered=False).extrude(10)
             .faces(">Z").workplane(centerOption="CenterOfMass").hole(8))
rec.save("plate.json", plate, name="plate", properties={"PartNo": "SS-1001"})
```

Then, on any machine and without CadQuery:

```bash
solidseas sldprt plate.json -o D:\Parts      # D:\Parts\plate.SLDPRT
```

Each feature is listed by the CadQuery call that made it, such as
`Boss-Extrude1, from extrude(10)`. The same limits apply as for any design: today
the part holds rectangles on the Front Plane (`Workplane("XY")`) extruded up from
it and one hole through all. Use `box(..., centered=(True, True, False))` rather than
a plain `box(...)`, which CadQuery centres on the plane. A hole drilled from a face
right through the part is sketched on the Front Plane and cut through all, which
gives the same hole. Calls SolidSeas does not translate yet, such as `fillet` or
`polygon`, are listed by name, and `--allow-partial` writes the part without them.
The recording is a plain `.json` file you can keep with the model's code.
### A file's versions

`solidseas history` lists the versions of a file, newest first, and
`solidseas diff` says what changed between two of them (provisional, API.md 3.26):

```bash
solidseas history D:\Jobs\Example\bracket.SLDPRT             # its versions, newest first
solidseas diff D:\Jobs\Example\bracket.SLDPRT                 # what changed in the newest version
solidseas diff D:\Jobs\Example\bracket.SLDPRT v2 working      # what changed since version 2
solidseas snapshot D:\Jobs\Example\bracket.SLDPRT --note "sent for quote"
```

In a Git repository the versions are the commits that changed the file.
SolidSeas reads the repository's own files, so it does not need Git installed, it
never runs a program the repository's settings name, and it never downloads
anything. A file kept with Git LFS is read from what Git LFS has already
downloaded to your PC; a version that is not there is listed as not on this
machine, and `git lfs fetch` brings it.

Anywhere else, the versions are the snapshots you take with `solidseas snapshot`:
a copy of the file as it is now, kept in your own data folder
(`%LOCALAPPDATA%\SolidSeas\history` on Windows), never beside the file. Add
`--project D:\Jobs\Example` to keep them in that project's `.solidseas\history`
folder instead, so everyone who opens the project finds them. A snapshot of a file
that has not changed since its last one stores nothing new.

When the file on disk differs from its newest commit or snapshot, it is listed on
top as the working copy. Name a version as `history` lists it: `v1` is the
oldest, `working` the file on disk, `latest` the newest commit or snapshot, or
give the first few characters of a commit or snapshot id.

`diff` compares what the file holds, not its bytes, because SOLIDWORKS writes
different bytes each time it saves, even when nothing changed: the custom and
configuration properties, the configurations, the material, the units, the
SOLIDWORKS version that saved it, and for a part the geometry of each
configuration. Geometry that is the same in both versions is reported unchanged;
when it differs, SolidSeas measures both versions and lists what changed, such as
the number of bodies, faces and edges, the volume, the area and the size.
Assemblies and drawings are compared on everything but their geometry for now.

## Other 3D formats

SolidSeas also reads 3D files of other formats (provisional, API.md 3.20): STL,
3MF, OBJ, PLY, OFF, glTF and GLB, AMF, Parasolid, STEP, ACIS SAB and Alibre
Design files are read now, and every one of them exports to STL and 3MF.

```bash
solidseas info part.stl                     # a model summary
solidseas preview part.stl -o out           # a preview of a file that stores none
solidseas export part.stl --format 3mf      # written for a slicer
solidseas list FOLDER --formats all         # every 3D file, the ones not read yet as unsupported
```

`solidseas list FOLDER --formats all` lists every 3D file, showing the formats
SolidSeas cannot read yet as `unsupported`. [Every 3D format](formats.md) lists
what is read from each.

For a mesh file (STL, 3MF, OBJ, PLY, OFF, glTF, AMF), `info` also gives the
overall size and the volume, in millimetres whatever unit the file uses, which
is what packing and a weight estimate need:

```text
size:            10.000 x 20.000 x 30.000 mm
bounds:          from (0.000, 0.000, 0.000) to (10.000, 20.000, 30.000) mm
volume:          6,000.000 mm3, 6.000 cm3
```

The size covers everything the file places, such as every object on a 3MF build
plate. The volume is that of a solid only when the mesh is closed, with no holes
or loose edges; for an open mesh `info` still gives the sum and says it is not
closed. An STL states no unit, so millimetres are assumed: if the file was
written in inches, the numbers are 25.4 times too small. With `--json` the same
numbers are in `measures` (API.md section 5.16).

### IGES and BREP

IGES and BREP files are read, and written, through the OCCT backend extension
([Every 3D format](formats.md#iges-and-brep-files)). Once its package is added
and it is switched on in the viewer's Tools > Extensions, the command line reads
these files as it reads STEP files, and `solidseas convert` writes them:

```bash
solidseas info part.igs                                   # read through Open CASCADE
solidseas export part.igs --format 3mf -o D:\Prints       # sewn into solids, then printed
solidseas convert bracket.SLDPRT --format iges -o D:\Out  # IGES (BRep mode) of the part
solidseas convert part.igs --format step -o D:\Out\part.step
solidseas convert part.step --format brep -o D:\Out       # Open CASCADE's own BREP
```

`convert` takes a SOLIDWORKS part or assembly, a Parasolid file, a STEP, ACIS
or Alibre Design part, a mesh file (STL, 3MF, OBJ, PLY, OFF, glTF, AMF), or an
IGES or BREP file, and writes `--format iges`, `brep` or `step` in millimetres.
SolidSeas writes STEP itself wherever it can, so STEP of a SOLIDWORKS document,
a Parasolid file, one of those parts or a mesh file needs no extension:

```bash
solidseas convert bracket.SLDPRT --format step -o D:\Out  # written by SolidSeas, no extension
```

IGES and BREP are written by Open CASCADE. A SOLIDWORKS document, a Parasolid
file, an ACIS or Alibre Design part or a mesh file goes through the STEP
SolidSeas writes of it first, so the same bodies are written, solids and surface
bodies both. A STEP
assembly, which SolidSeas' own STEP writer does not take, goes to Open CASCADE
when the extension is on. The message after the command, and `source` in its
`--json` output, say which wrote the file (`native` or `occt`). The output
follows the export's rules: never next to the source unless you add
`--allow-source-dir`, never over a file unless you add `--force`. A conversion
that needs the extension while it is not there stops before anything is
written, with a message that names the extension and what to add
(`format_not_supported`, rule `needs_extension`).

### Parasolid of other formats

`--format parasolid` writes a Parasolid file of a STEP, ACIS or Alibre Design
part or a mesh file, with no extension: the bodies SolidSeas reads, a mesh's
triangles as solids of planar faces. The file is text (`.x_t`) unless you name it
`.x_b`; `--format x_t` and `--format x_b` say which outright. An IGES or BREP
file goes through the STEP Open CASCADE writes of it, so it needs the OCCT
backend extension. A part of several bodies is written as SOLIDWORKS writes one,
an assembly of its bodies where they lie. A SOLIDWORKS part's own bodies are
written by `solidseas parasolid`, which copies them as SOLIDWORKS stored them.

```bash
solidseas convert bracket.step --format parasolid -o D:\Out     # D:\Out\bracket.x_t
solidseas convert print.stl --format x_b -o D:\Out\print.x_b
```

### SOLIDWORKS parts

`--format sldprt` writes a SOLIDWORKS part. Of a STEP file's one solid,
SolidSeas writes it itself, with nothing installed: a part whose one feature is
the imported body, which names the file by its name alone and keeps the STEP
product's name, id and revision as properties. Whether SOLIDWORKS opens these
parts has not been tried yet. Of a Parasolid or IGES file, and of anything else
SolidSeas writes STEP of (an ACIS or Alibre Design part, say), SOLIDWORKS makes
the part through that STEP: it needs a Windows PC with SOLIDWORKS installed and
the CAD Bridge extension added and switched on, and where it has them it makes
the part of a STEP file too ([Every 3D format](formats.md#solidworks-parts-from-other-formats)
says what you get). A STEP file of several bodies, a surface body, or an
assembly is refused (`unsupported_operation`, rule `one_solid` or
`model_assembly`).

```bash
solidseas convert bracket.step --format sldprt -o D:\Out    # D:\Out\bracket.sldprt
solidseas convert bracket.x_t --format sldprt -o D:\Out\bracket-imported.sldprt
```

SolidSeas starts a hidden SOLIDWORKS of its own for the file and ends it
afterwards. `SOLIDSEAS_SOLIDWORKS_EXE` names `SLDWORKS.exe` when it is not
where SOLIDWORKS installs it, and `SOLIDSEAS_SOLIDWORKS_TEMPLATE` the part
template to import into (otherwise the newest installed SOLIDWORKS's own
`Part.prtdot`). The part is always a new file: `--force` does not let it
replace one (`output_refused`, rule `exists`). The `--json` output's `report`
gives SOLIDWORKS' volume and surface area of the part beside SolidSeas' own of
the source, and `warnings` says when they differ by more than 1 % or the part
may keep a link to the copy SOLIDWORKS imported. A file SOLIDWORKS would import
as an assembly is refused before anything is written
(`unsupported_operation`, rule `solidworks_import`). Without Windows,
SOLIDWORKS or the CAD Bridge, the command stops with a message that says which
is missing (`format_not_supported`, rule `needs_extension`).

## The REST service

From another service, over HTTP on 127.0.0.1, with a bearer token from a file
only the starting account can read:

```bash
solidseas serve --root jobs=D:\Jobs
```

A service that starts with the computer can keep its settings in a file instead:
`solidseas serve --config serve.toml` ([API.md](../API.md) section 8.17).

To look at what a service serves, start it with `--viewer` and open
`http://127.0.0.1:8765/` in a browser on the same machine: a page lists the
folders and files, draws a part or an assembly in 3D and shows an assembly's
bill of materials, after you paste a token from the token file
([API.md](../API.md) section 8.18).

`solidseas openapi` prints the service's OpenAPI description, which HTTP tools
and code generators read, and `solidseas openapi -o FILE` saves it
([API.md](../API.md) section 8.19).

[SECURITY_REVIEW.md](../SECURITY_REVIEW.md) reviews the service for whoever has
to approve it. The service's `/v1/bom`, `/v1/mesh`, the catalog routes
(`--catalog`, among them `/v1/duplicates`, `/v1/missing` and `/v1/changes`), the
other formats (`--formats`) and the reference viewer (`--viewer`) are provisional
and may change. So are the commands `history`, `snapshot`, `diff`, `sldprt`,
`convert`, `drawing`, `mcp`, `openapi` and `export` (with its `--check`).
[What SolidSeas does](../FEATURES.md) gives each feature's status.

With `--formats` naming IGES or BREP (`--formats all`, or
`--formats solidworks,iges,occt_brep`), the service reads those files through the
OCCT backend extension when it is there as the service starts: their trees,
counts and rendered previews come from Open CASCADE, whose helper each of the
service's workers may then start. Switching the extension on or off takes effect
the next time the service starts.

## AI apps (MCP)

`solidseas mcp` lets an AI app that speaks the Model Context Protocol, such as
Claude Desktop or Claude Code, read the folders you name, read-only, with no port
and no token (provisional):

```bash
solidseas mcp --root jobs=D:\Jobs --catalog
```

Add `--formats all`, or format ids such as `--formats solidworks,step,stl`, and the
app reads STEP, STL and the other model files too, as `serve --formats` does.
The app starts the command itself, so it goes in the app's configuration rather
than in a console. [MCP.md](../MCP.md#reading-your-cad-files-from-any-mcp-app)
shows how to set an app up, lists what the app can read, and says what reaches its
AI model. In the viewer, Settings > Connector shows the configuration for the folder
you have open ([Connect other apps to SolidSeas](connector.md)).

## One answer, three ways

For a document the JSON is the same whichever way you ask: the Python library,
the command line or the REST service. Folder listings and reference resolution
differ a little between surfaces (where paths start, a few defaults), as
[API.md](../API.md) section 1.2 lists.
