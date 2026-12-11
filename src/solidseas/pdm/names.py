"""File names garbled by a code page mix-up, and the names they came from (provisional,
``docs/PDM.md`` section 10).

An archive made on an older Windows stores its file names as bytes of the code page that
Windows used: cp866 (the DOS code page) on a Russian system, cp1251 for programs that
used the ANSI code page, or UTF-8. Unpacked on a Western system without the archive's
UTF-8 flag, the same bytes are read as cp437 or cp850 (the DOS code pages there) or
cp1252, and the files get names made of the wrong characters: ``Деталь`` written as
cp866 and read as cp437 becomes ``äÑΓá½∞``. Windows keeps the result as valid UTF-16,
so nothing on disk looks broken; the letters are simply other letters.

:func:`garbled_names` looks at every name below a folder of a library. For a name with
characters outside ASCII it tries each pair in :data:`READINGS`: the name is encoded
back to bytes with the code page it was read as, and those bytes decoded with the code
page they were written in, both strictly, and the result must give the name again by the
reverse path. A reading counts only when its result is plausible (:func:`plausible` and
:func:`_convincing`): every word of one script, mostly letters of one script other than
Latin (or, for UTF-8, a name on disk that is no plausible name at all), and only
digits, spaces and common punctuation between.

One name often has two such readings: the bytes of ``Деталь`` in cp1251, read as cp1252,
also read back through cp437 and cp866 as ``ОЖХЕЙБ``. The first rule that leaves one
decides (``chosen_by``):

1. ``only_reading``: there is one;
2. ``utf8``: a UTF-8 reading of letters in the two-byte range (accented Latin, Greek,
   Cyrillic and others) wins, because bytes that were not UTF-8 seldom decode as such
   (the other reading is then usually the same bytes garbled twice);
3. ``letter_case``: the readings whose words are in lower case, in upper case, or mixed
   with each capital followed by a small letter (``Деталь``, ``ВалШестерня``) win;
4. ``other_names``: the reading through the code page pair that recovered the most other
   names in the same scan, by the rules above, wins, since names unpacked together were
   garbled the same way.

A name decided by none of them is ``unrecoverable`` (``ambiguous``) and its candidates
are listed. A name that looks garbled (a word mixing scripts, box-drawing characters,
C1 control characters or U+FFFD) with no plausible reading is ``unrecoverable`` too:
its letters were lost for good, often replaced by ``_`` when it was unpacked.

Standard library only. Nothing here writes, except :func:`write_plan`, which writes the
CSV file that ``pdm rename --plan`` takes, as a new file only.
"""

from __future__ import annotations

import csv
import io
import os
import re
import secrets
import stat
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from ..errors import InvalidArgumentError, OutputRefusedError
from ..resolve.names import fold

# (the code page the bytes were written in, the code page they were read as), in the order
# they are tried. Python's codec names.
READINGS: tuple[tuple[str, str], ...] = (
    ("cp866", "cp437"),
    ("cp866", "cp850"),
    ("cp866", "cp1252"),
    ("cp1251", "cp437"),
    ("cp1251", "cp850"),
    ("cp1251", "cp1252"),
    ("utf-8", "cp437"),
    ("utf-8", "cp850"),
    ("utf-8", "cp1252"),
)
_LABELS = {
    "cp866": "cp866",
    "cp437": "cp437",
    "cp850": "cp850",
    "cp1251": "cp1251",
    "cp1252": "cp1252",
    "utf-8": "UTF-8",
}
# Windows reads the five bytes cp1252 leaves undefined as the C1 controls of the same value
# (U+0081, U+008D, U+008F, U+0090, U+009D); Python's codec refuses them. UTF-8 for "с"
# (Cyrillic es) ends in 0x81, so a UTF-8 name read as cp1252 holds them often.
_CP1252_HOLES = {0x81, 0x8D, 0x8F, 0x90, 0x9D}
# Punctuation outside ASCII that names written in Cyrillic or Latin text use: the numero
# sign, guillemets, the en and em dash and the degree sign.
_EXTRA = frozenset("\u2116\u00ab\u00bb\u2013\u2014\u00b0")
_WINDOWS_FORBIDDEN = frozenset('<>:"/\\|?*')
_WORD = re.compile(r"[^\W\d_]+")
STATUSES = ("recovered", "unrecoverable")
REASONS = ("no_round_trip", "implausible", "ambiguous", "not_unicode")
CHOSEN_BY = ("only_reading", "utf8", "letter_case", "other_names")
CONFLICTS = ("exists", "duplicate")
PLAN_COLUMNS = ("path", "new_name", "reading")
MAX_PLAN_BYTES = 16 << 20


