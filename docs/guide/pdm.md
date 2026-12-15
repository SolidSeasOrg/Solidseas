# A library's history (PDM)

SolidSeas can keep the history of a whole folder of CAD projects, the way a small
PDM does: every version of every CAD file, a note for the versions you check in, and
any version back when you need it. It works without SOLIDWORKS running, because
SolidSeas reads the files itself. It also checks that each project holds every file
it uses, and keeps a library of common parts that projects copy from. This part is
provisional: its commands and JSON may still change. The design is in
[PDM.md](../PDM.md).

There is no check-out and no locking. A check-in is a note on a version, not a gate.

## Make a folder a library

```bash
solidseas pdm init D:\CAD
```

This writes `D:\CAD\.solidseas\vault` and changes nothing else. Every command after
that finds the library from any file or folder inside it, so you can run them from a
project folder.

By default each top-level folder is a section (such as `Jobs` or `Customers`), and
each folder directly under a section is a project. The `Library` section holds common
parts. To change that, edit `D:\CAD\.solidseas\vault\vault.json`:

| Setting | What it does |
|---|---|
| `sections` | the sections and how deep a project sits in each, such as `[{"folder": "Customers", "depth": 2}]` for `Customers\Acme\Job 12`. Empty means every top-level folder, depth 1. |
| `library` | the section that holds common parts (default `Library`) |
| `archive` | sections whose projects are history, not current work |
| `tracked` | extra extensions to keep versions of, such as `[".ext"]` |
| `ignore` | name patterns never tracked, such as `["*backup*"]` |
| `who` | the name check-ins carry when you do not give one |
| `skip_hidden` | `true` leaves out every file and folder whose name starts with a dot, and on Windows those marked hidden (default `false`) |

## What is tracked

CAD files in every format SolidSeas lists (SOLIDWORKS, STEP, IGES, Parasolid, STL,
3MF and the rest) and drawings' PDF and DXF exports. Pictures, archives and other
files are not. Folders that programs keep for themselves, such as `.solidseas`, `.git`,
`.svn` and `.Trash`, are passed over, and so are SOLIDWORKS' `~$` lock files and the
`._` files a Mac leaves on a shared drive. A project folder or a file whose name starts
with a dot, such as `.old bracket.SLDPRT`, is tracked like any other unless you set
`skip_hidden`. The same goes for `library add` and `library use --to`. A file or
folder that is a link (a symbolic link or a junction) is never followed, and `status`
lists it as skipped.

## See what changed

```bash
solidseas pdm status                 # the library, from anywhere inside it
solidseas pdm status D:\CAD\Jobs\1042
```

`status` lists files that are **new** (no version yet), **changed** since their
newest version, or **gone**. A file whose size and modified time match its newest
version is not read at all, so a status of a large library is quick. A file whose
modified time changed but whose content did not, as after a copy or a Git checkout,
is read once; its new time is noted, without a new version, and later statuses and
scans skip it again. A folder you
deleted can still be named: its files are listed as gone. The newest
version of every file is kept in one file, `.solidseas\vault\newest.json`, which
check-ins and scans keep up to date, so `status` does not have to look through the
history of every file. The first `status` after an update, or after that file is
deleted, reads the whole history once to make it again; that can take a minute or two
on a library of tens of thousands of files.

The check-ins are kept the same way: `.solidseas\vault\checkin-index.json` holds a
copy of each check-in record, so `log` and `status` read only the check-ins written
since, however many hourly scans the library has had. It too may be deleted; the next
command reads every check-in once to make it again.

A check-in record that cannot be read, or that is not a valid record (cut short by a
crash, or edited by hand), is left out, and `status` and `check` say so at the end:

```text
damaged   .solidseas/vault/checkins/2026/20260302T101500123456Z-3f9a1c7e2b4d.json: not a valid check-in record
1 check-in record is damaged and was left out: its notes, labels and removals are not read
```

Everything else is read as usual. Put the file back from a backup of the library, or
move it out of the vault if it holds nothing you need. `--json` lists the same
records under `damaged_checkins`.

## Check in

```bash
solidseas pdm checkin D:\CAD\Jobs\1042 -m "holes moved for the new bracket" --revision B
```

