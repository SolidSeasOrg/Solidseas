"""A library folder's vault: its settings, its history and check-ins (``docs/PDM.md``).

A library is a folder that ``pdm init`` gave a ``.solidseas/vault`` folder. The vault
keeps every version of every tracked CAD file in one snapshot store
(:class:`~solidseas.versions.snapstore.SnapshotStore`, ``docs/VERSIONS.md`` 4) whose
records name files by their path below the library, so the library can move. Check-ins
are records of their own (:mod:`.checkins`).

**What it writes.** Only its own ``.solidseas`` folder in the library, the file a
restore puts back, and the copies the common-parts library and ``check --fix`` make
(:mod:`.library`), each through a temporary name and a rename, never through a link
(``docs/PDM.md`` 7). A restore stores the current file as a version before it writes.
Every source file is opened read-only below the library with no link on the way
followed; a file or folder that is a link is never tracked.

**Fast status.** A file whose size and modification time are those of its newest
version is unchanged without being read; only the others are hashed. The newest
version of every file comes from an index, ``newest.json``, kept up to date through
the store's marks (:meth:`VaultStore.newest_all`, ``docs/VERSIONS.md`` 4.5), so a
status reads the records only of files whose versions changed since. In the same way the
check-in index, ``checkin-index.json`` (:class:`_CheckinIndex`), keeps a copy of every
check-in record, so a log or a status reads only the records written since.

**Read only.** A vault opened with ``read_only`` (``open_vault(path, read_only=True)``,
as the REST service opens one) writes nothing at all: both indexes are read when they
are there and otherwise made from the records, and kept in memory for as long as the
vault object lives, never written. Storing a version or a check-in in it is refused
(``output_refused``, rule ``read_only``).

**What is tracked.** CAD files below the library, in no tool's folder
(:data:`~solidseas.pdm.settings.TOOL_FOLDERS`). A name that starts with a dot is the
user's like any other, unless the settings' ``skip_hidden`` says otherwise.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime
import errno
import fnmatch
import hashlib
import json
import os
import re
import secrets
import stat
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from .. import __version__
from ..errors import (
    BusyError,
    InvalidArgumentError,
    LinkRefusedError,
    OutputRefusedError,
    PathRefusedError,
    SolidSeasError,
)
from ..formats import registry
from ..formats.solidworks._io import check_folder_within, open_readonly, relative_parts
from ..resolve.names import component_problem, fold
from ..versions import snapstore
from ..versions.gitrepo import _is_link
from .checkins import (
    CHECKIN_NAME,
    MAX_CHECKIN_BYTES,
    MAX_CHECKIN_FILES,
    MAX_LABEL,
    MAX_WHO,
    YEAR_NAME,
    Checkin,
    CheckinFile,
    checkin_from_json,
    record_json,
    valid_label,
    valid_relative,
)
from .settings import AutoSnapshots, Settings, tool_name

VAULT_PARTS = (".solidseas", "vault")
SETTINGS_NAME = "vault.json"
DRAWING_EXPORTS = (".pdf", ".dxf")
STATES = ("new", "changed", "gone", "unchanged")
_CHUNK = 1 << 20
_FOLD = sys.platform in ("win32", "darwin")
_O_BINARY = getattr(os, "O_BINARY", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_NEW_FILE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY | _O_NOFOLLOW | _O_CLOEXEC
_KEY = re.compile(r"[0-9a-f]{32}\Z")
_MTIME = re.compile(r"-?\d{1,20}\Z")
_HIDDEN_ATTRIBUTE = 0x2  # FILE_ATTRIBUTE_HIDDEN
NEWEST_NAME = "newest.json"
NEWEST_VERSION = 1
_MAX_NEWEST_BYTES = 512 << 20
_MARKS = "marks"
_MARK_NAME = re.compile(r"(\d{8}T\d{12}Z)-([0-9a-f]{12})\.(pending|json)\Z")
_MARK_ID = re.compile(r"\d{8}T\d{12}Z-[0-9a-f]{12}\Z")
_MARK_STALE_SECONDS = 24 * 3600
_MAX_MARK_BYTES = 1 << 20
_LOCKS = "locks"
LOCK_WAIT_SECONDS = 30.0
_LOCK_HELD = {errno.EACCES, errno.EAGAIN, errno.EDEADLK, getattr(errno, "EDEADLOCK", errno.EDEADLK)}
_THREAD_LOCKS: dict[str, threading.Lock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()
CHECKIN_INDEX_NAME = "checkin-index.json"
CHECKIN_INDEX_VERSION = 1
_MAX_CHECKIN_INDEX_BYTES = 512 << 20


def _iso(when: datetime.datetime | None) -> str | None:
    return None if when is None else when.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_ns(mtime_ns: int | None) -> str | None:
    if mtime_ns is None:
        return None
    try:
        return _iso(datetime.datetime.fromtimestamp(mtime_ns / 1e9, datetime.UTC))
    except (OverflowError, OSError, ValueError):
        return None


def _folded(rel: str) -> str:
    return fold(rel) if _FOLD else rel


def _refuse_link(path: str, what: str) -> None:
    if _is_link(path):
        raise LinkRefusedError(f"{path}: {what} is a link, which is never followed", detail={"rule": "link"})


def _nearest_folder(folder: str) -> str:
    """``folder``, or the nearest folder above it that is still there, so the history of
    a file whose folder was deleted can be read and the file put back."""
    while not os.path.lexists(folder):
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    return folder


def _make_folders(base: str, parts: list[str]) -> str:
    """``base`` joined with ``parts``, each folder made when missing; a link or a file on
    the way is refused."""
    cur = base
    for name in parts:
        cur = os.path.join(cur, name)
        _refuse_link(cur, "a folder on the way")
        try:
            os.mkdir(cur)
        except FileExistsError:
            pass
        if _is_link(cur) or not os.path.isdir(cur):
            raise PathRefusedError(f"{cur}: not a folder", detail={"rule": "not_a_folder"})
    return cur


# --------------------------------------------------------------------------- the store
class VaultStore(snapstore.SnapshotStore):
    """The vault's snapshot store, ``<library>/.solidseas/vault/store``. Its records keep
    the path below the library, as a project's store does, so the library can move."""

    def __init__(self, library: str, *, read_only: bool = False) -> None:
        super().__init__(os.path.join(library, *VAULT_PARTS, "store"), "vault", library)
        self.read_only = read_only
        self._kept_newest: _NewestCache | None = None  # the read-only store's cache, in memory

    def _load_newest(self) -> _NewestCache | None:
        """The newest-version cache: the one kept in memory by a read-only store, else
        the file's when it holds up."""
        if self.read_only and self._kept_newest is not None:
            return self._kept_newest
        return _NewestCache.load(self)

    def _save_newest(self, cache: _NewestCache) -> None:
        """Write the cache, or keep it in memory in a read-only store."""
        if self.read_only:
            self._kept_newest = cache
        else:
            cache.save(self)

    def recorded_path(self, path: str) -> str:
        full = os.path.abspath(os.fspath(path))
        try:
            parts = relative_parts(full, self.project)
        except PathRefusedError:
            raise PathRefusedError(
                "the file is not inside the library", detail={"rule": "outside_library"}
            ) from None
        return "/".join(parts)

    def _check_root(self) -> None:
        cur = self.project
        for name in (*VAULT_PARTS, "store"):
            cur = os.path.join(cur, name)
            _refuse_link(cur, "a folder of the vault")

    def _refuse_read_only(self) -> None:
        if self.read_only:
            raise OutputRefusedError(
                "the library was opened to be read only, so nothing is stored in it",
                detail={"rule": "read_only"},
            )

    def _make_root(self) -> None:
        self._refuse_read_only()
        self._check_root()
        cur = self.project
        for name in (*VAULT_PARTS, "store"):
            cur = self._folder(cur, name, create=True)

    def _folders(self, *names: str, create: bool) -> str:
        if create:
            self._refuse_read_only()
        return super()._folders(*names, create=create)

    def key_of(self, rel: str) -> str:
        """The record folder of the file at ``rel`` below the library."""
        return hashlib.sha256(_folded(rel).encode("utf-8", "surrogatepass")).hexdigest()[:32]

    def newest(self, key: str) -> snapstore.Snapshot | None:
        """The newest record in the folder ``key`` that holds up and names a file of that
        key. Only the newest names are read, so this stays cheap however many versions a
        file has."""
        self._check_root()
        st = snapstore.lstat_within(self.root, ("files", key))  # refuses a link on the way
        if st is None or not stat.S_ISDIR(st.st_mode):
            return None
        return self._newest_in(os.path.join(self.root, "files", key), key)

    def newest_of(self, path: str) -> snapstore.Snapshot | None:
        """The newest snapshot of the file at ``path``, from its newest records alone, so
        storing a file with a long history does not read every version's record."""
        return self.newest(self.key_of(self.recorded_path(path)))

    def _newest_in(self, folder: str, key: str) -> snapstore.Snapshot | None:
        """As :meth:`newest`, for a record folder already checked to be no link."""
        try:
            names = sorted((n for n in os.listdir(folder) if snapstore._RECORD_NAME.match(n)), reverse=True)
        except (FileNotFoundError, NotADirectoryError):
            return None
        for name in names:
            try:
                with open_readonly(os.path.join(folder, name), within=folder) as fh:
                    data = fh.read(snapstore.MAX_RECORD_BYTES + 1)
            except (OSError, SolidSeasError):
                continue
            snap = snapstore.parse_record(data, name)
            if snap is None or not valid_relative(snap.path) or self.key_of(snap.path) != key:
                continue
            return snap
        return None

    def _key_folders(self) -> dict[str, str] | None:
        """``{key: folder}`` of every record folder, or None when there is no ``files``."""
        st = snapstore.lstat_within(self.root, ("files",))
        if st is None or not stat.S_ISDIR(st.st_mode):
            return None
        files = os.path.join(self.root, "files")
        with os.scandir(files) as it:
            return {
                e.name: e.path
                for e in it
                if _KEY.match(e.name)
                and e.is_dir(follow_symlinks=False)
                and not (sys.platform == "win32" and _is_link(e.path))
            }

    def newest_all(self) -> dict[str, snapstore.Snapshot]:
        """The newest snapshot of every file the store has, keyed by its folded path.

        It comes from the newest-version cache (``newest.json``, :class:`_NewestCache`)
        when that holds up, after reading again only the record folders that changed
        since it was written; otherwise every record folder is read and the cache is
        written anew. The records stay the truth: the cache can always be deleted."""
        self._check_root()
        marks = self._list_marks()  # listed before any record is read
        folders = self._key_folders()
        if folders is None:
            folders = {}  # no version stored yet
        cache = self._load_newest()
        if cache is None:
            entries = {key: self._newest_in(folder, key) for key, folder in folders.items()}
            cache = _NewestCache(entries, {m for m, done, old in marks if done or old})
            self._save_newest(cache)
            return cache.index()
        stale: set[str] = set(folders) - set(cache.entries)  # written without a mark
        gone = set(cache.entries) - set(folders)
        absorbed = set()
        for name, done, old in marks:
            if name in cache.marks:
                continue
            keys = self._read_mark(name, done)
            if keys is None:  # a mark that does not hold up: read every folder
                stale = set(folders)
                absorbed.add(name)
                continue
            stale.update(k for k in keys if k in folders)
            if done or old:
                absorbed.add(name)
        for key in gone:
            del cache.entries[key]
        for key in stale:
            cache.entries[key] = self._newest_in(folders[key], key)
        if gone or stale or absorbed:
            cache.marks |= absorbed
            self._save_newest(cache)
        return cache.index()

    # ------------------------------------------------------------------ marks
    # A mark is a small file the vault writes, and flushes, before a batch of records:
    # ``marks/<time>-<id>.pending`` lists the record folders (keys) about to change, and
    # becomes ``.json`` once those records are on disk. The cache notes the marks it has
    # taken in; a reader reads again the folders of any mark it has not, and takes in a
    # finished mark (or one left pending by a crash a day ago). Marks are never
    # rewritten, so two programs writing at once never hide each other's records.
    def _marks_folder(self, *, create: bool) -> str:
        return self._folders(_MARKS, create=create)

    def _list_marks(self) -> list[tuple[str, bool, bool]]:
        """``(name, finished, old)`` of every mark, ``old`` for a pending one left a day
        ago or more."""
        st = snapstore.lstat_within(self.root, (_MARKS,))
        if st is None or not stat.S_ISDIR(st.st_mode):
            return []
        now = datetime.datetime.now(datetime.UTC)
        out = []
        for name in os.listdir(os.path.join(self.root, _MARKS)):
            m = _MARK_NAME.match(name)
            if m is None:
                continue
            done = m.group(3) == "json"
            old = False
            if not done:
                try:
                    when = datetime.datetime.strptime(m.group(1), "%Y%m%dT%H%M%S%fZ").replace(
                        tzinfo=datetime.UTC
                    )
                except ValueError:
                    continue
                old = (now - when).total_seconds() >= _MARK_STALE_SECONDS
            out.append((f"{m.group(1)}-{m.group(2)}", done, old))
        return out

    def _read_mark(self, name: str, done: bool) -> list[str] | None:
        """The keys a mark lists, or None when it cannot be read or does not hold up."""
        folder = os.path.join(self.root, _MARKS)
        path = os.path.join(folder, f"{name}.{'json' if done else 'pending'}")
        try:
            with open_readonly(path, within=folder) as fh:
                data = fh.read(_MAX_MARK_BYTES + 1)
        except FileNotFoundError:
            if done:
                return None
            return self._read_mark(name, True)  # finished meanwhile
        except (OSError, SolidSeasError):
            return None
        try:
            obj = json.loads(data.decode("ascii"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            return None
        keys = obj.get("keys") if isinstance(obj, dict) and obj.get("v") == 1 else None
        if len(data) > _MAX_MARK_BYTES or not isinstance(keys, list):
            return None
        if not all(isinstance(k, str) and _KEY.match(k) for k in keys):
            return None
        return keys

    def _mark_begin(self, keys: list[str]) -> str | None:
        folder = self._marks_folder(create=True)
        now = datetime.datetime.now(datetime.UTC)
        name = f"{now.strftime('%Y%m%dT%H%M%S%f')}Z-{secrets.token_hex(6)}"
        path = os.path.join(folder, f"{name}.pending")
        data = json.dumps({"v": 1, "keys": sorted(set(keys))}, separators=(",", ":")).encode("ascii")
        fd = os.open(path, _NEW_FILE, 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        snapstore.sync_file(path)
        snapstore.sync_folder(folder)
        return name

    def _mark_end(self, mark: str) -> None:
        folder = os.path.join(self.root, _MARKS)
        try:
            os.rename(os.path.join(folder, f"{mark}.pending"), os.path.join(folder, f"{mark}.json"))
        except OSError:
            pass  # it stays pending, and is taken in once it is a day old

    def _record_lock(self, key: str) -> contextlib.AbstractContextManager[Any]:
        """The lock of the store shard that holds the record folder ``key``
        (:func:`_shard_lock`), held while a check-in, scan or restore reads the file's
        newest record again and writes its own."""
        return _shard_lock(self._folders(_LOCKS, create=True), key[:2])

    def note_seen(self, seen: list[tuple[snapstore.Snapshot, int, int]]) -> None:
        """Note that each file, found with ``(size, mtime_ns)``, still holds its newest
        version ``snapshot`` (a status hashed it and compared), so that the next status
        takes it as unchanged without reading it (:class:`_NewestCache`, ``seen``). No
        version is stored and no record written. Only an existing cache that holds up is
        changed, and a note is kept only while its version is still the file's newest."""
        try:
            cache = self._load_newest()
            if cache is None:
                return
            noted = False
            for snap, size, mtime_ns in seen:
                if not valid_relative(snap.path):
                    continue
                key = self.key_of(snap.path)
                have = cache.entries.get(key)
                if have is None or have.record != snap.record or have.size != size:
                    continue  # another version was stored meanwhile
                cache.seen[key] = (snap.record, mtime_ns)
                noted = True
            if noted:
                self._save_newest(cache)
        except (OSError, SolidSeasError):
            pass  # a note not kept costs one more reading of the file

    def _records_added(self, snaps: list[snapstore.Snapshot], marks: list[str]) -> None:
        """Bring the cache up to date with the records just written, so the next status
        need not read them. Only an existing cache that holds up is updated."""
        try:
            cache = self._load_newest()
            if cache is None:
                self.newest_all()  # made from the records, these among them
                return
            for snap in snaps:
                if not valid_relative(snap.path):
                    continue
                key = self.key_of(snap.path)
                have = cache.entries.get(key)
                if have is None or have.record < snap.record:
                    cache.entries[key] = snap
            done = {name for name, finished, _old in self._list_marks() if finished}
            cache.marks |= {m for m in marks if m in done}
            self._save_newest(cache)
        except (OSError, SolidSeasError):
            pass  # a cache not updated is read again from the records


@contextlib.contextmanager
def _shard_lock(folder: str, shard: str, busy: Callable[[], BusyError] | None = None) -> Iterator[None]:
    """A short-lived lock of one shard of the store (``locks/<2 hex>.lock``, one for each
    first byte of a record folder's key), so that two programs, or two threads, storing
    the same file at the same instant write one record: the second finds the first's
    record once it has the lock. A threading lock keeps out the other threads of this
    program, and a lock of the file's first byte (``msvcrt.locking`` on Windows,
    ``fcntl.lockf`` elsewhere) the other programs, also on a network share that takes
    locks. The system lets go of that lock when a program ends or crashes, so a library
    is never left locked; the lock file stays, empty, and is used again.

    A lock still held after :data:`LOCK_WAIT_SECONDS` is ``busy`` (rule
    ``store_locked``) for that file alone; a holder keeps it for a few milliseconds. On
    a file system that offers no locks the store goes on without one, reading the newest
    record again just before it writes, as it did before. ``busy`` makes the error a lock
    held too long raises (:func:`_store_locked`'s by default)."""
    busy = busy or _store_locked
    path = os.path.join(folder, f"{shard}.lock")
    wait = LOCK_WAIT_SECONDS
    with _THREAD_LOCKS_GUARD:
        held = _THREAD_LOCKS.setdefault(os.path.normcase(os.path.abspath(path)), threading.Lock())
    deadline = time.monotonic() + wait
    if not held.acquire(timeout=wait):
        raise busy()
    try:
        _refuse_link(path, "a lock file of the vault")
        fd = os.open(path, os.O_RDWR | os.O_CREAT | _O_BINARY | _O_NOFOLLOW | _O_CLOEXEC, 0o600)
        try:
            locked = _lock_file(fd, deadline, busy)
            try:
                yield
            finally:
                if locked:
                    _unlock_file(fd)
        finally:
            os.close(fd)
    finally:
        held.release()


def _store_locked() -> BusyError:
    return BusyError(
        f"another program has been storing this file for more than {LOCK_WAIT_SECONDS:g} seconds: "
        "try again in a moment",
        detail={"rule": "store_locked"},
    )


def _lock_file(fd: int, deadline: float, busy: Callable[[], BusyError] | None = None) -> bool:
    """Lock the first byte of the open file ``fd``, waiting until ``deadline``
    (``time.monotonic``): True once locked, False when the file system offers no locks.
    Past the deadline ``busy()`` (:func:`_store_locked` by default) is raised."""
    delay = 0.002
    while True:
        try:
            if sys.platform == "win32":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, 0)
            return True
        except OSError as exc:
            if exc.errno not in _LOCK_HELD:
                return False
        if time.monotonic() >= deadline:
            raise (busy or _store_locked)()
        time.sleep(delay)
        delay = min(delay * 2, 0.05)


def _unlock_file(fd: int) -> None:
    try:
        if sys.platform == "win32":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.lockf(fd, fcntl.LOCK_UN, 1, 0)
    except OSError:
        pass  # closing the file lets go of the lock too


class _NewestCache:
    """``.solidseas/vault/newest.json``: the newest record of each record folder (None for
    a folder with none that holds up), and the marks already taken in. It is derived from
    the records and rebuilt from them whenever it is missing or does not hold up, so it
    is written with a temporary name and a rename but never flushed, and a crash that
    cuts it short costs one full read of the records.

    ``seen`` holds, for a record folder, a modification time its file was found with
    while it still held the newest version (hashed and compared by a status), with that
    version's record name: a file a copy tool or a Git checkout only touched is then
    taken as unchanged without being read again (:meth:`index`). It is not history, so it
    is kept here and never in the records: the file has no new version, and a note lost
    with the cache costs one more reading of the file. A note whose record is no longer
    the folder's newest is dropped."""

    def __init__(
        self,
        entries: dict[str, snapstore.Snapshot | None],
        marks: set[str],
        seen: dict[str, tuple[str, int]] | None = None,
    ) -> None:
        self.entries = entries
        self.marks = marks
        self.seen = {} if seen is None else seen

    @staticmethod
    def path(store: VaultStore) -> str:
        return os.path.join(os.path.dirname(store.root), NEWEST_NAME)

    @classmethod
    def load(cls, store: VaultStore) -> _NewestCache | None:
        path = cls.path(store)
        try:
            with open_readonly(path, within=os.path.dirname(path)) as fh:
                data = fh.read(_MAX_NEWEST_BYTES + 1)
        except (OSError, SolidSeasError):
            return None
        if len(data) > _MAX_NEWEST_BYTES:
            return None
        try:
            obj = json.loads(data.decode("ascii"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            return None
        if not isinstance(obj, dict) or obj.get("v") != NEWEST_VERSION:
            return None
        marks, files = obj.get("marks"), obj.get("files")
        if not isinstance(marks, list) or not isinstance(files, dict):
            return None
        if not all(isinstance(m, str) and _MARK_ID.match(m) for m in marks):
            return None
        entries: dict[str, snapstore.Snapshot | None] = {}
        for key, item in files.items():
            if not _KEY.match(key):
                return None
            if item is None:
                entries[key] = None
                continue
            if not isinstance(item, list) or len(item) != 2 or not isinstance(item[0], str):
                return None
            snap = snapstore.record_from_json(item[1], item[0])
            if snap is None or not valid_relative(snap.path) or store.key_of(snap.path) != key:
                return None
            entries[key] = snap
        seen: dict[str, tuple[str, int]] = {}
        noted = obj.get("seen", {})  # a cache an older SolidSeas wrote has none
        if not isinstance(noted, dict):
            return None
        for key, item in noted.items():
            if (
                not _KEY.match(key)
                or not isinstance(item, list)
                or len(item) != 2
                or not isinstance(item[0], str)
                or not snapstore._RECORD_NAME.match(item[0])
                or not isinstance(item[1], str)
                or not _MTIME.match(item[1])
            ):
                return None
            seen[key] = (item[0], int(item[1]))
        return cls(entries, set(marks), seen)

    def save(self, store: VaultStore) -> None:
        """Write the cache; a cache that cannot be written is left as it was."""
        obj = {
            "v": NEWEST_VERSION,
            "marks": sorted(self.marks),
            "files": {
                k: None if s is None else [s.record, s.to_json()] for k, s in sorted(self.entries.items())
            },
            "seen": {k: [record, str(mtime)] for k, (record, mtime) in sorted(self.current_seen().items())},
        }
        data = json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        path = self.path(store)
        tmp = os.path.join(os.path.dirname(path), f".tmp-newest-{secrets.token_hex(8)}")
        try:
            fd = os.open(tmp, _NEW_FILE, 0o600)
            with os.fdopen(fd, "wb") as out:
                out.write(data)
            os.replace(tmp, path)
        except OSError:
            pass
        finally:
            if os.path.lexists(tmp):
                os.remove(tmp)

    def current_seen(self) -> dict[str, tuple[str, int]]:
        """The notes of :attr:`seen` whose record is still their folder's newest."""
        out = {}
        for key, (record, mtime) in self.seen.items():
            snap = self.entries.get(key)
            if snap is not None and snap.record == record:
                out[key] = (record, mtime)
        return out

    def index(self) -> dict[str, snapstore.Snapshot]:
        """The newest snapshot of every file, keyed by its folded path, with the
        modification time noted in :attr:`seen` in place of the record's when there is
        one: the time the file was last found to hold that version."""
        seen = self.current_seen()
        out = {}
        for key, s in self.entries.items():
            if s is None:
                continue
            noted = seen.get(key)
            out[_folded(s.path)] = s if noted is None else dataclasses.replace(s, mtime_ns=noted[1])
        return out


class _CheckinIndex:
    """``.solidseas/vault/checkin-index.json``: for each check-in record that held up when
    it was read, keyed by ``<yyyy>/<name>``, its size and its JSON, so that a log or a
    status does not open every record each time (``docs/PDM.md`` 3). Hourly scans write
    up to 8,760 records a year.

    It is derived from the records, which stay the truth: an entry is used only while
    its record has the same size, is checked field by field each time it is used (as a
    record read from its file is), and is read again from its record when it does not
    hold up. The index is made again from the records when it is missing or does not
    parse, so it is written with a temporary name and a rename but never flushed, and a
    crash that cuts it short costs one reading of every record. A record that does not
    hold up is never kept in it: it is read again, and reported, each time."""

    def __init__(self, records: dict[str, Any]) -> None:
        self.records = records

    @staticmethod
    def path(vault: Vault) -> str:
        return os.path.join(vault.folder, CHECKIN_INDEX_NAME)

    @classmethod
    def load(cls, vault: Vault) -> _CheckinIndex | None:
        path = cls.path(vault)
        try:
            with open_readonly(path, within=vault.folder) as fh:
                data = fh.read(_MAX_CHECKIN_INDEX_BYTES + 1)
        except (OSError, SolidSeasError):
            return None
        if len(data) > _MAX_CHECKIN_INDEX_BYTES:
            return None
        try:
            obj = json.loads(data.decode("ascii"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            return None
        if not isinstance(obj, dict) or obj.get("v") != CHECKIN_INDEX_VERSION:
            return None
        records = obj.get("records")
        return cls(records) if isinstance(records, dict) else None

    def save(self, vault: Vault) -> None:
        """Write the index; one that cannot be written, or would be too large to read
        back, is left as it was."""
        obj = {"v": CHECKIN_INDEX_VERSION, "records": dict(sorted(self.records.items()))}
        data = json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        if len(data) > _MAX_CHECKIN_INDEX_BYTES:
            return
        path = self.path(vault)
        tmp = os.path.join(vault.folder, f".tmp-checkins-{secrets.token_hex(8)}")
        try:
            fd = os.open(tmp, _NEW_FILE, 0o600)
            with os.fdopen(fd, "wb") as out:
                out.write(data)
            os.replace(tmp, path)
        except OSError:
            pass
        finally:
            if os.path.lexists(tmp):
                os.remove(tmp)


class _CheckinRecords:
    """One reading of a vault's check-in records (:meth:`Vault._checkin_records`):
    ``entries`` are ``(year, name, JSON, from_index)`` in the order of their names, and
    ``damaged`` the records that do not hold up. Only the records a question needs are
    checked in full (:meth:`checkins`)."""

    def __init__(
        self,
        vault: Vault,
        entries: list[tuple[str, str, Any, bool]],
        damaged: list[dict[str, Any]],
        kept: dict[str, Any],
        changed: bool,
    ) -> None:
        self.vault = vault
        self.entries = entries
        self.damaged = sorted(damaged, key=lambda d: d["path"])
        self._kept = kept
        self._changed = changed

    def checkins(self, may_hold: Callable[[Any], bool] | None = None) -> list[Checkin]:
        """The records that hold up, oldest first; with ``may_hold``, only those whose
        JSON it says may hold what is asked for are checked and returned."""
        out = []
        for year, name, obj, from_index in self.entries:
            if may_hold is not None and not may_hold(obj):
                continue
            c = checkin_from_json(obj, name, year)
            if c is None and from_index:  # an entry that does not hold up: its record decides
                key = f"{year}/{name}"
                fresh, reason = self.vault._read_checkin(year, name)
                self._changed = True
                if fresh is None:
                    self._kept.pop(key, None)
                    if reason is not None:
                        self.damaged = sorted(
                            [*self.damaged, {"path": _checkin_path(year, name), "reason": reason}],
                            key=lambda d: d["path"],
                        )
                    continue
                self._kept[key] = [self._kept[key][0], fresh]
                c = checkin_from_json(fresh, name, year)
            if c is not None:
                out.append(c)
        out.sort(key=lambda c: (c.when, c.id))
        self.save()
        return out

    def save(self) -> None:
        """Write the index when this reading changed it; a read-only vault keeps it in
        memory instead."""
        if self._changed:
            index = _CheckinIndex(self._kept)
            if self.vault.read_only:
                self.vault._kept_checkins = index
            else:
                index.save(self.vault)
            self._changed = False


# --------------------------------------------------------------------------- results
@dataclass(frozen=True)
class SectionInfo:
    """A section of the library: ``kind`` is ``projects``, ``library`` or ``archive``."""

    folder: str
    depth: int
    kind: str

    def data(self) -> dict[str, Any]:
        return {"folder": self.folder, "depth": self.depth, "kind": self.kind}


@dataclass(frozen=True)
class Project:
    """A project folder: ``path`` below the library (``/``-separated), its section and
    whether that section is an archive."""

    path: str
    section: str
    archived: bool = False

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]

    def data(self) -> dict[str, Any]:
        return {"path": self.path, "name": self.name, "section": self.section, "archived": self.archived}


@dataclass
class ProjectActivity:
    """When a project was last worked on, as the disk and the vault say: how many tracked
    files it holds, the newest modification time among them, when its newest version was
    stored, and how many files are new or changed since their newest version going by
    their size and modification time (nothing is read, so a file only touched counts)."""

    project: Project
    files: int = 0
    modified_ns: int | None = None
    checked_in: datetime.datetime | None = None
    pending: int = 0

    @property
    def modified(self) -> datetime.datetime | None:
        if self.modified_ns is None:
            return None
        return datetime.datetime.fromtimestamp(self.modified_ns / 1e9, datetime.UTC)

    @property
    def last_activity(self) -> datetime.datetime | None:
        """When the project was last worked on: the newest change to one of its files.
        A check-in is not work on the files (a check-in of the whole library would make
        every project look recent), so it does not count."""
        return self.modified

    def data(self) -> dict[str, Any]:
        return {
            **self.project.data(),
            "files": self.files,
            "modified_utc": _iso(self.modified),
            "checked_in_utc": _iso(self.checked_in),
            "last_activity_utc": _iso(self.last_activity),
            "pending": self.pending,
        }


@dataclass
class FileState:
    """One tracked file in a status: ``state`` is new, changed, gone or unchanged.
    ``sha256`` is given when the file was read (it is not read when its size and time
    match its newest version). ``snapshot`` is that newest version."""

    path: str
    state: str
    size: int | None = None
    mtime_ns: int | None = None
    sha256: str | None = None
    snapshot: snapstore.Snapshot | None = field(default=None, repr=False)

    def data(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "state": self.state,
            "size": self.size,
            "modified_utc": _iso_ns(self.mtime_ns),
            "sha256": self.sha256,
            "version": None if self.snapshot is None else self.snapshot.id,
        }


@dataclass(frozen=True)
class DeletedFile:
    """A file gone from the library that the vault keeps versions of (:meth:`Vault.deleted`):
    ``path`` below the library, its newest version, and when a check-in recorded it as
    gone (None when none has since that version, so a status lists it as gone)."""

    path: str
    snapshot: snapstore.Snapshot = field(repr=False)
    removed: datetime.datetime | None = None

    def data(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "version": self.snapshot.id,
            "stored_utc": _iso(self.snapshot.taken),
            "size": self.snapshot.size,
            "removed_utc": _iso(self.removed),
        }


@dataclass
class Status:
    """What :meth:`Vault.status` found. ``files`` holds the new, changed and gone files
    (and the unchanged ones when asked); ``counts`` counts every state; ``skipped``
    lists files that could not be looked at, with the reason; ``damaged_checkins`` the
    check-in records that do not hold up (:meth:`Vault.damaged_checkins`)."""

    library: str
    scope: str
    files: list[FileState]
    counts: dict[str, int]
    skipped: list[dict[str, Any]] = field(default_factory=list)
    hashed: int = 0
    damaged_checkins: list[dict[str, Any]] = field(default_factory=list)

    def data(self) -> dict[str, Any]:
        return {
            "library": self.library,
            "scope": self.scope,
            "counts": dict(self.counts),
            "hashed": self.hashed,
            "files": [f.data() for f in self.files],
            "skipped": list(self.skipped),
            "damaged_checkins": list(self.damaged_checkins),
        }


@dataclass
class CheckinResult:
    """What a check-in or a scan did: the record it wrote (None when a scan found
    nothing to store), each file with its state before the check-in, and the files that
    could not be stored."""

    checkin: Checkin | None
    files: list[FileState]
    failed: list[dict[str, Any]]
    scope: list[str]
    skipped: list[dict[str, Any]] = field(default_factory=list)
    counts: dict[str, int] | None = None  # a scan's, from its status (its files leave out unchanged ones)
    list_unchanged: bool = False

    def data(self) -> dict[str, Any]:
        """The result as JSON: the stored, gone and failed files are listed, the
        unchanged ones only counted unless ``list_unchanged`` was asked for."""
        c = self.checkin
        stored = {f.path: f for f in c.files} if c is not None else {}
        rows = []
        for f in self.files:
            if f.state == "unchanged" and not self.list_unchanged:
                continue
            entry = stored.get(f.path)
            rows.append(
                {
                    "path": f.path,
                    "state": f.state,
                    "sha256": entry.sha256 if entry is not None else f.sha256,
                    "size": entry.size if entry is not None else f.size,
                    "version": entry.snapshot if entry is not None else None,
                    "stored": bool(entry is not None and entry.new),
                }
            )
        counts = dict(self.counts) if self.counts is not None else {s: 0 for s in STATES}
        if self.counts is None:
            for f in self.files:
                counts[f.state] += 1
        return {
            "checkin": None if c is None else c.brief(),
            "record": None if c is None else c.record,
            "scope": list(self.scope),
            "counts": counts,
            "stored": sum(1 for e in stored.values() if e.new),
            "files": rows,
            "failed": list(self.failed),
            "skipped": list(self.skipped),
        }


# --------------------------------------------------------------------------- the vault
class Vault:
    """An opened library (:func:`init`, :func:`open_vault`). A ``read_only`` vault
    writes nothing, not even its indexes, which it keeps in memory (see the module
    notes)."""

    created = False  # True on the vault init has just made

    def __init__(self, root: str, settings: Settings, *, read_only: bool = False) -> None:
        self.root = root
        self.folder = os.path.join(root, *VAULT_PARTS)
        self.settings = settings
        self.read_only = read_only
        self._kept_checkins: _CheckinIndex | None = None  # the read-only vault's index, in memory
        self.store = VaultStore(root, read_only=read_only)
        self._extensions = frozenset(registry.extensions("all")) | frozenset(DRAWING_EXPORTS)
        self._extensions |= frozenset(settings.tracked)
        self._ignore = [re.compile(fnmatch.translate(p.lower())) for p in settings.ignore]

    def __repr__(self) -> str:
        return f"<Vault {self.root!r}>"

    @property
    def library(self):
        """The common-parts library (:class:`~solidseas.pdm.library.Library`)."""
        from .library import Library

        return Library(self)

    # ------------------------------------------------------------------ automatic snapshots
    @property
    def auto(self):
        """The automatic snapshots' store (:class:`~solidseas.pdm.autosnap.AutoStore`,
        ``docs/PDM.md`` 3.1)."""
        from .autosnap import AutoStore

        store = self.__dict__.get("_auto")
        if store is None:
            store = self.__dict__["_auto"] = AutoStore(self.root, self.store)
        return store

    def history_store(self):
        """The vault's versions and the automatic snapshots together, read only, as the
        log, show, diff, restore and the History tab read a file's history
        (:class:`~solidseas.pdm.autosnap.HistoryStore`)."""
        from .autosnap import HistoryStore

        return HistoryStore(self.root, self.auto)

    def auto_snapshot(
        self, paths: str | os.PathLike | list[str | os.PathLike] | None = None, *, trigger: str
    ):
        """Take automatic snapshots of the changed tracked files at or below ``paths`` (the
        library when None) when the settings take them for ``trigger`` (``scan`` or
        ``save``), then apply the retention rule (:func:`~solidseas.pdm.autosnap.take`)."""
        from .autosnap import take

        if isinstance(paths, (str, os.PathLike)):
            paths = [paths]
        return take(self, paths, trigger=trigger)

    def prune(self, *, apply: bool = False, rule=None, plan=None, now=None):
        """``pdm prune``: the automatic snapshots the retention rule removes, a dry run
        unless ``apply`` (:func:`~solidseas.pdm.autosnap.prune`)."""
        from .autosnap import prune

        return prune(self, apply=apply, rule=rule, plan=plan, now=now)

    def auto_snapshots_info(self) -> dict[str, Any]:
        """The automatic snapshots' setting, how many there are, of how many files, and the
        bytes their own copies take (:func:`~solidseas.pdm.autosnap.info`)."""
        from .autosnap import info

        return info(self)

    def set_auto_snapshots(self, rule: AutoSnapshots) -> Vault:
        """Change ``vault.json``'s ``auto_snapshots`` to ``rule`` and nothing else: every
        other field, those this version does not know included, is written back as it was.
        The file is written through a temporary name and a rename, never through a link."""
        if not isinstance(rule, AutoSnapshots):
            raise InvalidArgumentError("rule is an AutoSnapshots", detail={"parameter": "auto_snapshots"})
        path = _settings_path(self.root)
        self.store._check_root()
        _refuse_link(path, "the vault's settings file")
        with open_readonly(path, within=self.root) as fh:
            data = fh.read(2 << 20)
        Settings.loads(data)  # the file as it is must hold up
        obj = json.loads(data.decode("utf-8-sig"))
        obj["auto_snapshots"] = rule.to_json()
        out = (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        new = Settings.loads(out)
        tmp = os.path.join(self.folder, f".tmp-{secrets.token_hex(8)}")
        fd = os.open(tmp, _NEW_FILE, 0o644)
        try:
            with os.fdopen(fd, "wb") as fh_out:
                fh_out.write(out)
                fh_out.flush()
                os.fsync(fh_out.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.lexists(tmp):
                os.remove(tmp)
        snapstore.sync_folder(self.folder)
        self.settings = new
        return self

    def check(
        self,
        path: str | os.PathLike | None = None,
        *,
        plan: bool = False,
        fix: bool = False,
        copy_toolbox: bool = False,
        who: str | None = None,
    ) -> dict[str, Any]:
        """``pdm check``: whether each project holds every file its documents reference
        (:func:`solidseas.pdm.library.check`, ``docs/PDM.md`` 5)."""
        from .library import check

        return check(self, path, plan=plan, fix=fix, copy_toolbox=copy_toolbox, who=who)

    # ------------------------------------------------------------------ paths
    def relative(self, path: str | os.PathLike) -> str:
        """The path of ``path`` below the library, ``/``-separated (``""`` for the library
        itself). A path outside the library is ``path_refused`` (rule ``outside_library``)."""
        full = os.path.abspath(os.fspath(path))
        if os.path.normcase(full) == os.path.normcase(self.root):
            return ""
        try:
            return "/".join(relative_parts(full, self.root))
        except PathRefusedError:
            raise PathRefusedError(
                f"{full}: not inside the library at {self.root}", detail={"rule": "outside_library"}
            ) from None

    def absolute(self, rel: str) -> str:
        return os.path.join(self.root, *rel.split("/")) if rel else self.root

    def tracked(self, path: str | os.PathLike) -> bool:
        """Whether the file at ``path`` is one the vault keeps versions of: inside the
        library, in no tool's folder (such as ``.solidseas`` or ``.git``,
        :data:`~solidseas.pdm.settings.TOOL_FOLDERS`; nor in any folder whose name starts
        with a dot when the settings' ``skip_hidden`` is on), with an extension
        of a CAD format SolidSeas lists, a drawing export (PDF, DXF) or ``tracked``, not a
        SOLIDWORKS lock file (``~$``) and matching no ``ignore`` pattern. The name alone
        decides; nothing on disk is looked at."""
        try:
            rel = self.relative(path)
        except PathRefusedError:
            return False
        return self._tracked_rel(rel)

    def _tracked_rel(self, rel: str) -> bool:
        if not rel:
            return False
        parts = rel.split("/")
        if any(self._skip_name(p) for p in parts):
            return False
        name = parts[-1]
        if name.startswith("~$") or registry.extension_of(name) not in self._extensions:
            return False
        if self._ignore:
            low, low_name = rel.lower(), name.lower()
            if any(p.match(low) or p.match(low_name) for p in self._ignore):
                return False
        return True

    def _skip_name(self, name: str) -> bool:
        """Whether a name is left out whatever is on disk: a tool's, or with
        ``skip_hidden`` any name that starts with a dot."""
        return tool_name(name) or (self.settings.skip_hidden and name.startswith("."))

    def _skip_entry(self, e: os.DirEntry) -> bool:
        """:meth:`_skip_name`, and with ``skip_hidden`` an entry Windows marks hidden."""
        if self._skip_name(e.name):
            return True
        if self.settings.skip_hidden and sys.platform == "win32":
            try:
                return bool(
                    getattr(e.stat(follow_symlinks=False), "st_file_attributes", 0) & _HIDDEN_ATTRIBUTE
                )
            except OSError:
                return False
        return False

    # ------------------------------------------------------------------ sections and projects
    def _top_folders(self) -> list[str]:
        out = []
        with os.scandir(self.root) as it:
            for e in it:
                if self._skip_entry(e) or not e.is_dir(follow_symlinks=False) or _is_link(e.path):
                    continue
                out.append(e.name)
        return sorted(out, key=str.casefold)

    def sections(self) -> list[SectionInfo]:
        """The library's sections as the settings name them (every top-level folder when
        they name none), each with its kind. A section folder that does not exist yet is
        listed all the same."""
        s = self.settings
        archive = {a.casefold() for a in s.archive}

        def kind(folder: str) -> str:
            if folder.casefold() == s.library.casefold():
                return "library"
            return "archive" if folder.casefold() in archive else "projects"

        if s.sections:
            return [SectionInfo(x.folder, x.depth, kind(x.folder)) for x in s.sections]
        return [SectionInfo(f, 1, kind(f)) for f in self._top_folders()]

    def _section(self, name: str) -> SectionInfo | None:
        for sec in self.sections() if self.settings.sections else ():
            if sec.folder.casefold() == name.casefold():
                return sec
        if self.settings.sections:
            return None
        s = self.settings
        kind = "library" if name.casefold() == s.library.casefold() else "projects"
        if kind == "projects" and name.casefold() in {a.casefold() for a in s.archive}:
            kind = "archive"
        return SectionInfo(name, 1, kind)

    def projects(self) -> list[Project]:
        """Every project folder: the folders ``depth`` levels below each section, the
        library section's excluded (it holds common parts, not projects). A folder whose
        name starts with a dot is a project like any other; tools' folders (and hidden
        ones when the settings say so) and links are passed over."""
        out: list[Project] = []
        for sec in self.sections():
            if sec.kind == "library":
                continue
            base = os.path.join(self.root, sec.folder)
            if _is_link(base) or not os.path.isdir(base):
                continue
            level = [(base, sec.folder)]
            for _ in range(sec.depth):
                nxt = []
                for folder, rel in level:
                    try:
                        with os.scandir(folder) as it:
                            entries = sorted(it, key=lambda e: e.name.casefold())
                    except OSError:
                        continue
                    for e in entries:
                        if self._skip_entry(e) or not e.is_dir(follow_symlinks=False) or _is_link(e.path):
                            continue
                        nxt.append((e.path, f"{rel}/{e.name}"))
                level = nxt
            out.extend(Project(rel, sec.folder, sec.kind == "archive") for _f, rel in level)
        return out

    def project_of(self, path: str | os.PathLike) -> Project | None:
        """The project the path lies in (or is, for a folder that exists); None for a
        path in the library section, outside every section or above a project's level."""
        try:
            rel = self.relative(path)
        except PathRefusedError:
            return None
        parts = rel.split("/") if rel else []
        if not parts:
            return None
        sec = self._section(parts[0])
        least = 1 + sec.depth if sec is not None else 0
        if not os.path.isdir(self.absolute(rel)):
            least += 1  # a file sits in its project, never is one
        if sec is None or sec.kind == "library" or len(parts) < least:
            return None
        if any(self._skip_name(p) for p in parts[: 1 + sec.depth]):
            return None
        return Project("/".join(parts[: 1 + sec.depth]), sec.folder, sec.kind == "archive")

    def project_activity(self, cancelled: Callable[[], bool] | None = None) -> list[ProjectActivity]:
        """Every project with when it was last worked on (:class:`ProjectActivity`), in
        the order :meth:`projects` lists them. Each tracked file is looked at with a stat
        only, never read, so a whole library takes about as long as listing it.
        ``cancelled`` is asked between projects; when it says so, the projects not yet
        walked are left out."""
        index = self.store.newest_all()
        out: list[ProjectActivity] = []
        by_path: dict[str, ProjectActivity] = {}
        for project in self.projects():
            act = ProjectActivity(project)
            out.append(act)
            by_path[_folded(project.path)] = act
        depths = sorted({p.path.count("/") + 1 for p in (a.project for a in out)})
        for key, snap in index.items():
            parts = key.split("/")
            for d in depths:
                act = by_path.get("/".join(parts[:d])) if len(parts) > d else None
                if act is not None:
                    if act.checked_in is None or snap.taken > act.checked_in:
                        act.checked_in = snap.taken
                    break
        done: list[ProjectActivity] = []
        for act in out:
            if cancelled is not None and cancelled():
                return done
            for frel, _full, st in self._walk(act.project.path, []):
                act.files += 1
                if act.modified_ns is None or st.st_mtime_ns > act.modified_ns:
                    act.modified_ns = st.st_mtime_ns
                snap = index.get(_folded(frel))
                if snap is None or (snap.size, snap.mtime_ns) != (st.st_size, st.st_mtime_ns):
                    act.pending += 1
            done.append(act)
        return done

    # ------------------------------------------------------------------ walking
    def _walk(self, rel: str, skipped: list[dict[str, Any]]) -> Iterator[tuple[str, str, os.stat_result]]:
        """``(rel, full, lstat)`` of every tracked regular file below the folder ``rel``.
        Tools' folders (and hidden ones when the settings say so) are passed over; a
        link is never followed and is listed in ``skipped`` when it would have been
        tracked."""
        stack = [(self.absolute(rel), rel)]
        while stack:
            folder, frel = stack.pop()
            try:
                it = os.scandir(folder)
            except OSError as exc:
                skipped.append({"path": frel, "reason": _reason(exc)})
                continue
            with it:
                entries = list(it)
            for e in entries:
                name = e.name
                if self._skip_entry(e):
                    continue
                erel = f"{frel}/{name}" if frel else name
                try:
                    if e.is_symlink():  # a link to a folder, or to a file
                        if self._tracked_rel(erel) or e.is_dir():  # stat only: nothing is read
                            skipped.append({"path": erel, "reason": "link"})
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if _is_link(e.path):  # a junction
                            skipped.append({"path": erel, "reason": "link"})
                        else:
                            stack.append((e.path, erel))
                        continue
                    if not self._tracked_rel(erel):
                        continue
                    st = e.stat(follow_symlinks=False)
                except OSError as exc:
                    skipped.append({"path": erel, "reason": _reason(exc)})
                    continue
                if stat.S_ISLNK(st.st_mode) or (sys.platform == "win32" and _is_link(e.path)):
                    skipped.append({"path": erel, "reason": "link"})
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                yield erel, e.path, st

    def _hash(self, full: str) -> tuple[str, int, int]:
        """``(sha256, size, mtime_ns)`` of the file, read once read-only below the library."""
        for _attempt in range(3):
            with open_readonly(full, within=self.root) as fh:
                before = os.fstat(fh.fileno())
                h = hashlib.sha256()
                n = 0
                while True:
                    chunk = fh.read(_CHUNK)
                    if not chunk:
                        break
                    h.update(chunk)
                    n += len(chunk)
                after = os.fstat(fh.fileno())
            if (before.st_size, before.st_mtime_ns) == (
                after.st_size,
                after.st_mtime_ns,
            ) and n == after.st_size:
                return h.hexdigest(), n, after.st_mtime_ns
        raise BusyError(
            "the file kept changing while it was read: try again once it is saved",
            detail={"rule": "file_changing"},
        )

    # ------------------------------------------------------------------ status
    def _scope(
        self, path: str | os.PathLike | None, index: dict[str, snapstore.Snapshot]
    ) -> tuple[str, bool]:
        """``(rel, is_file)`` of the path a command names (the library when None). A
        folder that was deleted is a folder still when ``index`` holds files below it."""
        if path is None:
            return "", False
        full = os.path.abspath(os.fspath(path))
        rel = self.relative(full)
        if rel and any(self._skip_name(p) for p in rel.split("/")):
            raise PathRefusedError(
                f"{full}: a tool's folder (such as .solidseas or .git) or a hidden folder is never tracked",
                detail={"rule": "hidden"},
            )
        _refuse_link(full, "the path")
        if os.path.isdir(full):
            check_folder_within(full, self.root)
            return rel, False
        check_folder_within(_nearest_folder(os.path.dirname(full)), self.root)
        if rel and not os.path.lexists(full):
            prefix = _folded(rel + "/")
            if any(key.startswith(prefix) for key in index):
                return rel, False
        if not self._tracked_rel(rel):
            raise InvalidArgumentError(
                f"{full}: not a file the vault tracks (a CAD file, or a drawing's PDF or DXF)",
                detail={"rule": "not_tracked", "parameter": "path"},
            )
        return rel, True

    def _removed(self, records: _CheckinRecords | None = None) -> dict[str, datetime.datetime]:
        """When each file was last checked in as gone, keyed by its folded path. Only the
        records that may name a removal are checked in full."""
        records = self._checkin_records() if records is None else records
        out: dict[str, datetime.datetime] = {}
        for c in records.checkins(_names_a_removal):
            for f in c.files:
                if f.removed:
                    out[_folded(f.path)] = c.when
        return out

    def status(self, path: str | os.PathLike | None = None, *, unchanged: bool = False) -> Status:
        """Tracked files below ``path`` (a folder or one file; the library when None)
        that are new, changed since their newest version, or gone. A file whose size and
        modification time are those of its newest version is unchanged and not read.
        ``unchanged`` lists the unchanged files too (they are always counted). The check-in
        records that do not hold up are listed in ``damaged_checkins``."""
        records = self._checkin_records()
        st = self._status(path, unchanged, self.store.newest_all(), lambda: self._removed(records))
        st.damaged_checkins = list(records.damaged)
        return st

    def _status(
        self,
        path: str | os.PathLike | None,
        unchanged: bool,
        index: dict[str, snapstore.Snapshot],
        removals: Callable[[], dict[str, datetime.datetime]],
    ) -> Status:
        """:meth:`status` against ``index`` (:meth:`VaultStore.newest_all`), with
        ``removals`` giving :meth:`_removed`'s answer, so a check-in of many paths reads
        the index and the check-ins once."""
        rel, is_file = self._scope(path, index)
        counts = {s: 0 for s in STATES}
        files: list[FileState] = []
        skipped: list[dict[str, Any]] = []
        hashed = 0
        seen: set[str] = set()
        touched: list[tuple[snapstore.Snapshot, int, int]] = []  # read: they hold their newest version

        def look(frel: str, full: str, st: os.stat_result) -> None:
            nonlocal hashed
            key = _folded(frel)
            seen.add(key)
            snap = index.get(key)
            fs = FileState(frel, "new", st.st_size, st.st_mtime_ns, None, snap)
            if snap is not None:
                if snap.size == st.st_size and snap.mtime_ns == st.st_mtime_ns:
                    fs.state = "unchanged"
                else:
                    try:
                        fs.sha256, fs.size, fs.mtime_ns = self._hash(full)
                    except (OSError, SolidSeasError) as exc:
                        skipped.append({"path": frel, "reason": _reason(exc)})
                        return
                    hashed += 1
                    fs.state = "unchanged" if fs.sha256 == snap.sha256 else "changed"
                    if fs.state == "unchanged":
                        touched.append((snap, fs.size, fs.mtime_ns))
            counts[fs.state] += 1
            if fs.state != "unchanged" or unchanged:
                files.append(fs)

        if is_file:
            full = self.absolute(rel)
            try:
                st = os.lstat(full)
            except FileNotFoundError:
                st = None
            if st is not None and stat.S_ISREG(st.st_mode):
                look(rel, full, st)
        elif not rel or os.path.lexists(self.absolute(rel)):  # a folder that is gone holds only gone files
            for frel, full, st in self._walk(rel, skipped):
                look(frel, full, st)
        removed = None
        prefix = _folded(rel + "/") if rel else ""
        for key, snap in index.items():
            if key in seen:
                continue
            if is_file and key != _folded(rel):
                continue
            if not is_file and prefix and not key.startswith(prefix):
                continue
            if not self._tracked_rel(snap.path) or os.path.lexists(self.absolute(snap.path)):
                continue
            if removed is None:
                removed = removals()
            gone_at = removed.get(key)
            if gone_at is not None and gone_at >= snap.taken:
                continue  # checked in as gone
            counts["gone"] += 1
            files.append(FileState(snap.path, "gone", None, None, None, snap))
        if touched:
            self.store.note_seen(touched)
        files.sort(key=lambda f: (f.path.casefold(), f.path))
        skipped.sort(key=lambda s: s["path"])
        return Status(self.root, rel, files, counts, skipped, hashed)

    def deleted(self, path: str | os.PathLike | None = None) -> list[DeletedFile]:
        """The tracked files below ``path`` (a folder, which may be deleted itself, or one
        file; the library when None) that are gone from disk and have versions in the
        vault, each with its newest version and when a check-in recorded it as gone, by
        path. Whether a check-in has recorded it or not, :meth:`restore` puts it back.
        Only the vault's indexes are read; the files are looked for with ``lstat``."""
        index = self.store.newest_all()
        rel, is_file = self._scope(path, index)
        prefix = _folded(rel + "/") if rel else ""
        removed: dict[str, datetime.datetime] | None = None
        out = []
        for key, snap in index.items():
            if is_file and key != _folded(rel):
                continue
            if not is_file and prefix and not key.startswith(prefix):
                continue
            if not self._tracked_rel(snap.path) or os.path.lexists(self.absolute(snap.path)):
                continue
            if removed is None:
                removed = self._removed()
            gone_at = removed.get(key)
            out.append(
                DeletedFile(
                    snap.path, snap, gone_at if gone_at is not None and gone_at >= snap.taken else None
                )
            )
        out.sort(key=lambda d: (d.path.casefold(), d.path))
        return out

    # ------------------------------------------------------------------ check-ins
    def checkins(self) -> list[Checkin]:
        """Every check-in record that holds up, oldest first. One that does not is left
        out, and :meth:`damaged_checkins` lists it."""
        return self._checkin_records().checkins()

    def damaged_checkins(self) -> list[dict[str, Any]]:
        """The check-in records that do not hold up, which every reading leaves out: each
        ``path`` below the library and the ``reason`` (``invalid_record``, or the error
        code of a record that could not be read, such as ``permission_denied``)."""
        return list(self._checkin_records().damaged)

    def _checkin_records(self) -> _CheckinRecords:
        """Every check-in record, from the check-in index (:class:`_CheckinIndex`) where it
        has the record at the size it has on disk, else read from its file and taken into
        the index when it holds up. A record that does not is in ``damaged``."""
        self.store._check_root()
        base = os.path.join(self.folder, "checkins")
        _refuse_link(base, "the vault's check-in folder")
        try:
            years = sorted(n for n in os.listdir(base) if YEAR_NAME.match(n))
        except (FileNotFoundError, NotADirectoryError):
            years = []
        index = self._kept_checkins if self.read_only and self._kept_checkins is not None else None
        if index is None:
            index = _CheckinIndex.load(self)
        cached = {} if index is None else index.records
        kept: dict[str, Any] = {}
        entries: list[tuple[str, str, Any, bool]] = []
        damaged: list[dict[str, Any]] = []
        changed = index is None
        for year in years:
            folder = os.path.join(base, year)
            if _is_link(folder) or not os.path.isdir(folder):
                continue
            with os.scandir(folder) as it:
                found = sorted(
                    ((e.name, e) for e in it if CHECKIN_NAME.match(e.name)), key=lambda pair: pair[0]
                )
            for name, e in found:
                key = f"{year}/{name}"
                try:
                    size = e.stat(follow_symlinks=False).st_size
                except OSError:
                    size = None
                item = cached.get(key)
                if isinstance(item, list) and len(item) == 2 and item[0] == size and size is not None:
                    kept[key] = item
                    entries.append((year, name, item[1], True))
                    continue
                changed = True
                obj, reason = self._read_checkin(year, name)
                if obj is None:
                    if reason is not None:  # else deleted since it was listed
                        damaged.append({"path": _checkin_path(year, name), "reason": reason})
                    continue
                kept[key] = [size, obj]
                entries.append((year, name, obj, False))
        changed = changed or len(kept) != len(cached)
        records = _CheckinRecords(self, entries, damaged, kept, changed)
        records.save()
        return records

    def _read_checkin(self, year: str, name: str) -> tuple[Any, str | None]:
        """``(JSON, None)`` of the record ``<year>/<name>`` when it holds up, else ``(None,
        reason)``; ``(None, None)`` when it is not there any more."""
        folder = os.path.join(self.folder, "checkins", year)
        try:
            with open_readonly(os.path.join(folder, name), within=self.folder) as fh:
                data = fh.read(MAX_CHECKIN_BYTES + 1)
        except FileNotFoundError:
            return None, None
        except (OSError, SolidSeasError) as exc:
            return None, _reason(exc)
        obj = record_json(data)
        if obj is None or checkin_from_json(obj, name, year) is None:
            return None, "invalid_record"
        return obj, None

    def _write_checkin(self, c: Checkin) -> Checkin:
        """Create the check-in record and flush it and its folders to disk. It is written
        only after every version it names, object and record, is on disk itself."""
        self.store._make_root()
        base = self.store._folder(self.folder, "checkins", create=True)
        folder = self.store._folder(base, f"{c.when.year:04d}", create=True)
        name = c.name()
        data = json.dumps(c.to_json(), ensure_ascii=True, sort_keys=True).encode("ascii")
        fd = os.open(os.path.join(folder, name), _NEW_FILE, 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        snapstore.sync_folder(folder)
        snapstore.sync_folder(base)
        return Checkin(
            c.id,
            c.when,
            c.note,
            c.who,
            c.revision,
            c.state,
            c.auto,
            c.solidseas,
            c.files,
            f"{c.when.year:04d}/{name}",
        )

    def _store_files(
        self,
        states: list[FileState],
        note: str | None,
        *,
        removals: bool,
        unchanged: bool = False,
        progress: Callable[[int, int, int], None] | None = None,
    ) -> tuple[list[CheckinFile], list[dict[str, Any]]]:
        """Store a version of each new or changed file in ``states`` and return the
        check-in's entries and the files that failed. The entries name the stored files,
        the gone ones with ``removals`` and the unchanged ones (with the version they
        have) only with ``unchanged``, which a revision or state needs to cover them. The
        versions are stored in batches
        (:meth:`~solidseas.versions.snapstore.SnapshotStore.add_many`), and all of them are
        on disk when this returns, before the check-in record that names them is written.
        ``progress(done, total, bytes)`` is called as files are copied."""
        from ..model import error_code

        snap_note = None if note is None else note[: snapstore.MAX_NOTE]
        to_store = [f for f in states if f.state not in ("gone", "unchanged")]
        total = len(to_store)
        report = None if progress is None else (lambda done, nbytes: progress(done, total, nbytes))
        results = self.store.add_many(
            [self.absolute(f.path) for f in to_store], note=snap_note, progress=report
        )
        stored = {id(f): r for f, r in zip(to_store, results, strict=True)}
        entries: list[CheckinFile] = []
        failed: list[dict[str, Any]] = []
        for f in states:
            if f.state == "gone":
                if removals:
                    entries.append(CheckinFile(f.path, None, None, None, False, True))
                continue
            if f.state == "unchanged":
                if unchanged and f.snapshot is not None:
                    entries.append(CheckinFile(f.path, f.snapshot.sha256, f.snapshot.size, f.snapshot.id))
                continue
            result = stored[id(f)]
            if isinstance(result, BaseException):
                failed.append({"path": f.path, "code": error_code(result), "message": str(result)})
                continue
            snap, new = result
            entries.append(CheckinFile(f.path, snap.sha256, snap.size, snap.id, new))
        return entries, failed

    def _new_checkin(
        self,
        entries: list[CheckinFile],
        note: str | None,
        *,
        who: str,
        revision: str | None = None,
        state: str | None = None,
        auto: bool = False,
    ) -> Checkin:
        return self._write_checkin(
            Checkin(
                secrets.token_hex(6),
                datetime.datetime.now(datetime.UTC),
                note,
                who,
                revision,
                state,
                auto,
                __version__,
                tuple(entries),
            )
        )

    def checkin(
        self,
        paths: str | os.PathLike | list[str | os.PathLike],
        note: str,
        revision: str | None = None,
        state: str | None = None,
        who: str | None = None,
        progress: Callable[[int, int, int], None] | None = None,
        list_unchanged: bool = False,
    ) -> CheckinResult:
        """Store a version of each new or changed tracked file under ``paths`` (files or
        folders) and write one check-in record with ``note``. The record names the files
        it stored and the gone ones, recorded as removed so status stops listing them.
        Unchanged files are not stored again, and the record names them, with the version
        they already have, only when a ``revision`` or ``state`` is given, so the label
        covers the whole set. Nothing is written when nothing changed and no label is
        given. ``revision`` and ``state`` are labels of at most 64 characters; ``who``
        defaults to the settings'. The result counts the unchanged files and lists them
        only with ``list_unchanged``. ``progress(done, total, bytes)`` is called as the
        new and changed files are copied."""
        if not isinstance(note, str) or not note.strip() or len(note) > snapstore.MAX_NOTE or "\0" in note:
            raise InvalidArgumentError(
                f"a check-in needs a note of at most {snapstore.MAX_NOTE} characters",
                detail={"parameter": "note"},
            )
        for value, name in ((revision, "revision"), (state, "state")):
            if value is not None and not valid_label(value):
                raise InvalidArgumentError(
                    f"{name} is text of at most {MAX_LABEL} characters", detail={"parameter": name}
                )
        who = self.settings.who if who is None else who
        if not isinstance(who, str) or len(who) > MAX_WHO or any(ord(c) < 32 for c in who):
            raise InvalidArgumentError(
                f"who is a name of at most {MAX_WHO} characters", detail={"parameter": "who"}
            )
        if isinstance(paths, (str, os.PathLike)):
            paths = [paths]
        if not paths:
            raise InvalidArgumentError(
                "name at least one file or folder to check in", detail={"parameter": "paths"}
            )
        states: dict[str, FileState] = {}
        scope: list[str] = []
        skipped: list[dict[str, Any]] = []
        index = self.store.newest_all()
        removed: list[dict[str, datetime.datetime]] = []

        def removals() -> dict[str, datetime.datetime]:
            if not removed:
                removed.append(self._removed())
            return removed[0]

        for p in paths:
            st = self._status(p, True, index, removals)
            scope.append(st.scope)
            skipped.extend(st.skipped)
            for f in st.files:
                states.setdefault(_folded(f.path), f)
        ordered = sorted(states.values(), key=lambda f: (f.path.casefold(), f.path))
        if not ordered:
            raise InvalidArgumentError(
                "there is no tracked file there to check in",
                detail={"rule": "nothing_tracked", "parameter": "paths"},
            )
        labelled = revision is not None or state is not None
        named = len(ordered) if labelled else sum(1 for f in ordered if f.state != "unchanged")
        if named > MAX_CHECKIN_FILES:
            raise InvalidArgumentError(
                f"a check-in holds at most {MAX_CHECKIN_FILES:,} files: check in a smaller folder",
                detail={"parameter": "paths"},
            )
        entries, failed = self._store_files(
            ordered, note, removals=True, unchanged=labelled, progress=progress
        )
        record = (
            self._new_checkin(entries, note, who=who, revision=revision, state=state) if entries else None
        )
        return CheckinResult(record, ordered, failed, scope, skipped, list_unchanged=list_unchanged)

    def scan(
        self,
        path: str | os.PathLike | None = None,
        progress: Callable[[int, int, int], None] | None = None,
    ) -> CheckinResult:
        """Store a version of every new or changed tracked file below ``path`` (the
        library when None), as an automatic check-in with no note. Nothing is written when
        nothing changed, so it is safe to run on a schedule. Gone files are only reported.
        ``progress`` is called as :meth:`checkin`'s is."""
        st = self.status(path)
        changed = [f for f in st.files if f.state in ("new", "changed")]
        entries, failed = self._store_files(changed, None, removals=False, progress=progress)
        record = self._new_checkin(entries, None, who=self.settings.who, auto=True) if entries else None
        return CheckinResult(record, st.files, failed, [st.scope], st.skipped, dict(st.counts))

    # ------------------------------------------------------------------ history
    def _file(self, path: str | os.PathLike) -> tuple[str, str]:
        full = os.path.abspath(os.fspath(path))
        rel = self.relative(full)
        if not self._tracked_rel(rel):
            raise InvalidArgumentError(
                f"{full}: not a file the vault tracks (a CAD file, or a drawing's PDF or DXF)",
                detail={"rule": "not_tracked", "parameter": "path"},
            )
        check_folder_within(_nearest_folder(os.path.dirname(full)), self.root)
        _refuse_link(full, "the file")
        return full, rel

    def _timeline(self, full: str, source: str, within: str | os.PathLike | None = None):
        from .. import versions

        if source not in ("vault", "git"):
            raise InvalidArgumentError("source is vault or git", detail={"parameter": "source"})
        if source == "git":
            return versions.timeline(full, source="git", within=within)
        return versions.timeline(full, source="snapshots", store=self.history_store())

    def _version_checkins(self, rel: str) -> dict[str, tuple[Checkin | None, list[Checkin]]]:
        """For each version of the file, keyed by its id: the check-in that stored it (the
        earliest that names it as new) and the check-ins that gave it a revision or state,
        newest first. A check-in that only names a version the file already had, as a
        whole-folder check-in once named every unchanged file, adds nothing."""
        key = _folded(rel)
        stored: dict[str, Checkin] = {}
        labelled: dict[str, list[Checkin]] = {}
        for c in self._checkin_records().checkins(_naming(rel)):  # oldest first
            for f in c.files:
                if f.snapshot is None or _folded(f.path) != key:
                    continue
                if f.new and f.snapshot not in stored:
                    stored[f.snapshot] = c
                if c.revision is not None or c.state is not None:
                    labelled.setdefault(f.snapshot, []).insert(0, c)
        return {s: (stored.get(s), labelled.get(s, [])) for s in set(stored) | set(labelled)}

    def log(self, path: str | os.PathLike, *, within: str | os.PathLike | None = None) -> dict[str, Any]:
        """The file's versions, newest first: the vault's, each with its note (that of the
        check-in that stored it, else the version's own), the revision and state labels
        check-ins gave it, and those check-ins; and the Git commits that changed it when the
        file sits in a Git repository. The working copy is on top when it differs from the
        newest version in the vault.

        ``within`` keeps the Git reading inside that folder (the REST service passes its
        root): a repository above it is not looked for, and one whose ``.git`` file,
        shared folder, alternates or LFS folder lies outside it is not read, which the
        warning ``git_unreadable`` says."""
        from .. import versions
        from ..versions import gitrepo

        full, rel = self._file(path)
        by_snapshot = self._version_checkins(rel)
        entries: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        with self._timeline(full, "vault") as t:
            working = t.working.data()
            for v in t.versions:
                row = _log_row(v.data(), "working" if v.kind == "working" else "vault")
                if v.kind == "snapshot":
                    row.update(_version_notes(row["subject"], *by_snapshot.get(v.id, (None, []))))
                    row["automatic"] = v.snapshot.auto if v.snapshot is not None else None
                entries.append(row)
        git = None
        try:
            repo = gitrepo.find_repository(full, within=within)
            if repo is not None:
                repo.close()
                with versions.timeline(full, source="git", within=within) as g:
                    git = {k: g.git[k] for k in ("work_tree", "path", "branch", "head")}
                    warnings.extend(g.warnings)
                    for v in g.stored:
                        entries.append(_log_row(v.data(), "git"))
        except (OSError, SolidSeasError) as exc:
            from ..model import error_code

            git = None
            entries = [e for e in entries if e["source"] != "git"]
            warnings.append(
                {
                    "code": "git_unreadable",
                    "stream": None,
                    "message": f"the Git history could not be read ({error_code(exc)}): {exc}",
                }
            )
        top = [e for e in entries if e["source"] == "working"]
        rest = sorted(
            (e for e in entries if e["source"] != "working"),
            key=lambda e: (e["time_utc"] or "", e["number"] or 0),
            reverse=True,
        )
        return {
            "file": {"name": os.path.basename(full), "path": full},
            "path": rel,
            "working": working,
            "git": git,
            "versions": top + rest,
            "warnings": warnings,
        }

    def show(
        self,
        path: str | os.PathLike,
        version: str,
        *,
        source: str = "vault",
        within: str | os.PathLike | None = None,
    ) -> dict[str, Any]:
        """One version's facts: the version, its document (format, type, release that
        saved it), its properties and configurations, and its geometry's counts and
        fingerprint per configuration (``docs/VERSIONS.md`` 5). ``within`` keeps the Git
        reading (``source="git"``) inside that folder, as :meth:`log` does."""
        from ..versions import DEFAULT_MAX_VERSION_BYTES
        from ..versions.versiondiff import Side, _document_brief

        full, rel = self._file(path)
        with self._timeline(full, source, within) as t:
            v = t.find(version)
            data = t.read(v, limit=DEFAULT_MAX_VERSION_BYTES)
            v.sha256 = v.sha256 or hashlib.sha256(data).hexdigest()
            vdata = v.data()
            if source == "vault" and v.kind == "snapshot":
                notes = _version_notes(vdata["subject"], *self._version_checkins(rel).get(v.id, (None, [])))
            else:
                notes = {"note": vdata["subject"], "stored_by": None, "labels": [], "checkins": []}
            notes["automatic"] = v.snapshot.auto if v.kind == "snapshot" and v.snapshot is not None else None
            with Side(data, os.path.basename(full)) as side:
                summary = side.summary
                return {
                    "file": {"name": os.path.basename(full), "path": full},
                    "source": t.source,
                    "version": vdata,
                    **notes,
                    "document": _document_brief(summary),
                    "properties": list(summary.get("properties") or []),
                    "configurations": [c.get("name") for c in summary.get("configurations") or []],
                    "geometry": {
                        "reason": side.geometry_reason,
                        "configurations": [
                            {"configuration": name, "summary": g} for name, g in side.geometry.items()
                        ],
                    },
                    "warnings": list(t.warnings) + list(side.warnings),
                }

    def diff(
        self,
        path: str | os.PathLike,
        older: str | None = None,
        newer: str | None = None,
        *,
        source: str = "vault",
        measure: bool = True,
        max_seconds: float = 60.0,
    ) -> dict[str, Any]:
        """``version_diff`` data between two versions of the file (``docs/VERSIONS.md`` 6),
        from the vault (or Git with ``source="git"``), named as ``pdm log`` lists them."""
        from .. import versions

        full, _rel = self._file(path)
        if source not in ("vault", "git"):
            raise InvalidArgumentError("source is vault or git", detail={"parameter": "source"})
        if source == "git":
            return versions.compare(
                full, older, newer, source="git", measure=measure, max_seconds=max_seconds
            )
        return versions.compare(
            full,
            older,
            newer,
            source="snapshots",
            store=self.history_store(),
            measure=measure,
            max_seconds=max_seconds,
        )

    # ------------------------------------------------------------------ restore
    def restore(
        self, path: str | os.PathLike, version: str, as_name: str | None = None, *, who: str | None = None
    ) -> dict[str, Any]:
        """Put a version of the file back from the vault. The current file, when there is
        one, is stored as a version first. Without ``as_name`` the file is replaced; with
        it, the version is written as a new file of that name in the same folder, which
        must not exist. Either way it is written through a temporary name and a rename,
        never through a link, and the restored file is checked in with a note."""
        from ..versions import DEFAULT_MAX_VERSION_BYTES

        full, rel = self._file(path)
        folder = os.path.dirname(full)
        target = full
        if as_name is not None:
            if (
                not isinstance(as_name, str)
                or component_problem(as_name) is not None
                or any(c in '/\\<>"|?*' for c in as_name)
            ):
                raise InvalidArgumentError(
                    "--as takes a file name for the same folder, without a folder", detail={"parameter": "as"}
                )
            if self._skip_name(as_name):
                raise PathRefusedError(
                    f"{as_name}: a name the vault never tracks (a tool's, or with skip_hidden one that "
                    "starts with a dot)",
                    detail={"rule": "hidden", "parameter": "as"},
                )
            target = os.path.join(folder, as_name)
            if not self._tracked_rel(self.relative(target)):
                raise InvalidArgumentError(
                    f"{as_name}: not a name the vault tracks: keep the file's extension",
                    detail={"rule": "not_tracked", "parameter": "as"},
                )
            if os.path.lexists(target):
                raise OutputRefusedError(
                    f"{target} already exists: a restore never writes over another file",
                    detail={"rule": "exists"},
                )
        with self._timeline(full, "vault") as t:  # named before the current file is stored
            v = t.find(version)
            if v.kind != "snapshot":
                raise InvalidArgumentError(
                    "name a version stored in the vault: vN, latest or its id",
                    detail={"parameter": "version"},
                )
            data = t.read(v, limit=DEFAULT_MAX_VERSION_BYTES)
            vdata = v.data()
        name = f"v{vdata['number']}"
        current = _regular_or_none(full)
        stored_first = None
        if current is not None:
            # ``current`` is the file as it was before it was stored, so a save that lands
            # while it is stored is seen below and the file is not replaced.
            snap, new = self.store.add(full, note=f"stored before restoring {name}")
            stored_first = {"version": snap.id, "new": new, "sha256": snap.sha256}
        written = not (target == full and stored_first is not None and stored_first["sha256"] == v.sha256)
        record = None
        if written:  # else the file already holds that version
            if not os.path.isdir(folder):  # the folder was deleted too: make it again
                base = _nearest_folder(folder)
                _make_folders(base, relative_parts(folder, base))
            tmp = _write_temp(folder, data)
            try:
                if target == full and current is not None:
                    now = _regular_or_none(full)
                    if now is None or (now.st_size, now.st_mtime_ns) != (
                        current.st_size,
                        current.st_mtime_ns,
                    ):
                        raise BusyError(
                            "the file changed while the version was put back: try again once it is saved",
                            detail={"rule": "file_changing"},
                        )
                    os.replace(tmp, full)
                else:
                    _rename_new(tmp, target)
            finally:
                if os.path.lexists(tmp):
                    os.remove(tmp)
            note = f"Restored {name} ({v.id})" + (f" from {rel}" if target != full else "")
            snap, new = self.store.add(target, note=note)
            record = self._new_checkin(
                [CheckinFile(self.relative(target), snap.sha256, snap.size, snap.id, new)],
                note,
                who=self.settings.who if who is None else who,
            )
        return {
            "file": {"name": os.path.basename(target), "path": target},
            "path": self.relative(target),
            "from": rel,
            "version": vdata,
            "replaced": target == full and current is not None and written,
            "written": written,
            "stored_first": stored_first,
            "checkin": None if record is None else record.brief(),
        }


def _checkin_path(year: str, name: str) -> str:
    """A check-in record's path below the library."""
    return "/".join((*VAULT_PARTS, "checkins", year, name))


def _record_files(obj: Any) -> list[Any] | None:
    """The ``files`` of a record's JSON, None when it has no list there (it does not hold
    up then, and :func:`~.checkins.checkin_from_json` says so)."""
    files = obj.get("files") if isinstance(obj, dict) else None
    return files if isinstance(files, list) else None


def _names_a_removal(obj: Any) -> bool:
    """Whether a record's JSON may record a file as removed: it is checked in full then."""
    files = _record_files(obj)
    return files is None or any(isinstance(f, dict) and f.get("removed") is True for f in files)


def _naming(rel: str) -> Callable[[Any], bool]:
    """A test of whether a record's JSON may name the file at ``rel`` (folded as the
    vault compares paths), checked in full then."""
    key, n = _folded(rel), len(rel)  # folding keeps a path's length

    def names(obj: Any) -> bool:
        files = _record_files(obj)
        if files is None:
            return True
        for f in files:
            p = f.get("path") if isinstance(f, dict) else None
            if isinstance(p, str) and len(p) == n and _folded(p) == key:
                return True
        return False

    return names


def _log_row(v: dict[str, Any], source: str) -> dict[str, Any]:
    return {
        "source": source,
        "number": v["number"] if source != "git" else None,
        "id": v["id"],
        "time_utc": v["time_utc"],
        "author": v["author"],
        "subject": v["subject"],
        "status": v["status"],
        "size": v["size"],
        "sha256": v["sha256"],
        "available": v["available"],
        "note": v["subject"],
        "automatic": None,
        "stored_by": None,
        "labels": [],
        "checkins": [],
    }


def _version_notes(subject: str | None, stored: Checkin | None, labelled: list[Checkin]) -> dict[str, Any]:
    """A vault version's ``note``, ``stored_by``, ``labels`` and ``checkins``
    (``docs/PDM.md`` 3): the note of the check-in that stored it, else the version's own;
    that check-in; each revision or state a check-in gave it, newest first, with its time;
    and those check-ins, newest first."""
    labels = [
        {
            "revision": c.revision,
            "state": c.state,
            "when_utc": c.when.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "who": c.who,
            "checkin": c.id,
        }
        for c in labelled
    ]
    named = list(labelled)
    if stored is not None and all(c is not stored for c in named):
        named.append(stored)
    named.sort(key=lambda c: (c.when, c.id), reverse=True)
    note = stored.note if stored is not None and stored.note else subject
    return {
        "note": note,
        "stored_by": None if stored is None else stored.brief(),
        "labels": labels,
        "checkins": [c.brief() for c in named],
    }


def _reason(exc: BaseException) -> str:
    from ..model import error_code

    return error_code(exc)


def _regular_or_none(path: str) -> os.stat_result | None:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    if _is_link(path):
        raise LinkRefusedError(
            f"{path}: the file is a link, which is never written through", detail={"rule": "link"}
        )
    if not stat.S_ISREG(st.st_mode):
        raise PathRefusedError(f"{path}: not a regular file", detail={"rule": "not_a_file"})
    return st


def _write_temp(folder: str, data: bytes) -> str:
    tmp = os.path.join(folder, f".solidseas-restore-{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, _NEW_FILE, 0o644)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        if os.path.lexists(tmp):
            os.remove(tmp)
        raise
    return tmp


def _rename_new(tmp: str, final: str) -> None:
    """Move ``tmp`` to ``final``, which must not exist: never over another file."""
    if sys.platform == "win32":
        try:
            os.rename(tmp, final)  # Windows refuses an existing name
        except FileExistsError:
            raise OutputRefusedError(f"{final} already exists", detail={"rule": "exists"}) from None
        return
    try:
        os.link(tmp, final)  # fails on an existing name, link or not
    except FileExistsError:
        raise OutputRefusedError(f"{final} already exists", detail={"rule": "exists"}) from None
    except OSError:
        if os.path.lexists(final):
            raise OutputRefusedError(f"{final} already exists", detail={"rule": "exists"}) from None
        os.rename(tmp, final)  # a file system without hard links
        return
    os.remove(tmp)


# --------------------------------------------------------------------------- opening
def _settings_path(root: str) -> str:
    return os.path.join(root, *VAULT_PARTS, SETTINGS_NAME)


def _read_settings(root: str) -> Settings:
    path = _settings_path(root)
    cur = root
    for name in VAULT_PARTS:
        cur = os.path.join(cur, name)
        _refuse_link(cur, "a folder of the vault")
    with open_readonly(path, within=root) as fh:
        data = fh.read(2 << 20)
    try:
        return Settings.loads(data)
    except InvalidArgumentError as exc:  # name the file, so the person knows which library's
        message = str(exc).removeprefix(f"{SETTINGS_NAME}: ")
        raise InvalidArgumentError(
            f"{path}: {message}. Nothing was changed: correct the file, or put back a copy from a backup",
            detail=exc.detail,
        ) from None


def _has_vault(folder: str) -> bool:
    st = snapstore.lstat_within(folder, (*VAULT_PARTS, SETTINGS_NAME))
    return st is not None and stat.S_ISREG(st.st_mode)


def find_library(path: str | os.PathLike) -> str | None:
    """The library that holds ``path``: the nearest folder at or above it with a
    ``.solidseas/vault/vault.json``; None when there is none."""
    cur = os.path.abspath(os.fspath(path))
    if not os.path.isdir(cur):
        cur = os.path.dirname(cur)
    while True:
        if _has_vault(cur):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def open_vault(path: str | os.PathLike = ".", *, read_only: bool = False) -> Vault:
    """The library that holds ``path`` (a file or folder in it), found by walking up to
    the nearest ``.solidseas/vault/vault.json``. ``invalid_argument`` (rule
    ``not_a_library``) when there is none. ``read_only`` opens it to be read only: it
    then writes nothing, its indexes included (see the module notes)."""
    root = find_library(path)
    if root is None:
        raise InvalidArgumentError(
            f"{os.path.abspath(os.fspath(path))} is not in a library: make one with "
            "solidseas pdm init FOLDER",
            detail={"rule": "not_a_library"},
        )
    return Vault(root, _read_settings(root), read_only=read_only)


def init(folder: str | os.PathLike, *, settings: Settings | None = None) -> Vault:
    """Make ``folder`` a library: its ``.solidseas/vault`` with ``vault.json``, an empty
    store and check-in folder. Nothing else in the folder is changed. A folder that
    already is a library is opened as it is (the vault's ``created`` is False then). A
    folder inside another library is refused."""
    root = os.path.abspath(os.fspath(folder))
    if not os.path.isdir(root):
        raise FileNotFoundError(2, "the folder does not exist", root)
    if _has_vault(root):
        return Vault(root, _read_settings(root))
    parent = find_library(os.path.dirname(root))
    if parent is not None and parent != root:
        raise InvalidArgumentError(
            f"{root} is inside the library at {parent}: a library cannot hold another",
            detail={"rule": "inside_library"},
        )
    settings = settings or Settings()
    vault = Vault(root, settings)
    vault.store._make_root()
    vault.store._folder(vault.folder, "checkins", create=True)
    tmp = os.path.join(vault.folder, f".tmp-{secrets.token_hex(8)}")
    fd = os.open(tmp, _NEW_FILE, 0o644)
    with os.fdopen(fd, "wb") as out:
        out.write(settings.dumps())
        out.flush()
        os.fsync(out.fileno())
    try:
        _rename_new(tmp, _settings_path(root))
    except OutputRefusedError:
        return Vault(root, _read_settings(root))  # made meanwhile
    finally:
        if os.path.lexists(tmp):
            os.remove(tmp)
    vault.created = True
    return vault


__all__ = [
    "CheckinResult",
    "DeletedFile",
    "FileState",
    "Project",
    "SectionInfo",
    "Status",
    "Vault",
    "VaultStore",
    "find_library",
    "init",
    "open_vault",
]
