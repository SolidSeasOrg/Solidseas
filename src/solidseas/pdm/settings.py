"""A library's settings: ``.solidseas/vault/vault.json``, format 1 (``docs/PDM.md`` 3).

The file is plain JSON a person may edit, and it sits in a folder others may write to,
so every field is checked before it is used. A field that does not hold up is an
``invalid_argument`` error (rule ``vault_settings``) that names the field; fields this
version does not know are kept out of the way and ignored.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from ..errors import InvalidArgumentError
from ..resolve.names import component_problem

FORMAT = 1
DEFAULT_LIBRARY = "Library"
MAX_SETTINGS_BYTES = 1 << 20
MAX_DEPTH = 4
MAX_ENTRIES = 1000
MAX_PATTERN = 260
MAX_WHO = 100
_FORBIDDEN = set('/\\<>"|?*')

# Folders that tools keep for themselves, never tracked and never a section or project:
# SolidSeas' own, version control, editors, sync programs and the operating systems'
# bookkeeping. Compared ignoring case. Any other name, dot or not, is the user's.
TOOL_FOLDERS = frozenset(
    name.casefold()
    for name in (
        ".solidseas",
        ".git",
        ".hg",
        ".svn",
        ".bzr",
        ".jj",
        ".beads",
        ".vs",
        ".vscode",
        ".idea",
        ".venv",
        ".cache",
        ".Trash",
        ".Trashes",
        ".fseventsd",
        ".Spotlight-V100",
        ".TemporaryItems",
        ".DocumentRevisions-V100",
        ".AppleDouble",
        ".stfolder",
        ".stversions",
        ".dropbox.cache",
    )
)


def tool_name(name: str) -> bool:
    """Whether a file or folder of this name belongs to a tool, not the user: a folder in
    :data:`TOOL_FOLDERS`, or a macOS resource-fork file (``._name``)."""
    return name.casefold() in TOOL_FOLDERS or name.startswith("._")


@dataclass(frozen=True)
class Section:
    """A top-level folder of the library that holds projects ``depth`` folders down: 1
    when each folder directly under it is a project, 2 when projects sit one folder
    further down (``Customers/Acme/Job 12``)."""

    folder: str
    depth: int = 1

    def to_json(self) -> dict[str, Any]:
        return {"folder": self.folder, "depth": self.depth}


AUTO_WHEN = ("scan", "save", "both")
MAX_KEEP = 1000
MAX_KEEP_DAYS = 3650
MAX_SIZE_MB = 1 << 30  # a cap of a petabyte is no cap, and still fits a JSON number exactly


@dataclass(frozen=True)
class AutoSnapshots:
    """``vault.json``'s ``auto_snapshots`` (``docs/PDM.md`` 3.1): whether SolidSeas takes a
    snapshot of each changed tracked file on its own, ``when`` (at each catalog scan, at
    each save the viewer notices, or both), and the retention rule that removes them
    again. Off by default: they cost disk space the person did not ask for.

    The rule keeps an automatic snapshot that is among the ``keep`` newest of its file
    or younger than ``keep_days`` days, then removes the oldest of the rest until the
    automatic snapshots' own copies take at most ``max_mb`` MB (1 MB = 1,048,576 bytes;
    0 is no cap). It never removes anything but an automatic snapshot, nor the newest
    version of a file. The defaults: ten saves of a part are a working session to step
    back through, two weeks always cover the whole of last week, and 5,120 MB bounds the
    worst case to well under the size of a library of a few thousand parts."""

    on: bool = False
    when: str = "both"
    keep: int = 10
    keep_days: int = 14
    max_mb: int = 5120

    @property
    def at_scan(self) -> bool:
        return self.on and self.when in ("scan", "both")

    @property
    def at_save(self) -> bool:
        return self.on and self.when in ("save", "both")

    @property
    def max_bytes(self) -> int | None:
        """The cap in bytes, None when there is none."""
        return self.max_mb << 20 if self.max_mb else None

    def to_json(self) -> dict[str, Any]:
        return {
            "on": self.on,
            "when": self.when,
            "keep": self.keep,
            "keep_days": self.keep_days,
            "max_mb": self.max_mb,
        }

    @classmethod
    def from_json(cls, obj: Any) -> AutoSnapshots:
        if not isinstance(obj, dict):
            raise _bad(
                "auto_snapshots is an object with on, when, keep, keep_days and max_mb", "auto_snapshots"
            )
        default = cls()
        on = obj.get("on", default.on)
        if not isinstance(on, bool):
            raise _bad("auto_snapshots.on is true or false", "auto_snapshots")
        when = obj.get("when", default.when)
        if when not in AUTO_WHEN:
            raise _bad("auto_snapshots.when is scan, save or both", "auto_snapshots")
        values = []
        for name, top in (("keep", MAX_KEEP), ("keep_days", MAX_KEEP_DAYS), ("max_mb", MAX_SIZE_MB)):
            value = obj.get(name, getattr(default, name))
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= top:
                raise _bad(f"auto_snapshots.{name} is a whole number from 0 to {top:,}", "auto_snapshots")
            values.append(value)
        return cls(on, when, *values)


@dataclass(frozen=True)
class Settings:
    """``vault.json``. ``sections`` empty means every top-level folder is a section of
    depth 1. ``library`` is the section of common parts, ``archive`` the sections whose
    projects are history, ``tracked`` extra extensions to track (``.ext``), ``ignore``
    glob patterns never tracked (matched against the path below the library and the
    file name, ignoring case), ``who`` the name check-ins carry unless one is given and
    ``skip_hidden`` whether hidden files and folders are left out too: names that start
    with a dot, and on Windows those with the hidden attribute. Off by default, so a
    project folder or file whose name starts with a dot is tracked like any other; the
    tool folders (:data:`TOOL_FOLDERS`) are always left out. ``auto_snapshots`` is the
    automatic snapshots' setting (:class:`AutoSnapshots`), off by default."""

    sections: tuple[Section, ...] = ()
    library: str = DEFAULT_LIBRARY
    archive: tuple[str, ...] = ()
    tracked: tuple[str, ...] = ()
    ignore: tuple[str, ...] = ()
    who: str = ""
    skip_hidden: bool = False
    auto_snapshots: AutoSnapshots = AutoSnapshots()

    def to_json(self) -> dict[str, Any]:
        return {
            "format": FORMAT,
            "sections": [s.to_json() for s in self.sections],
            "library": self.library,
            "archive": list(self.archive),
            "tracked": list(self.tracked),
            "ignore": list(self.ignore),
            "who": self.who,
            "skip_hidden": self.skip_hidden,
            "auto_snapshots": self.auto_snapshots.to_json(),
        }

    def dumps(self) -> bytes:
        return (json.dumps(self.to_json(), indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    @classmethod
    def from_json(cls, obj: Any) -> Settings:
        if not isinstance(obj, dict):
            raise _bad("the settings are not a JSON object", "format")
        if obj.get("format") != FORMAT:
            raise _bad(f"not format {FORMAT}: this SolidSeas reads format {FORMAT} only", "format")
        sections_raw = obj.get("sections", [])
        if not isinstance(sections_raw, list) or len(sections_raw) > MAX_ENTRIES:
            raise _bad("sections is a list of {folder, depth} objects", "sections")
        sections = []
        for item in sections_raw:
            if not isinstance(item, dict):
                raise _bad("each section is an object with folder and depth", "sections")
            folder = _folder_name(item.get("folder"), "sections")
            depth = item.get("depth", 1)
            if isinstance(depth, bool) or not isinstance(depth, int) or not 1 <= depth <= MAX_DEPTH:
                raise _bad(f"a section's depth is a whole number from 1 to {MAX_DEPTH}", "sections")
            sections.append(Section(folder, depth))
        if len({s.folder.casefold() for s in sections}) != len(sections):
            raise _bad("a section is listed twice", "sections")
        library = _folder_name(obj.get("library", DEFAULT_LIBRARY), "library")
        archive = tuple(_folder_name(a, "archive") for a in _list(obj.get("archive", []), "archive"))
        tracked = []
        for ext in _list(obj.get("tracked", []), "tracked"):
            if (
                not isinstance(ext, str)
                or not ext.startswith(".")
                or not 2 <= len(ext) <= 32
                or ext.count(".") != 1
                or any(c in _FORBIDDEN or c.isspace() or ord(c) < 32 for c in ext)
            ):
                raise _bad("tracked lists extensions such as .ext", "tracked")
            tracked.append(ext.lower())
        ignore = []
        for pattern in _list(obj.get("ignore", []), "ignore"):
            if not isinstance(pattern, str) or not 0 < len(pattern) <= MAX_PATTERN or "\0" in pattern:
                raise _bad(f"ignore lists glob patterns of at most {MAX_PATTERN} characters", "ignore")
            ignore.append(pattern)
        who = obj.get("who", "")
        if not isinstance(who, str) or len(who) > MAX_WHO or any(ord(c) < 32 for c in who):
            raise _bad(f"who is a name of at most {MAX_WHO} characters", "who")
        skip_hidden = obj.get("skip_hidden", False)
        if not isinstance(skip_hidden, bool):
            raise _bad("skip_hidden is true or false", "skip_hidden")
        auto = AutoSnapshots.from_json(obj.get("auto_snapshots", {}))
        return cls(tuple(sections), library, archive, tuple(tracked), tuple(ignore), who, skip_hidden, auto)

    @classmethod
    def loads(cls, data: bytes) -> Settings:
        if len(data) > MAX_SETTINGS_BYTES:
            raise _bad("larger than 1 MiB", "format")
        try:
            obj = json.loads(data.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise _bad("not valid JSON", "format") from None
        return cls.from_json(obj)


def _bad(message: str, field: str) -> InvalidArgumentError:
    return InvalidArgumentError(
        f"vault.json: {message}", detail={"rule": "vault_settings", "parameter": field}
    )


def _list(value: Any, field: str) -> list[Any]:
    if not isinstance(value, list) or len(value) > MAX_ENTRIES:
        raise _bad(f"{field} is a list of at most {MAX_ENTRIES} entries", field)
    return value


def _folder_name(value: Any, field: str) -> str:
    """One folder name directly in the library: no separator, not a tool's folder."""
    if (
        not isinstance(value, str)
        or component_problem(value) is not None
        or tool_name(value)
        or any(c in _FORBIDDEN for c in value)
    ):
        raise _bad(f"{value!r} is not the name of a folder in the library", field)
    return value


__all__ = [
    "AUTO_WHEN",
    "DEFAULT_LIBRARY",
    "FORMAT",
    "TOOL_FOLDERS",
    "AutoSnapshots",
    "Section",
    "Settings",
    "tool_name",
]