This stores a version of each new or changed file under the path and writes one
check-in with your note. The check-in records the files it stored and the ones that
are gone, which it records as removed so `status` stops listing them. Files that have
not changed are counted, not stored again, and left out of the check-in, so checking
in a whole library after changing two files writes a small record. `--list-unchanged`
lists them in the output too. When nothing changed, nothing is written.

`--revision` and `--state` (a label such as `released`) are the exception: with
either, the check-in also names every unchanged file under the path with the version
it already has, so the label covers the whole project. `--who` adds a name.

A part that sits in two projects with the same content is stored once, and a file
whose content the library already holds is read but not copied again.

## Scan on a schedule

```bash
solidseas pdm scan D:\CAD
```

`scan` stores a version of every new or changed file with no note. It writes nothing
when nothing changed, so it is safe to run every hour from Task Scheduler. A file
saved in SOLIDWORKS and never checked in still gets its earlier versions this way.

When a file could not be stored (SOLIDWORKS or another program had it open, or you
may not read it) or a folder could not be looked at, `scan` and `checkin` still store
everything else, list what they left out, and end with exit code 4 instead of 0, so a
scheduled task shows the run as failed. `status` ends with 4 too when it could not
look at a folder. Run the scan again once the file is closed.

The first scan of a large library stores every file and can take a while. It prints a
line every few seconds saying how many files it has stored so far. If it is stopped
part way, or the computer goes off, run it again: it carries on with the files it had
not stored, and nothing it stored is lost or left half-written.

## Automatic snapshots

A library can keep a copy of each file that changed without you checking it in: at
each catalog scan, at each save SolidSeas Desktop notices of the file it shows, or
both. They use disk space in the library's `.solidseas` folder, so the library takes
none until you turn them on:

```bash
solidseas pdm auto-snapshots D:\CAD --on
solidseas pdm auto-snapshots D:\CAD --when save --keep 20 --keep-days 30 --max-size 10240
solidseas pdm auto-snapshots D:\CAD
```

The first command turns them on with the defaults: taken at a scan and at a save, the
10 newest of each file kept, and every one from the last 14 days, within 5,120 MB. The
second changes when they are taken and the rule; the third shows the setting, how many
there are and the space they take. `--off` stops taking them and keeps the ones there.

A file is taken only when it differs from both its newest version and its newest
automatic snapshot, so a scan of an unchanged library writes nothing. An automatic
snapshot is not a check-in: `status` still lists the file as changed, and you check it
in as before. `log` lists automatic snapshots among the versions, marked as taken at a
catalog scan or when a save was noticed, and `show`, `diff` and `restore` take them
like any version. Their numbers can move down when older ones are removed; their ids
never change.

The rule removes automatic snapshots only. A version you checked in, one a scan or a
restore stored, one with a revision or state, and the newest version of each file are
always kept. When the snapshots reach the size limit, a changed file is still taken
and the oldest snapshots are removed to make room for it; only a file larger than the
limit itself is left out. To see what the rule would remove now, and the space that
frees:

```bash
solidseas pdm prune D:\CAD
solidseas pdm prune D:\CAD --apply
```

Without `--apply` nothing changes. The rule also runs each time automatic snapshots
are taken. In SolidSeas Desktop, PDM > Automatic Snapshots has the same setting and a
Prune Now button.

## A file's history

```bash
solidseas pdm log D:\CAD\Jobs\1042\bracket.SLDPRT
solidseas pdm show D:\CAD\Jobs\1042\bracket.SLDPRT v2
solidseas pdm diff D:\CAD\Jobs\1042\bracket.SLDPRT v2 v3
```

`log` lists the file's versions, newest first. Each shows the note of the check-in
that stored it; a later check-in of the whole folder does not replace it. A revision
or state a check-in gave the version is listed under it with when it was given and by
whom. `show` prints the same note and labels. When the file on disk differs from its newest
version it is listed on top as the working copy. When the project folder is also a
Git repository, the commits that changed the file are listed too.

