"""The PDM vault (``docs/PDM.md`` 3, 4 and 7): a library's settings, status, check-ins,
scans, logs and restores, on temporary folders and synthetic files, and ``solidseas pdm``
printing one strict JSON document per action."""

import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import time

import pytest

from jsonschema_subset import validate
from solidseas import cli, model, pdm, versions
from solidseas.errors import (
    BusyError,
    InvalidArgumentError,
    LinkRefusedError,
    OutputRefusedError,
    PathRefusedError,
)
from solidseas.pdm.checkins import parse_checkin
from solidseas.versions import snapstore
from support import FIXTURES, within

XB_A = FIXTURES / "o02_boxA.x_b"  # SOLIDWORKS' own Parasolid exports, public fixtures
XB_B = FIXTURES / "o07_boxB_h31.x_b"


def write(path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode() if isinstance(data, str) else data)


def bump(path, seconds: float = 2.0) -> None:
    """Move a file's modification time on, as a later save would."""
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + int(seconds * 1e9)))


@pytest.fixture
def lib(tmp_path):
    root = tmp_path / "CAD"
    write(root / "Jobs" / "1042" / "bracket.sldprt", "bracket one")
    write(root / "Jobs" / "1042" / "plate.step", "plate one")
    write(root / "Jobs" / "1043" / "bracket.sldprt", "bracket one")  # the same content in another project
    write(root / "Jobs" / "1043" / "notes.txt", "not CAD")
    (root / "Library").mkdir()
    return root


def files_of(folder) -> set[str]:
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


# --------------------------------------------------------------------------- init and settings
def test_init_writes_only_its_own_folder(lib):
    before = files_of(lib)
    vault = pdm.init(lib)
    assert vault.created and vault.root == str(lib)
    after = files_of(lib)
    assert after - before == {".solidseas/vault/vault.json"}
    assert (lib / ".solidseas" / "vault" / "store").is_dir()
    assert (lib / ".solidseas" / "vault" / "checkins").is_dir()
    settings = json.loads((lib / ".solidseas" / "vault" / "vault.json").read_text())
    assert settings == {
        "format": 1,
        "sections": [],
        "library": "Library",
        "archive": [],
        "tracked": [],
        "ignore": [],
        "who": "",
        "skip_hidden": False,
        "auto_snapshots": {"on": False, "when": "both", "keep": 10, "keep_days": 14, "max_mb": 5120},
    }
    again = pdm.init(lib)
    assert not again.created and files_of(lib) == after


def test_open_walks_up_and_refuses_outside(lib, tmp_path):
    pdm.init(lib)
    assert pdm.open(lib / "Jobs" / "1042" / "bracket.sldprt").root == str(lib)
    assert pdm.open(lib / "Jobs").root == str(lib)
    with pytest.raises(InvalidArgumentError) as err:
        pdm.open(tmp_path)
    assert err.value.detail["rule"] == "not_a_library"
    with pytest.raises(InvalidArgumentError) as err:
        pdm.init(lib / "Jobs")
    assert err.value.detail["rule"] == "inside_library"


def test_sections_and_projects(lib):
    vault = pdm.init(lib)
    assert [p.path for p in vault.projects()] == ["Jobs/1042", "Jobs/1043"]
    assert {s.folder: s.kind for s in vault.sections()} == {"Jobs": "projects", "Library": "library"}
    assert vault.project_of(lib / "Jobs" / "1042" / "sub" / "x.sldprt").path == "Jobs/1042"
    assert vault.project_of(lib / "Library" / "bolt.sldprt") is None
    settings = {
        "format": 1,
        "sections": [{"folder": "Customers", "depth": 2}, {"folder": "Old", "depth": 1}],
        "library": "Library",
        "archive": ["Old"],
        "tracked": [".ext"],
        "ignore": ["*backup*"],
        "who": "D",
    }
    (lib / ".solidseas" / "vault" / "vault.json").write_text(json.dumps(settings))
    (lib / "Customers" / "Acme" / "Job 12").mkdir(parents=True)
    (lib / "Old" / "2019").mkdir(parents=True)
    vault = pdm.open(lib)
    assert [(p.path, p.archived) for p in vault.projects()] == [
        ("Customers/Acme/Job 12", False),
        ("Old/2019", True),
    ]
    assert vault.project_of(lib / "Customers" / "Acme" / "x.sldprt") is None
    assert vault.project_of(lib / "Jobs" / "1042" / "x.sldprt") is None  # not a section any more


@pytest.mark.parametrize(
    "settings",
    [
        "not json",
        '{"format": 2}',
        '{"format": 1, "sections": [{"folder": "../up", "depth": 1}]}',
        '{"format": 1, "sections": [{"folder": "Jobs", "depth": 9}]}',
        '{"format": 1, "library": ".git"}',
        '{"format": 1, "sections": [{"folder": ".SolidSeas", "depth": 1}]}',
        '{"format": 1, "skip_hidden": "yes"}',
        '{"format": 1, "tracked": ["ext"]}',
        '{"format": 1, "ignore": [3]}',
        '{"format": 1, "who": 5}',
    ],
)
def test_malformed_settings_are_refused(lib, settings):
    pdm.init(lib)
    path = lib / ".solidseas" / "vault" / "vault.json"
    path.write_text(settings)
    before = files_of(lib)
    with pytest.raises(InvalidArgumentError) as err:
        pdm.open(lib)
    assert err.value.detail["rule"] == "vault_settings"
    assert str(err.value).startswith(f"{path}: ") and "vault.json: vault.json" not in str(err.value)
    with pytest.raises(InvalidArgumentError):
        pdm.init(lib)  # never written over
    assert path.read_text() == settings and files_of(lib) == before


def test_tracked(lib):
    (lib / ".solidseas").mkdir()
    (lib / ".solidseas" / "vault").mkdir()
    (lib / ".solidseas" / "vault" / "vault.json").write_text(
        json.dumps({"format": 1, "tracked": [".ext"], "ignore": ["*.bak.step", "Jobs/old/*"]})
    )
    vault = pdm.open(lib)
    yes = [
        "Jobs/1042/bracket.sldprt",
        "Jobs/1042/a.SLDASM",
        "x/a.step",
        "x/drawing.pdf",
        "x/flat.dxf",
        "x/a.ext",
        "x/.dotted/a.sldprt",  # a folder whose name starts with a dot is the user's
        "x/.a.sldprt",
    ]
    no = ["Jobs/1043/notes.txt", ".git/a.sldprt", "x/~$a.sldprt", "x/a.bak.step", "x/._a.sldprt"]
    no += ["Jobs/old/a.sldprt", ".solidseas/vault/store/objects/ab/a.sldprt", "x/.SVN/a.sldprt"]
    assert all(vault.tracked(lib / p) for p in yes)
    assert not any(vault.tracked(lib / p) for p in no)
    assert not vault.tracked(lib.parent / "elsewhere.sldprt")


# --------------------------------------------------------------------------- status
def test_status_new_changed_gone(lib):
    vault = pdm.init(lib)
    st = vault.status()
    assert st.counts == {"new": 3, "changed": 0, "gone": 0, "unchanged": 0}
    assert [f.path for f in st.files] == [
        "Jobs/1042/bracket.sldprt",
        "Jobs/1042/plate.step",
        "Jobs/1043/bracket.sldprt",
    ]
    vault.checkin([lib], "first")
    assert vault.status().counts == {"new": 0, "changed": 0, "gone": 0, "unchanged": 3}
    write(lib / "Jobs" / "1042" / "bracket.sldprt", "bracket two")
    bump(lib / "Jobs" / "1042" / "bracket.sldprt")
    (lib / "Jobs" / "1042" / "plate.step").unlink()
    write(lib / "Jobs" / "1043" / "frame.sldasm", "frame")
    st = vault.status()
    assert {f.path: f.state for f in st.files} == {
        "Jobs/1042/bracket.sldprt": "changed",
        "Jobs/1042/plate.step": "gone",
        "Jobs/1043/frame.sldasm": "new",
    }
    assert st.counts["unchanged"] == 1
    scoped = vault.status(lib / "Jobs" / "1043")
    assert scoped.scope == "Jobs/1043" and [f.path for f in scoped.files] == ["Jobs/1043/frame.sldasm"]
    one = vault.status(lib / "Jobs" / "1042" / "bracket.sldprt")
    assert [(f.path, f.state) for f in one.files] == [("Jobs/1042/bracket.sldprt", "changed")]
    with pytest.raises(InvalidArgumentError):
        vault.status(lib / "Jobs" / "1043" / "notes.txt")


def test_status_reads_only_files_whose_size_or_time_changed(lib, monkeypatch):
    vault = pdm.init(lib)
    for k in range(300):
        write(lib / "Jobs" / "big" / f"part{k:03d}.sldprt", f"part {k}")
    with monkeypatch.context() as m:
        m.setattr(os, "fsync", lambda fd: None)
        vault.checkin([lib], "all of them")
    calls = []
    real = pdm.Vault._hash
    monkeypatch.setattr(pdm.Vault, "_hash", lambda self, full: calls.append(full) or real(self, full))
    st = vault.status()
    assert st.counts["unchanged"] == 303 and st.hashed == 0 and calls == []
    bump(lib / "Jobs" / "big" / "part007.sldprt")  # saved again, the same content
    write(lib / "Jobs" / "big" / "part008.sldprt", "part 8, longer")
    st = vault.status()
    assert len(calls) == 2 and st.hashed == 2
    assert [(f.path, f.state) for f in st.files] == [("Jobs/big/part008.sldprt", "changed")]


