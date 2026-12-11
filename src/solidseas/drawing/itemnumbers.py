"""A company's item numbers and descriptions for a parts list, from a lookup file
(``docs/drawings/assemblies.md``, "Item numbers from a lookup file").

The file is CSV with a header row. Its columns are found by their headings, case and
spaces ignored, and any other column is left alone:

| Holds | Headings taken |
|---|---|
| the component's file name | File, File Name, Filename |
| its part number | Part Number, Part No., Part No, PN, P/N |
| the company's item number | Item Number, Item No., Item No, Item #, Item, Stock Number, Stock No., SKU |
| a description (optional) | Description, Desc |

The item number column and at least one of the file name and part number columns are
needed. A row matches a parts list line when its file name is the line's file name
without its folder, case ignored, with or without the extension, or else when its
part number is the line's part number, case ignored. The parts list heads its column as
the file heads the item number column, in capitals.

The file is untrusted input: at most :data:`MAX_BYTES` bytes and :data:`MAX_ROWS`
rows, each cell at most a title field's length (:attr:`DrawingLimits.title_chars`),
no control characters, and an error names the row and column when one is not. It is
read as UTF-8 (with or without a byte order mark), else as Windows-1252, which Excel
writes; a comma, semicolon or tab separates the columns, whichever the header holds
most of.
"""

from __future__ import annotations

import csv
import io
import os
import re
from dataclasses import dataclass, field
from typing import Any

from ..errors import InvalidArgumentError
from .limits import DEFAULT_LIMITS

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 10_000
CELL_CHARS = DEFAULT_LIMITS.title_chars
HEADING_CHARS = 24
DEFAULT_HEADING = "ITEM NO."
ROLES: dict[str, tuple[str, ...]] = {
    "file": ("file", "file name", "filename"),
    "part_number": ("part number", "part no", "pn", "p/n", "partnumber"),
    "item_number": (
        "item number",
        "item no",
        "item #",
        "item",
        "itemnumber",
        "stock number",
        "stock no",
        "sku",
    ),
    "description": ("description", "desc"),
}
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

Row = tuple[str, str, str, str]  # file name, part number, item number, description


def _bad(message: str) -> InvalidArgumentError:
    return InvalidArgumentError(f"item numbers: {message}", detail={"parameter": "item_numbers"})


def _fold(text: str) -> str:
    return " ".join(text.casefold().split())


def _base(name: str) -> str:
    """A file name without its folder, whichever separator the folder uses."""
    return re.split(r"[\\/]", name)[-1]


def _stem(name: str) -> str:
    return os.path.splitext(name)[0]


def _role(heading: str) -> str | None:
    key = _fold(heading.replace("_", " ")).rstrip(".").strip()
    for role, names in ROLES.items():
        if key in names:
            return role
    return None


def _heading(text: str) -> str:
    """The parts list's heading for the item number column: the file's own heading in
    capitals, or :data:`DEFAULT_HEADING` when that is too long or reads as the parts
    list's own ITEM column."""
    shown = " ".join(text.replace("_", " ").split()).upper()
    if not shown or len(shown) > HEADING_CHARS or shown == "ITEM" or _CONTROL.search(shown):
        return DEFAULT_HEADING
    return shown


@dataclass(frozen=True)
class ItemNumbers:
    """A lookup of item numbers and descriptions: the parts list column's ``heading`` and
    the ``rows``, each (file name, part number, item number, description), any of them
    empty but the file name and part number not both. Checked when made, so one read
    from a drawing file is held to the same bounds as one read from a lookup file."""

    heading: str = DEFAULT_HEADING
    rows: tuple[Row, ...] = ()
    _index: dict = field(default_factory=dict, init=False, repr=False, compare=False, hash=False)

    def __post_init__(self) -> None:
        h = self.heading
        if not isinstance(h, str) or not h.strip() or len(h) > HEADING_CHARS or _CONTROL.search(h):
            raise _bad(f"the heading is text of 1 to {HEADING_CHARS} characters")
        if not isinstance(self.rows, tuple) or len(self.rows) > MAX_ROWS:
            raise _bad(f"at most {MAX_ROWS:,} rows")
        for n, row in enumerate(self.rows, 1):
            if not (isinstance(row, tuple) and len(row) == 4 and all(isinstance(c, str) for c in row)):
                raise _bad(f"entry {n} is not four texts")
            if any(len(c) > CELL_CHARS or _CONTROL.search(c) for c in row):
                raise _bad(f"entry {n} holds text over {CELL_CHARS} characters or control characters")
            if not (row[0].strip() or row[1].strip()):
                raise _bad(f"entry {n} names no file and no part number")

    def _built(self) -> dict:
        if not self._index:
            files: dict[str, int] = {}
            parts: dict[str, int] = {}
            for k, (name, number, _item, _desc) in enumerate(self.rows):
                if name.strip():
                    files.setdefault(_fold(_base(name)), k)
                if number.strip():
                    parts.setdefault(_fold(number), k)
            self._index.update(files=files, parts=parts)
        return self._index

    def find(self, file_name: str, part_number: str = "") -> tuple[str, str] | None:
        """(item number, description) of the row for a component: by its file name
        without the folder, case ignored, the row's name with or without the extension;
        else by its part number, case ignored. None when no row names it."""
        index = self._built()
        name = _fold(_base(file_name or ""))
        if name:
            for key in (name, _fold(_stem(name))):
                k = index["files"].get(key)
                if k is not None:
                    return self.rows[k][2], self.rows[k][3]
        if part_number and part_number.strip():
            k = index["parts"].get(_fold(part_number))
            if k is not None:
                return self.rows[k][2], self.rows[k][3]
        return None

    def to_json(self) -> dict[str, Any]:
        return {"heading": self.heading, "rows": [list(r) for r in self.rows]}

    @staticmethod
    def from_json(data: Any) -> ItemNumbers:
        """An :class:`ItemNumbers` from :meth:`to_json`'s object; InvalidArgumentError
        for anything else."""
        if not (
            isinstance(data, dict) and set(data) == {"heading", "rows"} and isinstance(data["rows"], list)
        ):
            raise _bad("not an object of heading and rows")
        rows = data["rows"]
        if len(rows) > MAX_ROWS or not all(isinstance(r, list) for r in rows):
            raise _bad(f"rows are at most {MAX_ROWS:,} lists")
        return ItemNumbers(data["heading"], tuple(tuple(r) for r in rows))