def _decode(data: bytes, codec: str) -> str:
    if codec != "cp1252":
        return data.decode(codec)
    return "".join(chr(b) if b in _CP1252_HOLES else bytes([b]).decode("cp1252") for b in data)


def _encode(text: str, codec: str) -> bytes:
    if codec != "cp1252":
        return text.encode(codec)
    out = bytearray()
    for ch in text:
        if ord(ch) in _CP1252_HOLES:
            out.append(ord(ch))
        else:
            out += ch.encode("cp1252")
    return bytes(out)


def _script(ch: str) -> str:
    """The first word of a letter's Unicode name: ``LATIN``, ``CYRILLIC``, ``GREEK``..."""
    name = unicodedata.name(ch, "")
    return name.split(" ", 1)[0] if name else "UNKNOWN"


def _allowed(ch: str) -> bool:
    if ord(ch) > 0xFFFF:  # past the Basic Multilingual Plane: rare letters, emoji
        return False
    if ch.isalpha():
        return True
    if ch.isascii():
        return ch.isprintable() and ch not in _WINDOWS_FORBIDDEN
    return ch in _EXTRA


def plausible(text: str) -> bool:
    """Whether ``text`` reads as a name: letters (of the Basic Multilingual Plane), ASCII
    digits, spaces, ASCII punctuation a Windows name may hold and :data:`_EXTRA`, every
    word (a run of letters) of one script, and no ``«`` right after a letter or ``»`` right
    before one."""
    if not text or not all(_allowed(c) for c in text):
        return False
    for i, c in enumerate(text):
        if c == "«" and i > 0 and text[i - 1].isalnum():
            return False
        if c == "»" and i + 1 < len(text) and text[i + 1].isalnum():
            return False
    return all(len({_script(c) for c in w}) == 1 for w in _WORD.findall(text))


def _natural_case(text: str) -> bool:
    """Whether every word of ``text`` is in lower case, in upper case, or mixed with each
    capital followed by a small letter (``Деталь``, ``ВалШестерня``)."""
    for w in _WORD.findall(text):
        if w.islower() or w.isupper():
            continue
        for i, c in enumerate(w):
            if c.isupper() and (i + 1 == len(w) or not w[i + 1].islower()):
                return False
    return True


def _looks_garbled(text: str) -> bool:
    """Whether a name on disk looks like the product of a code page mix-up: a word that
    mixes scripts, box-drawing or block characters, C1 controls, or U+FFFD."""
    for c in text:
        o = ord(c)
        if 0x80 <= o <= 0x9F or 0x2500 <= o <= 0x259F or o == 0xFFFD:
            return True
    return any(len({_script(c) for c in w}) > 1 for w in _WORD.findall(text))


def _stem(name: str) -> str:
    stem, ext = os.path.splitext(name)
    return stem if stem and ext.isascii() else name


def _convincing(text: str, name: str) -> bool:
    """Whether a reading ``text`` of the name on disk ``name`` is plausible enough to offer
    (module notes). Judged on the part before the extension."""
    if text == name or not plausible(text):
        return False
    stem = _stem(text)
    scripts = Counter(_script(c) for c in stem if c.isalpha())
    others = {s: n for s, n in scripts.items() if s != "LATIN"}
    if len(others) > 1:
        return False
    if others:
        return sum(others.values()) >= scripts.get("LATIN", 0)
    # Only Latin letters: only a UTF-8 name brings back accented Latin, and only from a name
    # that is no name at all as it stands.
    return not plausible(_stem(name))


@dataclass(frozen=True)
class Reading:
    """One way to read a name back: the bytes were ``written_as`` one code page and
    ``read_as`` another, which gives ``text``; ``plausible`` is whether it counts."""

    written_as: str
    read_as: str
    text: str
    plausible: bool

    @property
    def pair(self) -> tuple[str, str]:
        return self.written_as, self.read_as

    @property
    def label(self) -> str:
        return f"{_LABELS[self.written_as]} read as {_LABELS[self.read_as]}"

    def data(self) -> dict[str, Any]:
        return {
            "written_as": _LABELS[self.written_as],
            "read_as": _LABELS[self.read_as],
            "text": self.text,
            "plausible": self.plausible,
        }