def store_records(lib) -> list:
    return sorted((lib / ".solidseas" / "vault" / "store" / "files").rglob("*.json"))


def test_a_file_touched_but_not_changed_is_read_once(lib):
    """A copy tool or a Git checkout gives a file a new modification time and the same
    content. The status that reads it notes the new time, without a new version, so the
    next status takes the file as unchanged without reading it."""
    vault = pdm.init(lib)
    vault.checkin([lib], "first")
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    stored = store_records(lib)
    bump(part)
    st = vault.status()
    assert st.hashed == 1 and st.counts["unchanged"] == 3 and st.files == []
    st = vault.status()
    assert st.hashed == 0 and st.counts["unchanged"] == 3
    assert store_records(lib) == stored  # no new version
    assert [a.pending for a in vault.project_activity()] == [0, 0]
    bump(part)  # a scan notes it too
    assert vault.scan().data()["stored"] == 0 and vault.status().hashed == 0
    assert store_records(lib) == stored
    newest_file(lib).unlink()  # the note goes with the cache: the file is read once more
    assert vault.status().hashed == 1
    assert vault.status().hashed == 0
    seen_ns = part.stat().st_mtime_ns
    write(part, "bracket two")  # a new version: the time noted for the old one no longer counts
    bump(part, 5)
    vault.checkin([part], "second")
    write(part, "bracket one")
    os.utime(part, ns=(part.stat().st_atime_ns, seen_ns))
    st = vault.status()
    assert st.hashed == 1 and [f.state for f in st.files] == ["changed"]


def test_status_on_many_files_is_quick(lib, monkeypatch):
    vault = pdm.init(lib)
    for k in range(3000):
        write(lib / "Jobs" / f"p{k % 30:02d}" / f"part{k:04d}.sldprt", f"{k}")
    with monkeypatch.context() as m:
        m.setattr(os, "fsync", lambda fd: None)  # the first scan's time is the disk's, not the test's
        vault.scan()
    t0 = time.perf_counter()
    st = vault.status()
    assert st.counts["unchanged"] == 3003 and st.hashed == 0
    assert time.perf_counter() - t0 < 20  # about 0.3 s on the development VM


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need a privilege on Windows")
def test_links_are_never_followed(lib, tmp_path):
    vault = pdm.init(lib)
    outside = tmp_path / "outside"
    write(outside / "secret.sldprt", "outside")
    os.symlink(outside, lib / "Jobs" / "linked")
    os.symlink(outside / "secret.sldprt", lib / "Jobs" / "1042" / "link.sldprt")
    st = vault.status()
    assert {s["path"]: s["reason"] for s in st.skipped} == {
        "Jobs/1042/link.sldprt": "link",
        "Jobs/linked": "link",
    }
    assert all("secret" not in f.path and "link" not in f.path for f in st.files)
    with pytest.raises(PathRefusedError):
        vault.checkin([lib / "Jobs" / "linked" / "secret.sldprt"], "no")
    with pytest.raises(LinkRefusedError):
        vault.checkin([lib / "Jobs" / "1042" / "link.sldprt"], "no")


# --------------------------------------------------------------------------- check-ins and scans
def objects(lib) -> list[str]:
    return sorted(
        p.name for p in (lib / ".solidseas" / "vault" / "store" / "objects").rglob("*") if p.is_file()
    )


def records(lib) -> list:
    folder = lib / ".solidseas" / "vault" / "checkins"
    return sorted(folder.rglob("*.json"))


def test_checkin_stores_shared_content_once(lib):
    vault = pdm.init(lib)
    result = vault.checkin([lib / "Jobs"], "first issue", revision="A", state="draft", who="D. M.")
    data = result.data()
    assert data["stored"] == 3 and data["counts"]["new"] == 3
    assert len(objects(lib)) == 2  # the two brackets are one content
    (rec,) = records(lib)
    c = parse_checkin(rec.read_bytes(), rec.name, rec.parent.name)
    assert (c.note, c.revision, c.state, c.who, c.auto) == ("first issue", "A", "draft", "D. M.", False)
    assert sorted(f.path for f in c.files) == [
        "Jobs/1042/bracket.sldprt",
        "Jobs/1042/plate.step",
        "Jobs/1043/bracket.sldprt",
    ]
    by_path = {f.path: f for f in c.files}
    assert by_path["Jobs/1042/bracket.sldprt"].sha256 == by_path["Jobs/1043/bracket.sldprt"].sha256
    assert by_path["Jobs/1042/bracket.sldprt"].snapshot != by_path["Jobs/1043/bracket.sldprt"].snapshot
    assert all(f.new and not f.removed for f in c.files)
    again = vault.checkin([lib / "Jobs" / "1042"], "label it", revision="B").data()
    assert again["stored"] == 0 and again["counts"]["unchanged"] == 2 and len(records(lib)) == 2
    assert again["files"] == []  # counted, not listed
    rec = records(lib)[-1]
    c = parse_checkin(rec.read_bytes(), rec.name, rec.parent.name)
    assert sorted(f.path for f in c.files) == ["Jobs/1042/bracket.sldprt", "Jobs/1042/plate.step"]
    assert all(not f.new and f.snapshot for f in c.files)  # the revision covers the unchanged files
    listed = vault.checkin([lib / "Jobs" / "1042"], "label it", state="draft", list_unchanged=True).data()
    assert len(listed["files"]) == 2 and all(not f["stored"] and f["version"] for f in listed["files"])
    nothing = vault.checkin([lib / "Jobs"], "no change, no label").data()
    assert nothing["checkin"] is None and nothing["counts"]["unchanged"] == 3 and len(records(lib)) == 3


def test_a_checkin_records_only_what_it_stored(lib, monkeypatch):
    vault = pdm.init(lib)
    for k in range(2000):
        write(lib / "Jobs" / f"p{k % 20:02d}" / f"part{k:04d}.sldprt", f"{k}")
    with monkeypatch.context() as m:
        m.setattr(os, "fsync", lambda fd: None)
        vault.checkin([lib], "all of them")
    write(lib / "Jobs" / "p03" / "part0003.sldprt", "three, changed")
    write(lib / "Jobs" / "p07" / "part0007.sldprt", "seven, changed")
    (lib / "Jobs" / "1042" / "plate.step").unlink()
    data = vault.checkin([lib], "two changed").data()
    assert data["stored"] == 2 and data["counts"] == {"new": 0, "changed": 2, "gone": 1, "unchanged": 2000}
    assert sorted((f["path"], f["state"]) for f in data["files"]) == [
        ("Jobs/1042/plate.step", "gone"),
        ("Jobs/p03/part0003.sldprt", "changed"),
        ("Jobs/p07/part0007.sldprt", "changed"),
    ]
    assert len(json.dumps(data)) < 4000
    rec = records(lib)[-1]
    assert rec.stat().st_size < 2000  # it was about 300 KB when every unchanged file was named
    c = parse_checkin(rec.read_bytes(), rec.name, rec.parent.name)
    assert sorted((f.path, f.new, f.removed) for f in c.files) == [
        ("Jobs/1042/plate.step", False, True),
        ("Jobs/p03/part0003.sldprt", True, False),
        ("Jobs/p07/part0007.sldprt", True, False),
    ]


def test_a_checkin_of_many_paths_reads_the_index_once(lib, monkeypatch):
    vault = pdm.init(lib)
    vault.checkin([lib], "first")
    for name in ("1042/bracket.sldprt", "1042/plate.step", "1043/bracket.sldprt"):
        write(lib / "Jobs" / name, f"{name} changed")
        bump(lib / "Jobs" / name)
    (lib / "Jobs" / "1043" / "bracket.sldprt").unlink()
    reads: list = []
    real = pdm.VaultStore.newest_all
    monkeypatch.setattr(pdm.VaultStore, "newest_all", lambda self: reads.append(1) or real(self))
    real_removed = pdm.Vault._removed
    monkeypatch.setattr(pdm.Vault, "_removed", lambda self: reads.append(2) or real_removed(self))
    paths = [
        lib / "Jobs" / "1042" / "bracket.sldprt",
        lib / "Jobs" / "1042" / "plate.step",
        lib / "Jobs" / "1043",
    ]
    data = vault.checkin(paths, "three paths").data()
    assert data["stored"] == 2 and data["counts"]["gone"] == 1
    assert reads.count(1) == 1 and reads.count(2) <= 1


