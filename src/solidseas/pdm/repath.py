"""Re-pathing a reference stored in a SOLIDWORKS document, and renaming a file with every
reference to it (provisional, ``docs/PDM.md`` section 10).

SolidSeas never edits a stored reference itself: a reference sits in several deflated,
checksummed sections of the document. The change is made by the person's own SOLIDWORKS
through the CAD Bridge (``docs/EXTENSIONS.md`` section 9), in a hidden instance of the
bridge's own: ``replace_reference`` runs ``ISldWorks::ReplaceReferencedDocument``, which
rewrites a document's references without opening it in a window
(``solidseas/swapi/README.md``). SolidSeas' own reader then reads the document back.

* :func:`repath` changes one reference of one document.
* :func:`rename` renames a file, or each file of a plan, and changes every reference to
  it in the library's documents: those whose reference the documented search
  (:mod:`.check`, ``docs/PDM.md`` 5) finds at that file.

Each is a dry run unless ``apply``: it reads, checks and says what would change. Applied:

1. every file it will touch is stored in the vault first, in one check-in;
2. the bridge's SOLIDWORKS is started, before anything changes, so a SOLIDWORKS that does
   not start changes nothing;
3. each file is renamed through a temporary name and a rename that never replaces a file;
4. each reference is changed through the bridge, and each document is read back at once:
   the reference must now name the new file, every other reference must be as it was,
   and the file must have changed;
5. on any failure the bridge's SOLIDWORKS is ended, every rename is undone and every
   document that changed is restored from the vault (:meth:`~.vault.Vault.restore`, which
   stores the failed state as a version first), and the result says what failed and what
   was put back.

On success the files are checked in with a note saying what was done. The bridge is
found as the viewer finds it (:func:`cad_bridge`): an administrator's policy that turns
the CAD Bridge off is kept, and so is the viewer's switch when the app part is installed.
"""

from __future__ import annotations

import ntpath
import os
import secrets
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import policy
from ..errors import (
    BusyError,
    FeatureDisabledError,
    InvalidArgumentError,
    OutputRefusedError,
    PathRefusedError,
    SolidSeasError,
)
from ..resolve.names import DOCUMENT_EXTENSIONS, component_problem, fold
from ..versions import snapstore

BRIDGE_EXTENSION = "cad-bridge"  # the extension's id (solidseas_app.extensions.CATALOG)
STEPS = ("store", "start", "rename", "repath", "verify", "checkin")
_FORBIDDEN = frozenset('<>:"/\\|?*')

BridgeFactory = Callable[[], Any]


# --------------------------------------------------------------------------- the bridge
def cad_bridge() -> tuple[str | None, str | None]:
    """``(path, None)`` of the bridge program the PDM may run, or ``(None, why not)``. The
    machine policy comes first (an administrator's ``DisableExtensions`` or
    ``AllowedExtensions``), then the platform, then the app's own rule when it is
    installed (:func:`solidseas_app.extensions.solidworks_bridge`: the package's bridge,
    switched on, its files as added), else the bridge a source checkout finds."""
    pol = policy.current()
    if not policy.extension_allowed(pol, BRIDGE_EXTENSION):
        return None, "Set by your administrator: the CAD Bridge is off."
    if sys.platform != "win32":
        return None, "The CAD Bridge runs on Windows, with SOLIDWORKS installed."
    try:
        from solidseas_app import extensions
    except ImportError:
        extensions = None
    if extensions is not None:
        return extensions.solidworks_bridge(pol=pol)
    from ..swapi.bridge import EXE_NAME, find_bridge

    found = find_bridge()
    if found is None or not found.is_file():
        return None, f"{EXE_NAME} was not found: build it with scripts/build-bridge.ps1"
    return str(found), None


def default_factory(solidworks_exe: str | os.PathLike | None = None) -> BridgeFactory:
    """What starts the bridge (:class:`~solidseas.swapi.bridge.Bridge`), or
    ``feature_disabled`` (rule ``cad_bridge``) saying why it cannot be used."""
    path, why = cad_bridge()
    if path is None:
        raise FeatureDisabledError(f"the CAD Bridge is not available: {why}", detail={"rule": "cad_bridge"})

    def start():
        from ..swapi.bridge import Bridge

        return Bridge(path, solidworks_exe=solidworks_exe)

    return start


def _bridge_status(factory: BridgeFactory | None) -> dict[str, Any]:
    if factory is not None:
        return {"available": True, "reason": None}
    path, why = cad_bridge()
    return {"available": path is not None, "reason": why}


def _network(path: str) -> bool:
    return path.startswith(("\\\\", "//"))


