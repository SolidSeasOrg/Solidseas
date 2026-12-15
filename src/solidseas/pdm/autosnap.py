"""A library's automatic snapshots (``docs/PDM.md`` 3.1): copies of the tracked files
that changed, taken on their own at each catalog scan or each save the viewer notices,
and the retention rule that removes them again. Off by default (``vault.json``'s
``auto_snapshots``, :class:`~solidseas.pdm.settings.AutoSnapshots`): they cost disk space
the person did not ask for.

**Where.** ``<library>/.solidseas/vault/auto``, a snapshot store of their own
(:class:`AutoStore`): records named and keyed as the vault's, each marked ``auto`` with
what took it, and copies of their own. No version is ever stored in the vault and no
check-in is written, so ``pdm status`` and ``pdm checkin`` work as they did: a file whose
only copy since its newest version is an automatic snapshot is still changed, and a
check-in stores it as a version of the vault. Content the vault already holds is read
from the vault's copies and never copied again.

**Reading.** The vault's history (:class:`HistoryStore`: ``pdm log``, ``show``, ``diff``,
``restore`` and the History tab) lists the automatic snapshots among the vault's
versions by time, numbered with them, each marked automatic.

**Retention** (:func:`prune`). Only automatic snapshots are ever removed: never a version
in the vault (a check-in's, a scan's, a restore's, a labelled one), and never the newest
version of a file, automatic or not. The rule keeps those among the ``keep`` newest of
their file or younger than ``keep_days``, then removes the oldest of the rest until the
store's own copies fit ``max_mb``. A copy goes only when no snapshot that stays names it,
or when the vault holds the same content intact (the snapshot is read from there then).
A dry run changes nothing. Applied, the records go first and are flushed, then the
copies, so a crash leaves at most copies no record names, which the next prune removes.
While any record cannot be read, no copy is removed.

**Locks.** Taking automatic snapshots and pruning hold one lock of the store
(``auto/locks/store.lock``, the vault's :func:`~solidseas.pdm.vault._shard_lock`), so a
prune never removes a copy that a snapshot being taken has found and is about to name.
A check-in, a scan or a restore holds only the vault store's own locks and writes
nothing a prune removes, so neither waits for the other.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import stat
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from ..errors import (
    BusyError,
    InvalidArgumentError,
    LinkRefusedError,
    PathRefusedError,
    SolidSeasError,
    VersionUnavailableError,
)
from ..formats.solidworks._io import check_folder_within, open_readonly
from ..versions import snapstore
from ..versions.gitrepo import _is_link
from .checkins import valid_relative
from .settings import AutoSnapshots
from .vault import (
    VAULT_PARTS,
    Vault,
    VaultStore,
    _folded,
    _reason,
    _refuse_link,
    _shard_lock,
    find_library,
    open_vault,
)

AUTO_FOLDER = "auto"
TRIGGERS = snapstore.AUTO_TRIGGERS
_LOCKS = "locks"
_LOCK_NAME = "store"
_KEY = re.compile(r"[0-9a-f]{32}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_SHARD = re.compile(r"[0-9a-f]{2}\Z")


def _auto_locked() -> BusyError:
    from . import vault as _vault

    return BusyError(
        "another program has been taking or pruning this library's automatic snapshots for more than "
        f"{_vault.LOCK_WAIT_SECONDS:g} seconds: try again in a moment",
        detail={"rule": "store_locked"},
    )


def _iso(when: datetime.datetime | None) -> str | None:
    return None if when is None else when.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- the stores
class AutoStore(snapstore.SnapshotStore):
    """``<library>/.solidseas/vault/auto``: the automatic snapshots. Records are keyed by
    the path below the library as the vault's are, and every one it writes is marked
    ``auto``. Its copies are its own, but a copy the vault's store holds intact is never
    made again: such a snapshot is read from the vault."""

    def __init__(self, library: str, vault_store: VaultStore | None = None) -> None:
        super().__init__(os.path.join(library, *VAULT_PARTS, AUTO_FOLDER), "auto", library)
        self.vault_store = vault_store if vault_store is not None else VaultStore(library)

    # paths and folders, as the vault's
    def recorded_path(self, path: str) -> str:
        return self.vault_store.recorded_path(path)

    def key_of(self, rel: str) -> str:
        return self.vault_store.key_of(rel)

    def _check_root(self) -> None:
        cur = self.project
        for name in (*VAULT_PARTS, AUTO_FOLDER):
            cur = os.path.join(cur, name)
            _refuse_link(cur, "a folder of the vault")

    def _make_root(self) -> None:
        self._check_root()
        cur = self.project
        for name in (*VAULT_PARTS, AUTO_FOLDER):
            cur = self._folder(cur, name, create=True)

    def lock(self):
        """The store's one lock, held while snapshots are taken and while a prune removes
        (``busy``, rule ``store_locked``, after 30 s)."""
        self._make_root()
        return _shard_lock(self._folders(_LOCKS, create=True), _LOCK_NAME, _auto_locked)

    # reading
    def newest_of(self, path: str) -> snapstore.Snapshot | None:
        """The newest automatic snapshot of the file at ``path``, from its newest records
        alone."""
        key = self.key_of(self.recorded_path(path))
        self._check_root()
        st = snapstore.lstat_within(self.root, ("files", key))
        if st is None or not stat.S_ISDIR(st.st_mode):
            return None
        return self.vault_store._newest_in(os.path.join(self.root, "files", key), key)

    def own_object(self, sha256: str, size: int) -> bool:
        """Whether the store's own copies hold ``sha256`` (at that size)."""
        return snapstore.SnapshotStore.has_object(self, sha256, size)

    def has_object(self, sha256: str, size: int) -> bool:
        return self.own_object(sha256, size) or self.vault_store.has_object(sha256, size)

    def read(self, snap: snapstore.Snapshot, *, limit: int) -> bytes:
        if self.own_object(snap.sha256, snap.size):
            try:
                return super().read(snap, limit=limit)
            except VersionUnavailableError:
                pass  # removed meanwhile, held by the vault: read from there
        return self.vault_store.read(snap, limit=limit)

    def _known_intact(self, sha: str, size: int, verified: set[str]) -> bool:
        if sha in verified:
            return True
        vs = self.vault_store
        if (self.own_object(sha, size) and self._intact(sha, size)) or (
            vs.has_object(sha, size) and vs._intact(sha, size)
        ):
            verified.add(sha)
            return True
        return False

    # writing: always under the store's lock, so a prune cannot remove a copy found here
    def add_many(self, paths: list[str], **options: Any):  # type: ignore[override]
        if not paths:
            return []
        with self.lock():
            return super().add_many(paths, **options)

    # listing, for retention
    def records(self) -> tuple[list[tuple[snapstore.Snapshot, str, int]], set[str], list[str]]:
        """Every record: ``(snapshot, record file, its size)`` of each one that holds up;
        the hashes named by records that do not hold up but name one (their copies are
        kept); and the record files that could not be read or name no copy (no copy is
        removed while there is one)."""
        self._check_root()
        out: list[tuple[snapstore.Snapshot, str, int]] = []
        foreign: set[str] = set()
        unreadable: list[str] = []
        st = snapstore.lstat_within(self.root, ("files",))
        if st is None or not stat.S_ISDIR(st.st_mode):
            return out, foreign, unreadable
        files = os.path.join(self.root, "files")
        with os.scandir(files) as it:
            folders = [(e.name, e.path) for e in it if _KEY.match(e.name) and e.is_dir(follow_symlinks=False)]
        for key, folder in sorted(folders):
            if _is_link(folder):
                continue
            try:
                names = sorted(n for n in os.listdir(folder) if snapstore._RECORD_NAME.match(n))
            except OSError:
                unreadable.append(folder)
                continue
            for name in names:
                path = os.path.join(folder, name)
                try:
                    rst = os.lstat(path)
                    if _is_link(path) or not stat.S_ISREG(rst.st_mode):
                        continue
                    with open_readonly(path, within=folder) as fh:
                        data = fh.read(snapstore.MAX_RECORD_BYTES + 1)
                except FileNotFoundError:
                    continue
                except (OSError, SolidSeasError):
                    unreadable.append(path)
                    continue
                snap = snapstore.parse_record(data, name)
                if snap is None or not valid_relative(snap.path) or self.key_of(snap.path) != key:
                    # damaged, or another file's: the copy it names is kept, and while what
                    # it names cannot be told, no copy is removed
                    try:
                        obj = json.loads(data.decode("utf-8"))
                    except (UnicodeDecodeError, ValueError, RecursionError):
                        obj = None
                    sha = obj.get("sha256") if isinstance(obj, dict) else None
                    if isinstance(sha, str) and _SHA256.match(sha):
                        foreign.add(sha)
                    else:
                        unreadable.append(path)
                    continue
                out.append((snap, path, rst.st_size))
        return out, foreign, unreadable

    def objects(self) -> dict[str, tuple[str, int]]:
        """``{sha256: (path, size)}`` of every copy in the store's own ``objects`` folder."""
        self._check_root()
        out: dict[str, tuple[str, int]] = {}
        st = snapstore.lstat_within(self.root, ("objects",))
        if st is None or not stat.S_ISDIR(st.st_mode):
            return out
        base = os.path.join(self.root, "objects")
        with os.scandir(base) as it:
            shards = [e.path for e in it if _SHARD.match(e.name) and e.is_dir(follow_symlinks=False)]
        for shard in sorted(shards):
            if _is_link(shard):
                continue
            prefix = os.path.basename(shard)
            try:
                with os.scandir(shard) as it:
                    entries = list(it)
            except OSError:
                continue
            for e in entries:
                if not _SHA256.match(e.name) or not e.name.startswith(prefix):
                    continue
                try:
                    est = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISREG(est.st_mode) and not _is_link(e.path):
                    out[e.name] = (e.path, est.st_size)
        return out

    def bytes_used(self) -> int:
        """The bytes of the store's own copies."""
        return sum(size for _path, size in self.objects().values())