def test_checkin_records_gone_files(lib):
    vault = pdm.init(lib)
    vault.checkin([lib], "first")
    (lib / "Jobs" / "1042" / "plate.step").unlink()
    assert vault.status().counts["gone"] == 1
    data = vault.checkin([lib / "Jobs" / "1042"], "plate dropped").data()
    assert {f["path"]: f["state"] for f in data["files"]}["Jobs/1042/plate.step"] == "gone"
    assert vault.status().counts == {"new": 0, "changed": 0, "gone": 0, "unchanged": 2}
    write(lib / "Jobs" / "1042" / "plate.step", "plate back")
    assert {f.path: f.state for f in vault.status().files} == {"Jobs/1042/plate.step": "changed"}


def test_checkin_needs_a_note_and_something_tracked(lib):
    vault = pdm.init(lib)
    with pytest.raises(InvalidArgumentError):
        vault.checkin([lib], "  ")
    with pytest.raises(InvalidArgumentError):
        vault.checkin([lib], "x", revision="r" * 65)
    (lib / "Empty").mkdir()
    with pytest.raises(InvalidArgumentError) as err:
        vault.checkin([lib / "Empty"], "nothing")
    assert err.value.detail["rule"] == "nothing_tracked"
    with pytest.raises(PathRefusedError):
        vault.checkin([lib.parent], "outside")


def test_scan(lib):
    vault = pdm.init(lib)
    data = vault.scan().data()
    assert data["stored"] == 3 and data["checkin"]["auto"] and data["checkin"]["note"] is None
    assert len(records(lib)) == 1
    nothing = vault.scan().data()
    assert nothing["checkin"] is None and nothing["stored"] == 0 and len(records(lib)) == 1
    write(lib / "Jobs" / "1043" / "bracket.sldprt", "bracket changed in 1043")
    (lib / "Jobs" / "1042" / "plate.step").unlink()
    data = vault.scan(lib / "Jobs").data()
    assert data["stored"] == 1 and data["counts"]["gone"] == 1
    assert vault.status().counts["gone"] == 1  # a scan only reports a gone file


# --------------------------------------------------------------------------- storing in batches
def many(lib, n: int = 7) -> list:
    """``n`` more parts in one project, each its own content, two of them alike."""
    paths = []
    for i in range(n):
        path = lib / "Jobs" / "2000" / f"p{i}.sldprt"
        write(path, f"part {min(i, n - 2)}" * 50)
        paths.append(path)
    return paths


def store_state(lib) -> tuple[list, list, list]:
    """``(records, objects, temporary copies)`` of the vault's store, each record parsed."""
    store = lib / ".solidseas" / "vault" / "store"
    recs = [snapstore.parse_record(p.read_bytes(), p.name) for p in sorted((store / "files").rglob("*.json"))]
    objs = [p for p in (store / "objects").rglob("*") if p.is_file() and not p.name.startswith(".tmp-")]
    tmps = [p for p in (store / "objects").rglob(".tmp-*")]
    return recs, objs, tmps


def assert_every_record_has_its_object(lib) -> None:
    store = lib / ".solidseas" / "vault" / "store"
    recs, _objs, tmps = store_state(lib)
    assert tmps == []
    for r in recs:
        assert r is not None
        obj = store / "objects" / r.sha256[:2] / r.sha256
        assert hashlib.sha256(obj.read_bytes()).hexdigest() == r.sha256


def test_objects_are_on_disk_before_a_record_names_them(lib, monkeypatch):
    """Copies are flushed before they get their object names, objects and their folders
    before the first record naming them, and records before the check-in record."""
    many(lib)
    vault = pdm.init(lib)
    monkeypatch.setattr(snapstore, "BATCH_FILES", 3)  # 10 files: four batches
    events: list[tuple[str, str]] = []
    lock = threading.Lock()

    def spy(kind, real):
        def inner(path, *rest):
            out = real(path, *rest)
            with lock:
                events.append((kind, os.fspath(path), *(os.fspath(r) for r in rest)))
            return out

        return inner

    monkeypatch.setattr(snapstore, "sync_file", spy("file", snapstore.sync_file))
    monkeypatch.setattr(snapstore, "sync_folder", spy("folder", snapstore.sync_folder))
    monkeypatch.setattr(snapstore.os, "rename", spy("rename", os.rename))
    real_record = snapstore.SnapshotStore._write_record
    monkeypatch.setattr(
        snapstore.SnapshotStore,
        "_write_record",
        lambda self, full, snap: spy("record", lambda _sha: real_record(self, full, snap))(snap.sha256),
    )
    real_checkin = pdm.Vault._write_checkin
    monkeypatch.setattr(
        pdm.Vault, "_write_checkin", lambda self, c: spy("checkin", lambda _x: real_checkin(self, c))("")
    )
    data = vault.scan().data()
    assert data["stored"] == 10 and not data["failed"]
    store = lib / ".solidseas" / "vault" / "store"
    synced: set[str] = set()
    placed: dict[str, int] = {}  # object path -> when it was renamed into place
    durable: set[str] = set()
    records_seen = []
    for n, (kind, path, *rest) in enumerate(events):
        if kind in ("file", "folder"):
            synced.add(path)
            for obj, at in placed.items():
                if kind == "folder" and os.path.dirname(obj) == path and at < n:
                    durable.add(os.path.basename(obj))
        elif kind == "rename":
            assert path in synced, "a copy got its object name before it was flushed"
            placed[rest[0]] = n
        elif kind == "record":
            assert path in durable, "a record was written before its object was on disk"
            records_seen.append(n)
        elif kind == "checkin":
            recs = list((store / "files").rglob("*.json"))
            assert len(recs) == 10 and all(str(r) in synced for r in recs)
            assert all(str(r.parent) in synced for r in recs)
    assert len(records_seen) == 10 and events[-1][0] == "checkin"
    assert_every_record_has_its_object(lib)


@pytest.mark.parametrize("where", ["flushing the copies", "writing the records"])
def test_a_failure_part_way_leaves_no_record_without_its_object_and_a_rerun_completes(
    lib, monkeypatch, where
):
    """A crash, simulated by an error no caller catches, between copying and naming the
    objects or between the objects and the records: no record names a missing object, no
    check-in is written, and the next scan stores everything."""
    many(lib)
    vault = pdm.init(lib)
    monkeypatch.setattr(snapstore, "BATCH_FILES", 4)
    calls = []

    def crash(*args, **kwargs):
        if where == "writing the records" or ".tmp-" in os.fspath(args[0][0]):
            calls.append(args)
        if len(calls) == (2 if where == "flushing the copies" else 6):  # in the second batch
            raise KeyboardInterrupt
        return real(*args, **kwargs)

    if where == "flushing the copies":
        real = snapstore._sync_files
        monkeypatch.setattr(snapstore, "_sync_files", crash)
    else:
        real = snapstore.SnapshotStore._write_record
        monkeypatch.setattr(snapstore.SnapshotStore, "_write_record", crash)
    with pytest.raises(KeyboardInterrupt):
        vault.scan()
    monkeypatch.undo()
    assert records(lib) == []
    assert_every_record_has_its_object(lib)
    recs, objs, _ = store_state(lib)
    assert 0 < len(recs) < 10 and len(objs) < 9
    data = vault.scan().data()
    assert not data["failed"] and data["stored"] == 10 - len(recs)
    assert vault.status().counts == {"new": 0, "changed": 0, "gone": 0, "unchanged": 10}
    assert_every_record_has_its_object(lib)
    assert len(store_state(lib)[0]) == 10 and len(objects(lib)) == 8


def test_storing_reads_only_each_file_s_newest_record(lib, monkeypatch):
    """A file with a long history is compared with its newest version without every
    version's record being read."""
    vault = pdm.init(lib)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    for n in range(5):
        write(part, f"bracket {n}")
        bump(part, n + 1)
        vault.scan()
    monkeypatch.setattr(
        snapstore.SnapshotStore, "snapshots", lambda self, path: pytest.fail("every record was read")
    )
    write(part, "bracket 2")  # content a version already has, but not the newest
    bump(part, 9)
    write(lib / "Jobs" / "1042" / "plate.step", "plate one")  # what the newest version holds
    bump(lib / "Jobs" / "1042" / "plate.step", 9)
    data = vault.scan().data()
    assert data["stored"] == 1 and [f["path"] for f in data["files"] if f["stored"]] == [
        "Jobs/1042/bracket.sldprt"
    ]


def test_content_another_program_stored_meanwhile_is_not_stored_again(lib, monkeypatch):
    """Two check-ins of the same files at once: the second to write its records finds
    the first's, so each file still has one version, which both check-ins name."""
    vault = pdm.init(lib)
    real = pdm.VaultStore._mark_begin
    other: list = []

    def meanwhile(self, keys):
        if not other:  # the other program stores the same files just before these records
            other.append(None)
            other[0] = pdm.open(lib).checkin([lib / "Jobs"], "the other program")
        return real(self, keys)

    monkeypatch.setattr(pdm.VaultStore, "_mark_begin", meanwhile)
    mine = vault.checkin([lib / "Jobs"], "mine")
    monkeypatch.undo()
    theirs = other[0]
    assert theirs.data()["stored"] == 3 and mine.data()["stored"] == 0
    assert {f.path: f.snapshot for f in mine.checkin.files} == {
        f.path: f.snapshot for f in theirs.checkin.files
    }
    assert len(store_state(lib)[0]) == 3  # one record per file
    log = vault.log(lib / "Jobs" / "1042" / "bracket.sldprt")
    assert [(v["number"], v["note"]) for v in log["versions"]] == [(1, "the other program")]


