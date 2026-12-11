# PDM: a history, a parts library and self-contained projects

SolidSeas manages a library folder of CAD projects the way a small PDM does. It keeps
every version of every CAD file, with a note for the versions you check in. It keeps a
library of common parts and copies them into projects rather than letting projects
point at them. It also checks that each project holds every file it references. All
of it works without SOLIDWORKS running, because SolidSeas reads the files itself.

This document is the design. The user guide (`docs/guide/pdm.md`) covers how to use
it.

Status: steps 1 to 5 of section 8 are built (provisional, `solidseas.pdm`,
`docs/API.md` 3.29): the vault, check-in, scan, status, log, show, diff, restore and
the list of deleted files, `pdm check` with `--plan` and `--fix`, and the library of
common parts, on the command line. Candidates are found from file sizes and the vault's newest versions,
not from the folder catalog. The viewer's part (step 4) is built too: the History
tab, the PDM menu, the Library of Common Parts window and Check Project's Make
Copies (`solidseas_app/viewer/pdmaction.py` and `pdmlibrary.py`). So is step 5:
`serve --pdm` and `mcp --pdm` answer status, logs, versions, check-ins, the
self-contained check and the deleted files, read-only (`docs/API.md` 8.6). Automatic
snapshots, with their retention rule and `pdm prune`, are built too (section 3.1).

## 1. What it is for

- **History.** Every CAD file in the library has a history. You check files in with a
  note when a change matters, and a scan records any other saved change automatically,
  so a file saved in SOLIDWORKS and never checked in still has its earlier versions.
  Any version can be opened, compared with another, or restored.
- **Self-contained projects.** No project references a file outside its own folder. A
  part used by two unrelated projects is copied into each, and `pdm check` lists every
  reference that leaves its project, including one that SOLIDWORKS' search would find
  in a neighbouring project.
- **A library of common parts.** Parts used in many projects live once in the library
  section, with an item number and a description. Using one copies it into the
  project, and the vault remembers where the copy came from. When the library part
  changes, `pdm library updates` lists the projects whose copy is behind.

## 2. Decisions

