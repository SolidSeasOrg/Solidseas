# Assembly drawings

A drawing of a SOLIDWORKS assembly has its views, a parts list (the bill of
materials as a table, each item with the number of its own drawing), an item
balloon on each part the list names, the title block and the revision block,
written as the same `.ssdrw`, PDF and DXF as a part's drawing. It has no
dimensions: it references its components, whose own drawings carry theirs. `docs/DRAWINGS.md` puts assemblies in
stage 4; this page says what is built ahead of it.

`solidseas drawing new frame.SLDASM --out DIR --pdf --dxf` makes one, and so do
File > New Drawing... and every Make Drawing entry of the viewer on an assembly
of its own file (a sub-assembly's row of the Components tab included).

| Module | Holds |
|---|---|
| `drawing/assembly.py` | `open_assembly`: what an assembly drawing is made from; `PlacedBody`, `AssemblyInstance`, `AssemblyContents`; `assembly_options`; `is_assembly` |
| `drawing/shown.py` | the components left out and the sub-assemblies drawn as one box: name patterns, the box body, the bills of materials without them |
| `drawing/facegraph.py` | `place`: a part's model where an instance puts it; `from_bodies` taking placed bodies; `placed_box` |
| `drawing/plan/assembly.py` | the plan: views, title fields, the parts list's lines and the balloons |
| `drawing/layout/partslist.py` | the parts list and the balloons on the sheet |
| `drawing/types.py` | `BomLine` and `Balloon`, and the plan's `bom` and `balloons` |
| `drawing/display.py` | the sheet's `PartsList` and `Balloon` annotations (compact tags `parts` and `balloon`) |
| `drawing/itemnumbers.py` | `read_item_numbers` and `ItemNumbers`: a company's item numbers and descriptions from a lookup file |

## What is read

`open_source` hands an assembly (a `.SLDASM` path, or an open assembly
document) to `assembly.open_assembly`, which reads one configuration:

- **The instances**, each placed in the assembly's frame, as the viewer's 3D view
  and the STEP export place them: `solidseas.geometry.display_geometry` with the
  sources `nested`, `file` and `brep`, so each part is read from its own file,
  found by reference resolution, or from the document a virtual part is stored
  in. Resolution searches the assembly's own folder, as SOLIDWORKS does; inside
  `assembly.searching(folders)` it searches those folders first, and the
  assembly's folder as well when none of them holds it. The viewer's drawing
  process passes the folder the window has open with every request, so an
  assembly opened from a project folder finds parts kept elsewhere in it, as 3D
  Print and the 3D view find them. A part's stored path outside the folders
  searched is looked at too on a local drive, unless
  `assembly.searching(folders, outside=False)` says not to, as the viewer's
  drawing process does while its setting Look for Referenced Files Only in the
  Opened Folder is on.
- **Each part's bodies**, read once for each file and configuration used however
  many instances use it: the solid bodies SOLIDWORKS shows. Each instance gets a
  `PlacedBody` per body, named `INSTANCE/BODY` (`o02_boxA-1/Config-0/body1`).
- **The bill of materials**, top level only, SOLIDWORKS' default
  (`solidseas.bom.build_bom`, with the resolution the instances were found by):
  each row's item, PART NUMBER, DESCRIPTION and QTY., and the instances it stands
  for. A part inside a sub-assembly is counted in the sub-assembly's line.

The source has format `sldasm`, the assembly's own name, units, properties, file
hash and properties digest, and no material. Its geometry digest covers each
drawn instance's id, its part's face signatures and its placement, so moving a
component or changing a part changes it.

**What is left out**, with the reason in the warnings (`INSTANCE is not drawn:
...`), the first 20 by name: an instance `display_geometry` skips (its file not
found, a cycle, a limit), one whose part stores no solid body for the
configuration it uses (o16's o06 in OracleAlt), one placed scaled or sheared, and
what is excluded or hidden (below).
A mirrored instance is drawn. When nothing can be drawn the assembly is refused
with `not_implemented`, rule `no_instances`, naming the first three. An instance
excluded from the bill of materials is drawn and gets no balloon.

**`bodies`** (the option) names what to draw by instance id or by body name;
none named is every instance.

**Limits.** `DrawingLimits.instances` (1,000, at most 10,000) bounds the
instances read. A part's bodies count once against `bodies`; their faces and
edges count for every instance, since every instance is drawn.

## Components left out and simplified

Three options on `DrawingOptions` (and on `open_source` and `open_assembly`)
say what of the assembly the drawing shows. They are kept in the `.ssdrw`
options, written only when set, so Update from Model, `drawing check --model`
and every edit read the assembly again with the same choice.

| Option | Command line | Drawing Settings | Does |
|---|---|---|---|
| `exclude` | `--exclude PATTERN`, repeatable | Assemblies > Excluded components | leaves out each component a pattern names, with everything inside it |
| `simplify` | `--simplify PATTERN`, repeatable | Assemblies > Simplified sub-assemblies | draws each sub-assembly a pattern names as one box |
| `show_hidden` | `--show-hidden` | | draws and balloons the components and bodies the model hides |

`drawing new` uses Drawing Settings' patterns first and then those of the
command line, each once. The viewer's wizard uses Drawing Settings' patterns,
for its reading of the assembly on page 1 as well.

**Patterns** are shell-style (`*REF*`, `bracket-?`, `[AB]-*`) and ignore case.
A pattern names an instance when it matches its name as the component tree shows
it (`RADIO REF-1`), that name without the number (`RADIO REF`), its file's name
(`radio ref.SLDPRT`) or that name without the extension, at any depth of the
assembly. At most 200 patterns of each kind, each 1 to 256 characters with no
control character.

**Left out.** A component left out is not read, not drawn, not ballooned and
not in the parts list, and nothing under it is read. Each one is named in the
warnings with its reason: `RADIO REF-1 is not drawn: it is excluded by the
pattern '*REF*'`.

**Hidden.** By default the drawing does not draw what the model's display hides:
a hidden component (with everything inside it), named once in the warnings as
`INSTANCE is not drawn: it is hidden in the assembly`, and a part's hidden bodies
(`INSTANCE: 1 body is hidden in its part and not drawn`; a part all of whose solid
bodies are hidden is not drawn, `every solid body of its part is hidden`). Hidden
is not excluded: SOLIDWORKS' BOM counts a hidden component, and so does the
drawing's parts list. Its line stays, with no balloon, and is named in the note
`ITEM 3 NOT SHOWN` (below). With `show_hidden` hidden components and bodies are
drawn and ballooned. A component an `exclude` pattern names is left out even
when it is hidden. What is read as hidden:

- a part at the top of the assembly: the configuration's first display state,
  else its hidden flag; any other instance, sub-assemblies and everything inside
  them included: its own hidden flag (`swHidden`, `docs/FORMAT.md` 12.1, where
  how far this matches SOLIDWORKS is still a hypothesis);
- a body: the shown flag SOLIDWORKS keeps on it (`BODY_IN_LIGHTWEIGHT_PERM`,
  `docs/FORMAT.md` 10.9).

What the reader cannot tell is drawn: a body with no shown flag (most imported
bodies have none), a display state other than the configuration's first, a
component hidden only by the top assembly's display state while inside a
sub-assembly, and a body hidden from the assembly (not in its part).

**Simplified.** Each instance of a sub-assembly a `simplify` pattern names is
drawn as one solid box: the sub-assembly's bounding box in its own axes, placed
where the instance is, so it turns with it. The box counts as one body, gets one
balloon and has one parts list line, the sub-assembly's own (its file name and
properties), with no line for anything inside it. In a parts-only list, which
names no sub-assembly, it has a line of its own after the parts. Instances of
one sub-assembly in one configuration share one box body, as a part's instances
share its bodies. The warnings say how each box was found: `SUB-1 is drawn as
one box: the box its assembly stores of it`.

The box is the one the assembly stores for the sub-assembly's model
(`swBoundingBox`, `docs/FORMAT.md` 12.1), so nothing inside the sub-assembly is
read for its geometry: neither its own file nor any part under it is opened for
that, and parts that are not there do not matter. The bill of materials still
reads the sub-assembly's file and the files under it, once each for their
properties, before its lines are taken out. When the assembly stores no usable box
(a model with none, one thinner than a micrometre, or one that two models
disagree on), the instance is read as usual and the box is measured round its
parts' display meshes in its own axes; their B-rep is not read. A sub-assembly
neither way gives a box for is left out with that reason.

On a synthetic assembly holding one sub-assembly of 500 distinct parts and one
part beside it, reading the source took 4.3 s whole and 1.1 s with the
sub-assembly as a box, and the whole drawing 10.7 s and 1.1 s. Nearly all of
that 1.1 s is the bills of materials of every type, which read the 500 files'
properties (the top-level one alone took 0.26 s). Whole, its 500 bodies are far
past the drawing's default limit of 64.

A box and not a hull: a convex hull would need every part's mesh inside the
sub-assembly, the reads the box saves, and draws every facet as a face of its
own. Three small rounded parts (14 faces, 872 mesh points) gave a hull of
about 480 flat faces, each edge a line on the sheet, where a box has 6.

## The model

`facegraph.from_bodies` takes placed bodies: each part body is tessellated once,
at the chord of the whole assembly, and `facegraph.place` moves the model
for every instance: points, normals, every surface and curve, boxes and
vertices, with the face and edge signatures and the axis groups worked out again
in the assembly's frame. A mirrored placement keeps each face's outward normal,
reverses the triangles' winding and turns each circle's and ellipse's normal
round, so (u, v) and curve parameters still name the same points. The merged
model's body `k` is placed body `k`, which the views' runs carry, so a visible
edge on the sheet is known to belong to its instance.

The assembly's chord is its quality's share of its diagonal (from the parts'
boxes placed), taken down to the nearest of 1 mm halved any number of times
(`facegraph.assembly_chord`; never below the tessellator's least chord). It is
never coarser than the assembly's own share and at most twice as fine, and
assemblies of about the same size get the same chord, so a screw or printed
part they share is tessellated once and taken from the tessellation cache for
the others (`docs/DRAWINGS.md` 8.12).

## Options, features and views

`assembly_options` fills what the user left to SolidSeas with the assembly's
defaults: the front, top and right views and the isometric, hidden lines off,
and the front seen from the assembly's own front (+Z, SOLIDWORKS' Front view).
What the user chose stays. There are no features: the features stage gives an
empty `FeatureSet`. The views stage draws the views as for a part; the plan adds the
hidden lines of a part hidden behind others (below).

## The plan

`plan.assembly.make_plan`, which the plan stage calls for an assembly:

- the views as drawn, all kept;
- the assembly's overall size (`plan.assembly.overall_size`): its length, width
  and height along the frame's axes, from the extent of every placed body, each
  a reference dimension (in parentheses, role `envelope`) in a view that shows
  both its ends as lines, the main view first. When an end is on a curved face,
  so no straight line ends there in any view, the size is stated whole in a
  note instead, `OVERALL SIZE (REF): 220.0 X 241.4 X 60.0`;
- no other dimensions, no datums and no tolerance block;
- the title fields as a part's, from the assembly's properties and what was
  typed: an assembly's title block has no material or finish of its own;
- the parts list's lines (`plan.bom`), each with the number of the item's own
  drawing (`plan.assembly.drawing_number`), as SolidSeas numbers a drawing of
  that part or sub-assembly: its property among Drawing Settings' drawing number
  names (`title_sources.number`: DwgNo, Drawing Number, DrawingNo, Number), else
  its file name without the extension. A component stored inside the assembly (a
  virtual or embedded one) has no file, so no drawing, of its own, and none is
  given;
- a balloon for each line (`plan.balloons`). It goes in the first view, in this
  order, where one of its instances shows a visible edge: the isometric, the
  front, then the other views; the other views that show it are kept in order
  (`Balloon.others`), for a layout that leaves the first out (an isometric with
  no room). Its leader ends at the middle of a visible run of the line's
  instances: of the runs at least a quarter as long as the instance's longest,
  the one nearest the view's outline going out from the view's centre, so the
  leader is short and the leaders fan out;
- a part hidden behind others (`plan.assembly.show_hidden`): a line drawn in some
  view none of whose instances shows a visible run in any (on the corpus, 11 of
  295 items, each inside another instance's box) has its instances' hidden lines
  drawn, dashed on the hidden layer, in every view that draws no hidden lines of
  its own; the isometric draws none. Only those instances go through the
  hidden-line engine again (`views.with_hidden`), and a hidden run lying along a
  line the view already draws is left out, as in a view drawn whole with hidden
  lines on. Its balloon then goes as above on those hidden runs: in the front,
  then the other views, its leader's arrowhead on the middle of a dashed line, as
  a drafter points at a part seen only through hidden lines. The views stage
  itself is unchanged, so a drawing with no hidden part draws no hidden line and
  is the same as before;
- a line none of whose instances shows a run at all, visible or hidden, gets no
  balloon, and the plan says so. A line none of whose instances is drawn at all
  (hidden in the assembly, its file not found, no solid bodies) is named in one
  note, `ITEMS 3, 7 NOT SHOWN`, and the check `ASM.balloons` says it as
  information rather than as a warning; one drawn with no edge in any view stays a
  warning;
- the lines chosen to be ballooned on every instance, and the item numbers of a
  lookup file, as the two sections below say.

## The layout

**The parts list** stands on the title block, its right edge the title block's,
as ASME Y14.34 places a parts list on the field of a drawing: the column
headings at the bottom, next to the title block, and the items above them from
1 upward. Its columns are ITEM, PART NO., DWG NO., DESCRIPTION and QTY.: SOLIDWORKS' default
BOM table's, their headings shortened to fit an A sheet's title block, with the
drawing number after the part number, so the reader goes from an item to its
own drawing. DWG NO. is left out when no line's drawing number says more than its
part number (the same, case ignored, or empty), as when every part's file name is
its part number and none has a drawing number property: the column would repeat
PART NO. and make the list about twice as wide (`partslist.default_columns`). A
parts list set in the BOM editor keeps the columns it names. It is lettered at the notes' height, in capitals when Drawing
Settings letter notes so, each row twice the text height. ITEM and QTY. are as
wide as their headings; the others share the rest by what they hold. The list is
as wide as the title block, or wider, growing leftward, when its texts need the
room (up to 1.6 times the title block's width, `partslist.MAX_GROW`); a text too
long even then is cut with an ellipsis. The notes stand above it. The sheet
frame reserves it (`SheetFrame.parts`), so the views keep clear of it and a long
list takes a larger sheet.

**A long parts list** (`partslist.shape`) continues in columns to its left when it
would stand taller than 60% of the field above the title block
(`partslist.PARTS_SHARE`): each column has its own headings at the bottom, the
first stands on the title block and the items go on, column by column,
leftward. As many columns stand side by side as three quarters of the border's
width holds. Each column is a parts list annotation of its own, and the checks
read them all.

**A list longer than those columns hold** goes on to more sheets
(`partslist.continued`, `docs/DRAWINGS.md` 11.7). The first sheet's columns are
filled, and the rest of the list goes on sheets of the same size after it: each
with the continuation title block (the drawing's size, CAGE, number and revision,
the scale and SHEET n OF m, in the first's corner and as wide but lower), the
border and the stamps, and the list standing on that block as on the first, in
as many columns as the border's width holds,
each as tall as the field above the title block and each with its headings, so
a reader picking up any sheet sees what the columns are. The last sheet's
columns share its lines evenly. Every title block says SHEET n OF m, the first
sheet's too. The views, balloons, notes and revision block stay on the first
sheet. A drawing goes to at most `DrawingLimits.sheets` sheets (16), its last
taking every line left; one held to a single sheet (`sheets=1`) stands its
columns taller instead.

**A stacked balloon.** A balloon with no clear place of its own stacks on a balloon
already drawn in its view whose part's point is within 20 mm of its own
(`partslist.stacked_balloon`), as ASME Y14.34 allows for items that sit together:
touching it, beyond it along its leader, or else to one side, with no leader of its
own (its annotation's leader holds only the point on its part). Only when none of
those is clear is it drawn where it does not fit and reported.

**A balloon** is a circle round its item number, at the notes' height, on a
leader ending in an arrowhead on the edge the plan chose (a hidden one for a
part hidden behind others). Views that
carry balloons get room all round for a balloon and the shortest leader, the
isometric too. Each balloon goes outside its view in the direction from the
view's centre through the edge where it can, its leader at 15 to 75 degrees as
every leader is, the circle clear of the views, texts, dimension lines and other
balloons, and the leader crossing no hard item or other leader; a degree away
from straight out counts as a millimetre of leader. A balloon with no clear
place is put at the first place on the sheet and reported (`R11.collisions`),
never left out; one whose views are all off the sheet is reported.

## A parts list of your own

Drawing > Edit Parts List... opens the BOM editor (the one the BOM tab's Edit BOM...
opens) on the assembly's bills of materials: top level only, parts only or
indented; the columns, their order and headings (a DWG NO. column holds each item's
drawing number, and any property of the parts can be a column); rows moved or
hidden; and any cell typed over. Apply makes it the drawing's parts list, as one
step Undo takes back. The lines are numbered as shown and the balloons carry those
numbers; a hidden row has no balloon. The table definition is kept in the
`.ssdrw` options as `parts_list` (written only when set, so other drawings' files
are as before), and Update from Model applies it to the BOM read again, keeping
every edit whose part is still there and reporting the rest
(`solidseas.bomtable`).

## A balloon on every instance

A parts list line has one balloon, which says what the part is; a fitter kitting
hardware at a bench also wants to see where each screw, washer and nut goes. The
lines named by `--balloon-each PATTERN` (repeat it for more), or by Drawing
Settings' Assemblies page, are ballooned on every instance instead:

```text
solidseas drawing new frame.SLDASM --out DIR --detail simplified --isometric-sheet --pdf --units in --balloon-each "9*A*" --balloon-each "*SHCS*"
```

A pattern is shell-style (`*` any text, `?` one character, `[...]` one of those
characters), case ignored, and chooses a line when it matches the line's file name
without its folder, with or without the extension (`91290A250.SLDPRT` or
`91290A250`), its part number, its description or its company item number (below).
Lines no pattern chooses keep their one balloon. Each instance's balloon goes on
an edge of that instance as a line's does, in the first view that shows it, so a
screw seen only in the front is ballooned there; a sub-assembly's line is
ballooned on each instance of the sub-assembly. An instance hidden behind others
gets its hidden lines drawn, and its balloon on them, as a hidden part does.

`--balloon-style` says how they are drawn:

| Style | Drawn as |
|---|---|
| `each` (the default) | a balloon on each instance, each with its own leader |
| `leaders` | one balloon for the instances in each view, with the quantity beside it (`8X`) and a leader to each instance |

In the `leaders` style the balloon is placed where every one of its leaders stands
at 15 to 75 degrees and crosses no text, other balloon or other leader, with the
circle and the quantity clear of the views and of everything placed; the quantity
stands beside the circle on the side away from the leaders. When no place has
all of them clear, the instances are split in two across the way they spread
most, each half with a balloon and quantity of its own, and so on down to a single
instance, which gets a plain balloon. The quantity counts the leaders of that
balloon, not the line's QTY.

**Names.** The first balloon of a line is named by its item, as every balloon is
(`3`); the others by the item and the instance they point at
(`3@91290A250-2`), the instance by a hash of its id when the name would be longer
than 296 characters. The editor's drag, `edit.move_balloon` and
`edit.reset_balloon` take a balloon by its name, and the `balloons` option keeps
moved balloons by name, so each is moved and put back on its own; a balloon with
several leaders moves with all of them following.

**The bound.** A drawing carries at most `DrawingLimits.balloons` (500, at most
5,000) balloons and leaders. A chosen line that would pass it keeps its one
balloon, and the plan's warnings say so: `item 3 (91290A250) has one balloon rather
than one on each of its 900 instances: a drawing carries at most 500 balloons and
leaders`.

**Drawing Settings.** The Assemblies page holds the patterns (Balloon every
instance of, separated by semicolons) and the style; a new assembly drawing
takes them when the command or the wizard gives none, and `--balloon-each` or
`--balloon-style` on the command line wins over them. The drawing's options hold
`balloon_each` and `balloon_style` only when they were given
(`edit.set_balloon_each` sets them on a drawing); the drawing's own snapshot of
Drawing Settings answers otherwise, so it is laid out the same way every time.

## Item numbers from a lookup file

A company that stocks hardware under its own numbers can give the parts list a
column of them with `--item-numbers FILE` (or the Assemblies page's Item numbers
file in Drawing Settings). The file is CSV with a header row; its columns are
found by their headings, case, spaces and a trailing full stop ignored, and other
columns are left alone:

| Column | Headings taken | Needed |
|---|---|---|
| file name | `File Name`, `File`, `Filename` | this or the part number |
| part number | `Part Number`, `Part No.`, `PN`, `P/N` | this or the file name |
| item number | `Item Number`, `Item No.`, `Item #`, `Item`, `Stock Number`, `Stock No.`, `SKU` | yes |
| description | `Description`, `Desc` | no |

```text
File Name,Item Number,Description
91290A250.SLDPRT,HW-1001,"SCREW, SOCKET HEAD CAP, M5 X 20"
spacer_10,HW-1002,
```

A row matches a parts list line when its file name is the line's component's file
name without the folder, case ignored, with or without the extension; or else when
its part number is the line's, case ignored. The parts list then has a column of
item numbers after PART NO., headed as the file heads the item number column, in
capitals (`ITEM NUMBER`, `STOCK NO.`, `SKU`; `ITEM NO.` for a heading of `Item`, so
it is not read as the list's own ITEM column, and `STOCK NO.` when the list has
the file's heading already, as a list set in the BOM editor has ITEM NO.). A row's
description takes the place of the model's in DESCRIPTION; an empty one keeps the
model's, and so does a description typed over in the BOM editor. A line the file
has no row for has an empty cell, and the plan's warnings name the items, the
first 20.

The file is read once, when the drawing is made, and kept in the drawing's options
as `item_numbers` (its heading and rows), so the drawing reads the same on any PC
and is laid out the same without the file; `edit.set_item_numbers` replaces it or
takes it away. The command line and the viewer read the file Drawing Settings
name; through the library, give it as
`DrawingOptions(item_numbers=read_item_numbers(path))`
(`solidseas.drawing.itemnumbers`). The file is untrusted input:

- at most 2 MiB and 10,000 rows, each cell at most 256 characters (a title field's
  length), and no control characters or line breaks in a cell;
- read as UTF-8, with or without a byte order mark, else as Windows-1252, as Excel
  writes it; a comma, semicolon or tab separates the columns, whichever the header
  holds most of;
- blank rows, and rows with neither an item number nor a description, are passed
  over; two rows naming the same file or part number with a different item number
  or description are refused.

A file that breaks a rule is refused with `invalid_argument` naming the row and
column, such as `item numbers: row 14, column 2: longer than 256 characters`, and
nothing is written. A file named in Drawing Settings that cannot be read is said
in the warnings, and the drawing is made without item numbers. A pattern of
`--balloon-each` may name an item number (`HW-10*`).

## The file and the writers

The drawing's `model.format` is `sldasm`. The sheet carries the `PartsList`
annotation (its box, the headings and each line's cells) and a `Balloon` for
each balloon (its item, circle and leader), with the compact tags `parts` and
`balloon`; a SolidSeas from before them cannot read such a sheet. A balloon of an
item ballooned on every instance also holds its name (`key`) and, in the `leaders`
style, its further leaders (`more`, each the point on its part and its end on the
circle); both are written only when there are any, so a drawing without them is
written exactly as before. The PDF, the
DXF and the screen draw the painted layer, so the parts list and balloons are
lines, circles and text in each (the DXF on the `TITLE` and `NOTES` layers).

A drawing whose list goes on to more sheets keeps them in the same `sheet`
member, as the first sheet's `continuation`; a drawing of one sheet is written
exactly as before. The PDF has a page for each sheet, in order. The DXF is one
file with the sheets side by side in model space, left to right, an inch of
paper apart, each with its own border and title block, since model space is what
every DXF reader shows. The SVG writer gives a file for each sheet
(`svg.to_svgs`).

## The checks

An assembly's drawing has no dimensions, so the checks of a part's dimensions,
tolerances, material, notes and process do not run on it: `R2.units`,
`R3.tolerance`, `R3.block`, `R3.basic`, `R3.roles`, `R6.material`,
`R13.plusminus`, `R13.scheme`, `R14.notes`, `R15.process`, `COV.unclaimed` and
the `R4` graphs. `R6.title` asks for no material or finish, and `R12.views` asks
no view to carry a dimension. Its own:

| Id | Says | Level |
|---|---|---|
| `ASM.parts` | the sheet has no parts list (the first sheet always carries its start) | error |
| `ASM.balloons` | an item of the parts list, on any of its sheets, has no balloon (no view on the sheet shows an edge of it, visible or hidden); a balloon names no item of the list (an error) | warning |

A balloon on every instance is checked as any other: its circle and leaders by the
layout checks, and its item against the parts list.

## Editing and Update from Model

The edits that are not about dimensions work as for a part: the title fields,
notes, sheet and scale, units, views added and removed, Drawing Settings,
signing, release and revisions. Every one lays the sheet out again with the
parts list and balloons. Update from Model reads the assembly again, its parts
included; a drawing whose assembly and parts are unchanged reports the model
unchanged.

## The command line and the JSON

`drawing new`, `check`, `update`, `export` and `show` take an assembly as a part.
The summary says `PRELIMINARY assembly drawing NUMBER, revision A: 7 items and 6
balloons in 4 views, sheet C at 1:1`, and for a list on more sheets `... in 4
views, 3 A sheets at 1:4`. In `drawing_result` the drawing's
`model.format` is `sldasm` (`sldprt` for a part), `counts.items` and
`counts.balloons` count the parts list's lines (on every sheet) and the
balloons, `counts.sheets` the sheets, and `coverage`
is null, since an assembly has no features to cover.

## The viewer

- **Make Drawing** and **New Drawing** are on for an assembly of its own file,
  a sub-assembly's row included; one stored inside its assembly is refused, as a
  virtual part is.
- **The wizard** reads the assembly on page 1 (the drawing process's probe gives
  its instances in place of bodies, how many items its parts list has and which
  instances are left out, read with Drawing Settings' Excluded components and
  Simplified sub-assemblies as the drawing will be); page 2 has no material or finish; pages 3 and 5, how
  a part is made and its dimensions, are skipped; page 4 starts from the
  assembly's views. A drawing whose parts list goes on to more sheets is
  previewed a sheet at a time, Previous Sheet and Next Sheet under the preview
  paging through them.
- **The editor** shows the sheet; Add Dimension, Remove Dimension, Reset Position
  and Tolerance Block are off, their tooltips saying why. Picking the parts list
  selects nothing to edit. A balloon is dragged to a new place, its leader
  following, as one undoable step (`edit.move_balloon`; `edit.reset_balloon` puts
  it back where layout places it). The drawing keeps where it was put as its
  offset from the point its leader ends on (the `balloons` option, in the file
  only when one was moved), so it follows its part when the views move; one put
  on something, or with its leader outside 15 to 75 degrees, is reported by the
  checks as a balloon layout places would be. A drawing of several sheets is
  paged through with Drawing > Next Sheet and Previous Sheet (Ctrl+Page Down and
  Ctrl+Page Up, also on the toolbar), the status bar saying which sheet is shown;
  edits are made on the first sheet, which a selected dimension, note or view
  brings back, except a balloon's move on the isometric's own sheet.
  Drawing > Isometric on Its Own Sheet puts the isometric on the sheet after the
  first, its balloons with it (the plan puts each balloon in the isometric first),
  leaving the first sheet's other views and the start of the parts list more
  room; the parts list's own sheets follow it.
- **The self-test's dry run** draws an assembly as it draws a part, leaving out
  removing a dimension, and checks that the sheet carries the parts list and a
  balloon.

## Not yet

- A balloon's own edits beyond moving it (a leader added or taken away by hand,
  stacking by hand).
- Item numbers in `solidseas bom`'s output; they are in the drawing's parts list only.
- Exploded views, sections of assemblies.
- Views on later sheets beyond the isometric: the projected views stay on the
  first sheet with the front.
- A reference dimension to the tip of a curved face (the overall size is then a
  note).