# A program that checks in one file once a gate file appears, slowed down between looking
# for the file's newest version and writing its own record, so that runs started at the
# same instant overlap there.
RACER = """
import os, sys, time
from solidseas import pdm

lib, part, gate, ready = sys.argv[1:5]
real = pdm.VaultStore._write_record

def slow(self, full, snap):
    time.sleep(0.4)
    return real(self, full, snap)

pdm.VaultStore._write_record = slow
vault = pdm.open(lib)
open(ready, "w").close()
while not os.path.exists(gate):
    time.sleep(0.002)
print(vault.checkin([part], "at once").data()["stored"])
"""

# A program that takes the lock of a file's store shard and holds it until it is killed.
HOLDER = """
import sys, time
from solidseas import pdm

lib, key, ready = sys.argv[1:4]
with pdm.open(lib).store._record_lock(key):
    open(ready, "w").close()
    time.sleep(600)
"""


def python_child(code: str, *args) -> subprocess.Popen:
    import solidseas

    src = str(pathlib.Path(solidseas.__file__).resolve().parents[1])
    env = dict(os.environ, PYTHONPATH=src)
    return subprocess.Popen(
        [sys.executable, "-c", code, *map(str, args)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def wait_for(paths, timeout: float = 60.0) -> None:
    end = time.monotonic() + timeout
    while not all(p.exists() for p in paths):
        assert time.monotonic() < end, "a child program did not start"
        time.sleep(0.01)


def test_check_ins_reaching_the_same_file_at_once_record_one_version(lib, tmp_path):
    """Three programs check in the same changed file at the same instant. Each holds a
    short lock of the file's store shard while it looks for the file's newest version and
    writes its own, so one records the version and the others find it and name it."""
    vault = pdm.init(lib)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    vault.checkin([part], "first")
    write(part, "bracket two")
    bump(part)
    gate = tmp_path / "go"
    ready = [tmp_path / f"ready{n}" for n in range(3)]
    children = [python_child(RACER, lib, part, gate, r) for r in ready]
    try:
        wait_for(ready)
        gate.touch()
        outs = [c.communicate(timeout=120) for c in children]
    finally:
        for c in children:
            c.kill()
    assert [c.returncode for c in children] == [0, 0, 0], [err for _out, err in outs]
    assert sorted(int(out) for out, _err in outs) == [0, 0, 1]
    log = vault.log(part)
    assert [v["number"] for v in log["versions"]] == [2, 1]
    assert [c["note"] for c in log["versions"][0]["checkins"]] == ["at once"]
    assert len(vault.checkins()) == 4  # every run wrote its check-in, naming the one version


def test_check_ins_in_two_threads_record_one_version(lib, monkeypatch):
    vault = pdm.init(lib)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    vault.checkin([part], "first")
    write(part, "bracket two")
    bump(part)
    real = pdm.VaultStore._write_record
    monkeypatch.setattr(
        pdm.VaultStore, "_write_record", lambda self, full, snap: time.sleep(0.3) or real(self, full, snap)
    )
    results: list = []
    start = threading.Barrier(2)

    def run() -> None:
        v = pdm.open(lib)
        start.wait()
        results.append(v.checkin([part], "at once").data()["stored"])

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert sorted(results) == [0, 1]
    assert [v["number"] for v in vault.log(part)["versions"]] == [2, 1]


def test_a_lock_held_too_long_fails_the_file_and_a_crash_releases_it(lib, tmp_path, monkeypatch):
    from solidseas.pdm import vault as vault_mod

    vault = pdm.init(lib)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    vault.checkin([part], "first")
    write(part, "bracket two")
    bump(part)
    ready = tmp_path / "ready"
    holder = python_child(HOLDER, lib, vault.store.key_of("Jobs/1042/bracket.sldprt"), ready)
    try:
        wait_for([ready])
        monkeypatch.setattr(vault_mod, "LOCK_WAIT_SECONDS", 0.5)
        data = vault.checkin([part], "while it is held").data()
        assert data["stored"] == 0 and [(f["path"], f["code"]) for f in data["failed"]] == [
            ("Jobs/1042/bracket.sldprt", "busy")
        ]
    finally:
        holder.kill()  # a crash: the system lets go of its lock
        holder.communicate(timeout=60)
    t0 = time.perf_counter()
    data = vault.checkin([part], "after the crash").data()
    assert data["stored"] == 1 and data["failed"] == []
    assert time.perf_counter() - t0 < 5


def test_a_copy_that_cannot_be_flushed_is_not_stored(lib, monkeypatch):
    vault = pdm.init(lib)

    def failing(paths, pool=None):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(snapstore, "_sync_files", failing)
    data = vault.scan().data()
    assert data["checkin"] is None and data["stored"] == 0 and len(data["failed"]) == 3
    monkeypatch.undo()
    recs, objs, tmps = store_state(lib)
    assert (recs, objs, tmps) == ([], [], [])
    assert vault.scan().data()["stored"] == 3


def test_a_long_scan_says_how_far_it_is(capsys, lib, monkeypatch):
    many(lib)
    monkeypatch.setattr(snapstore, "BATCH_FILES", 3)
    monkeypatch.setattr(cli._StoreProgress, "EVERY", 0.0)
    assert cli.main(["pdm", "init", str(lib)]) == 0
    capsys.readouterr()
    assert cli.main(["pdm", "scan", str(lib)]) == 0
    out, err = capsys.readouterr()
    assert "check-in" in out and "solidseas: stored " in err and " of 10 files (" in err
    write(lib / "Jobs" / "3000" / "a.sldprt", "a")
    write(lib / "Jobs" / "3000" / "b.sldprt", "b")
    code, env = run(capsys, "pdm", "scan", str(lib))  # nothing on standard error with --json
    assert code == 0 and env["data"]["checkin"]["stored"] == 2


# --------------------------------------------------------------------------- log
def test_log_is_newest_first_with_notes(lib):
    vault = pdm.init(lib)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    vault.checkin([part], "first cut", revision="A")
    write(part, "bracket two")
    vault.scan()
    write(part, "bracket three")
    vault.checkin([part], "holes moved", revision="B", state="released")
    vault.checkin([part], "same file, labelled again")
    write(part, "bracket four")
    log = vault.log(part)
    assert log["path"] == "Jobs/1042/bracket.sldprt" and log["git"] is None
    assert [v["source"] for v in log["versions"]] == ["working", "vault", "vault", "vault"]
    assert [v["number"] for v in log["versions"]] == [4, 3, 2, 1]
    v3, v2, v1 = log["versions"][1:]
    assert v3["note"] == "holes moved" and v3["stored_by"]["note"] == "holes moved"
    assert [c["note"] for c in v3["checkins"]] == ["holes moved"]  # naming it again adds nothing
    assert [(x["revision"], x["state"]) for x in v3["labels"]] == [("B", "released")]
    assert v2["checkins"][0]["auto"] and v2["stored_by"]["auto"] and v2["labels"] == []
    assert v1["note"] == "first cut" and [x["revision"] for x in v1["labels"]] == ["A"]


def old_style_checkin(vault, paths, note, **labels):
    """A check-in written as records were before they named only what they stored: every
    unchanged file under the paths named with the version it already had."""
    states = [f for p in paths for f in vault.status(p, unchanged=True).files]
    entries, failed = vault._store_files(states, note, removals=True, unchanged=True)
    assert not failed
    return vault._new_checkin(entries, note, who="D. M.", **labels)


def test_an_old_style_record_does_not_replace_a_version_s_note(lib):
    vault = pdm.init(lib)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    shutil.copyfile(XB_A, lib / "Jobs" / "1042" / "model.x_b")
    vault.checkin([lib], "baseline")
    write(lib / "Jobs" / ".hidden" / "dot.sldprt", "a dot-named file")
    old_style_checkin(vault, [lib], "Files and folders whose names start with a dot")
    rec = records(lib)[-1]
    c = parse_checkin(rec.read_bytes(), rec.name, rec.parent.name)
    assert len(c.files) == 5 and sum(f.new for f in c.files) == 1  # it names the unchanged ones
    for name in ("bracket.sldprt", "plate.step", "model.x_b"):
        (v1,) = vault.log(lib / "Jobs" / "1042" / name)["versions"]
        assert v1["note"] == "baseline" and v1["labels"] == []
        assert [c["note"] for c in v1["checkins"]] == ["baseline"]
    (dot,) = vault.log(lib / "Jobs" / ".hidden" / "dot.sldprt")["versions"]
    assert dot["note"] == "Files and folders whose names start with a dot"
    old_style_checkin(vault, [lib], "whole library, issued", revision="C", state="issued")
    (v1,) = vault.log(part)["versions"]
    assert v1["note"] == "baseline"  # a revision is a label, not the version's note
    assert [(x["revision"], x["state"]) for x in v1["labels"]] == [("C", "issued")]
    assert [c["note"] for c in v1["checkins"]] == ["whole library, issued", "baseline"]
    shown = vault.show(lib / "Jobs" / "1042" / "model.x_b", "v1")
    assert shown["note"] == "baseline" and [x["revision"] for x in shown["labels"]] == ["C"]


# --------------------------------------------------------------------------- restore
def test_restore_replaces_after_storing_the_current_file(lib):
    vault = pdm.init(lib)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    vault.checkin([part], "first")
    write(part, "edited, never checked in")
    result = vault.restore(part, "v1")
    assert part.read_text() == "bracket one" and result["replaced"] and result["written"]
    assert result["stored_first"]["new"]
    log = vault.log(part)
    notes = [v["subject"] for v in log["versions"]]
    assert notes[0].startswith("Restored v1") and notes[1] == "stored before restoring v1"
    assert (
        versions.read_version(part, "v2", source="snapshots", store=vault.store)
        == b"edited, never checked in"
    )
    assert vault.status().counts["changed"] == 0
    assert not [p for p in part.parent.iterdir() if p.name.startswith(".")]  # no temporary file left


def test_restore_as_a_new_file(lib):
    vault = pdm.init(lib)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    vault.checkin([part], "first")
    write(part, "bracket two")
    result = vault.restore(part, "v1", as_name="bracket v1.sldprt")
    assert (part.parent / "bracket v1.sldprt").read_text() == "bracket one"
    assert part.read_text() == "bracket two" and not result["replaced"]
    assert result["path"] == "Jobs/1042/bracket v1.sldprt" and result["from"] == "Jobs/1042/bracket.sldprt"
    assert result["stored_first"]["new"]  # the current file was stored too
    with pytest.raises(OutputRefusedError):
        vault.restore(part, "v1", as_name="bracket v1.sldprt")
    for bad in ("../x.sldprt", "sub/x.sldprt", "x.txt"):
        with pytest.raises(InvalidArgumentError):
            vault.restore(part, "v1", as_name=bad)
    with pytest.raises(PathRefusedError) as err:
        vault.restore(part, "v1", as_name="._x.sldprt")  # a resource fork's name
    assert err.value.detail == {"rule": "hidden", "parameter": "as"}
    result = vault.restore(part, "v1", as_name=".bracket v1.sldprt")  # a dot name is the user's
    assert result["path"] == "Jobs/1042/.bracket v1.sldprt"
    assert (part.parent / ".bracket v1.sldprt").read_text() == "bracket one"


def test_restore_a_deleted_file_and_an_unchanged_one(lib):
    vault = pdm.init(lib)
    part = lib / "Jobs" / "1042" / "plate.step"
    vault.checkin([part], "first")
    unchanged = vault.restore(part, "latest")
    assert not unchanged["written"] and unchanged["checkin"] is None and part.read_text() == "plate one"
    part.unlink()
    result = vault.restore(part, "v1")
    assert result["written"] and result["stored_first"] is None and part.read_text() == "plate one"


def test_a_deleted_folder_s_files_keep_their_history(capsys, lib):
    """A folder deleted with its files: their history can still be read, the folder can
    be named to status and check-in, which list the files as gone, and a restore puts
    the folder back with the file."""
    vault = pdm.init(lib)
    part = lib / "Jobs" / "1043" / "old" / "nut.sldprt"
    write(part, "nut one")
    vault.checkin([lib], "first")
    shutil.rmtree(lib / "Jobs" / "1043")
    assert [v["number"] for v in vault.log(part)["versions"]] == [1]
    for folder in (lib / "Jobs" / "1043", lib / "Jobs" / "1043" / "old"):
        st = vault.status(folder)
        assert st.counts["gone"] == 2 - (folder.name == "old") and st.skipped == []
    code, env = run(capsys, "pdm", "status", str(lib / "Jobs" / "1043"))
    assert code == 0 and check(env, "pdm_result")["status"]["counts"]["gone"] == 2
    with pytest.raises(InvalidArgumentError):
        vault.status(lib / "Jobs" / "1099")  # never held a tracked file
    result = vault.restore(part, "v1")
    assert result["written"] and part.read_text() == "nut one"
    assert vault.status(lib / "Jobs" / "1043").counts["gone"] == 1  # the bracket
    data = vault.checkin([lib / "Jobs" / "1043"], "the bracket went with the folder").data()
    assert data["counts"]["gone"] == 1 and vault.status().counts["gone"] == 0


def test_deleted_files_are_listed_with_their_newest_version(lib):
    """The files gone from disk that the vault keeps versions of, whether or not a
    check-in has recorded them as gone (status lists only those it has not)."""
    vault = pdm.init(lib)
    vault.checkin([lib], "first")
    plate = lib / "Jobs" / "1042" / "plate.step"
    write(plate, "plate two")
    bump(plate)
    vault.checkin([plate], "second")
    newest = vault.log(plate)["versions"][0]["id"]
    plate.unlink()
    shutil.rmtree(lib / "Jobs" / "1043")
    vault.checkin([lib / "Jobs" / "1043"], "1043 dropped")
    gone = vault.deleted()
    assert [(d.path, d.removed is not None) for d in gone] == [
        ("Jobs/1042/plate.step", False),
        ("Jobs/1043/bracket.sldprt", True),
    ]
    assert gone[0].snapshot.id == newest and gone[0].removed is None
    row = gone[1].data()
    assert set(row) == {"path", "version", "stored_utc", "size", "removed_utc"}
    assert row["removed_utc"] is not None and row["version"] == gone[1].snapshot.id
    assert vault.status().counts["gone"] == 1  # the one not checked in as gone
    assert [d.path for d in vault.deleted(lib / "Jobs" / "1043")] == ["Jobs/1043/bracket.sldprt"]
    assert [d.path for d in vault.deleted(plate)] == ["Jobs/1042/plate.step"]
    assert vault.deleted(lib / "Jobs" / "1042" / "bracket.sldprt") == []
    vault.restore(lib / "Jobs" / "1043" / "bracket.sldprt", gone[1].snapshot.id)
    assert [d.path for d in vault.deleted()] == ["Jobs/1042/plate.step"]


def test_restore_names_the_version_before_storing_the_current_file(lib):
    vault = pdm.init(lib)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    vault.checkin([part], "first")
    write(part, "edited")
    result = vault.restore(part, "latest")  # the newest version in the vault, not the edit just stored
    assert result["version"]["number"] == 1 and part.read_text() == "bracket one"
    write(part, "edited again")
    with pytest.raises(InvalidArgumentError):
        vault.restore(part, "working")
    assert part.read_text() == "edited again"


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need a privilege on Windows")
def test_restore_refuses_links(lib, tmp_path):
    vault = pdm.init(lib)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    vault.checkin([part], "first")
    target = tmp_path / "elsewhere.sldprt"
    write(target, "not in the library")
    part.unlink()
    os.symlink(target, part)
    with pytest.raises(LinkRefusedError):
        vault.restore(part, "v1")
    assert target.read_text() == "not in the library"
    plate = lib / "Jobs" / "1042" / "plate.step"
    vault.checkin([plate], "first")
    os.symlink(tmp_path / "nowhere.step", plate.parent / "taken.step")
    with pytest.raises(OutputRefusedError):
        vault.restore(plate, "v1", as_name="taken.step")
    assert not (tmp_path / "nowhere.step").exists()


# --------------------------------------------------------------------------- records others may write
def test_malformed_records_are_skipped(lib):
    vault = pdm.init(lib)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    vault.checkin([part], "good one")
    (good,) = records(lib)
    year = good.parent
    text = json.loads(good.read_text())
    bad = {
        "20260101T000000000000Z-aaaaaaaaaaaa.json": b"not json",
        "20260101T000000000001Z-bbbbbbbbbbbb.json": json.dumps(dict(text, id="bbbbbbbbbbbc")).encode(),
        "20260101T000000000002Z-cccccccccccc.json": json.dumps(dict(text, id="cccccccccccc")).encode(),
        "20260101T000000000003Z-dddddddddddd.json": json.dumps(
            dict(text, id="dddddddddddd", when_utc="2026-01-01T00:00:00.000003Z", files=[{"path": "../x"}])
        ).encode(),
        "20260101T000000000004Z-eeeeeeeeeeee.json": json.dumps(
            dict(text, id="eeeeeeeeeeee", when_utc="2026-01-01T00:00:00.000004Z", note=7)
        ).encode(),
        "readme.txt": b"ignored",
    }
    for name, data in bad.items():
        (year / name).write_bytes(data)
    elsewhere = year.parent / "1999"
    elsewhere.mkdir()
    (elsewhere / good.name).write_bytes(good.read_bytes())  # in the wrong year's folder
    assert [c.note for c in vault.checkins()] == ["good one"]
    snaps = lib / ".solidseas" / "vault" / "store" / "files"
    (folder,) = [p for p in snaps.iterdir() if p.is_dir()]
    (folder / "29990101T000000000000Z-ffffffffffff.json").write_bytes(b"{broken")
    log = vault.log(part)
    assert [v["checkins"][0]["note"] for v in log["versions"]] == ["good one"]
    assert [v["note"] for v in log["versions"]] == ["good one"]
    assert vault.status().counts == {"new": 2, "changed": 0, "gone": 0, "unchanged": 1}


# --------------------------------------------------------------------------- the command line
def run(capsys, *argv) -> tuple[int, dict]:
    code = cli.main([*argv, "--json"])
    out, err = capsys.readouterr()
    assert err == "", err
    return code, json.loads(out)


def check(env: dict, kind: str) -> dict:
    assert env["kind"] == kind and env["ok"] is (kind != "error")
    assert validate(env, model.envelope_schema(kind), strict=True) == []
    return env["data"] if env["ok"] else env["error"]


def test_every_action_as_json(capsys, lib):
    part = lib / "Jobs" / "1042" / "model.x_b"
    shutil.copyfile(XB_A, part)
    code, env = run(capsys, "pdm", "init", str(lib))
    data = check(env, "pdm_result")
    assert code == 0 and data["action"] == "init" and data["init"]["created"] and data["library"] == str(lib)
    code, env = run(capsys, "pdm", "status", str(lib))
    data = check(env, "pdm_result")
    assert code == 0 and data["status"]["counts"]["new"] == 4 and data["checkin"] is None
    code, env = run(capsys, "pdm", "checkin", str(lib / "Jobs"), "-m", "first", "--revision", "A")
    data = check(env, "pdm_result")
    assert code == 0 and data["checkin"]["stored"] == 4 and data["checkin"]["checkin"]["revision"] == "A"
    shutil.copyfile(XB_B, part)
    code, env = run(capsys, "pdm", "scan", str(lib))
    data = check(env, "pdm_result")
    assert code == 0 and data["action"] == "scan" and data["checkin"]["stored"] == 1
    code, env = run(capsys, "pdm", "log", str(part))
    data = check(env, "pdm_result")
    assert code == 0 and [v["number"] for v in data["log"]["versions"]] == [2, 1]
    code, env = run(capsys, "pdm", "show", str(part), "v1")
    data = check(env, "pdm_result")["show"]
    assert code == 0 and data["version"]["number"] == 1 and data["geometry"]["configurations"]
    code, env = run(capsys, "pdm", "diff", str(part), "--no-measures")
    data = check(env, "pdm_result")["diff"]
    assert code == 0 and (data["from"]["number"], data["to"]["number"]) == (1, 2)
    assert data["geometry"]["configurations"][0]["status"] == "changed"
    code, env = run(capsys, "pdm", "restore", str(part), "v1", "--as", "model v1.x_b")
    data = check(env, "pdm_result")["restore"]
    assert code == 0 and data["path"] == "Jobs/1042/model v1.x_b"
    assert (lib / "Jobs" / "1042" / "model v1.x_b").read_bytes() == XB_A.read_bytes()
    code, env = run(capsys, "pdm", "status", str(lib / "Jobs" / "1043" / "notes.txt"))
    assert code == 2 and check(env, "error")["code"] == "invalid_argument"
    code, env = run(capsys, "pdm", "restore", str(part), "v1", "--as", "model v1.x_b")
    assert code != 0 and check(env, "error")["code"] == "output_refused"


def test_plain_words(capsys, lib):
    assert cli.main(["pdm", "init", str(lib)]) == 0
    assert "is now a library" in capsys.readouterr().out
    assert cli.main(["pdm", "status", str(lib)]) == 0
    out = capsys.readouterr().out
    assert "new       Jobs/1042/bracket.sldprt" in out and "3 new, 0 changed, 0 gone, 0 unchanged" in out
    assert cli.main(["pdm", "checkin", str(lib), "-m", "first issue", "--revision", "A"]) == 0
    assert "3 stored, 0 unchanged, revision A" in capsys.readouterr().out
    assert cli.main(["pdm", "scan", str(lib)]) == 0
    assert "nothing new to store (3 unchanged)" in capsys.readouterr().out
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    write(part, "bracket two")
    assert cli.main(["pdm", "log", str(part)]) == 0
    out = capsys.readouterr().out
    assert "working copy" in out and "first issue" in out and "revision A, " in out
    assert cli.main(["pdm", "restore", str(part), "v1"]) == 0
    out = capsys.readouterr().out
    assert "stored the current file first" in out and "put v1" in out
    assert part.read_text() == "bracket one"


def test_deleted_files_on_the_command_line(capsys, lib):
    """``pdm deleted [PATH]``: the files gone from disk that the vault keeps versions of,
    below the library, a folder (deleted or not) or one file, in words and as JSON."""
    vault = pdm.init(lib)
    vault.checkin([lib], "first")
    plate = lib / "Jobs" / "1042" / "plate.step"
    newest = vault.log(plate)["versions"][0]["id"]
    plate.unlink()
    shutil.rmtree(lib / "Jobs" / "1043")
    vault.checkin([lib / "Jobs" / "1043"], "1043 dropped")
    before = files_of(lib)

    code, env = run(capsys, "pdm", "deleted", str(lib))
    data = check(env, "pdm_result")
    assert code == 0 and data["action"] == "deleted" and data["status"] is None
    assert data["deleted"]["scope"] == ""
    files = data["deleted"]["files"]
    assert [(f["path"], f["removed_utc"] is not None) for f in files] == [
        ("Jobs/1042/plate.step", False),
        ("Jobs/1043/bracket.sldprt", True),
    ]
    assert files[0] == vault.deleted(plate)[0].data() and files[0]["version"] == newest
    code, env = run(capsys, "pdm", "deleted", str(lib / "Jobs" / "1043"))  # a deleted folder
    data = check(env, "pdm_result")["deleted"]
    assert code == 0 and data["scope"] == "Jobs/1043"
    assert [f["path"] for f in data["files"]] == ["Jobs/1043/bracket.sldprt"]
    code, env = run(capsys, "pdm", "deleted", str(plate))
    assert [f["path"] for f in check(env, "pdm_result")["deleted"]["files"]] == ["Jobs/1042/plate.step"]
    code, env = run(capsys, "pdm", "deleted", str(lib / "Jobs" / "1042" / "notes.txt"))
    assert code == 2 and check(env, "error")["detail"]["rule"] == "not_tracked"

    assert cli.main(["pdm", "deleted", str(lib)]) == 0
    out = capsys.readouterr().out
    assert f"Jobs/1042/plate.step  (newest version {newest}, " in out
    assert "; not checked in as deleted)" in out and "; checked in as deleted 20" in out
    assert "2 deleted files have versions in the library; pdm restore FILE latest puts one back" in out
    assert cli.main(["pdm", "deleted", str(lib / "Library")]) == 0
    assert capsys.readouterr().out == "no file deleted from Library has a version in the library\n"
    assert files_of(lib) == before  # it only reads


def test_a_file_left_out_ends_with_exit_code_4(capsys, lib, monkeypatch):
    """A check-in or scan that could not store a file, or a status that could not look
    at a folder, ends with exit code 4, so a scheduled scan that left something out is
    noticed. The rest is stored."""
    run(capsys, "pdm", "init", str(lib))
    real = snapstore.SnapshotStore._copy_or_error

    def locked(self, full, *rest):
        if full.endswith("plate.step"):
            return PermissionError(13, "the file is in use", full)
        return real(self, full, *rest)

    monkeypatch.setattr(snapstore.SnapshotStore, "_copy_or_error", locked)
    code, env = run(capsys, "pdm", "scan", str(lib))
    data = check(env, "pdm_result")["checkin"]
    assert (
        code == 4 and data["stored"] == 2 and [f["path"] for f in data["failed"]] == ["Jobs/1042/plate.step"]
    )
    code, env = run(capsys, "pdm", "checkin", str(lib), "-m", "again")
    assert code == 4 and check(env, "pdm_result")["checkin"]["failed"]
    monkeypatch.undo()
    code, env = run(capsys, "pdm", "scan", str(lib))
    assert code == 0 and check(env, "pdm_result")["checkin"]["stored"] == 1
    real_scandir = os.scandir

    def unreadable(path):
        if os.fspath(path).endswith("1043"):
            raise PermissionError(13, "Permission denied", os.fspath(path))
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", unreadable)
    code, env = run(capsys, "pdm", "status", str(lib))
    data = check(env, "pdm_result")["status"]
    assert code == 4 and data["skipped"] == [{"path": "Jobs/1043", "reason": "permission_denied"}]


def test_projects_limit_is_a_positive_number(capsys, lib):
    pdm.init(lib)
    for bad in ("0", "-1"):
        code, env = run(capsys, "pdm", "projects", str(lib), "--limit", bad)
        assert code == 2 and check(env, "error")["code"] == "invalid_argument"
    code, env = run(capsys, "pdm", "projects", str(lib), "--limit", "1")
    data = check(env, "pdm_result")["projects"]
    assert code == 0 and len(data["projects"]) == 1 and data["total"] == 2


def test_an_unknown_action_is_a_usage_error(capsys):
    code, env = run(capsys, "pdm", "nope")
    assert code == 2 and check(env, "error")["code"] == "invalid_argument"


# --------------------------------------------------------------------------- dot names
def test_dot_named_projects_and_files_are_tracked_and_tool_folders_are_not(lib):
    write(lib / "Jobs" / ".1044" / "part.sldprt", "in a dot-named project")
    write(lib / "Jobs" / "1042" / ".spare.sldprt", "a dot-named file")
    write(lib / "Jobs" / "1042" / ".git" / "x.sldprt", "a tool's folder")
    write(lib / "Jobs" / "1042" / "._bracket.sldprt", "a resource fork")
    vault = pdm.init(lib)
    assert [p.path for p in vault.projects()] == ["Jobs/.1044", "Jobs/1042", "Jobs/1043"]
    assert vault.project_of(lib / "Jobs" / ".1044" / "part.sldprt").path == "Jobs/.1044"
    st = vault.status()
    assert {f.path for f in st.files} >= {"Jobs/.1044/part.sldprt", "Jobs/1042/.spare.sldprt"}
    assert st.counts["new"] == 5
    assert [f.path for f in vault.status(lib / "Jobs" / ".1044").files] == ["Jobs/.1044/part.sldprt"]
    with pytest.raises(PathRefusedError) as err:
        vault.status(lib / "Jobs" / "1042" / ".git")
    assert err.value.detail["rule"] == "hidden"
    data = vault.checkin([lib], "with the dot names").data()
    assert data["stored"] == 5
    settings = json.loads((lib / ".solidseas" / "vault" / "vault.json").read_text())
    (lib / ".solidseas" / "vault" / "vault.json").write_text(json.dumps(dict(settings, skip_hidden=True)))
    vault = pdm.open(lib)
    assert [p.path for p in vault.projects()] == ["Jobs/1042", "Jobs/1043"]
    assert vault.status().counts["new"] == 0 and not vault.tracked(lib / "Jobs" / "1042" / ".spare.sldprt")


# --------------------------------------------------------------------------- the newest-version cache
def count_record_reads(monkeypatch) -> list[str]:
    reads: list[str] = []
    real = pdm.VaultStore._newest_in
    monkeypatch.setattr(
        pdm.VaultStore, "_newest_in", lambda self, folder, key: reads.append(key) or real(self, folder, key)
    )
    return reads


def newest_file(lib):
    return lib / ".solidseas" / "vault" / "newest.json"


def test_status_reads_the_cache_not_every_record(lib, monkeypatch):
    vault = pdm.init(lib)
    assert vault.status().counts["new"] == 3
    vault.checkin([lib], "first")
    assert newest_file(lib).is_file()
    reads = count_record_reads(monkeypatch)
    assert vault.status().counts == {"new": 0, "changed": 0, "gone": 0, "unchanged": 3}
    assert reads == []
    write(lib / "Jobs" / "1042" / "bracket.sldprt", "bracket two")
    bump(lib / "Jobs" / "1042" / "bracket.sldprt")
    write(lib / "Jobs" / "1043" / "frame.sldasm", "frame")
    assert {f.path: f.state for f in vault.status().files} == {
        "Jobs/1042/bracket.sldprt": "changed",
        "Jobs/1043/frame.sldasm": "new",
    }
    vault.checkin([lib], "second")  # its own versions go into the cache as they are written
    reads.clear()
    assert vault.status().counts == {"new": 0, "changed": 0, "gone": 0, "unchanged": 4}
    assert reads == []
    vault.restore(lib / "Jobs" / "1042" / "bracket.sldprt", "v1")
    reads.clear()  # storing compares the file with its newest record; the status reads none
    assert vault.status().counts["unchanged"] == 4 and reads == []
    log = vault.log(lib / "Jobs" / "1042" / "bracket.sldprt")
    (bracket,) = [f for f in vault.status(unchanged=True).files if f.path == "Jobs/1042/bracket.sldprt"]
    assert bracket.snapshot.id == log["versions"][0]["id"]


@pytest.mark.parametrize("damage", ["missing", "garbage", "other path", "another format", "a time noted"])
def test_a_cache_that_does_not_hold_up_is_rebuilt_from_the_records(lib, monkeypatch, damage):
    vault = pdm.init(lib)
    vault.checkin([lib], "first")
    cache = newest_file(lib)
    obj = json.loads(cache.read_text())
    if damage == "missing":
        cache.unlink()
    elif damage == "garbage":
        cache.write_bytes(b"{not json")
    elif damage == "other path":
        key = next(iter(obj["files"]))
        obj["files"][key][1]["path"] = "Jobs/elsewhere.sldprt"
        cache.write_text(json.dumps(obj))
    elif damage == "a time noted":
        key = next(iter(obj["files"]))
        obj["seen"] = {key: [obj["files"][key][0], "not a time"]}
        cache.write_text(json.dumps(obj))
    else:
        obj["v"] = 99
        cache.write_text(json.dumps(obj))
    reads = count_record_reads(monkeypatch)
    assert vault.status().counts == {"new": 0, "changed": 0, "gone": 0, "unchanged": 3}
    assert len(reads) == 3
    reads.clear()
    assert vault.status().counts["unchanged"] == 3 and reads == []


def test_versions_another_program_stored_are_found(lib, monkeypatch):
    """A second program checks in while this one's cache is not told: the marks it wrote
    bring this one's status up to date, and only the folders they name are read."""
    vault = pdm.init(lib)
    vault.checkin([lib], "first")
    other = pdm.open(lib)
    write(lib / "Jobs" / "1042" / "bracket.sldprt", "bracket two")
    bump(lib / "Jobs" / "1042" / "bracket.sldprt")
    with monkeypatch.context() as m:
        m.setattr(pdm.VaultStore, "_records_added", lambda self, snaps, marks: None)  # its cache write lost
        other.checkin([lib / "Jobs" / "1042"], "from the other program")
    reads = count_record_reads(monkeypatch)
    assert vault.status().counts == {"new": 0, "changed": 0, "gone": 0, "unchanged": 3}
    assert len(reads) == 1
    reads.clear()
    assert vault.status().counts["unchanged"] == 3 and reads == []
    # an older SolidSeas writes no marks: a file it stores for the first time is still found
    write(lib / "Jobs" / "1043" / "frame.sldasm", "frame")
    with monkeypatch.context() as m:
        m.setattr(pdm.VaultStore, "_records_added", lambda self, snaps, marks: None)
        m.setattr(pdm.VaultStore, "_mark_begin", lambda self, keys: None)
        other.checkin([lib / "Jobs" / "1043"], "no marks")
    assert vault.status().counts == {"new": 0, "changed": 0, "gone": 0, "unchanged": 4}


def test_a_mark_left_pending_is_read_until_it_is_a_day_old(lib, monkeypatch):
    vault = pdm.init(lib)
    vault.checkin([lib], "first")
    write(lib / "Jobs" / "1042" / "bracket.sldprt", "bracket two")
    bump(lib / "Jobs" / "1042" / "bracket.sldprt")
    with monkeypatch.context() as m:  # a crash after the records, before the mark is finished
        m.setattr(pdm.VaultStore, "_mark_end", lambda self, mark: None)
        m.setattr(pdm.VaultStore, "_records_added", lambda self, snaps, marks: None)
        vault.checkin([lib / "Jobs" / "1042" / "bracket.sldprt"], "second")
    marks = lib / ".solidseas" / "vault" / "store" / "marks"
    (pending,) = [p for p in marks.iterdir() if p.suffix == ".pending"]
    reads = count_record_reads(monkeypatch)
    for _ in range(2):
        assert vault.status().counts["unchanged"] == 3
        assert len(reads) == 1  # read each time: the program writing it may still be running
        reads.clear()
    pending.rename(marks / ("20000101T000000000000Z-" + pending.name.split("-", 1)[1]))
    assert vault.status().counts["unchanged"] == 3 and len(reads) == 1
    reads.clear()
    assert vault.status().counts["unchanged"] == 3 and reads == []


# --------------------------------------------------------------------------- when projects were worked on
def test_project_activity_tells_when_each_project_was_worked_on(lib, capsys):
    vault = pdm.init(lib)
    write(lib / "Customers" / "Acme Co" / "base.sldprt", "base")
    old = lib / "Jobs" / "1043" / "bracket.sldprt"
    os.utime(old, (1_700_000_000, 1_700_000_000))
    vault.checkin([lib], "everything")
    bump(lib / "Jobs" / "1042" / "plate.step", 30)
    acts = {a.project.path: a for a in vault.project_activity()}
    assert set(acts) == {"Jobs/1042", "Jobs/1043", "Customers/Acme Co"}
    a = acts["Jobs/1042"]
    assert (a.files, a.pending) == (2, 1)  # notes.txt is not CAD; plate.step was touched
    assert a.checked_in is not None and a.last_activity == a.modified
    assert acts["Jobs/1043"].last_activity.timestamp() == 1_700_000_000  # a check-in is not work
    assert acts["Jobs/1043"].pending == 0
    assert acts["Jobs/1043"].data()["last_activity_utc"] == "2023-11-14T22:13:20Z"
    assert vault.project_activity(lambda: True) == []

    found = pdm.search_projects(vault.project_activity(), "")
    assert found[-1].project.path == "Jobs/1043"

    code, env = run(capsys, "pdm", "projects", str(lib), "--search", "acme")
    data = check(env, "pdm_result")
    assert code == 0 and data["action"] == "projects" and data["status"] is None
    got = data["projects"]
    assert got["search"] == "acme" and got["total"] == 3
    assert [(p["path"], p["files"], p["pending"]) for p in got["projects"]] == [("Customers/Acme Co", 1, 0)]
    assert got["projects"][0]["score"] > 0
    code, env = run(capsys, "pdm", "projects", str(lib), "--limit", "1")
    got = check(env, "pdm_result")["projects"]
    assert [p["path"] for p in got["projects"]] == ["Jobs/1042"] and got["projects"][0]["score"] is None


# --------------------------------------------------------------------------- the check-in index
def count_checkin_reads(monkeypatch) -> list[str]:
    """The names of the check-in record files read from now on."""
    from solidseas.pdm import vault as vault_mod

    reads: list[str] = []
    real = vault_mod.open_readonly

    def counting(path, *args, **kwargs):
        if f"{os.sep}checkins{os.sep}" in os.fspath(path):
            reads.append(os.path.basename(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(vault_mod, "open_readonly", counting)
    return reads


def checkin_index(lib):
    return lib / ".solidseas" / "vault" / "checkin-index.json"


def test_log_and_the_gone_check_read_the_check_in_index(lib, monkeypatch):
    vault = pdm.init(lib)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    vault.checkin([lib], "first")
    for k in range(3):
        write(part, f"bracket {k + 2}")
        bump(part, k + 1)
        vault.checkin([part], f"change {k + 1}")
    (lib / "Jobs" / "1042" / "plate.step").unlink()
    reads = count_checkin_reads(monkeypatch)
    notes = ["change 3", "change 2", "change 1", "first"]
    assert [v["note"] for v in vault.log(part)["versions"]] == notes
    assert len(reads) == 4 and checkin_index(lib).is_file()  # the first reading makes the index
    reads.clear()
    assert vault.status().counts["gone"] == 1 and reads == []
    assert [v["note"] for v in vault.log(part)["versions"]] == notes and reads == []
    vault.checkin([lib / "Jobs" / "1042"], "plate dropped")  # records plate.step as removed
    reads.clear()
    assert vault.status().counts["gone"] == 0
    assert len(reads) == 1  # the new record alone
    reads.clear()
    assert vault.status().counts["gone"] == 0 and reads == []
    assert [c.note for c in vault.checkins()][-1] == "plate dropped" and reads == []


@pytest.mark.parametrize(
    "damage", ["missing", "garbage", "another format", "an entry altered", "a record gone"]
)
def test_a_check_in_index_that_does_not_hold_up_is_made_again(lib, monkeypatch, damage):
    vault = pdm.init(lib)
    vault.checkin([lib], "first")
    write(lib / "Jobs" / "1042" / "bracket.sldprt", "bracket two")
    vault.checkin([lib], "second")
    assert [c.note for c in vault.checkins()] == ["first", "second"]
    index = checkin_index(lib)
    obj = json.loads(index.read_text())
    assert obj["v"] == 1 and len(obj["records"]) == 2
    first, second = records(lib)
    expected, reread = ["first", "second"], 2
    if damage == "missing":
        index.unlink()
    elif damage == "garbage":
        index.write_bytes(b"{not json")
    elif damage == "another format":
        index.write_text(json.dumps(dict(obj, v=99)))
    elif damage == "an entry altered":
        key = f"{first.parent.name}/{first.name}"
        obj["records"][key][1]["note"] = 7  # does not hold up: the record's own file decides
        index.write_text(json.dumps(obj))
        reread = 1
    else:
        second.unlink()
        expected, reread = ["first"], 0
    reads = count_checkin_reads(monkeypatch)
    assert [c.note for c in vault.checkins()] == expected
    assert len(reads) == reread
    reads.clear()
    assert [c.note for c in vault.checkins()] == expected
    assert reads == []


# Windows looks at each new file the first time it is opened: on a Windows VM most of this
# test's 85 s went on opening the 10,000 records it had just written, which a vault's
# records, written an hour apart, never meet. Run beside other tests it needs longer than
# the suite's five minutes a test.
@pytest.mark.timeout(900)
def test_log_and_status_stay_quick_with_10000_check_ins(lib, monkeypatch):
    """Hourly scans write up to 8,760 check-in records a year. Once the index holds them,
    a status (which looks for gone files' removals) and a log read none of them."""
    import datetime

    from solidseas.pdm.checkins import Checkin, CheckinFile

    vault = pdm.init(lib)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    vault.checkin([lib], "first")
    folder = lib / ".solidseas" / "vault" / "checkins" / "2025"
    folder.mkdir()
    start = datetime.datetime(2025, 1, 1, tzinfo=datetime.UTC)
    for i in range(10_000):
        sha = hashlib.sha256(str(i).encode()).hexdigest()
        files = (CheckinFile(f"Jobs/{i % 50:04d}/p{i % 7}.sldprt", sha, 10, f"{i:012x}", True),)
        if i % 1000 == 0:
            files += (CheckinFile(f"Jobs/{i % 50:04d}/old{i}.sldprt", None, None, None, False, True),)
        when = start + datetime.timedelta(minutes=50 * i)
        c = Checkin(f"{i:012x}", when, None, "", None, None, True, "0", files)
        (folder / c.name()).write_text(json.dumps(c.to_json()))
    (lib / "Jobs" / "1042" / "plate.step").unlink()
    reads = count_checkin_reads(monkeypatch)
    t0 = time.perf_counter()
    assert vault.status().counts["gone"] == 1
    first = time.perf_counter() - t0
    assert len(reads) == 10_001  # the first reading makes the index
    reads.clear()
    t0 = time.perf_counter()
    st = vault.status()
    log = vault.log(part)
    again = time.perf_counter() - t0
    assert reads == [] and st.counts["gone"] == 1 and st.damaged_checkins == []
    assert [v["note"] for v in log["versions"]] == ["first"]
    assert again < 10  # about 0.1 s on the development VM, against 1.6 s for each before the index
    assert first < within(60)  # a guard against a hang


# --------------------------------------------------------------------------- damaged check-in records
def test_damaged_check_in_records_are_reported(capsys, lib):
    vault = pdm.init(lib)
    vault.checkin([lib], "good one")
    (good,) = records(lib)
    year = good.parent
    (year / "20260101T000000000000Z-aaaaaaaaaaaa.json").write_bytes(b"not json")
    (year / "readme.txt").write_bytes(b"not a record: not reported")
    elsewhere = year.parent / "1999"
    elsewhere.mkdir()
    (elsewhere / good.name).write_bytes(good.read_bytes())  # in another year's folder
    expected = [
        {"path": f".solidseas/vault/checkins/1999/{good.name}", "reason": "invalid_record"},
        {
            "path": f".solidseas/vault/checkins/{year.name}/20260101T000000000000Z-aaaaaaaaaaaa.json",
            "reason": "invalid_record",
        },
    ]
    st = vault.status()
    assert st.damaged_checkins == expected and st.data()["damaged_checkins"] == expected
    assert st.counts["unchanged"] == 3  # the rest is read as before
    assert [c.note for c in vault.checkins()] == ["good one"]
    assert vault.damaged_checkins() == expected
    code, env = run(capsys, "pdm", "status", str(lib))
    assert code == 0 and check(env, "pdm_result")["status"]["damaged_checkins"] == expected
    assert cli.main(["pdm", "status", str(lib)]) == 0
    out = capsys.readouterr().out
    assert f"damaged   .solidseas/vault/checkins/1999/{good.name}: not a valid check-in record" in out
    assert "2 check-in records are damaged and were left out" in out
    code, env = run(capsys, "pdm", "check", str(lib / "Jobs" / "1042"))
    assert code == 0 and check(env, "pdm_result")["check"]["damaged_checkins"] == expected
    assert cli.main(["pdm", "check", str(lib / "Jobs" / "1042")]) == 0
    assert "2 check-in records are damaged and were left out" in capsys.readouterr().out
    (elsewhere / good.name).unlink()
    (year / "20260101T000000000000Z-aaaaaaaaaaaa.json").unlink()
    assert vault.status().damaged_checkins == []
    assert cli.main(["pdm", "status", str(lib)]) == 0
    assert "damaged" not in capsys.readouterr().out


def test_restore_leaves_a_file_saved_while_it_was_stored(lib, monkeypatch):
    vault = pdm.init(lib)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    vault.checkin([part], "first")
    write(part, "edited, never checked in")
    real = vault.store.add

    def add_then_save(path, *args, **kwargs):  # a save that lands just after the file was read
        result = real(path, *args, **kwargs)
        if os.fspath(path) == str(part) and part.read_bytes() == b"edited, never checked in":
            write(part, "saved meanwhile, longer")
        return result

    monkeypatch.setattr(vault.store, "add", add_then_save)
    with pytest.raises(BusyError):
        vault.restore(part, "v1")
    assert part.read_text() == "saved meanwhile, longer"
    assert not [p for p in part.parent.iterdir() if p.name.startswith(".")]  # no temporary file left