| Decision | Choice | Why |
|---|---|---|
| Adopt a PDM product or build one | Build into SolidSeas | The open PLM products either reach SOLIDWORKS only through a client that needs it running (Odoo PLM, whose CAD connector is not open source), are not free for production (Aras), or are no longer maintained (DocDokuPLM, OpenPLM). Daily use here must work while the SOLIDWORKS seat is elsewhere. |
| Version engine | SolidSeas' snapshot store (`docs/VERSIONS.md` 4), one store for the whole library | It is content-addressed, so a part shared by 10 projects is stored once. Records are never rewritten, so it needs no lock and no server, and a backup is a plain copy of new files. It needs nothing installed on the PC. Git with LFS was the runner-up. It would need a newer Git, about twice the disk space, one repository per project, and changes to the project folders that are already Git repositories (whose history SolidSeas reads as it is, `docs/VERSIONS.md` 3). |
| What is tracked | CAD documents: SOLIDWORKS, STEP, IGES, Parasolid, STL, 3MF and the other formats SolidSeas lists, plus drawings' PDF and DXF exports | Pictures, archives and videos are most of the bytes and seldom change. The backup covers them. `vault.json` can add kinds. |
| Names that start with a dot | Tracked, except the folders tools keep for themselves (`pdm.settings.TOOL_FOLDERS`: `.solidseas`, `.git`, `.svn`, `.Trash` and the like) and `._` resource-fork files; `skip_hidden` in `vault.json` leaves out every dot name, and on Windows anything marked hidden | The real library had a project folder and 20 files whose names start with a dot (39 CAD files) that a rule against every dot name left out. A dot there is the user's naming, not a tool's. |
| Locking and check-out | None | There is one user. A check-in is a note on a version, not a gate. |
| Where data lives | `<library>\.solidseas\vault\` | It moves and backs up with the library, and paths in it are relative to the library. |

## 3. The vault

`solidseas pdm init FOLDER` makes FOLDER a library. Under it:

- `.solidseas/vault/vault.json`: the settings (format 1).
  - `sections`: the top-level folders that hold projects and how deep a project sits (default: every top-level folder is a section, and each folder directly under a section is a project).
  - `library`: the section that holds common parts (default `Library`).
  - `archive`: sections whose projects are history, not work (they are tracked but never checked for self-containment).
  - `tracked`: extra extensions to track.
  - `ignore`: glob patterns that are never tracked.
  - `auto_snapshots`: whether the library takes automatic snapshots, when, and the retention rule that removes them (section 3.1). Off by default.
- `.solidseas/vault/store/`: the snapshot store, `objects/` and `files/`, as `docs/VERSIONS.md` 4.2 describes, keyed by the path relative to the library, `marks/`, a note of the record folders each batch of versions changed (`docs/VERSIONS.md` 4.5), and `locks/`, up to 256 empty files whose first byte a check-in, scan or restore locks for a moment while it records a version (`docs/VERSIONS.md` 4.6).
- `.solidseas/vault/newest.json`: the newest version of every file, a cache that `status` reads instead of every file's records (`docs/VERSIONS.md` 4.5). It is made from the records and may be deleted at any time. It also notes a file whose modification time changed while its content did not (a copy tool, a Git checkout): the status that reads the file and finds its newest version notes the new time there, with no new version, so later ones take it as unchanged without reading it again. The note is not history, so it is kept only in the cache; it lapses when the file gets a new version, and one lost with the cache costs one more reading of the file.
- `.solidseas/vault/checkin-index.json`: a copy of every check-in record that holds up, with its size, so that `log` and the check for files checked in as gone do not open every record each time. Hourly scans write up to 8,760 records a year. It is made from the records and may be deleted at any time: an entry is used only while its record keeps its size, is checked field by field each time it is used, and is read again from its record when it does not hold up. On a generated history of 10,000 check-ins, a `log` or a `status` with a gone file took 1.4 to 1.6 s each, reading every record; with the index they take 0.13 s, after one reading of 2.5 s that makes it.
- `.solidseas/vault/checkins/<yyyy>/<time>-<id>.json`: one record per check-in. It holds the id, when, the note, an optional name for who (from the settings, empty by default), and for each file its relative path, SHA-256, size and snapshot id, with `new` when the check-in stored that version and `removed` when it recorded the file as gone. It may also carry a revision label and a state. A record names only the files it stored and the ones it records as removed, so a check-in of two changed files in a library of 20,000 stays under a kilobyte. With a revision or state it also names every unchanged file under its paths with the version it already has, so the label covers the whole set. Records written before this rule name every unchanged file in every check-in; they read the same. Records are never rewritten. A later record can supersede a label or state. A record that does not hold up (not JSON, a field that is not valid, a name that does not match its contents, or one in another year's folder) is left out, and `status` and `check` list it under `damaged_checkins` with its path and reason, so it is never skipped without a word. Nothing stops for it.

  A version's note is the note of the check-in that stored it: the earliest record that names that version with `new` true, or, when none does, the note the version was stored with. A later check-in that names the same version does not change its note. When it carries a revision or state, that is a label of the version, listed with its time and who, newest first. A later check-in with neither adds nothing to the version's history, so the old records that named every unchanged file in a whole-library check-in no longer give each file that check-in's note.
- `.solidseas/vault/library/items/<item id>.json`, `.../links/<time>-<id>.json` and `.../edits/<time>-<id>.json`: library items, the record of each copy made into a project, and the changes of an item's number or description (section 6). These are append-only like the rest.
- `.solidseas/vault/auto/`: the automatic snapshots (section 3.1), a snapshot store of their own with `objects/`, `files/` and `locks/store.lock`. It exists only once the library has taken one, and it is the only part of the vault anything is ever removed from.

Everything is plain JSON and content files. Nothing in the vault needs SQLite, so a
library may sit on a network share. The
folder catalog (`solidseas index`) is the fast index over it, and a vault can be read
with the catalog cleared.

### 3.1 Automatic snapshots

A library can keep a copy of each tracked file that changed without anyone checking it
in: at each catalog scan (`solidseas index`, or the viewer's index of the folder), at
each save the viewer notices of the file it shows, or both. It costs disk space nobody
asked for, so it is off until the library is set to take them, with `pdm
auto-snapshots --on` or the viewer's PDM > Automatic Snapshots.

`vault.json`'s `auto_snapshots` holds the setting:

| Field | Default | Meaning |
|---|---|---|
| `on` | `false` | Take automatic snapshots at all. |
| `when` | `both` | `scan`, `save` or `both`. |
| `keep` | `10` | Keep the newest N automatic snapshots of each file. Ten saves cover a working session on a part, enough to step back through an afternoon. |
| `keep_days` | `14` | Also keep every one younger than D days. Two weeks always cover the whole of last week, whatever day it is now. |
| `max_mb` | `5120` | Then remove the oldest of the rest until the automatic snapshots' own copies take at most this many MB (1 MB is 1,048,576 bytes; 0 means no cap). 5 GB bounds the worst case, a large assembly saved all day, on a drive that also holds the library. |

What is taken. A file is taken when its content differs from both its newest version
in the vault and its newest automatic snapshot. A file whose size and modification time
match either is not read at all; any other is hashed. A catalog scan takes the files of
each library that holds one of its roots, below that root; a library that lies below a
scanned root is not covered by that scan. The scans `solidseas serve` runs take none,
since the service never writes to a library. The viewer notices a save by looking at
the shown file's size and modification time every two seconds, and takes it once a
change has held still for one more look. Files that do not fit under the size cap are
left out with `size_cap` and taken at a later round.

Where they go. Automatic snapshots are kept in `.solidseas/vault/auto/`, a store of
their own whose records are marked `auto` with what took them. Nothing is written to
the vault's store and no check-in is written, so `pdm status` still lists the file as
changed and a check-in stores it as usual. A copy whose content the vault already holds
is not made: the snapshot is read from the vault's copy.

How they read. `pdm log`, `show`, `diff` and `restore`, the History tab and the
read-only service list them among the vault's versions by time, numbered in one
sequence and marked `automatic` (`scan` or `save`). A version's number can change when
a prune removes an older automatic snapshot; its id never does.

What retention removes. The rule keeps an automatic snapshot that is among the `keep`
newest of its file or younger than `keep_days`. Then, while the store's own copies take
more than `max_mb`, the oldest of the rest go first. Every round that takes a snapshot
applies the rule, and `pdm prune` applies it on demand. It never removes:

- anything in the vault's store: a check-in's version, a scan's, the version a restore
  stores first, or one with a revision or state;
- the newest version of a file, when that is an automatic snapshot;
- a copy that a kept automatic snapshot names, or that a record it cannot read might
  name. While any record cannot be read, no copy is removed and `pdm prune` says so.

A copy the vault also holds intact is removed from the automatic store, since the
snapshot reads the vault's. Applied, a prune removes the records first and flushes
them, then the copies, so a crash leaves at most copies no record names, which the next
prune removes.

Locks. Taking automatic snapshots and applying a prune hold the store's one lock,
`auto/locks/store.lock`, as the vault's shard locks are held (`docs/VERSIONS.md` 4.6),
so a prune never removes a copy a round has just found and is about to name. A lock
still held after 30 s fails with `busy` (rule `store_locked`). A check-in, scan or
restore never takes this lock and never waits for a prune, since they write nothing a
prune removes. A dry run takes no lock.

## 4. Commands

| Command | What it does |
|---|---|
| `pdm init FOLDER` | Make FOLDER a library: writes `vault.json` and an empty store. Changes nothing else. |
| `pdm status [PATH]` | Tracked files that are new, changed since their newest version, or gone, for the library, a project or a folder. A deleted folder can be named while the vault holds files below it: they are gone. |
| `pdm checkin PATH... -m NOTE [--revision R] [--state S] [--list-unchanged]` | Store a version of each changed file under PATH and write one check-in record (section 3). Unchanged files are counted and not stored again; `--list-unchanged` lists them in the output. Nothing is written when nothing changed and no label is given. |
| `pdm scan [PATH]` | Store a version of every changed tracked file, as an automatic check-in with no note. Safe to run on a schedule. |
| `pdm log FILE` | The file's versions, newest first, each with the note of the check-in that stored it and its revision and state labels (section 3). Git history is included when the file sits in a Git repository. |
| `pdm show FILE VERSION` and `pdm diff FILE A B` | One version's facts, or what changed between two (`docs/VERSIONS.md` 5 and 6). |
| `pdm restore FILE VERSION [--as NAME]` | Put a version back. The current file is stored as a version first. Without `--as` it replaces the file. With `--as` it writes a new file in the same folder; a name that starts with a dot is allowed, a name the vault never tracks (`._x`, or any dot name with `skip_hidden`) is refused. A folder deleted with the file is made again. |
| `pdm deleted [PATH]` | Tracked files gone from disk that have versions, for the library, a folder (which may be deleted itself) or one file: each with its newest version, when that was stored, and when a check-in recorded it as gone, if one has. Reads only the vault's indexes; `pdm restore FILE latest` puts one back. |
| `pdm check [PROJECT]` | References that leave the project, are missing, or are ambiguous (section 5). |
| `pdm projects [PATH] [-s TEXT] [--limit N]` | The projects, most recently worked on first (the newest change to one of their files; a check-in does not count), with their file count and how many files changed since their newest version. `-s` keeps those whose name, section or path match every word, in any order, letters may be left out, best first (`pdm.search`). The viewer's Projects view shows the same. |
| `pdm library ...` | `candidates`, `add`, `list`, `use`, `updates`, `update`, `edit` (section 6). |
| `pdm auto-snapshots [PATH] [--on \| --off] [--when scan\|save\|both] [--keep N] [--keep-days D] [--max-size MB]` | The automatic snapshot setting and what they hold (how many, of how many files, the space their copies take). The options change `vault.json`'s `auto_snapshots` and nothing else (section 3.1). |
| `pdm prune [PATH] [--apply]` | The automatic snapshots the retention rule removes, each with why, and the bytes that frees. A dry run unless `--apply`, which removes them and ends with exit code 4 when something could not be removed. |

Every command takes `--json`, the same envelope as the rest of the command line.
`checkin` and `scan` end with exit code 4 when a file could not be stored or a folder
could not be looked at (`failed`, or `skipped` for a reason other than a link), and
`status` when a folder or file could not be looked at; everything else is still
stored or reported. A scheduled scan that left something out is then not taken for
a good one.

## 5. Self-contained check

For each SOLIDWORKS document in a project, every reference is resolved in the
order the SOLIDWORKS help topic "Search Routine for Referenced Documents" gives
(`resolve_references(search="documented")`), taking each document as the one
opened:

1. the document's own folder: the bare name, then the stored folder's tails under
   it, shortest first (`p.SLDPRT`, `xx\p.SLDPRT`, `yy\xx\p.SLDPRT`);
2. each folder above it in turn, with tails of one or more components only: the
   bare name is not tried there;
3. the stored path.

There is no step for the old position relative to the document: a file there is
found only when the climb reaches the folder the two share. The climb continues
past the project folder to the drive root, because that is where a reference leaks
into a neighbouring project. Nothing of this has been tried in SOLIDWORKS itself
yet (bead SolidSeas-bx4q): the order is the help topic's worked example. A
reference that only the bare name in a folder above the document finds is reported
on its own, for the user to confirm in SOLIDWORKS.

The first file the search reaches decides. When it was made as another document (its
stored creation time differs), the reference is a different document and the search
does not go on past it, even when a later step would find the right file: that is the
file SOLIDWORKS would open. A file with no stored creation time to compare, such as an
import source, counts as found. SolidSeas' name index, which finds a file of that name
anywhere under the project or the library, is not part of this search: a file only it
finds leaves the reference missing (or Toolbox, for a Toolbox part), and is listed in
the finding's `candidates`.

A result is one of these:

- **ok**: found inside the project.
- **outside**: found only outside the project. The finding names the folder and whether it is the library, another project or elsewhere.
- **needs confirmation**: found only as the bare name in a folder above the document, a search SOLIDWORKS may not make. Confirm by opening the assembly in SOLIDWORKS. It counts as a problem, and the plan copies the file beside the document.
- **toolbox**: Toolbox hardware. This is reported, and it is ok when the installation loads Toolbox from its own folder. The ones found nowhere are counted on their own (`toolbox_not_found`), so a summary can say SOLIDWORKS needs them in its Toolbox.
- **inside the parent**: a virtual component, or one stored inside its assembly (an imported STEP assembly). An imported component whose stored name has no folder is looked for on disk first, by the same search, and is inside the parent only when no file of that name with its stored creation time is found.
- **missing**: not found where SOLIDWORKS looks. A file of that name that the search does not reach, elsewhere in the project or in the library, is listed in `candidates`.
- **different document**: the first file of that name the search reaches has another identity (stored creation time): it is another document.

A part's own external files (base part, mirrored part, in-context assembly, import
source) are checked like an assembly's components. `pdm check --plan` lists the
copies that would make a project self-contained without making them, and
`pdm check --fix` makes them: each copy goes beside each document that refers to the
file (once per folder), because the document's own folder is the only one where
SOLIDWORKS tries the bare name. Each copy is a new file in the project, never one
over an existing file, and is recorded as a library link when its source is a
library item.

The plan runs to closure (`plan_copies`, bead SolidSeas-lu3y.18). A copy that is a
document, such as a sub-assembly, has references of its own, and from its new folder
the search may not find them where it found them from the source's folder: on a real
library 6 of 20 copies were sub-assemblies whose parts were then found only by the
bare name one folder above. So each planned copy is read from its source and its
references are searched for as if it already sat at its destination, by the same
documented search, over the real files plus every copy planned so far (a planned
copy counts as a file at its destination with its source's identity). What it needs
is planned beside it in the next round. Rounds repeat until one adds nothing, at most
10 (`MAX_ROUNDS`). Each copy records its `round` (1 for the project's own documents)
and its `referenced_by`, which from round 2 on are planned copies at their
destinations; conflicts carry their round too. A reference of a planned copy that no
copy can place is listed in `unplaced` with a reason: `missing`,
`different_document` or `ambiguous` (the check's result from the copy's
destination), `unreadable` (the source could not be read) or `round_limit` (a copy
would be needed past the last round). `pdm check --fix` makes the whole set and
checks the project again.

The project's own documents are searched again too (bead SolidSeas-lu3y.22). A
document whose reference was missing, or found further away, may reach one of the new
copies first once they are made. So after each round, every project document that
refers to a file of the name of a copy planned in that round is searched again, by
the same search over the real files plus the planned copies, and only the references
whose result changes are acted on. One that now finds a copy only as the bare name in
a folder above gets a copy of its own beside the document in the next round, under
the same round limit. One that now reaches a copy made as another document is listed
in `unplaced` as `different_document`, with the project document as both its
`document` and its `source`.

## 6. The common-parts library

- `pdm library candidates` lists documents whose identical content sits in two or more projects, most widely shared first. Toolbox parts and parts already in the library are excluded.
- `pdm library add FILE [--item N] [--description D]` copies the file into the library section as a library item and stores its first version. The source file is not changed. Item numbers are given or made up in sequence (`SS-00001`).
- `pdm library use ITEM PROJECT [--to SUBFOLDER]` copies the item's current version into the project (the project's root folder by default, where SOLIDWORKS' search finds it from any folder below) and writes a link record. A file of that name that already exists in the project is never replaced. The command stops and says so instead.
- `add` and `--to` follow the vault's rule for names that start with a dot (section 2): a file below a folder such as `.old` can be added, and `--to` may name one; a tool's folder, such as `.git`, is refused (`path_refused`, rule `hidden`), and with `skip_hidden` so is every dot name.
- `pdm library updates` lists links whose library item has a newer version than the copy, and copies that were edited in the project since they were made.
- `pdm library update PROJECT ITEM` replaces the project's copy with the item's current version. It stores the current copy as a version first, and it refuses when the copy was edited in the project unless `--force` is given.
- `pdm library edit ITEM [--number N] [--description D]` changes an item's number or description by writing an edit record that names the item by the number its item record has; the item record itself is never rewritten. The edits apply oldest first. The numbers an item had stay its aliases: they still find it, so link records made under an old number keep their item, and no other item can be given one (an item may take back its own). An edit that would give an item a number another item has or had, or that names no item, is skipped when the records are read, like any record that does not hold up.

In SOLIDWORKS, insert a library part from the project's own copy, not from the
library folder. `pdm check` reports a reference into the library as **outside**.

## 7. What it writes

The PDM writes only where you ask it to:

- its own `.solidseas` folder in the library, including the automatic snapshots when
  the library is set to take them (section 3.1);
- the file a restore puts back;
- the copies `library add`, `library use`, `library update` and `check --fix` make.

Each write goes through a temporary name and a rename, never through a link, and
never over a file without storing that file as a version first. The only removals are
a prune's, of automatic snapshots alone, never through a link. A copy never replaces
a file SolidSeas did not make for that purpose. It never edits the paths stored
inside a SOLIDWORKS document. Only SOLIDWORKS does that, when it saves.

## 8. Order of work

1. The vault, check-in, scan, status, log and restore on the command line.
2. The self-contained check, with a part's external files and imported components resolved correctly.
3. The library: candidates, add, use, updates.
4. In the viewer: a History tab, a PDM menu (Check In, Status, Check Project, Restore), and a Library panel.
5. Read-only REST routes and Connector tools for history and status.
6. Backup of the vault to a server (a later phase, chosen by the user).

## 9. Not decided

- Whether to re-save older documents in SOLIDWORKS 2024. A re-save rewrites the stored paths and converts the file for good.
- Where the library lives besides the PC.