def _text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def _delimiter(first_line: str) -> str:
    counts = {d: first_line.count(d) for d in (",", ";", "\t")}
    best = max(counts, key=lambda d: (counts[d], d == ","))
    return best if counts[best] else ","


def parse_item_numbers(raw: bytes) -> ItemNumbers:
    """The lookup a lookup file's bytes hold (see the module notes); InvalidArgumentError,
    its message naming the row and column, when they hold none."""
    if len(raw) > MAX_BYTES:
        raise _bad(f"the file is larger than {MAX_BYTES // (1024 * 1024)} MiB")
    text = _text(raw)
    if "\x00" in text:
        raise _bad("the file is not text")
    first = text.split("\n", 1)[0]
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=_delimiter(first), strict=True)
    try:
        header = next(reader, None)
        if header is None or not any(c.strip() for c in header):
            raise _bad("the file has no header row")
        columns: dict[str, int] = {}
        for k, name in enumerate(header):
            role = _role(name)
            if role is None:
                continue
            if role in columns:
                what = role.replace("_", " ")
                raise _bad(f"the header names the {what} twice (columns {columns[role] + 1} and {k + 1})")
            columns[role] = k
        if "item_number" not in columns or not ({"file", "part_number"} & set(columns)):
            raise _bad(
                "the header needs an item number column (Item Number, Item No., Stock No., SKU) and a "
                "file name or part number column (File Name, Part Number)"
            )
        heading = _heading(header[columns["item_number"]])
        rows: list[Row] = []
        seen: dict[tuple[str, str], tuple[int, str, str]] = {}
        for line, cells in enumerate(reader, 2):
            if not any(c.strip() for c in cells):
                continue
            if len(rows) >= MAX_ROWS:
                raise _bad(f"the file has more than {MAX_ROWS:,} rows")

            def cell(role: str, cells=cells, line=line) -> str:
                k = columns.get(role)
                value = cells[k].strip() if k is not None and k < len(cells) else ""
                if len(value) > CELL_CHARS:
                    raise _bad(f"row {line}, column {k + 1}: longer than {CELL_CHARS} characters")
                if _CONTROL.search(value) or "\n" in value or "\r" in value:
                    raise _bad(f"row {line}, column {k + 1}: it holds control characters or a line break")
                return value

            name, number = cell("file"), cell("part_number")
            item, description = cell("item_number"), cell("description")
            if not (name or number):
                raise _bad(f"row {line}: no file name or part number to match")
            if not (item or description):
                continue  # nothing to say about it
            for key in (("file", _fold(_base(name))), ("part", _fold(number))):
                if not key[1]:
                    continue
                before = seen.get(key)
                if before is not None and before[1:] != (item, description):
                    raise _bad(
                        f"row {line}: {key[1]!r} is also on row {before[0]} with another item number "
                        "or description"
                    )
                seen.setdefault(key, (line, item, description))
            rows.append((name, number, item, description))
    except csv.Error as exc:
        raise _bad(f"row {reader.line_num}: {exc}") from None
    return ItemNumbers(heading, tuple(rows))


def read_item_numbers(path: str | os.PathLike) -> ItemNumbers:
    """The lookup in the file at ``path``, read once and bounded (see the module notes)."""
    with open(path, "rb") as fh:
        raw = fh.read(MAX_BYTES + 1)
    return parse_item_numbers(raw)


def is_assembly_path(part: Any) -> bool:
    """Whether ``part`` names a SOLIDWORKS assembly file, the drawings a lookup is for."""
    return isinstance(part, (str, os.PathLike)) and os.fspath(part).lower().endswith(".sldasm")


def settings_lookup(options: Any, settings: Any, part: Any) -> tuple[Any, list[str]]:
    """``options`` for a new drawing of ``part`` with the lookup Drawing Settings name
    (``assemblies.item_numbers``) when ``part`` is an assembly and ``options`` hold none,
    and the warnings: a lookup file that cannot be read is said, and the drawing is made
    without one."""
    from dataclasses import replace

    path = getattr(getattr(settings, "assemblies", None), "item_numbers", None)
    if not path or options.item_numbers is not None or not is_assembly_path(part):
        return options, []
    try:
        return replace(options, item_numbers=read_item_numbers(path)), []
    except OSError as exc:
        why = exc.strerror or str(exc)
    except InvalidArgumentError as exc:
        why = str(exc)
    return options, [
        f"assemblies.item_numbers: the file could not be read ({why}); the parts list has no item numbers"
    ]


__all__ = [
    "DEFAULT_HEADING",
    "MAX_BYTES",
    "MAX_ROWS",
    "ROLES",
    "ItemNumbers",
    "is_assembly_path",
    "parse_item_numbers",
    "read_item_numbers",
    "settings_lookup",
]