class HistoryStore(VaultStore):
    """The vault's history as the log and the History tab read it: the vault's versions
    and the automatic snapshots together, by time (:class:`AutoStore`). Read only."""

    def __init__(self, library: str, auto: AutoStore | None = None) -> None:
        super().__init__(library)
        self.auto = auto if auto is not None else AutoStore(library, VaultStore(library))

    def snapshots(self, path: str) -> list[snapstore.Snapshot]:
        merged = super().snapshots(path) + self.auto.snapshots(path)
        merged.sort(key=lambda s: (s.taken, s.record))
        return merged

    def has_object(self, sha256: str, size: int) -> bool:
        return super().has_object(sha256, size) or self.auto.own_object(sha256, size)

    def read(self, snap: snapstore.Snapshot, *, limit: int) -> bytes:
        if snap.auto is not None:
            return self.auto.read(snap, limit=limit)
        return super().read(snap, limit=limit)

    def add_many(self, paths: list[str], **options: Any):  # type: ignore[override]
        raise InvalidArgumentError(
            "the history of a library is read only here: store versions through the vault",
            detail={"parameter": "store"},
        )


# --------------------------------------------------------------------------- retention
@dataclass(frozen=True)
class Removal:
    """An automatic snapshot a prune removes: the snapshot, its record file and that
    file's size, and why (``rule``: neither among the newest nor young enough;
    ``size_cap``: the oldest past the size cap)."""

    snapshot: snapstore.Snapshot
    record: str
    record_bytes: int
    reason: str

    def data(self) -> dict[str, Any]:
        s = self.snapshot
        return {
            "path": s.path,
            "version": s.id,
            "taken_utc": _iso(s.taken),
            "trigger": s.auto,
            "size": s.size,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class CopyRemoval:
    """A copy a prune removes from the automatic snapshots' store: no snapshot that stays
    names it (``unused``), or the vault holds the same content intact (``library_holds``)."""

    sha256: str
    path: str
    size: int
    reason: str

    def data(self) -> dict[str, Any]:
        return {"sha256": self.sha256, "bytes": self.size, "reason": self.reason}


@dataclass
class PruneResult:
    """What :func:`prune` found, or did with ``applied``: the rule, the automatic
    snapshots before and after, what goes and why, the bytes that frees and the bytes the
    store's own copies take before and after. ``over_cap`` is True when the copies left
    are still over the cap: only newest versions are left then, which are never removed.
    ``failed`` lists what could not be removed (applied only)."""

    library: str
    applied: bool
    rule: AutoSnapshots
    snapshots: int
    files: int
    newest: int
    removed: list[Removal]
    copies: list[CopyRemoval]
    used_bytes: int
    left_bytes: int
    over_cap: bool
    warnings: list[str] = field(default_factory=list)
    failed: list[dict[str, Any]] = field(default_factory=list)
    freed: int | None = None  # applied: the bytes actually removed

    @property
    def freed_bytes(self) -> int:
        if self.freed is not None:
            return self.freed
        return sum(r.record_bytes for r in self.removed) + sum(c.size for c in self.copies)

    def data(self) -> dict[str, Any]:
        return {
            "applied": self.applied,
            "rule": self.rule.to_json(),
            "snapshots": self.snapshots,
            "files": self.files,
            "kept": self.snapshots - len(self.removed),
            "newest_kept": self.newest,
            "removed": [r.data() for r in self.removed],
            "copies": [c.data() for c in self.copies],
            "freed_bytes": self.freed_bytes,
            "used_bytes": self.used_bytes,
            "left_bytes": self.left_bytes,
            "over_cap": self.over_cap,
            "warnings": list(self.warnings),
            "failed": list(self.failed),
        }


def _plan(
    vault: Vault,
    rule: AutoSnapshots,
    now: datetime.datetime,
    listed: PruneResult | None = None,
) -> PruneResult:
    """What the rule removes now (nothing is removed here). With ``listed``, an earlier
    dry run, only what it listed and the rule still removes: a snapshot it did not list
    stays, and so does every copy such a snapshot names."""
    allowed = None if listed is None else {(r.snapshot.path, r.snapshot.id) for r in listed.removed}
    allowed_copies = None if listed is None else {c.sha256 for c in listed.copies}
    auto = vault.auto
    records, foreign, unreadable = auto.records()
    objects = auto.objects()
    newest = vault.store.newest_all() if records else {}
    held: dict[str, bool] = {}

    def vault_holds(sha: str, size: int) -> bool:
        if sha not in held:
            vs = vault.store
            try:
                held[sha] = vs.has_object(sha, size) and vs._intact(sha, size)
            except (OSError, SolidSeasError):
                held[sha] = False
        return held[sha]

    by_key: dict[str, list[tuple[snapstore.Snapshot, str, int]]] = {}
    for snap, path, size in records:
        by_key.setdefault(auto.key_of(snap.path), []).append((snap, path, size))
    young = datetime.timedelta(days=rule.keep_days)
    refs: dict[str, int] = {}
    removable: list[tuple[snapstore.Snapshot, str, int]] = []  # kept by the rule, removable for the cap
    removals: list[Removal] = []
    protected = 0
    automatic = 0
    for items in by_key.values():
        items.sort(key=lambda t: (t[0].taken, t[0].record), reverse=True)
        top = items[0][0]
        vnew = newest.get(_folded(top.path))
        top_newest = vnew is None or top.taken > vnew.taken
        rank = 0
        for i, (snap, path, size) in enumerate(items):
            if snap.auto is None:  # not automatic: never removed
                refs[snap.sha256] = refs.get(snap.sha256, 0) + 1
                continue
            automatic += 1
            keep_newest = i == 0 and top_newest
            if keep_newest:
                protected += 1
            may_go = allowed is None or (snap.path, snap.id) in allowed
            if keep_newest or rank < rule.keep or now - snap.taken < young or not may_go:
                refs[snap.sha256] = refs.get(snap.sha256, 0) + 1
                if not keep_newest and may_go:
                    removable.append((snap, path, size))
            else:
                removals.append(Removal(snap, path, size, "rule"))
            rank += 1

    def own_bytes() -> int:
        return sum(
            size
            for sha, (_p, size) in objects.items()
            if (refs.get(sha, 0) > 0 or sha in foreign) and not vault_holds(sha, size)
        )

    used = sum(size for _p, size in objects.values())
    cap = rule.max_bytes
    left = own_bytes()
    if cap is not None and left > cap:
        removable.sort(key=lambda t: (t[0].taken, t[0].record))
        for snap, path, size in removable:
            if left <= cap:
                break
            removals.append(Removal(snap, path, size, "size_cap"))
            refs[snap.sha256] -= 1
            obj = objects.get(snap.sha256)
            if (
                refs[snap.sha256] == 0
                and obj is not None
                and snap.sha256 not in foreign
                and not vault_holds(snap.sha256, obj[1])
            ):
                left -= obj[1]
    copies: list[CopyRemoval] = []
    warnings: list[str] = []
    if unreadable:
        first = os.path.relpath(unreadable[0], vault.root).replace(os.sep, "/")
        warnings.append(
            f"{len(unreadable):,} records of automatic snapshots could not be read ({first} first), so no "
            "copy is removed: remove or repair them, then prune again"
        )
    else:
        for sha, (path, size) in sorted(objects.items()):
            if allowed_copies is not None and sha not in allowed_copies:
                continue
            if refs.get(sha, 0) == 0 and sha not in foreign:
                copies.append(CopyRemoval(sha, path, size, "unused"))
            elif vault_holds(sha, size):
                copies.append(CopyRemoval(sha, path, size, "library_holds"))
    removals.sort(key=lambda r: (r.snapshot.path.casefold(), r.snapshot.taken))
    gone = {c.sha256 for c in copies}
    left = sum(size for sha, (_p, size) in objects.items() if sha not in gone)
    return PruneResult(
        vault.root,
        False,
        rule,
        automatic,
        len(by_key),
        protected,
        removals,
        copies,
        used,
        left,
        cap is not None and left > cap,
        warnings,
    )


def prune(
    vault: Vault,
    *,
    apply: bool = False,
    rule: AutoSnapshots | None = None,
    plan: PruneResult | None = None,
    now: datetime.datetime | None = None,
) -> PruneResult:
    """Apply the retention rule (``rule``, else the library's) to the automatic snapshots:
    with ``apply`` False, a dry run that lists what would go and the bytes it would free
    and changes nothing; with ``apply``, remove it under the store's lock, the records
    first. ``plan``, a dry run's result, limits what is removed to what it listed and
    the rule still removes. Never removes anything but an automatic snapshot, nor the
    newest version of a file, nor a copy a snapshot that stays still names."""
    rule = rule if rule is not None else vault.settings.auto_snapshots
    now = now if now is not None else datetime.datetime.now(datetime.UTC)
    if not apply:
        return _plan(vault, rule, now)
    if not os.path.isdir(vault.auto.root):
        return _plan(vault, rule, now)
    with vault.auto.lock():
        return _apply(vault, _plan(vault, rule, now, plan))


def _apply(vault: Vault, result: PruneResult) -> PruneResult:
    from ..model import error_code

    freed = 0
    failed: list[dict[str, Any]] = []
    still_named: set[str] = set()
    folders: set[str] = set()
    removed: list[Removal] = []
    for r in result.removed:
        try:
            freed += _remove_file(r.record)
            folders.add(os.path.dirname(r.record))
            removed.append(r)
        except FileNotFoundError:
            continue  # removed meanwhile: not counted
        except (OSError, SolidSeasError) as exc:
            failed.append({"path": r.snapshot.path, "code": error_code(exc), "message": str(exc)})
            still_named.add(r.snapshot.sha256)
    for folder in sorted(folders):
        snapstore.sync_folder(folder)
        try:
            os.rmdir(folder)  # a file with no automatic snapshot left
        except OSError:
            pass
    if folders:
        snapstore.sync_folder(os.path.join(vault.auto.root, "files"))
    copies: list[CopyRemoval] = []
    shards: set[str] = set()
    for c in result.copies:
        if c.sha256 in still_named and c.reason == "unused":
            continue
        try:
            freed += _remove_file(c.path)
            shards.add(os.path.dirname(c.path))
            copies.append(c)
        except FileNotFoundError:
            continue
        except (OSError, SolidSeasError) as exc:
            failed.append({"path": c.sha256, "code": error_code(exc), "message": str(exc)})
    for shard in sorted(shards):
        snapstore.sync_folder(shard)
    result.removed = removed
    result.copies = copies
    result.applied = True
    result.failed = failed
    result.freed = freed
    left = vault.auto.bytes_used()
    result.left_bytes = left
    cap = result.rule.max_bytes
    result.over_cap = cap is not None and left > cap
    return result


def _remove_file(path: str) -> int:
    """Remove one file of the store, never through a link: its size."""
    st = os.lstat(path)
    if _is_link(path) or not stat.S_ISREG(st.st_mode):
        raise LinkRefusedError(
            f"{path}: not a plain file of the store, which is never removed through", detail={"rule": "link"}
        )
    os.remove(path)
    return st.st_size


# --------------------------------------------------------------------------- taking
@dataclass
class AutoResult:
    """What one round of automatic snapshots did: whether the library takes them for this
    trigger (``enabled``), the snapshots taken, how many files were unchanged since their
    newest version or automatic snapshot, the files left out (``size_cap`` for one larger
    than the cap itself, or a link or a folder that could not be listed), those that
    failed, and the prune that followed."""

    library: str
    trigger: str
    enabled: bool
    taken: list[dict[str, Any]] = field(default_factory=list)
    unchanged: int = 0
    skipped: list[dict[str, Any]] = field(default_factory=list)
    failed: list[dict[str, Any]] = field(default_factory=list)
    pruned: PruneResult | None = None

    def data(self) -> dict[str, Any]:
        return {
            "library": self.library,
            "trigger": self.trigger,
            "enabled": self.enabled,
            "taken": list(self.taken),
            "unchanged": self.unchanged,
            "skipped": list(self.skipped),
            "failed": list(self.failed),
            "pruned": None if self.pruned is None else self.pruned.data(),
        }

    def brief(self) -> dict[str, Any]:
        """The counts a catalog scan reports for the library."""
        p = self.pruned
        return {
            "library": self.library,
            "taken": len(self.taken),
            "unchanged": self.unchanged,
            "skipped": len(self.skipped),
            "failed": len(self.failed),
            "removed": 0 if p is None else len(p.removed),
            "freed_bytes": 0 if p is None else p.freed_bytes,
            "error": None,
        }


def _files(vault: Vault, paths: Iterable[str | os.PathLike] | None, skipped: list[dict[str, Any]]):
    """``{folded rel: (rel, full, lstat)}`` of the tracked regular files at or below
    ``paths`` (the library when None). A path outside the library, in a tool's folder or
    gone is passed over."""
    found: dict[str, tuple[str, str, os.stat_result]] = {}
    for p in [None] if paths is None else list(paths):
        if p is None:
            rel = ""
        else:
            try:
                rel = vault.relative(p)
            except PathRefusedError:
                continue
        if rel and any(vault._skip_name(x) for x in rel.split("/")):
            continue
        full = vault.absolute(rel)
        try:
            st = os.lstat(full)
        except OSError:
            continue
        if _is_link(full):
            if rel:
                skipped.append({"path": rel, "reason": "link"})
            continue
        try:
            if stat.S_ISDIR(st.st_mode):
                check_folder_within(full, vault.root)
                for frel, ffull, fst in vault._walk(rel, skipped):
                    found.setdefault(_folded(frel), (frel, ffull, fst))
            elif stat.S_ISREG(st.st_mode) and vault._tracked_rel(rel):
                check_folder_within(os.path.dirname(full), vault.root)
                found.setdefault(_folded(rel), (rel, full, st))
        except (OSError, SolidSeasError) as exc:
            skipped.append({"path": rel, "reason": _reason(exc)})
    return found


def take(
    vault: Vault,
    paths: Iterable[str | os.PathLike] | None = None,
    *,
    trigger: str,
    now: datetime.datetime | None = None,
) -> AutoResult:
    """Take an automatic snapshot of each tracked file at or below ``paths`` (files or
    folders; the library when None) that changed since its newest version in the vault
    and since its newest automatic snapshot, when the library's setting takes them for
    ``trigger`` (``scan`` or ``save``); then apply the retention rule when any was taken.

    A file whose size and modification time are those of either is unchanged without
    being read; any other is hashed, and taken only when its content is neither's. A file
    larger than the size cap itself is left out with ``size_cap``, since no prune could
    make room for it; every other is taken, and the prune that follows removes the oldest
    automatic snapshots until the store's own copies fit the cap again (never a file's
    newest version, so the newest work is always kept). Nothing is written when nothing
    changed."""
    from ..model import error_code

    if trigger not in TRIGGERS:
        raise InvalidArgumentError(
            f"trigger is one of {', '.join(TRIGGERS)}", detail={"parameter": "trigger"}
        )
    rule = vault.settings.auto_snapshots
    enabled = rule.at_scan if trigger == "scan" else rule.at_save
    result = AutoResult(vault.root, trigger, enabled)
    if not enabled:
        return result
    files = _files(vault, paths, result.skipped)
    if not files:
        return result
    index = vault.store.newest_all()
    auto = vault.auto
    todo: list[tuple[str, str, int]] = []
    touched: list[tuple[snapstore.Snapshot, int, int]] = []
    for key in sorted(files):
        rel, full, st = files[key]
        vnew = index.get(key)
        if vnew is not None and (vnew.size, vnew.mtime_ns) == (st.st_size, st.st_mtime_ns):
            result.unchanged += 1
            continue
        try:
            anew = auto.newest_of(full)
        except (OSError, SolidSeasError):
            anew = None
        if anew is not None and (anew.size, anew.mtime_ns) == (st.st_size, st.st_mtime_ns):
            result.unchanged += 1
            continue
        try:
            sha, size, mtime_ns = vault._hash(full)
        except FileNotFoundError:
            continue
        except (OSError, SolidSeasError) as exc:
            result.failed.append({"path": rel, "code": error_code(exc), "message": str(exc)})
            continue
        if vnew is not None and sha == vnew.sha256:
            touched.append((vnew, size, mtime_ns))
            result.unchanged += 1
            continue
        if anew is not None and sha == anew.sha256:
            result.unchanged += 1
            continue
        todo.append((rel, full, size))
    if touched:
        vault.store.note_seen(touched)
    if not todo:
        return result
    cap = rule.max_bytes
    chosen: list[tuple[str, str, int]] = []
    for rel, full, size in todo:
        if cap is not None and size > cap:
            result.skipped.append({"path": rel, "reason": "size_cap"})
            continue
        chosen.append((rel, full, size))
    if not chosen:
        return result
    try:
        outcomes = auto.add_many([full for _rel, full, _size in chosen], auto=trigger)
    except BusyError as exc:
        for rel, _full, _size in chosen:
            result.failed.append({"path": rel, "code": error_code(exc), "message": str(exc)})
        return result
    for (rel, _full, _size), outcome in zip(chosen, outcomes, strict=True):
        if isinstance(outcome, BaseException):
            result.failed.append({"path": rel, "code": error_code(outcome), "message": str(outcome)})
            continue
        snap, new = outcome
        if not new:
            result.unchanged += 1
            continue
        result.taken.append({"path": rel, "version": snap.id, "size": snap.size, "sha256": snap.sha256})
    if result.taken:
        try:
            result.pruned = prune(vault, apply=True, rule=rule, now=now)
        except (OSError, SolidSeasError) as exc:
            result.failed.append(
                {"path": "", "code": error_code(exc), "message": f"the prune that follows: {exc}"}
            )
    return result


# --------------------------------------------------------------------------- the triggers
def after_catalog_scan(folders: Iterable[str]) -> list[dict[str, Any]]:
    """The automatic snapshots of a catalog scan of ``folders`` (its roots): for each
    library that holds one of them and takes automatic snapshots at a scan, a round over
    the folders of the scan inside it (the whole library for its own top folder). Each
    library's :meth:`AutoResult.brief`, with ``error`` set when it could not be done. Never
    raises: a catalog scan does not fail for its snapshots."""
    from ..model import error_info

    groups: dict[str, list[str]] = {}
    out: list[dict[str, Any]] = []
    for folder in folders:
        try:
            lib = find_library(folder)
        except (OSError, SolidSeasError):
            continue
        if lib is not None:
            groups.setdefault(lib, []).append(os.path.abspath(folder))
    for lib, paths in groups.items():
        try:
            vault = open_vault(lib)
            if not vault.settings.auto_snapshots.at_scan:
                continue
            out.append(take(vault, paths, trigger="scan").brief())
        except Exception as exc:  # noqa: BLE001 - reported with the scan, never raised
            out.append(
                {
                    "library": lib,
                    "taken": 0,
                    "unchanged": 0,
                    "skipped": 0,
                    "failed": 0,
                    "removed": 0,
                    "freed_bytes": 0,
                    "error": error_info(exc, reader_message=False),
                }
            )
    return out


def snapshot_saved(path: str | os.PathLike) -> AutoResult | None:
    """An automatic snapshot of the file at ``path``, which the viewer noticed was saved,
    when it lies in a library that takes them at a save: the round's result, or None
    outside a library."""
    lib = find_library(path)
    if lib is None:
        return None
    return take(open_vault(lib), [path], trigger="save")


def info(vault: Vault) -> dict[str, Any]:
    """The setting and what the automatic snapshots hold now: how many, of how many files,
    and the bytes of the store's own copies."""
    there = os.path.isdir(vault.auto.root)
    records = vault.auto.records()[0] if there else []
    automatic = [snap for snap, _p, _s in records if snap.auto is not None]
    return {
        "settings": vault.settings.auto_snapshots.to_json(),
        "snapshots": len(automatic),
        "files": len({vault.auto.key_of(s.path) for s in automatic}),
        "used_bytes": vault.auto.bytes_used() if there else 0,
    }


__all__ = [
    "AUTO_FOLDER",
    "TRIGGERS",
    "AutoResult",
    "AutoStore",
    "CopyRemoval",
    "HistoryStore",
    "PruneResult",
    "Removal",
    "after_catalog_scan",
    "info",
    "prune",
    "snapshot_saved",
    "take",
]