def readings(name: str) -> list[Reading]:
    """Every exact round trip of ``name`` through :data:`READINGS`, in that order, with
    whether each is plausible. Empty for an ASCII name."""
    if name.isascii():
        return []
    out: list[Reading] = []
    for written, read in READINGS:
        try:
            raw = _encode(name, read)
            text = raw.decode(written)  # strict: bytes that are no text in that code page fail
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
        if text == name or text.encode(written) != raw or _decode(raw, read) != name:
            continue
        out.append(Reading(written, read, text, _convincing(text, name)))
    return out


def _escaped(text: str) -> str:
    """``text`` with every character outside printable ASCII as ``\\uXXXX``, so a console
    without those characters still shows which they are."""
    return "".join(c if c.isascii() and c.isprintable() else f"\\u{ord(c):04x}" for c in text)


@dataclass
class NameFinding:
    """One name below the folder looked at that looks garbled or can be read back.

    ``path`` is below the library, ``/``-separated; ``kind`` is ``file`` or ``folder``.
    ``status`` is ``recovered`` (``recovered`` holds the name it came from, ``chosen``
    the reading that gave it and ``chosen_by`` the rule that picked it, module notes) or
    ``unrecoverable`` (``reason``: ``no_round_trip``, no code page pair gives the name
    back exactly; ``implausible``, every pair that does gives no plausible name;
    ``ambiguous``, the rules leave several, listed in ``candidates``; ``not_unicode``,
    the name is not valid Unicode). ``conflict`` is ``exists`` when the folder already
    holds the recovered name (ignoring case) and ``duplicate`` when two names in one
    folder recover to the same name. ``planned`` says whether the plan renames it: a
    recovered file that the vault tracks, with no conflict."""

    path: str
    kind: str
    name: str
    status: str
    reason: str | None = None
    readings: list[Reading] = field(default_factory=list)
    candidates: list[Reading] = field(default_factory=list)
    chosen: Reading | None = None
    chosen_by: str | None = None
    conflict: str | None = None
    tracked: bool = False
    planned: bool = False

    @property
    def recovered(self) -> str | None:
        return None if self.chosen is None else self.chosen.text

    def data(self) -> dict[str, Any]:
        rec = self.recovered
        return {
            "path": self.path,
            "kind": self.kind,
            "name": self.name,
            "name_escaped": _escaped(self.name),
            "status": self.status,
            "reason": self.reason,
            "recovered": rec,
            "recovered_escaped": None if rec is None else _escaped(rec),
            "reading": None if self.chosen is None else self.chosen.label,
            "chosen_by": self.chosen_by,
            "candidates": sorted({r.text for r in self.candidates}),
            "readings": [r.data() for r in self.readings],
            "conflict": self.conflict,
            "tracked": self.tracked,
            "planned": self.planned,
        }


def _distinct(found: list[Reading]) -> dict[str, Reading]:
    """The readings by text, the first of each kept."""
    out: dict[str, Reading] = {}
    for r in found:
        out.setdefault(r.text, r)
    return out


def judge(name: str) -> NameFinding | None:
    """What :func:`garbled_names` says of one name by rules 1 to 3 of the module notes
    (``path`` and ``kind`` left empty), or None when the name does not look garbled and
    has no plausible reading. Rule 4 needs the other names: :func:`garbled_names`
    applies it."""
    if any(0xD800 <= ord(c) <= 0xDFFF for c in name):
        return NameFinding("", "", name, "unrecoverable", "not_unicode")
    found = readings(name)
    good = [r for r in found if r.plausible]
    if not good:
        if not _looks_garbled(name):
            return None
        return NameFinding("", "", name, "unrecoverable", "implausible" if found else "no_round_trip", found)
    left = good
    for rule, keep in (
        ("only_reading", lambda r: True),
        ("utf8", _alphabet_utf8),
        ("letter_case", lambda r: _natural_case(_stem(r.text))),
    ):
        narrowed = [r for r in left if keep(r)] or left
        texts = _distinct(narrowed)
        if len(texts) == 1:
            return NameFinding("", "", name, "recovered", None, found, chosen=narrowed[0], chosen_by=rule)
        left = narrowed
    return NameFinding("", "", name, "unrecoverable", "ambiguous", found, candidates=left)


def _alphabet_utf8(r: Reading) -> bool:
    """A UTF-8 reading in the two-byte range (U+0080 to U+07FF: accented Latin, Greek,
    Cyrillic, Armenian, Hebrew, Arabic). Three-byte characters come about by chance:
    ``р`` and two capitals in cp866 are a valid UTF-8 sequence for one CJK character."""
    return r.written_as == "utf-8" and all(ord(c) < 0x800 for c in r.text)