class _Session:
    """One SOLIDWORKS of the bridge's own for a run of changes."""

    def __init__(self, factory: BridgeFactory, solidworks_exe: str | os.PathLike | None) -> None:
        self.bridge = factory()
        try:
            args = {} if solidworks_exe is None else {"exe": os.fspath(solidworks_exe)}
            self.info = self.bridge.request("start_solidworks", args)
        except BaseException:
            self.close()
            raise

    def dependencies(self, document: str) -> list[dict[str, Any]]:
        got = self.bridge.request(
            "document_dependencies", {"document": document, "allow_network": _network(document)}
        )
        deps = got.get("dependencies") if isinstance(got, dict) else None
        return [d for d in deps or [] if isinstance(d, dict) and isinstance(d.get("path"), str)]

    def replace(self, document: str, old: str, new: str) -> dict[str, Any]:
        args = {
            "document": document,
            "old": old,
            "new": new,
            "allow_network": _network(document) or _network(new),
        }
        return self.bridge.request("replace_reference", args)

    def close(self) -> None:
        b, self.bridge = self.bridge, None
        if b is not None:
            b.close()


# --------------------------------------------------------------------------- reading
@dataclass(frozen=True)
class Reference:
    """One reference SolidSeas' reader finds in a document: its file key, the path the
    document stores, the file name, the document type, whether the document uses it
    directly (False for a file inside a sub-assembly) and a part's relation to it."""

    key: str
    stored_path: str | None
    file_name: str | None
    doc_type: str | None = None
    direct: bool | None = None
    relation: str | None = None

    def data(self) -> dict[str, Any]:
        return {"key": self.key, "stored_path": self.stored_path, "file_name": self.file_name}


@dataclass(frozen=True)
class DocumentReferences:
    """What :func:`read_references` read: the references, the input of the documented
    search, and the release that last saved the document (``SOLIDWORKS 2024``) when
    known."""

    path: str
    references: tuple[Reference, ...]
    resolution_input: Any = None
    saved_with: str | None = None

    def stored(self) -> dict[str, str]:
        """Every stored path, by its folded form (:func:`_norm`)."""
        return {_norm(r.stored_path): r.stored_path for r in self.references if r.stored_path}


def read_references(path: str, within: str) -> DocumentReferences:
    """The references of the document at ``path``, read read-only below ``within`` with
    SolidSeas' reader. Raises ``OSError`` or a :class:`SolidSeasError` when it cannot be
    read."""
    from ..formats.solidworks import open_document
    from ..resolve import ResolutionInput

    with open_document(path, hold_open=True, within=within) as doc:
        inp = ResolutionInput.from_document(doc)
        files = doc.reference_set().files
        try:
            saved = doc.saved_version.release
        except Exception:  # the version history is not needed to change a reference
            saved = None
    refs = tuple(
        Reference(f.key, f.stored_path, f.file_name, f.doc_type, f.direct, getattr(f, "relation", None))
        for f in files.values()
    )
    return DocumentReferences(path, refs, inp, saved)


def _norm(path: str) -> str:
    """A stored path folded for comparison as Windows compares paths."""
    return fold(path.replace("/", "\\"))


def _name_of(path: str) -> str:
    return ntpath.basename(path.replace("/", "\\"))


def _expected(before: DocumentReferences, changes: Iterable[tuple[str, str]]) -> dict[str, str]:
    paths = before.stored()
    for old, new in changes:
        paths.pop(_norm(old), None)
        paths[_norm(new)] = new
    return paths


def _difference(expected: dict[str, str], got: dict[str, str]) -> tuple[list[str], list[str]]:
    """The stored paths ``expected`` that ``got`` lacks, and those it has that were not expected."""
    missing = sorted(expected[k] for k in expected.keys() - got.keys())
    extra = sorted(got[k] for k in got.keys() - expected.keys())
    return missing, extra


# --------------------------------------------------------------------------- where used
@dataclass
class _Use:
    """One reference to change: in ``document`` (its path now), the reference stored as
    ``stored``, which the search finds at the file of ``move`` (an index)."""

    document: str
    reference: Reference
    move: int
    result: str


