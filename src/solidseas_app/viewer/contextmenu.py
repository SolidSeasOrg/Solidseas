"""The SolidSeas submenu of File Explorer's right-click menu: which entries each file type
has, what the viewer checks before it runs one, and the installer's registry entries.

The installer adds a submenu, SolidSeas (SolidSeas Lite for SolidSeas Viewer Lite), to the
classic right-click menu of every file type the viewer reads (on Windows 11 it is under
Show more options). Each entry starts the viewer with one of the options of
:data:`ENTRIES` and the file, ``SolidSeasViewer.exe --print "C:\\Parts\\bracket.sldprt"``.
Open hands the file to the viewer that is already running (:mod:`.handoff`), which lists
its folder and selects it (:mod:`.contextactions`); each of the others runs its job in a
process of its own with no viewer window, through the code of the viewer's own command
(:mod:`.quickjob`).

Which entries a type has is decided here from what the viewer's commands accept, by its
extension, so the menu and the viewer agree (:func:`actions_for`):

* **Open**: every format the viewer reads (:mod:`solidseas.formats.registry`), except
  ACIS text, which the ACIS reader refuses (:data:`.filetypes.NOT_READ`). IGES and BREP,
  which only the OCCT backend extension reads, are in the full edition's menu, where the
  viewer then says what they need when the extension is off, and not in Lite's, which
  has no extensions.
* **3D Print** and **Export STL**: every part or assembly the viewer reads, as 3D Print
  and Export for 3D Printing take them; not a drawing.
* **Export STEP**: the formats File > Export STEP writes from
  (:data:`.printing.STEP_SOURCES`).
* **Make Drawing**: SOLIDWORKS parts and assemblies, and the formats drawings are made of
  (:data:`solidseas.drawing.source.MODEL_FORMATS` and ``MESH_FORMATS``), but an assembly
  of another format.
* **Copy BOM**: SOLIDWORKS assemblies, the documents with a BOM tab.

The file types with the same entries share one key of entries in the registry
(:data:`GROUPS`), so each set is written once. :func:`iss_text` writes
``packaging/ContextMenu.iss``, which ``packaging/SolidSeas.iss`` includes, and
``tests/test_installer.py`` checks that the file in the repository is what it writes:
``python scripts/write-context-menu.py`` writes it again after a change here.
:func:`registry_problems` checks an installed menu, for the release workflow
(``scripts/check-context-menu.py``).

Nothing here imports Qt.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Entry:
    """One entry of the submenu: the ``action`` its request names, the viewer's command-line
    ``option`` that asks for it, its ``text`` in File Explorer's menu, its registry ``key``
    (the entries are shown in the order of their keys' names), and what it does, said in a
    refusal: SolidSeas cannot ``doing`` the file."""

    action: str
    option: str
    text: str
    key: str
    doing: str


ENTRIES = (
    Entry("open", "--open", "Open", "10open", "open"),
    Entry("print", "--print", "3D Print", "20print", "3D print"),
    Entry("export-step", "--export-to-step", "Export STEP...", "30step", "export as STEP"),
    Entry("export-stl", "--export-to-stl", "Export STL...", "40stl", "export as STL"),
    Entry("drawing", "--make-drawing", "Make Drawing", "50drawing", "make a drawing of"),
    Entry("copy-bom", "--copy-bom", "Copy BOM", "60bom", "copy the BOM of"),
)
ACTIONS = tuple(e.action for e in ENTRIES)
BY_ACTION = {e.action: e for e in ENTRIES}

# The keys of entries the registry holds, by the entries they have. A new set of entries needs
# a name here: iss_text refuses one it cannot name.
GROUPS = {
    ACTIONS: "Assembly",
    ("open", "print", "export-step", "export-stl", "drawing"): "Part",
    ("open", "print", "export-stl", "drawing"): "Model",
    ("open", "print", "export-stl"): "Shape",
    ("open",): "Document",
}

# Extensions whose documents are assemblies, as far as the name tells.
ASSEMBLY_EXTENSIONS = frozenset({".sldasm", ".ad_asm"})
DRAWING_EXTENSIONS = frozenset({".slddrw"})

# The registry names of each edition: the submenu's verb key and its text, and the prefix of
# the keys of entries (SolidSeas.Menu.Part). Lite's differ, so both editions installed side
# by side show two submenus, each starting its own program.
VERB = {False: "SolidSeas", True: "SolidSeasLite"}
MENU_TEXT = {False: "SolidSeas", True: "SolidSeas Lite"}
MENU_KEY = {False: "SolidSeas.Menu", True: "SolidSeasLite.Menu"}
EXE = {False: "SolidSeasViewer.exe", True: "SolidSeasViewerLite.exe"}
ISS_PATH = os.path.join("packaging", "ContextMenu.iss")


def actions_for(extension: str, *, lite: bool) -> tuple[str, ...]:
    """The actions of the submenu of files with ``extension`` (``.sldprt``, any case), in
    the order of :data:`ENTRIES`; () for a type that has no submenu."""
    from solidseas.drawing.source import MESH_FORMATS, MODEL_FORMATS
    from solidseas.formats import registry

    from .filetypes import NOT_READ
    from .printing import STEP_SOURCES

    ext = extension.lower()
    spec = registry.by_extension(ext)
    if spec is None or spec.reader is None or ext in NOT_READ:
        return ()
    if spec.backend is not None:  # read only through an extension, which Lite does not have
        return () if lite else ("open",)
    if ext in DRAWING_EXTENSIONS:
        return ("open",)
    assembly = ext in ASSEMBLY_EXTENSIONS
    solidworks = spec.id == registry.SOLIDWORKS
    actions = ["open", "print"]
    if spec.id in STEP_SOURCES:
        actions.append("export-step")
    actions.append("export-stl")
    if solidworks or spec.id in MESH_FORMATS or (spec.id in MODEL_FORMATS and not assembly):
        actions.append("drawing")
    if solidworks and assembly:
        actions.append("copy-bom")
    return tuple(actions)


def extensions(*, lite: bool) -> tuple[str, ...]:
    """Every extension that has a submenu, in the registry's order."""
    from solidseas.formats import registry

    out = []
    for spec in registry.FORMATS.values():
        for ext in spec.extensions:
            if actions_for(ext, lite=lite):
                out.append(ext)
    return tuple(out)


def groups(*, lite: bool) -> list[tuple[str, tuple[str, ...], tuple[str, ...]]]:
    """The keys of entries: ``(name, actions, extensions)`` for each set of entries some
    type has, in the order of :data:`GROUPS`. ``ValueError`` for a set :data:`GROUPS`
    does not name."""
    found: dict[tuple[str, ...], list[str]] = {}
    for ext in extensions(lite=lite):
        found.setdefault(actions_for(ext, lite=lite), []).append(ext)
    unnamed = [a for a in found if a not in GROUPS]
    if unnamed:
        raise ValueError(f"name these sets of entries in contextmenu.GROUPS: {unnamed}")
    return [(name, acts, tuple(found[acts])) for acts, name in GROUPS.items() if acts in found]


def group_of(extension: str, *, lite: bool) -> str | None:
    """The name of the key of entries the submenu of ``extension`` names, or None."""
    acts = actions_for(extension, lite=lite)
    return GROUPS.get(acts) if acts else None


def refusal(action: str, path: str, *, lite: bool) -> str | None:
    """Why the viewer does not run ``action`` on ``path`` as asked from the right-click
    menu, said for the person; None when it goes ahead. The path must be absolute, name a
    file that is there, and be of a type whose submenu has the entry: the same rules as
    the menu, so a request made by hand is held to them too."""
    entry = BY_ACTION.get(action)
    if entry is None:
        return f"SolidSeas has no command {action!r}."
    if not os.path.isabs(path):
        return f"SolidSeas cannot {entry.doing} {path}: the right-click menu gives a file's full path."
    name = os.path.basename(path) or path
    if os.path.isdir(path):
        return f"SolidSeas cannot {entry.doing} {name}: it is a folder.\n\n{path}"
    if not os.path.isfile(path):
        return f"SolidSeas cannot {entry.doing} {name}: there is no file there now.\n\n{path}"
    ext = os.path.splitext(path)[1].lower()
    if action not in actions_for(ext, lite=lite):
        shown = ext.lstrip(".").upper() or "these"
        what = entry.text.rstrip(".")
        if not actions_for(ext, lite=lite):
            return f"SolidSeas cannot {entry.doing} {name}: it does not read {shown} files."
        return f"SolidSeas cannot {entry.doing} {name}: {what} is not offered for {shown} files."
    return None


# --------------------------------------------------------------------------- the installer
def _quoted(text: str) -> str:
    """``text`` as an Inno Setup parameter value: in double quotes, each one inside doubled."""
    return '"' + text.replace('"', '""') + '"'


def _line(subkey: str, *, name: str | None = None, data: str | None = None, flags: str, tasks: str) -> str:
    parts = ["Root: HKA", f"Subkey: {_quoted(subkey)}"]
    if name is None:
        parts.append("ValueType: none")
    else:
        parts += ["ValueType: string", f"ValueName: {_quoted(name)}", f"ValueData: {_quoted(data or '')}"]
    parts += [f"Flags: {flags}", f"Tasks: {tasks}"]
    return "; ".join(parts)


ISS_HEADER = """\
; The SolidSeas submenu of File Explorer's right-click menu, included by SolidSeas.iss.
;
; Written by scripts\\write-context-menu.py from src\\solidseas_app\\viewer\\contextmenu.py,
; which decides the entries of each file type from what the viewer's commands accept. Do
; not edit it by hand: tests\\test_installer.py checks that it is what the code writes.
;
; Every key is under HKA: HKCU\\Software\\Classes for an install for the current user, the
; machine's Software\\Classes for one for all users. For each group of file types with the
; same entries, a key of entries, {#MenuKey}.<group>\\shell\\<entry>, holds each entry's
; text and its command; each file type's
; SystemFileAssociations\\<.ext>\\shell\\{#MenuVerb} is the submenu, which names that key in
; ExtendedSubCommandsKey. No ProgID, default verb, OpenWithProgids entry or association is
; touched, so a double-click opens the file as it did before.
;
; With the contextmenu task (on unless left out, /MERGETASKS="!contextmenu"), the keys are
; written and the uninstaller removes them (uninsdeletekey), and the two keys above each
; submenu when nothing else is left in them (uninsdeletekeyifempty). Without it, the keys an
; earlier install wrote are removed.
"""


# Lite has no hand-off (it carries no QtNetwork), so Open for each of several selected files
# would open a window each: its submenu and entries are offered for one file only.
ONE_FILE = "Single"


def _one_file_only(key: str, tasks: str) -> list[str]:
    """Lite's ``MultiSelectModel`` line for the verb ``key``, in an ``#ifdef Lite`` block."""
    return [
        "#ifdef Lite",
        _line(key, name="MultiSelectModel", data=ONE_FILE, flags="uninsdeletekey", tasks=tasks),
        "#endif",
    ]


def iss_text() -> str:
    """The text of ``packaging/ContextMenu.iss``: the ``[Registry]`` entries of both
    editions, Lite's names coming from the ``#define`` lines of ``SolidSeas.iss`` and the
    file types only the full edition has in an ``#ifndef Lite`` block."""
    full = {name: (acts, exts) for name, acts, exts in groups(lite=False)}
    lite = {name: (acts, exts) for name, acts, exts in groups(lite=True)}
    if any(name not in full or full[name][0] != acts for name, (acts, _e) in lite.items()):
        raise ValueError("Lite's groups must be the full edition's, with fewer file types")
    on, off = "contextmenu", "not contextmenu"
    exe = '"{app}\\{#AppExe}"'
    out = [ISS_HEADER, "[Registry]"]
    removed: list[tuple[str, bool]] = []  # (a key the task's absence removes, in Lite too)

    out.append("; The keys of entries, one for each group of file types.")
    for name, (acts, _exts) in full.items():
        both = name in lite
        block = []
        root = f"Software\\Classes\\{{#MenuKey}}.{name}"
        block.append(_line(root, flags="uninsdeletekey", tasks=on))
        for action in acts:
            e = BY_ACTION[action]
            key = f"{root}\\shell\\{e.key}"
            block.append(_line(key, name="MUIVerb", data=e.text, flags="uninsdeletekey", tasks=on))
            block += _one_file_only(key, on)
            block.append(
                _line(
                    f"{key}\\command",
                    name="",
                    data=f'{exe} {e.option} "%1"',
                    flags="uninsdeletekey",
                    tasks=on,
                )
            )
        out += block if both else ["#ifndef Lite", *block, "#endif"]
        removed.append((root, both))

    out.append("; The submenu of each file type.")
    for name, (_acts, exts) in full.items():
        for ext in exts:
            both = ext in lite.get(name, ((), ()))[1]
            types = f"Software\\Classes\\SystemFileAssociations\\{ext}"
            verb = f"{types}\\shell\\{{#MenuVerb}}"
            block = [
                _line(types, flags="uninsdeletekeyifempty", tasks=on),
                _line(f"{types}\\shell", flags="uninsdeletekeyifempty", tasks=on),
                _line(verb, name="MUIVerb", data="{#MenuName}", flags="uninsdeletekey", tasks=on),
                _line(verb, name="Icon", data="{app}\\{#AppExe},0", flags="uninsdeletekey", tasks=on),
                _line(
                    verb,
                    name="ExtendedSubCommandsKey",
                    data=f"{{#MenuKey}}.{name}",
                    flags="uninsdeletekey",
                    tasks=on,
                ),
                *_one_file_only(verb, on),
            ]
            out += block if both else ["#ifndef Lite", *block, "#endif"]
            removed.append((verb, both))

    out.append("; Without the task, the keys an earlier install wrote are removed.")
    for key, both in removed:
        line = _line(key, flags="deletekey", tasks=off)
        out += [line] if both else ["#ifndef Lite", line, "#endif"]
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------- an installed menu
Reader = Callable[[str, str], "str | None"]


def registry_problems(read: Reader, *, exe: str, lite: bool, installed: bool = True) -> list[str]:
    """What is wrong with the menu in one root of the registry, for the release workflow:
    ``read(subkey, value)`` gives a string value under ``Software\\Classes`` of that root
    (``""`` for the default value) or None when the key or value is not there. With
    ``installed`` every key must be there, naming ``exe``; without it none may be."""
    problems: list[str] = []
    verb, key, menu = VERB[lite], MENU_KEY[lite], MENU_TEXT[lite]
    command_of = {}
    for name, acts, exts in groups(lite=lite):
        for action in acts:
            e = BY_ACTION[action]
            command_of[(name, e.key)] = (e.text, f'"{exe}" {e.option} "%1"')
        for ext in exts:
            sub = f"SystemFileAssociations\\{ext}\\shell\\{verb}"
            want = {"MUIVerb": menu, "Icon": f"{exe},0", "ExtendedSubCommandsKey": f"{key}.{name}"}
            if lite:
                want["MultiSelectModel"] = ONE_FILE
            for value, data in want.items():
                got = read(sub, value)
                if installed and got != data:
                    problems.append(f"{sub} {value}: {got!r}, not {data!r}")
                elif not installed and got is not None:
                    problems.append(f"{sub} {value} is still there")
    for (name, entry_key), (text, command) in command_of.items():
        sub = f"{key}.{name}\\shell\\{entry_key}"
        values = [("MUIVerb", text, sub), ("", command, f"{sub}\\command")]
        if lite:
            values.append(("MultiSelectModel", ONE_FILE, sub))
        for value, data, where in values:
            got = read(where, value)
            if installed and got != data:
                problems.append(f"{where} {value or '(default)'}: {got!r}, not {data!r}")
            elif not installed and got is not None:
                problems.append(f"{where} {value or '(default)'} is still there")
    return problems


__all__ = [
    "ACTIONS",
    "BY_ACTION",
    "ENTRIES",
    "Entry",
    "GROUPS",
    "actions_for",
    "extensions",
    "group_of",
    "groups",
    "iss_text",
    "refusal",
    "registry_problems",
]


# The version of a request's message on the hand-off pipe (:mod:`.handoff`).
REQUEST_VERSION = 1


@dataclass(frozen=True)
class Request:
    """One request from the right-click menu: an action of :data:`ACTIONS` and the absolute
    path of the file it is for. It lives here, without Qt, so SolidSeas Viewer Lite, which
    carries no QtNetwork and so no hand-off, makes and runs requests too."""

    action: str
    path: str

    def message(self) -> dict:
        return {"v": REQUEST_VERSION, "action": self.action, "path": self.path}