def _decide_by_other_names(findings: list[NameFinding]) -> None:
    """Rule 4 of the module notes, for the ``ambiguous`` findings, from the others."""
    votes: Counter[tuple[str, str]] = Counter()
    for f in findings:
        if f.chosen is not None:
            for r in f.readings:
                if r.plausible and r.text == f.chosen.text:
                    votes[r.pair] += 1
    if not votes:
        return
    for f in findings:
        if f.reason != "ambiguous":
            continue
        best: dict[str, int] = {}
        for r in f.candidates:
            best[r.text] = max(best.get(r.text, 0), votes[r.pair])
        ranked = sorted(best.items(), key=lambda kv: -kv[1])
        if ranked[0][1] > 0 and (len(ranked) == 1 or ranked[0][1] > ranked[1][1]):
            text = ranked[0][0]
            f.chosen = max((r for r in f.candidates if r.text == text), key=lambda r: votes[r.pair])
            f.chosen_by = "other_names"
            f.status, f.reason = "recovered", None


def garbled_names(vault, path: str | os.PathLike | None = None) -> dict[str, Any]:
    """The names below ``path`` (a folder of the library; the library when None) that look
    garbled or can be read back: files and folders, in no tool's folder, no link followed.
    The ``names`` part of ``pdm_result``: ``scope``, ``looked_at`` (names), ``counts``,
    ``findings`` (:meth:`NameFinding.data`), ``skipped`` (``path``, ``reason``) and
    ``plan`` (null; the CLI fills it in when it writes one)."""
    from ..versions.gitrepo import _is_link
    from .vault import _reason

    top = vault.root if path is None else os.path.abspath(os.fspath(path))
    rel = vault.relative(top)
    if rel and any(vault._skip_name(p) for p in rel.split("/")):
        raise InvalidArgumentError(
            f"{top}: a tool's folder (such as .solidseas or .git) is never looked at",
            detail={"rule": "hidden", "parameter": "path"},
        )
    if _is_link(top) or not os.path.isdir(top):
        raise InvalidArgumentError(
            f"{top}: name a folder of the library (not a file, not a link)",
            detail={"rule": "not_a_folder", "parameter": "path"},
        )
    groups: list[tuple[Counter[str], list[NameFinding]]] = []
    skipped: list[dict[str, Any]] = []
    looked = 0
    stack = [(top, rel)]
    while stack:
        folder, frel = stack.pop()
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            skipped.append({"path": frel, "reason": _reason(exc)})
            continue
        mine: list[NameFinding] = []
        for e in entries:
            if vault._skip_entry(e):
                continue
            erel = f"{frel}/{e.name}" if frel else e.name
            try:
                st = e.stat(follow_symlinks=False)
            except OSError as exc:
                skipped.append({"path": erel, "reason": _reason(exc)})
                continue
            link = stat.S_ISLNK(st.st_mode) or _is_link(e.path)
            is_dir = stat.S_ISDIR(st.st_mode) and not link
            if is_dir:
                stack.append((e.path, erel))
            elif link or not stat.S_ISREG(st.st_mode):
                continue
            looked += 1
            f = judge(e.name)
            if f is None:
                continue
            f.path, f.kind = erel, "folder" if is_dir else "file"
            f.tracked = not is_dir and vault._tracked_rel(erel)
            mine.append(f)
        groups.append((Counter(fold(e.name) for e in entries), mine))
    _decide_by_other_names([f for _, mine in groups for f in mine])
    out: list[NameFinding] = []
    for siblings, mine in groups:
        for f in mine:
            if f.recovered is not None and fold(f.recovered) != fold(f.name) and siblings[fold(f.recovered)]:
                f.conflict = "exists"
        targets = Counter(fold(f.recovered) for f in mine if f.recovered is not None and f.conflict is None)
        for f in mine:
            if f.recovered is not None and f.conflict is None and targets[fold(f.recovered)] > 1:
                f.conflict = "duplicate"
            f.planned = f.status == "recovered" and f.kind == "file" and f.tracked and f.conflict is None
        out.extend(mine)
    out.sort(key=lambda f: (f.path.casefold(), f.path))
    skipped.sort(key=lambda s: s["path"])
    return {
        "scope": rel,
        "looked_at": looked,
        "counts": {
            "recovered": sum(1 for f in out if f.status == "recovered"),
            "unrecoverable": sum(1 for f in out if f.status == "unrecoverable"),
            "planned": sum(1 for f in out if f.planned),
        },
        "findings": [f.data() for f in out],
        "skipped": skipped,
        "plan": None,
    }