@dataclass
class _Scan:
    documents: int = 0
    uses: list[_Use] = field(default_factory=list)
    will_find: list[dict[str, Any]] = field(default_factory=list)
    unreadable: list[tuple[str, str]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    read: dict[str, DocumentReferences] = field(default_factory=dict)


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _project_folder(vault, path: str, lib: Path | None) -> Path:
    from .check import _inside

    proj = vault.project_of(path)
    if proj is not None:
        return Path(vault.absolute(proj.path))
    if lib is not None and _inside(path, lib):
        return lib
    return Path(os.path.dirname(path))


def _findings(vault, doc: DocumentReferences, cache, lib: Path | None) -> list[tuple[Reference, Any]]:
    """Each direct reference of ``doc`` with its :class:`~.check.Finding`: where the
    documented search finds it, from where the document is."""
    from ..resolve import resolve_references
    from ..roots import Roots
    from .check import _finding, _roots

    inp = doc.resolution_input
    if inp is None or not inp.files:
        return []
    project = _project_folder(vault, doc.path, lib)
    resolution = resolve_references(
        inp,
        Roots(_roots(project, lib)),
        cache=cache,
        allow_outside_roots=True,
        search_above_roots=True,
        skip_unavailable_roots=True,
        search="documented",
    )
    by_key = {r.key: r for r in doc.references}
    out = []
    for f in inp.files:
        if f.direct is False:  # stored for a file inside a sub-assembly: that one refers to it
            continue
        r = resolution.results.get(f.key)
        ref = by_key.get(f.key)
        if r is None or ref is None:
            continue
        out.append((ref, _finding(Path(doc.path), ref, r, project, lib)))
    return out


def where_used(vault, files: Iterable[str | os.PathLike], *, new_names: Iterable[str] = ()) -> _Scan:
    """Every SOLIDWORKS document the vault tracks whose direct references the documented
    search finds at one of ``files`` (each reference a :class:`_Use`, ``move`` its index in
    ``files``), and the references found nowhere whose file name is one of ``new_names``
    (the same order), which a rename to that name may let SOLIDWORKS find. Documents that
    cannot be read are listed in ``unreadable``."""
    from ..resolve import IndexCache
    from .library import library_folder

    wanted = {_key(os.fspath(f)): i for i, f in enumerate(files)}
    names = {fold(n): i for i, n in enumerate(new_names)}
    lib = library_folder(vault)
    cache = IndexCache()
    scan = _Scan()
    for rel, full, _st in vault._walk("", scan.skipped):
        if not rel.lower().endswith(DOCUMENT_EXTENSIONS) or os.path.basename(rel).startswith("~$"):
            continue
        scan.documents += 1
        try:
            doc = read_references(full, vault.root)
            found = _findings(vault, doc, cache, lib)
        except (OSError, SolidSeasError) as exc:
            scan.unreadable.append((full, type(exc).__name__))
            continue
        scan.read[_key(full)] = doc
        for ref, f in found:
            if f.found is not None:
                i = wanted.get(_key(str(f.found)))
                if i is not None:
                    scan.uses.append(_Use(full, ref, i, f.result))
            elif names and ref.file_name and fold(ref.file_name) in names:
                scan.will_find.append(
                    {
                        "document": full,
                        "key": ref.key,
                        "stored_path": ref.stored_path,
                        "move": names[fold(ref.file_name)],
                    }
                )
    scan.skipped.sort(key=lambda s: s["path"])
    return scan


# --------------------------------------------------------------------------- checks
def _lock_file(path: str) -> str:
    return os.path.join(os.path.dirname(path), "~$" + os.path.basename(path))


def _closed(path: str, what: str) -> None:
    """``busy`` (rule ``open_in_solidworks``) when a SOLIDWORKS has the file open: its
    ``~$`` lock file is beside it."""
    if os.path.lexists(_lock_file(path)):
        raise BusyError(
            f"{path}: {what} is open in SOLIDWORKS ({os.path.basename(_lock_file(path))} is beside it): "
            "close it there first",
            detail={"rule": "open_in_solidworks"},
        )


def _document(vault, path: str | os.PathLike, what: str = "document") -> tuple[str, str]:
    """``(full, rel)`` of a SOLIDWORKS document the vault tracks, a regular file."""
    from .vault import _regular_or_none

    full = os.path.abspath(os.fspath(path))
    rel = vault.relative(full)
    if not rel.lower().endswith(DOCUMENT_EXTENSIONS) or not vault._tracked_rel(rel):
        raise InvalidArgumentError(
            f"{full}: the {what} must be a SOLIDWORKS document (.sldasm, .slddrw or .sldprt) "
            "that the vault tracks",
            detail={"rule": "not_a_document", "parameter": what},
        )
    _check_folder(vault, full)
    if _regular_or_none(full) is None:
        raise FileNotFoundError(2, "no such file", full)
    return full, rel


def _check_folder(vault, full: str) -> None:
    """Refuse a file whose folder is reached through a link or junction below the library,
    as a check-in does: the file would be one outside the library."""
    from ..formats.solidworks._io import check_folder_within

    check_folder_within(os.path.dirname(full), vault.root)


def _check_name(vault, full: str, rel: str, new_name: Any) -> tuple[str, str]:
    """``(target, new rel)`` for renaming the file at ``full`` to ``new_name`` in its folder."""
    if (
        not isinstance(new_name, str)
        or component_problem(new_name) is not None
        or any(c in _FORBIDDEN for c in new_name)
        or new_name != new_name.strip()
        or new_name.endswith(".")
    ):
        raise InvalidArgumentError(
            f"{new_name!r}: a new name is a file name for the same folder, without a folder",
            detail={"rule": "bad_name", "parameter": "new_name"},
        )
    old_name = os.path.basename(full)
    if os.path.splitext(new_name)[1].lower() != os.path.splitext(old_name)[1].lower():
        raise InvalidArgumentError(
            f"{new_name}: keep the extension of {old_name}: SOLIDWORKS replaces a reference only with a "
            "document of the same type",
            detail={"rule": "extension", "parameter": "new_name"},
        )
    if new_name == old_name:
        raise InvalidArgumentError(f"{old_name} already has that name", detail={"rule": "same_name"})
    if vault._skip_name(new_name):
        raise PathRefusedError(
            f"{new_name}: a name the vault never tracks (a tool's, or with skip_hidden one that "
            "starts with a dot)",
            detail={"rule": "hidden", "parameter": "new_name"},
        )
    folder = os.path.dirname(full)
    target = os.path.join(folder, new_name)
    new_rel = vault.relative(target)
    if not vault._tracked_rel(new_rel):
        raise InvalidArgumentError(
            f"{new_name}: not a name the vault tracks",
            detail={"rule": "not_tracked", "parameter": "new_name"},
        )
    want = fold(new_name)
    with os.scandir(folder) as it:
        for e in it:
            if fold(e.name) == want and e.name != old_name:
                raise OutputRefusedError(
                    f"{os.path.join(folder, e.name)} already exists: a rename never takes another "
                    "file's name, even one that differs only in case",
                    detail={"rule": "exists"},
                )
    return target, new_rel


@dataclass(frozen=True)
class _Move:
    source: str
    target: str
    rel: str
    new_rel: str

    @property
    def new_name(self) -> str:
        return os.path.basename(self.target)


def _moves(vault, rows: list[tuple[str, str]]) -> list[_Move]:
    from .vault import _regular_or_none

    moves: list[_Move] = []
    sources: dict[str, int] = {}
    targets: dict[str, int] = {}
    for i, (path, new_name) in enumerate(rows):
        p = os.fspath(path)
        full = os.path.abspath(p if os.path.isabs(p) else vault.absolute(p.replace("\\", "/").strip("/")))
        rel = vault.relative(full)
        if not vault._tracked_rel(rel):
            raise InvalidArgumentError(
                f"{full}: not a file the vault tracks", detail={"rule": "not_tracked", "parameter": "file"}
            )
        _check_folder(vault, full)
        if _regular_or_none(full) is None:
            raise FileNotFoundError(2, "no such file", full)
        target, new_rel = _check_name(vault, full, rel, new_name)
        # Compared as Windows compares names, whatever this file system does. A new name that
        # is another row's file is refused by _check_name already: that file is there.
        for key, seen, what in (
            (fold(full), sources, "renamed twice"),
            (fold(target), targets, "the new name of two files"),
        ):
            if key in seen:
                raise InvalidArgumentError(
                    f"{full}: rows {seen[key] + 1} and {i + 1} of the plan give one file {what}",
                    detail={"rule": "plan"},
                )
            seen[key] = i
        moves.append(_Move(full, target, rel, new_rel))
    return moves


# --------------------------------------------------------------------------- the run
class _Failed(Exception):
    """A step of an applied run failed: ``step`` (:data:`STEPS`), the file, the code."""

    def __init__(self, step: str, path: str | None, code: str, message: str) -> None:
        super().__init__(message)
        self.step, self.path, self.code, self.message = step, path, code, message


def _code(exc: BaseException) -> str:
    from ..model import error_code

    code = getattr(exc, "code", None)
    if isinstance(code, str) and not isinstance(exc, SolidSeasError | OSError):
        return code  # the bridge's own code: refused, not_found, replace_failed, timeout...
    return error_code(exc)


@dataclass
class _Change:
    """The references to change in one document: ``now`` is where it is when they are
    changed (its new name when it is renamed too)."""

    path: str
    rel: str
    now: str
    before: DocumentReferences
    changes: list[tuple[Reference, str]] = field(default_factory=list)  # (reference, new full path)
    result: str | None = None


class _Run:
    """An applied run (module notes, steps 1 to 5). ``factory`` is None when no document
    needs a change: nothing then starts SOLIDWORKS."""

    def __init__(self, vault, factory: BridgeFactory | None, solidworks_exe, who: str | None) -> None:
        self.vault = vault
        self.factory = factory
        self.solidworks_exe = solidworks_exe
        self.who = vault.settings.who if who is None else who
        self.session: _Session | None = None
        self.versions: dict[str, Any] = {}  # rel -> the snapshot stored first
        self.stats: dict[str, tuple[int, int]] = {}  # rel -> (size, mtime_ns) when stored
        self.renamed: list[_Move] = []
        self.touched: list[_Change] = []
        self.changed: list[dict[str, Any]] = []
        self.out: dict[str, Any] = {
            "ok": False,
            "solidworks": None,
            "stored": None,
            "versions": [],
            "renamed": [],
            "changed": self.changed,
            "failed": None,
            "put_back": [],
            "checkin": None,
        }

    def rel(self, full: str) -> str:
        return self.vault.relative(full)

    # 1
    def store_first(self, paths: list[str], note: str) -> None:
        from ..model import error_code
        from .checkins import CheckinFile
        from .vault import _regular_or_none

        entries = []
        for full in paths:
            rel = self.rel(full)
            if rel in self.versions:
                continue
            try:
                _closed(full, "the file")
                snap, new = self.vault.store.add(full, note=note[: snapstore.MAX_NOTE])
                st = _regular_or_none(full)
            except (OSError, SolidSeasError) as exc:
                raise _Failed("store", rel, error_code(exc), str(exc)) from exc
            if st is None or st.st_size != snap.size:
                raise _Failed(
                    "store", rel, "busy", f"{rel} changed while it was stored: try again once it is saved"
                )
            self.versions[rel] = snap
            self.stats[rel] = (st.st_size, st.st_mtime_ns)
            self.out["versions"].append({"path": rel, "version": snap.id, "sha256": snap.sha256})
            if new:
                entries.append(CheckinFile(rel, snap.sha256, snap.size, snap.id, True))
        if entries:
            record = self.vault._new_checkin(entries, note[: snapstore.MAX_NOTE], who=self.who)
            self.out["stored"] = record.brief()

    def unchanged_since_stored(self, full: str, rel: str) -> None:
        from .vault import _regular_or_none

        st = _regular_or_none(full)
        if st is None or (st.st_size, st.st_mtime_ns) != self.stats[rel]:
            raise _Failed("repath", rel, "busy", f"{rel} changed after it was stored: it was saved meanwhile")

    # 2
    def start(self) -> None:
        if self.factory is None:
            return
        try:
            self.session = _Session(self.factory, self.solidworks_exe)
        except Exception as exc:
            raise _Failed("start", None, _code(exc), f"SOLIDWORKS did not start: {exc}") from exc
        info = self.session.info if isinstance(self.session.info, dict) else {}
        self.out["solidworks"] = {"revision": info.get("revision"), "pid": info.get("pid")}

    # 3
    def rename(self, m: _Move) -> None:
        from .vault import _rename_new

        folder = os.path.dirname(m.source)
        tmp = os.path.join(folder, f".solidseas-rename-{secrets.token_hex(8)}.tmp")
        try:
            _closed(m.source, "the file")
            os.rename(m.source, tmp)
        except (OSError, SolidSeasError) as exc:
            raise _Failed("rename", m.rel, _code(exc), str(exc)) from exc
        try:
            _rename_new(tmp, m.target)
        except (OSError, SolidSeasError) as exc:
            try:
                _rename_new(tmp, m.source)
            except (OSError, SolidSeasError):
                pass  # put_back says the file is missing
            raise _Failed("rename", m.rel, _code(exc), str(exc)) from exc
        self.renamed.append(m)
        self.out["renamed"].append({"path": m.rel, "new_path": m.new_rel})

    # 4
    def repath(self, c: _Change) -> None:
        assert self.session is not None
        self.touched.append(c)
        try:
            deps = self.session.dependencies(c.now)
        except Exception as exc:
            raise _Failed(
                "repath", c.rel, _code(exc), f"SOLIDWORKS could not list the references: {exc}"
            ) from exc
        try:  # the last look before SOLIDWORKS writes the file
            _closed(c.now, "the document")
        except BusyError as exc:
            raise _Failed("repath", c.rel, "busy", str(exc)) from exc
        self.unchanged_since_stored(c.now, c.rel)
        done: list[tuple[str, str]] = []
        for ref, new in c.changes:
            row = {
                "path": c.rel,
                "key": ref.key,
                "old": ref.stored_path,
                "new": new,
                "replaced": False,
                "verified": False,
                "saved_with": c.before.saved_with,
                "saved_with_after": None,
            }
            self.changed.append(row)
            old = _stored_as(deps, ref.stored_path or "", c.rel)
            try:
                got = self.session.replace(c.now, old, new)
            except Exception as exc:
                raise _Failed(
                    "repath", c.rel, _code(exc), f"SOLIDWORKS did not change the reference: {exc}"
                ) from exc
            row["replaced"] = bool(got.get("replaced")) if isinstance(got, dict) else False
            if isinstance(got, dict) and isinstance(got.get("after"), list):
                deps = [d for d in got["after"] if isinstance(d, dict) and isinstance(d.get("path"), str)]
            done.append((ref.stored_path or "", new))
            self.verify(c, done, row)

    def verify(self, c: _Change, done: list[tuple[str, str]], row: dict[str, Any]) -> None:
        from .vault import _regular_or_none

        try:
            after = read_references(c.now, self.vault.root)
        except (OSError, SolidSeasError) as exc:
            raise _Failed(
                "verify", c.rel, _code(exc), f"SolidSeas could not read the document back: {exc}"
            ) from exc
        missing, extra = _difference(_expected(c.before, done), after.stored())
        if missing or extra:
            said = []
            if missing:
                said.append("it no longer names " + ", ".join(missing))
            if extra:
                said.append("it now names " + ", ".join(extra))
            raise _Failed(
                "verify",
                c.rel,
                "verify_failed",
                "the references read back are not those expected: " + "; ".join(said),
            )
        st = _regular_or_none(c.now)
        if st is not None and (st.st_size, st.st_mtime_ns) == self.stats[c.rel]:
            raise _Failed(
                "verify",
                c.rel,
                "verify_failed",
                "SOLIDWORKS reported the change, but the file did not change",
            )
        row["verified"] = True
        row["saved_with_after"] = after.saved_with

    # 5
    def put_back(self) -> None:
        if self.session is not None:
            try:
                self.session.close()
            except Exception:  # pragma: no cover - close ends the job whatever happens
                pass
            self.session = None
        for m in reversed(self.renamed):
            self._rename_back(m)
        for c in self.touched:
            self._restore(c.path, c.rel)

    def _rename_back(self, m: _Move) -> None:
        from .vault import _rename_new

        row = {"path": m.rel, "action": "renamed_back", "ok": False, "message": None}
        self.out["put_back"].append(row)
        folder = os.path.dirname(m.target)
        tmp = os.path.join(folder, f".solidseas-rename-{secrets.token_hex(8)}.tmp")
        try:
            os.rename(m.target, tmp)
            try:
                _rename_new(tmp, m.source)
            except (OSError, SolidSeasError):
                _rename_new(tmp, m.target)
                raise
            row["ok"] = True
        except (OSError, SolidSeasError) as exc:
            row["message"] = f"{m.new_rel} could not be renamed back to {m.rel}: {exc}"

    def _restore(self, full: str, rel: str) -> None:
        snap = self.versions.get(rel)
        row = {"path": rel, "action": "restored", "ok": False, "message": None}
        try:
            sha, _size, _mtime = self.vault._hash(full)
        except (OSError, SolidSeasError) as exc:
            row["message"] = f"{rel} could not be read: {exc}"
            self.out["put_back"].append(row)
            return
        if snap is None or sha == snap.sha256:
            return  # unchanged: nothing to put back
        self.out["put_back"].append(row)
        try:
            self.vault.restore(full, snap.id, who=self.who)
            sha, _size, _mtime = self.vault._hash(full)
        except (OSError, SolidSeasError) as exc:
            row["message"] = f"{rel} could not be restored from the vault: {exc}"
            return
        row["ok"] = sha == snap.sha256
        if not row["ok"]:
            row["message"] = f"{rel} does not hold the stored version after the restore"

    def finish(self, paths: list[str], note: str) -> None:
        if self.session is not None:
            self.session.close()
            self.session = None
        try:
            result = self.vault.checkin(paths, note[: snapstore.MAX_NOTE], who=self.who)
        except (OSError, SolidSeasError) as exc:
            # Everything is done and verified; only the record of it is missing. A scan stores it.
            self.out["failed"] = {"step": "checkin", "path": None, "code": _code(exc), "message": str(exc)}
            self.out["ok"] = True
            return
        self.out["checkin"] = None if result.checkin is None else result.checkin.brief()
        self.out["ok"] = True

    def fail(self, f: _Failed) -> None:
        self.out["failed"] = {"step": f.step, "path": f.path, "code": f.code, "message": f.message}
        self.put_back()


def _stored_as(deps: list[dict[str, Any]], stored: str, rel: str) -> str:
    """The reference ``stored`` as SOLIDWORKS lists it among ``deps``: the same path, or
    else the one path with the same file name."""
    want = _norm(stored)
    paths = [d["path"] for d in deps]
    for p in paths:
        if _norm(p) == want:
            return p
    name = fold(_name_of(stored))
    named = {_norm(p): p for p in paths if fold(_name_of(p)) == name}
    if len(named) == 1:
        return next(iter(named.values()))
    listed = ", ".join(paths) or "none"
    raise _Failed(
        "repath",
        rel,
        "not_found",
        f"SOLIDWORKS lists no reference to {stored}"
        + (" (several of that name)" if named else "")
        + f": it lists {listed}",
    )


def _run(
    vault,
    moves: list[_Move],
    changes: list[_Change],
    factory: BridgeFactory | None,
    solidworks_exe,
    who: str | None,
    note_first: str,
    note_done: str,
) -> dict[str, Any]:
    run = _Run(vault, factory, solidworks_exe, who)
    try:
        run.store_first([m.source for m in moves] + [c.path for c in changes], note_first)
        run.start()
        for m in moves:
            run.rename(m)
        for c in changes:
            run.repath(c)
    except _Failed as f:
        run.fail(f)
        return run.out
    except BaseException as exc:
        run.fail(_Failed("repath", None, _code(exc), str(exc)))
        if not isinstance(exc, Exception):
            raise
        return run.out
    paths = [m.source for m in moves] + [m.target for m in moves] + [c.now for c in changes]
    run.finish(list(dict.fromkeys(paths)), note_done)
    return run.out


# --------------------------------------------------------------------------- repath
def repath(
    vault,
    document: str | os.PathLike,
    old: str,
    new: str | os.PathLike,
    *,
    apply: bool = False,
    bridge: BridgeFactory | None = None,
    solidworks_exe: str | os.PathLike | None = None,
    who: str | None = None,
) -> dict[str, Any]:
    """Change the reference ``old`` of ``document`` to the file ``new`` (module notes): the
    ``repath`` part of ``pdm_result``. ``old`` is the stored path as ``solidseas
    references`` shows it, or the file name alone when only one reference has it.
    ``new`` is the file it should name now, which must exist and be of the same type.
    ``bridge`` makes a started bridge (tests give a stand-in); by default the CAD Bridge
    (:func:`default_factory`), which ``apply`` needs."""
    full, rel = _document(vault, document)
    if not isinstance(old, str) or not old.strip():
        raise InvalidArgumentError("name the reference to change", detail={"parameter": "old"})
    before = read_references(full, vault.root)
    ref = _match(before, old, full)
    target = os.path.abspath(os.fspath(new))
    from .vault import _regular_or_none

    if _regular_or_none(target) is None:
        raise FileNotFoundError(2, "the new reference does not exist", target)
    if os.path.splitext(target)[1].lower() != os.path.splitext(_name_of(ref.stored_path or ""))[1].lower():
        raise InvalidArgumentError(
            f"{target}: SOLIDWORKS replaces a reference only with a document of the same type",
            detail={"rule": "extension", "parameter": "new"},
        )
    if _norm(ref.stored_path or "") == _norm(target):
        raise InvalidArgumentError(f"{rel} already names {target}", detail={"rule": "same_name"})
    try:
        new_rel = vault.relative(target)
    except PathRefusedError:
        new_rel = None
    payload: dict[str, Any] = {
        "apply": apply,
        "document": rel,
        "saved_with": before.saved_with,
        "reference": ref.data(),
        "new": target,
        "new_path": new_rel,
        "references_before": sorted(before.stored().values()),
        "references_expected": sorted(_expected(before, [(ref.stored_path or "", target)]).values()),
        "open_in_solidworks": os.path.lexists(_lock_file(full)),
        "bridge": _bridge_status(bridge),
        "run": None,
    }
    if not apply:
        return payload
    _closed(full, "the document")
    factory = bridge if bridge is not None else default_factory(solidworks_exe)
    change = _Change(full, rel, full, before, [(ref, target)])
    first = f"Stored before re-pathing {_name_of(ref.stored_path or '')} to {os.path.basename(target)}"
    done = f"Re-pathed {_name_of(ref.stored_path or '')} in {rel}: it now names {target}"
    payload["run"] = _run(vault, [], [change], factory, solidworks_exe, who, first, done)
    return payload


def _match(doc: DocumentReferences, old: str, full: str) -> Reference:
    """The reference ``old`` names: the stored path, or else the one stored path with that
    file name. A reference stored only for a file inside a sub-assembly is refused."""
    want = _norm(old.strip())
    refs = [r for r in doc.references if r.stored_path]
    hits = [r for r in refs if _norm(r.stored_path) == want]
    if not hits and not any(c in old for c in "\\/:"):
        name = fold(old.strip())
        hits = [r for r in refs if fold(_name_of(r.stored_path)) == name]
    if not hits:
        listed = ", ".join(sorted({_name_of(r.stored_path) for r in refs})) or "none"
        raise InvalidArgumentError(
            f"{full} stores no reference to {old} (it refers to: {listed})",
            detail={"rule": "no_such_reference", "parameter": "old"},
        )
    direct = [r for r in hits if r.direct is not False]
    if not direct:
        raise InvalidArgumentError(
            f"{old} is stored in {full} only for a file inside a sub-assembly: "
            "re-path it in that sub-assembly",
            detail={"rule": "inside_subassembly", "parameter": "old"},
        )
    paths = {_norm(r.stored_path) for r in direct}
    if len(paths) > 1:
        raise InvalidArgumentError(
            f"{full} stores several references named {old}: give the whole stored path ("
            + ", ".join(sorted(r.stored_path for r in direct))
            + ")",
            detail={"rule": "ambiguous_reference", "parameter": "old"},
        )
    return direct[0]


# --------------------------------------------------------------------------- rename
def rename(
    vault,
    file: str | os.PathLike | None = None,
    new_name: str | None = None,
    *,
    plan: list[tuple[str, str]] | None = None,
    apply: bool = False,
    bridge: BridgeFactory | None = None,
    solidworks_exe: str | os.PathLike | None = None,
    who: str | None = None,
) -> dict[str, Any]:
    """Rename ``file`` to ``new_name`` in its folder, or each ``(path, new_name)`` of
    ``plan`` (paths below the library or full), and change every reference to it in the
    library's documents (module notes): the ``rename`` part of ``pdm_result``. Every row is
    checked before anything is done: the file is tracked, the new name keeps its extension
    and is free in the folder (ignoring case), no file is renamed twice and no new name is
    another row's file. ``bridge`` as for :func:`repath`."""
    if plan is None:
        if file is None or new_name is None:
            raise InvalidArgumentError(
                "name a file and its new name, or a plan", detail={"parameter": "file"}
            )
        rows = [(os.path.abspath(os.fspath(file)), new_name)]
    else:
        if file is not None or new_name is not None:
            raise InvalidArgumentError(
                "give a file and a new name, or a plan, not both", detail={"parameter": "plan"}
            )
        rows = list(plan)
    moves = _moves(vault, rows)
    scan = where_used(vault, [m.source for m in moves], new_names=[m.new_name for m in moves])
    by_source = {_key(m.source): m for m in moves}
    changes: dict[str, _Change] = {}
    for u in scan.uses:
        k = _key(u.document)
        c = changes.get(k)
        if c is None:
            moved = by_source.get(k)
            c = changes[k] = _Change(
                u.document, vault.relative(u.document), moved.target if moved else u.document, scan.read[k]
            )
        if all(_norm(r.stored_path or "") != _norm(u.reference.stored_path or "") for r, _ in c.changes):
            c.changes.append((u.reference, moves[u.move].target))
            c.result = c.result or u.result
    ordered = sorted(changes.values(), key=lambda c: (c.rel.casefold(), c.rel))
    counts = [0] * len(moves)
    for u in scan.uses:
        counts[u.move] += 1
    payload: dict[str, Any] = {
        "apply": apply,
        "renames": [
            {"path": m.rel, "new_name": m.new_name, "new_path": m.new_rel, "references": counts[i]}
            for i, m in enumerate(moves)
        ],
        "documents": [
            {
                "path": c.rel,
                "saved_with": c.before.saved_with,
                "renamed_to": vault.relative(c.now) if c.now != c.path else None,
                "open_in_solidworks": os.path.lexists(_lock_file(c.path)),
                "changes": [
                    {"key": r.key, "old": r.stored_path, "new": new, "result": _result_of(scan, c.path, r)}
                    for r, new in c.changes
                ],
            }
            for c in ordered
        ],
        "will_find": [
            {
                "document": vault.relative(w["document"]),
                "key": w["key"],
                "stored_path": w["stored_path"],
                "new_path": moves[w["move"]].new_rel,
            }
            for w in scan.will_find
        ],
        "documents_read": scan.documents,
        "unreadable": [{"path": vault.relative(p), "exception": e} for p, e in scan.unreadable],
        "skipped": scan.skipped,
        "bridge": _bridge_status(bridge),
        "run": None,
    }
    if not apply:
        return payload
    for m in moves:
        _closed(m.source, "the file")
    for c in ordered:
        _closed(c.path, "the document")
    factory = None  # nothing refers to the files: renaming them needs no SOLIDWORKS
    if ordered:
        factory = bridge if bridge is not None else default_factory(solidworks_exe)
    if len(moves) == 1:
        what = f"{moves[0].rel} to {moves[0].new_name}"
    else:
        what = f"{len(moves)} files"
    first = f"Stored before renaming {what}"
    done = f"Renamed {what}" + (f" and re-pathed {len(ordered)} documents" if ordered else "")
    if len(moves) > 1:
        done += ": " + "; ".join(f"{m.rel} to {m.new_name}" for m in moves)
    payload["run"] = _run(vault, moves, ordered, factory, solidworks_exe, who, first, done)
    return payload


def _result_of(scan: _Scan, document: str, ref: Reference) -> str:
    for u in scan.uses:
        if u.document == document and u.reference.key == ref.key:
            return u.result
    return "ok"


__all__ = [
    "BRIDGE_EXTENSION",
    "STEPS",
    "DocumentReferences",
    "Reference",
    "cad_bridge",
    "default_factory",
    "read_references",
    "rename",
    "repath",
    "where_used",
]