Name a version as `log` lists it: `v1` is the oldest, `latest` the newest, `working`
the file on disk, or the first few characters of its id. `show` gives one version's
properties, configurations and geometry, and `diff` what changed between two, as
`solidseas diff` does (see [a file's versions](command-line.md#a-files-versions)).
Add `--source git` to read Git's versions instead of the library's.

## Put a version back

```bash
solidseas pdm restore D:\CAD\Jobs\1042\bracket.SLDPRT v2
solidseas pdm restore D:\CAD\Jobs\1042\bracket.SLDPRT v2 --as "bracket v2.SLDPRT"
```

Before anything is written, the file as it is now is stored as a version, so a
restore never loses work. Without `--as`, the file is replaced by that version. With
`--as`, the version is written as a new file of that name in the same folder, and an
existing file of that name is never replaced. Either way the restored file is
checked in with a note that says which version it came from.

A file you deleted keeps its history, even when its whole folder went with it: `log`
lists its versions, and `restore` puts it back, making the folder again when it is
gone. To see which deleted files the library can put back:

```bash
solidseas pdm deleted D:\CAD\Jobs\1042
```

It lists every file below the folder that is gone from disk and has versions, with
its newest version, when that was stored, and whether a check-in has recorded it as
deleted yet. The folder may be one you deleted too, and you can name the library or a
single file instead. It only reads the library; `solidseas pdm restore FILE latest`
puts one back. In SolidSeas Desktop, PDM > Deleted Files lists the same files for the
chosen folder and puts the one you choose back.

## Check that a project holds everything it uses

```bash
solidseas pdm check D:\CAD\Jobs\1042
solidseas pdm check                  # every project in the library
```

`check` reads every SOLIDWORKS document in the project and looks for each file it
references in the order the SOLIDWORKS help describes: in the document's own folder
first, then in each folder above it under the folders the reference was saved in,
then at the saved path. It keeps climbing past the project folder, because that is
how a part in a neighbouring project ends up in an assembly without anyone noticing.
The first file of that name the search reaches is the one SOLIDWORKS opens, so `check`
stops there too, even when the right file sits further on. Each reference that is not
found inside the project is listed:

| Result | What it means |
|---|---|
| outside | found only outside the project: in the library, in another project, or elsewhere |
| to confirm | found only by its name in a folder above the document, where SOLIDWORKS may not look; open the assembly in SOLIDWORKS to confirm |
| Toolbox | Toolbox hardware not in the project; fine when SOLIDWORKS loads Toolbox from its own folder |
| missing | not found where SOLIDWORKS looks; a file of that name elsewhere in the project or the library is named after it, as out of SOLIDWORKS' search |
| another document | the first file of that name the search reaches is a different document |
| ambiguous | several files could be it |

Toolbox parts found nowhere on the computer are not listed, but the summary says how
many there are: SOLIDWORKS needs them in its Toolbox to open the project.

Without a project, `check` goes through every project in the library and says which
are self-contained. Projects in the archive sections are left out.

```bash
solidseas pdm check D:\CAD\Jobs\1042 --plan
solidseas pdm check D:\CAD\Jobs\1042 --fix
```

`--plan` lists the copies that would make the project self-contained: each file found
outside, or only by a search to confirm, goes beside each document that uses it,
because the document's own folder is the only one where SOLIDWORKS looks for the
file by its name alone. A copied sub-assembly has parts of its own, and from its new
folder it may not find them where it did before, so the plan also looks at each copy
from where it will be and adds what it needs beside it, and again for those, until
nothing more is needed (at most 10 rounds). Each copy in the plan says which round
added it and which document needs it, and anything the plan cannot place (not
found, another document of that name in the way, or past the last round) is listed.
`--fix` makes the whole set of copies at once and checks the project again. A copy
is always a new file. When a file of that name is already
there, nothing is copied and `check` says why. A file copied from the library is
remembered as a copy of that library item, so `pdm library updates` can tell you
when the library part changes. Add `--copy-toolbox` when this installation does not
load Toolbox parts from their own folder and they should be copied too.

Missing files and other documents of the same name cannot be fixed by a copy. Open
the assembly in SOLIDWORKS to point it at the right file.

## The library of common parts

Parts used in many projects, such as hardware or standard brackets, can live once in
the library's `Library` section, each with an item number and a description. A
project never points into the library: using a part copies it into the project, and
the vault remembers which version went where.

```bash
solidseas pdm library candidates
```

`candidates` lists parts and assemblies whose identical content sits in two or more
projects, the most widely shared first. Toolbox parts and parts the library already
holds are left out. Only files that share a size with another file are read, so it
is quick on a large library.

```bash
solidseas pdm library add D:\CAD\Jobs\1042\bolt.SLDPRT -d "M6 x 20 bolt"
solidseas pdm library add D:\CAD\Library\Hardware\nut.SLDPRT --item NUT-M6
solidseas pdm library list
```

`add` copies the file into the `Library` folder and makes it a library item. The
file you named is not changed. A file of that name already in `Library` is never
replaced. A file that already sits in the library section is made an item where it
is. Items are numbered `SS-00001`, `SS-00002` and so on, unless you give a number
with `--item`. `list` shows every item with its current version and how many
projects have a copy.

```bash
solidseas pdm library use SS-00001 D:\CAD\Jobs\1050
solidseas pdm library use SS-00001 D:\CAD\Jobs\1050 --to parts\hardware
```

`use` copies the item's current version into the project's top folder, where
SOLIDWORKS finds it from any folder below, or into the folder `--to` names. When the
project already has a file of that name, nothing is copied. In SOLIDWORKS, insert
the part from the project's copy, not from the `Library` folder.

```bash
solidseas pdm library updates
solidseas pdm library update D:\CAD\Jobs\1050 SS-00001
```

`updates` lists the copies whose library item has changed since they were made, and
the copies that were edited in their project. `update` replaces the project's copy
with the item's current version. The copy is kept as a version first, so `pdm log`
and `pdm restore` can bring it back. A copy that was edited in the project is not
replaced unless you add `--force`.

```bash
solidseas pdm library edit SS-00001 -d "M6 x 20 bolt, zinc"
solidseas pdm library edit SS-00001 --number BOLT-M6-20
```

`edit` changes an item's description, its number, or both. The number it had stays
with it as an alias: `SS-00001` still finds the item, the copies made under it stay
linked to it, and no other item can take it. `list` shows each item's earlier
numbers. The change is kept as a new record beside the item's own, which is never
rewritten, like the rest of the vault. Run from outside the library, name a folder in
it after the options or before them: `pdm library edit SS-00001 -d "M6 bolt" D:\CAD`.

## Rename a file and the references to it

A SOLIDWORKS assembly or drawing stores the full path of every file it uses. Rename a
part in Explorer and every document that uses it opens with the part missing. These
commands rename the file and have SOLIDWORKS change the stored paths too. They need
SOLIDWORKS on this computer and the CAD Bridge (see
[Extensions](../EXTENSIONS.md)); without them they still show what they would do.
This part is newer than the rest of the PDM and has not yet been run against
SOLIDWORKS: keep a backup and try it on a copy of a project first.

```bash
solidseas pdm rename D:\CAD\Jobs\1042\bracket.SLDPRT "bracket arm.SLDPRT"
solidseas pdm rename D:\CAD\Jobs\1042\bracket.SLDPRT "bracket arm.SLDPRT" --apply
```

Without `--apply` nothing changes: it lists every document in the library that uses
the file, the reference each one stores and what it would store, and the documents
it could not read. It also lists references that point nowhere today and name the
new name, which the rename may let SOLIDWORKS find. With `--apply` it:

1. stops if SOLIDWORKS has any of those files open (close them there first);
2. keeps every file it will touch as a version;
3. starts a hidden SOLIDWORKS of its own (your own SOLIDWORKS is left alone);
4. renames the file;
5. has SOLIDWORKS change the reference in each document, and reads each one back to
   check that it now names the new file and that nothing else changed;
6. checks in what it did, with a note.

If anything fails, it puts everything back as it was, from the versions it kept, and
says what failed and what it put back. A file that no document uses is renamed without
SOLIDWORKS.

To change one reference in one document, without renaming anything:

```bash
solidseas pdm repath D:\CAD\Jobs\1042\frame.SLDASM bracket.SLDPRT D:\CAD\Jobs\1042\parts\bracket.SLDPRT --apply
```

The second argument is the reference as `solidseas references` or `pdm check` shows
it, or just its file name when only one reference has that name. The new file must
exist and be the same kind of document.

Add `--solidworks C:\...\SLDWORKS.exe` when SOLIDWORKS is not in its usual folder.

### Names garbled when an archive was unpacked

Files from an archive made on a Russian Windows often come out with names like
`äÑΓá½∞.SLDPRT` in place of `Деталь.SLDPRT`: the archive stored the name in an old
code page, and the program that unpacked it read it as another.

```bash
solidseas pdm names D:\CAD\Jobs\1042
solidseas pdm names D:\CAD --write-plan D:\rename-plan.csv
solidseas pdm rename --plan D:\rename-plan.csv --library D:\CAD
solidseas pdm rename --plan D:\rename-plan.csv --library D:\CAD --apply
```

`names` changes nothing. For each garbled name it shows the name on disk and the name
it came from, each with its character codes, and how it was read back (for example
"cp866 read as cp437"). It suggests a name only when the bytes convert back exactly
and the result reads as a name. When two readings are possible it picks one by its
letter case, or by how the other names it looked at were garbled, and says why; when
it cannot tell, it lists both.
Names whose letters were lost when they were unpacked (often replaced by `_` or `?`)
cannot be recovered, and it says so. A recovered name that is already taken in the
folder is not planned.

`--write-plan` writes a CSV file with one row per file to rename, which opens in a
spreadsheet. Check it, delete the rows you do not want, then give it to `pdm rename
--plan`: every row is checked before anything is renamed, and the dry run shows every
document whose references will change.

## Find a project

```bash
solidseas pdm projects               # every project, most recently worked on first
solidseas pdm projects -s "acme brkt"
```

`projects` lists the library's projects with their files, when each was last worked
on (the newest change to one of its files; a check-in does not count) and how many
files have changes not checked in. `-s` keeps the projects whose name, customer or
section match the words, in any order, with letters left out if you like, best match
first. Files are looked at, never read, so it takes about as long as `status`.

## In the viewer

The Projects view, beside the folder tree, lists the same projects with a search
box, and a click opens the project. See [Projects](viewer.md#projects).

SolidSeas Desktop has a PDM menu while the opened folder lies in a library: Check
In (with the note, revision and state, after listing what changed), Changes,
Check Project, Library of Common Parts, Restore Version, which puts back the
version chosen on the History tab, Deleted Files, which lists the files deleted
from the chosen folder that have versions and puts one back, and Automatic
Snapshots, the setting above. The History tab lists a library file's
versions, each with the note of the check-in that stored it and its newest revision
and state; the tip on a version lists every label with its time. Outside a library the menu offers Make This
Folder a Library, which does what `pdm init` does.

Check Project's Make Copies does what `check --plan` and `check --fix` do: it
lists the copies, asks, makes them and shows the project checked again. The
Library of Common Parts window does what `pdm library` does: it lists the items
with a search box, and Use in Project, Show Copies, Update Copies, Edit and Add
to Library work on the chosen item. Its Candidates tab lists the parts that several
projects share. A file in the list that is not an item yet has Add to the
Library on its right-click menu. See [The PDM menu](viewer.md#the-pdm-menu).

## What SolidSeas writes

Only the library's own `.solidseas` folder (with the automatic snapshots, when you
turn them on), the file a restore puts back, the copies that `library add`,
`library use`, `library update` and `check --fix` make, the files
`pdm rename --apply` renames and the plan `pdm names --write-plan` writes. The only
thing SolidSeas ever removes is an automatic snapshot its rule no longer keeps.
Each file is written under a temporary name and then renamed, never through a link.
A copy never replaces a file, except that `library update` replaces a copy it made
itself, after keeping it as a version. SolidSeas never changes the paths stored
inside a SOLIDWORKS document itself: with `pdm repath --apply` and `pdm rename
--apply`, SOLIDWORKS changes them, after SolidSeas has kept each document as a
version. The vault is plain JSON and content files, so a backup of the library
folder is a backup of its history, and it moves with the library.

Every command takes `--json` and prints one `pdm_result` document, described in
[API.md](../API.md).

## Read the history from another program

The REST service and the MCP server can answer from a library too, read-only, when
you start them with `--pdm`:

```bash
solidseas serve --root jobs=D:\CAD\Jobs --pdm
solidseas mcp --root jobs=D:\CAD\Jobs --pdm
```

They then answer what `status`, `log`, `show` and `deleted` print, the recent
check-ins and `pdm check`'s findings for a project, for the library that holds each
root (the root
itself, a folder above it or one inside it). Every path in an answer is relative to the
root, and the history of files outside the root is left out. The routes are off unless
you ask for them, because they send your check-in notes and the facts of earlier
versions, deleted files included, to whoever holds a token or uses the app. The routes
and their answers are in [API.md](../API.md) (8.6 and 5.21), and the MCP tools in
[MCP.md](../MCP.md).