def plan_rows(findings: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The plan's rows (:data:`PLAN_COLUMNS`) from the ``findings`` of :func:`garbled_names`:
    each planned file, with the reading that recovered it."""
    return [
        {"path": f["path"], "new_name": f["recovered"], "reading": f["reading"] or ""}
        for f in findings
        if f["planned"]
    ]


def _csv_cell(text: str) -> str:
    """A cell a spreadsheet will not take for a formula (``=``, ``+``, ``-`` or ``@`` first)."""
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def write_plan(target: str | os.PathLike, rows: list[dict[str, str]]) -> str:
    """Write the rename plan to ``target``, a new CSV file (``output_refused``, rule
    ``exists``, when the name is taken), through a temporary name and a rename. UTF-8 with
    a byte order mark, so a spreadsheet on Windows shows the names as they are. A cell
    that would start a formula is written with a leading apostrophe, which
    :func:`read_plan` takes off again. Returns the path written."""
    from .vault import _rename_new

    full = os.path.abspath(os.fspath(target))
    if os.path.lexists(full):
        raise OutputRefusedError(
            f"{full} already exists: the plan is written as a new file", detail={"rule": "exists"}
        )
    folder = os.path.dirname(full)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(PLAN_COLUMNS)
    for r in rows:
        w.writerow([_csv_cell(r["path"]), _csv_cell(r["new_name"]), r.get("reading", "")])
    data = buf.getvalue().encode("utf-8-sig")
    tmp = os.path.join(folder, f".solidseas-plan-{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o644)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        _rename_new(tmp, full)
    finally:
        if os.path.lexists(tmp):
            os.remove(tmp)
    return full


def _uncell(text: str) -> str:
    text = text.strip()
    return text[1:] if text.startswith("'") and text[1:2] in ("=", "+", "-", "@") else text


def read_plan(source: str | os.PathLike) -> list[tuple[str, str]]:
    """The ``(path, new_name)`` rows of a rename plan: a CSV file with a header row naming
    ``path`` and ``new_name`` (other columns are ignored), UTF-8 with or without a byte
    order mark. ``invalid_argument`` (rule ``plan``) for a file that is not one."""
    full = os.path.abspath(os.fspath(source))
    with open(full, "rb") as fh:
        data = fh.read(MAX_PLAN_BYTES + 1)
    if len(data) > MAX_PLAN_BYTES:
        raise InvalidArgumentError(
            f"{full}: a plan is at most {MAX_PLAN_BYTES >> 20} MiB", detail={"rule": "plan"}
        )
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise InvalidArgumentError(f"{full}: the plan is not UTF-8 text", detail={"rule": "plan"}) from None
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = [h.strip().lower() for h in next(reader)]
    except StopIteration:
        raise InvalidArgumentError(f"{full}: the plan is empty", detail={"rule": "plan"}) from None
    except csv.Error as exc:
        raise InvalidArgumentError(f"{full}: not a CSV file: {exc}", detail={"rule": "plan"}) from None
    if "path" not in header or "new_name" not in header:
        raise InvalidArgumentError(
            f"{full}: the first row must name the columns path and new_name", detail={"rule": "plan"}
        )
    ip, inn = header.index("path"), header.index("new_name")
    rows: list[tuple[str, str]] = []
    try:
        for n, row in enumerate(reader, start=2):
            if not any(cell.strip() for cell in row):
                continue
            if len(row) <= max(ip, inn) or not row[ip].strip() or not row[inn].strip():
                raise InvalidArgumentError(
                    f"{full}: row {n} has no path or no new_name", detail={"rule": "plan"}
                )
            rows.append((_uncell(row[ip]), _uncell(row[inn])))
    except csv.Error as exc:
        raise InvalidArgumentError(f"{full}: not a CSV file: {exc}", detail={"rule": "plan"}) from None
    if not rows:
        raise InvalidArgumentError(f"{full}: the plan has no rows", detail={"rule": "plan"})
    return rows


__all__ = [
    "CHOSEN_BY",
    "CONFLICTS",
    "PLAN_COLUMNS",
    "READINGS",
    "REASONS",
    "STATUSES",
    "NameFinding",
    "Reading",
    "garbled_names",
    "judge",
    "plan_rows",
    "plausible",
    "read_plan",
    "readings",
    "write_plan",
]
