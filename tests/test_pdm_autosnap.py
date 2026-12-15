"""A library's automatic snapshots and their retention (``docs/PDM.md`` 3.1): off by
default, one snapshot of a changed file at a catalog scan or a noticed save and none of
an unchanged one, a retention rule that never removes what it must keep, ``pdm prune``
as a dry run and applied, and the store's lock against a concurrent check-in and a
second program. All on temporary folders and synthetic files."""

import datetime
import json
import shutil
import threading
import time

import pytest

from jsonschema_subset import validate
from solidseas import catalog, cli, model, pdm
from solidseas.errors import BusyError
from solidseas.pdm import autosnap
from solidseas.pdm.settings import AutoSnapshots
from test_pdm_vault import XB_A, XB_B, bump, python_child, wait_for, write

DAY = datetime.timedelta(days=1)
PART = "Jobs/1042/bracket.sldprt"


@pytest.fixture
def lib(tmp_path):
    root = tmp_path / "CAD"
    write(root / "Jobs" / "1042" / "bracket.sldprt", "bracket one")
    write(root / "Jobs" / "1042" / "plate.step", "plate one")
    write(root / "Jobs" / "1043" / "bracket.sldprt", "bracket one")  # the same content in another project
    (root / "Library").mkdir()
    return root


def opted_in(lib, **rule) -> pdm.Vault:
    vault = pdm.init(lib)
    vault.checkin([lib / "Jobs"], "first")
    vault.set_auto_snapshots(AutoSnapshots(**{"on": True, **rule}))
    return pdm.open(lib)


def edit(path, text: str, seconds: float = 2.0) -> None:
    write(path, text)
    bump(path, seconds)


def auto_files(lib) -> dict[str, tuple[int, int]]:
    """Every file of the automatic snapshots' store: ``{path: (size, mtime_ns)}``."""
    root = lib / ".solidseas" / "vault" / "auto"
    if not root.exists():
        return {}
    return {
        p.relative_to(root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
        for p in root.rglob("*")
        if p.is_file() and "locks" not in p.parts
    }


def auto_bytes(lib) -> int:
    return sum(size for size, _mtime in auto_files(lib).values())


def vault_store_files(lib) -> dict[str, bytes]:
    root = lib / ".solidseas" / "vault" / "store"
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def automatic_rows(vault, path) -> list[dict]:
    return [v for v in vault.log(path)["versions"] if v["automatic"]]


def take_many(vault, lib, count: int, *, prefix: str = "draft", size: int = 0) -> None:
    """``count`` automatic snapshots of the bracket, each of new content."""
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    for i in range(count):
        text = f"{prefix} {i}"
        edit(part, text + "x" * max(0, size - len(text)), seconds=2.0 * (i + 1))
        assert len(vault.auto_snapshot(part, trigger="save").taken) == 1


# --------------------------------------------------------------------------- the setting
def test_off_by_default(lib, tmp_path):
    vault = pdm.init(lib)
    assert vault.settings.auto_snapshots == AutoSnapshots()
    assert not vault.settings.auto_snapshots.on
    raw = json.loads((lib / ".solidseas" / "vault" / "vault.json").read_text())
    assert raw["auto_snapshots"] == {"on": False, "when": "both", "keep": 10, "keep_days": 14, "max_mb": 5120}
    edit(lib / "Jobs" / "1042" / "bracket.sldprt", "bracket two")
    result = vault.auto_snapshot(trigger="scan")
    assert not result.enabled and result.taken == []
    assert pdm.snapshot_saved(lib / "Jobs" / "1042" / "bracket.sldprt").taken == []
    with catalog.open(str(lib), db=tmp_path / "c.db") as cat:
        data = cat.scan(workers=1, previews=False)
    assert data["auto_snapshots"] == []
    assert not (lib / ".solidseas" / "vault" / "auto").exists()


def test_the_setting_keeps_every_other_field_of_vault_json(lib):
    vault = pdm.init(lib)
    path = lib / ".solidseas" / "vault" / "vault.json"
    raw = json.loads(path.read_text())
    raw["who"] = "D"
    raw["a_later_field"] = {"kept": True}
    path.write_text(json.dumps(raw))
    vault = pdm.open(lib)
    vault.set_auto_snapshots(AutoSnapshots(on=True, when="save", keep=3, keep_days=2, max_mb=100))
    after = json.loads(path.read_text())
    assert after["who"] == "D" and after["a_later_field"] == {"kept": True}
    assert after["auto_snapshots"] == {"on": True, "when": "save", "keep": 3, "keep_days": 2, "max_mb": 100}
    assert pdm.open(lib).settings.auto_snapshots.at_save
    assert not pdm.open(lib).settings.auto_snapshots.at_scan
    assert [p.name for p in path.parent.iterdir() if p.name.startswith(".tmp-")] == []


@pytest.mark.parametrize(
    "bad",
    [
        {"on": "yes"},
        {"when": "hourly"},
        {"keep": -1},
        {"keep_days": 1.5},
        {"max_mb": True},
        {"keep": 1_000_001},
    ],
)
def test_a_bad_setting_is_refused(lib, bad):
    pdm.init(lib)
    path = lib / ".solidseas" / "vault" / "vault.json"
    raw = json.loads(path.read_text())
    raw["auto_snapshots"] = {**raw["auto_snapshots"], **bad}
    path.write_text(json.dumps(raw))
    with pytest.raises(Exception) as err:
        pdm.open(lib)
    assert model.error_code(err.value) == "invalid_argument"


# --------------------------------------------------------------------------- taking them
def test_a_catalog_scan_takes_one_snapshot_of_each_changed_file_and_none_when_unchanged(lib, tmp_path):
    vault = opted_in(lib, when="scan")
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    edit(part, "bracket two")
    write(lib / "Jobs" / "1043" / "new.step", "never checked in")
    with catalog.open(str(lib), db=tmp_path / "c.db") as cat:
        data = cat.scan(workers=1, previews=False)
        env = model.envelope("catalog_scan", data)
        assert validate(env, model.envelope_schema("catalog_scan"), strict=True) == []
        [entry] = data["auto_snapshots"]
        assert entry["library"] == str(lib) and entry["error"] is None
        assert (entry["taken"], entry["unchanged"], entry["removed"]) == (2, 2, 0)
        assert [v["automatic"] for v in automatic_rows(vault, part)] == ["scan"]
        new_rows = vault.log(lib / "Jobs" / "1043" / "new.step")["versions"]
        assert [v["automatic"] for v in new_rows if v["source"] == "vault"] == ["scan"]
        again = cat.scan(workers=1, previews=False)["auto_snapshots"]
        assert [(e["taken"], e["unchanged"]) for e in again] == [(0, 4)]
    assert len(automatic_rows(vault, part)) == 1
    # a noticed save takes none when the library takes them at a scan only
    edit(part, "bracket three", seconds=4)
    assert pdm.snapshot_saved(part).taken == []
    assert len(automatic_rows(vault, part)) == 1


def test_a_noticed_save_takes_one_snapshot_and_none_when_unchanged(lib):
    vault = opted_in(lib, when="save")
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    assert pdm.snapshot_saved(part).taken == []  # unchanged since its check-in
    edit(part, "bracket two")
    result = pdm.snapshot_saved(part)
    assert [t["path"] for t in result.taken] == [PART] and result.data()["trigger"] == "save"
    assert pdm.snapshot_saved(part).taken == []  # unchanged since that snapshot
    bump(part, 6)  # saved again with the same content
    assert pdm.snapshot_saved(part).taken == []
    rows = vault.log(part)["versions"]
    assert [(v["source"], v["automatic"]) for v in rows] == [("vault", "save"), ("vault", None)]
    assert rows[0]["number"] == 2 and rows[0]["stored_by"] is None and rows[0]["checkins"] == []
    # a catalog scan takes none when the library takes them at a save only
    assert pdm.after_catalog_scan([str(lib)]) == []
    # outside a library, nothing
    assert pdm.snapshot_saved(lib.parent / "elsewhere.sldprt") is None


def test_automatic_snapshots_leave_status_and_checkins_as_they_were(lib):
    part = lib / "Jobs" / "1042" / "model.x_b"
    shutil.copyfile(XB_A, part)
    vault = opted_in(lib)
    before = vault_store_files(lib)
    shutil.copyfile(XB_B, part)
    bump(part)
    assert len(vault.auto_snapshot(trigger="scan").taken) == 1
    assert vault_store_files(lib) == before  # nothing written to the vault's store
    assert vault.status(part).files[0].state == "changed"
    data = vault.checkin([part], "second").data()
    assert data["stored"] == 1
    rows = vault.log(part)["versions"]
    assert [(v["number"], v["automatic"], v["note"]) for v in rows] == [
        (3, None, "second"),
        (2, "scan", None),
        (1, None, "first"),
    ]
    # its content is read from the vault now, and the next round takes nothing
    assert vault.auto_snapshot(trigger="scan").taken == []
    shown = vault.show(part, "v2")
    assert shown["automatic"] == "scan" and shown["version"]["number"] == 2
    assert vault.diff(part, "v1", "v2", measure=False)["to"]["number"] == 2


def test_content_the_vault_holds_is_not_copied_again(lib):
    vault = opted_in(lib)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    edit(part, "bracket two")
    vault.checkin([part], "second")
    edit(part, "bracket one", seconds=4)  # back to the first version's content
    [taken] = vault.auto_snapshot(trigger="save").taken
    assert [p for p in auto_files(lib) if p.startswith("objects/")] == []
    restored = lib / "Jobs" / "1042" / "copy.sldprt"
    vault.restore(part, taken["version"], as_name=restored.name)
    assert restored.read_text() == "bracket one"


def test_the_size_cap_leaves_out_only_a_file_larger_than_the_cap(lib):
    vault = opted_in(lib, max_mb=1)
    a = lib / "Jobs" / "1042" / "bracket.sldprt"
    b = lib / "Jobs" / "1042" / "plate.step"
    edit(a, "a" * 700_000)
    edit(b, "b" * ((1 << 20) + 1))
    result = vault.auto_snapshot(trigger="scan")
    assert [t["path"] for t in result.taken] == ["Jobs/1042/bracket.sldprt"]
    assert result.skipped == [{"path": "Jobs/1042/plate.step", "reason": "size_cap"}]


def test_the_index_says_what_its_automatic_snapshots_left_out(capsys, lib, tmp_path):
    opted_in(lib, when="scan", max_mb=1)
    edit(lib / "Jobs" / "1042" / "bracket.sldprt", "bracket two")
    edit(lib / "Jobs" / "1042" / "plate.step", "b" * ((1 << 20) + 1))
    # the synthetic parts are not SOLIDWORKS documents, so the index ends partial
    cli.main(["index", str(lib), "--db", str(tmp_path / "c.db"), "--no-previews", "--workers", "1"])
    assert f"automatic snapshots of {lib}: 1 taken, 1 left out" in capsys.readouterr().out


def test_two_files_that_fit_the_cap_only_together_are_both_taken(lib):
    vault = opted_in(lib, max_mb=1)
    edit(lib / "Jobs" / "1042" / "bracket.sldprt", "a" * 700_000)
    edit(lib / "Jobs" / "1042" / "plate.step", "b" * 700_000)
    result = vault.auto_snapshot(trigger="scan")
    assert [t["path"] for t in result.taken] == ["Jobs/1042/bracket.sldprt", "Jobs/1042/plate.step"]
    assert result.skipped == []
    # each is its file's newest version, which the prune never removes
    assert result.pruned.removed == [] and result.pruned.over_cap


def test_saves_near_the_cap_keep_being_taken_and_the_oldest_go(lib):
    vault = opted_in(lib, max_mb=1)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    ids = []
    for i in range(6):
        text = f"save {i} "
        edit(part, text + "x" * (300_000 - len(text)), seconds=2.0 * (i + 1))
        result = vault.auto_snapshot(part, trigger="save")
        assert result.skipped == [], i
        [taken] = result.taken
        ids.append(taken["version"])
        assert not result.pruned.over_cap and result.pruned.left_bytes <= 1 << 20
        if i >= 3:  # a fourth copy no longer fits: the oldest goes for it
            assert [(r.snapshot.id, r.reason) for r in result.pruned.removed] == [(ids[i - 3], "size_cap")]
    rows = automatic_rows(vault, part)
    assert [v["id"] for v in rows] == ids[:2:-1]  # the three newest, newest first
    assert auto_bytes(lib) <= 1 << 20
    vault.restore(part, ids[-1], as_name="newest.sldprt")
    assert (part.parent / "newest.sldprt").read_text().startswith("save 5 ")


# --------------------------------------------------------------------------- retention
def test_retention_keeps_the_newest_and_the_young(lib):
    vault = opted_in(lib, keep=2, keep_days=0)
    take_many(vault, lib, 5)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    rows = automatic_rows(vault, part)
    assert len(rows) == 2  # the rule ran after each round
    dry = vault.prune(rule=AutoSnapshots(on=True, keep=1, keep_days=7))
    assert dry.removed == []  # every one is younger than a week
    later = datetime.datetime.now(datetime.UTC) + 30 * DAY
    dry = vault.prune(rule=AutoSnapshots(on=True, keep=1, keep_days=7), now=later)
    assert [r.snapshot.id for r in dry.removed] == [rows[1]["id"]]


def test_retention_never_removes_what_it_must_keep(lib):
    vault = opted_in(lib, keep=100, keep_days=100)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    other = lib / "Jobs" / "1043" / "bracket.sldprt"
    take_many(vault, lib, 3)  # three automatic snapshots of the bracket
    edit(other, "draft 1", seconds=3)  # the same content as the bracket's second one, in another file
    vault.auto_snapshot(other, trigger="save")
    vault.checkin([part], "checked in", revision="B")  # a check-in and a labelled version
    edit(part, "draft 9", seconds=20)
    newest = vault.auto_snapshot(part, trigger="save").taken[0]["version"]  # newer than every version
    vault_before = vault_store_files(lib)
    later = datetime.datetime.now(datetime.UTC) + 365 * DAY
    result = vault.prune(apply=True, rule=AutoSnapshots(on=True, keep=0, keep_days=0, max_mb=0), now=later)
    removed = {(r.snapshot.path, r.snapshot.id) for r in result.removed}
    # the vault's versions are untouched: check-ins, labels, the scan's and the restore's
    assert vault_store_files(lib) == vault_before
    rows = vault.log(part)["versions"]
    assert [v["note"] for v in rows if not v["automatic"]] == ["checked in", "first"]
    assert rows[0]["labels"] == [] and any(v["labels"] for v in rows)
    # the newest version of each file stays, automatic or not
    assert (PART, newest) not in removed and [v["id"] for v in automatic_rows(vault, part)] == [newest]
    [kept] = automatic_rows(vault, other)
    # the copy the other file's newest snapshot names is still there, as is every version's
    restored = vault.restore(other, kept["id"], as_name="kept.sldprt")
    assert restored["written"] and (other.parent / "kept.sldprt").read_text() == "draft 1"
    for path in (part, other):
        assert all(v["available"] for v in vault.log(path)["versions"] if v["source"] == "vault")


def test_a_copy_kept_records_name_stays_and_an_unreadable_record_keeps_every_copy(lib):
    vault = opted_in(lib, keep=100, keep_days=100)
    take_many(vault, lib, 3)
    later = datetime.datetime.now(datetime.UTC) + 365 * DAY
    rule = AutoSnapshots(on=True, keep=0, keep_days=0)
    folder = next((lib / ".solidseas" / "vault" / "auto" / "files").iterdir())
    (folder / "20000101T000000000000Z-ffffffffffff.json").write_bytes(b"{broken")
    dry = vault.prune(rule=rule, now=later)
    assert len(dry.removed) == 2 and dry.copies == [] and dry.warnings
    applied = vault.prune(apply=True, rule=rule, now=later)
    assert len(applied.removed) == 2 and applied.copies == []
    assert len([p for p in auto_files(lib) if p.startswith("objects/")]) == 3
    (folder / "20000101T000000000000Z-ffffffffffff.json").unlink()
    applied = vault.prune(apply=True, rule=rule, now=later)
    assert applied.removed == [] and len(applied.copies) == 2
    assert all(c.reason == "unused" for c in applied.copies)


def test_the_size_cap_removes_the_oldest_first(lib):
    vault = opted_in(lib, keep=100, keep_days=100, max_mb=0)
    take_many(vault, lib, 4, size=400_000)
    rows = automatic_rows(vault, lib / "Jobs" / "1042" / "bracket.sldprt")
    result = vault.prune(rule=AutoSnapshots(on=True, keep=100, keep_days=100, max_mb=1))
    assert [r.reason for r in result.removed] == ["size_cap", "size_cap"]
    assert [r.snapshot.id for r in result.removed] == [rows[-1]["id"], rows[-2]["id"]]
    assert result.left_bytes <= 1 << 20 and not result.over_cap


# --------------------------------------------------------------------------- pdm prune
def test_a_dry_run_changes_nothing(lib):
    vault = opted_in(lib, keep=100, keep_days=100)
    take_many(vault, lib, 4)
    before = auto_files(lib)
    later = datetime.datetime.now(datetime.UTC) + 365 * DAY
    dry = vault.prune(rule=AutoSnapshots(on=True, keep=1, keep_days=0), now=later)
    assert len(dry.removed) == 3 and not dry.applied
    assert auto_files(lib) == before


def test_apply_frees_exactly_what_the_dry_run_listed(lib):
    vault = opted_in(lib, keep=100, keep_days=100)
    take_many(vault, lib, 5, size=5000)
    later = datetime.datetime.now(datetime.UTC) + 365 * DAY
    rule = AutoSnapshots(on=True, keep=2, keep_days=0)
    dry = vault.prune(rule=rule, now=later)
    before = auto_bytes(lib)
    applied = vault.prune(apply=True, rule=rule, plan=dry, now=later)
    assert [r.data() for r in applied.removed] == [r.data() for r in dry.removed]
    assert [c.data() for c in applied.copies] == [c.data() for c in dry.copies]
    assert applied.freed_bytes == dry.freed_bytes == before - auto_bytes(lib) > 0
    assert len(automatic_rows(vault, lib / "Jobs" / "1042" / "bracket.sldprt")) == 2
    assert vault.prune(rule=rule, now=later).removed == []


def test_apply_removes_only_what_an_earlier_dry_run_listed(lib):
    vault = opted_in(lib, keep=100, keep_days=100)
    take_many(vault, lib, 2)
    later = datetime.datetime.now(datetime.UTC) + 365 * DAY
    rule = AutoSnapshots(on=True, keep=0, keep_days=0)
    dry = vault.prune(rule=rule, now=later)
    take_many(vault, lib, 2, prefix="more")  # more come in after the list was shown
    applied = vault.prune(apply=True, rule=rule, plan=dry, now=later)
    assert {r.snapshot.id for r in applied.removed} == {r.snapshot.id for r in dry.removed}
    assert len(dry.removed) == 1  # of the first two, the older one (the newest is kept)
    assert len(automatic_rows(vault, lib / "Jobs" / "1042" / "bracket.sldprt")) == 3


def run(capsys, *argv) -> tuple[int, dict]:
    code = cli.main([*argv, "--json"])
    out, err = capsys.readouterr()
    assert err == "", err
    env = json.loads(out)
    assert validate(env, model.envelope_schema(env["kind"]), strict=True) == []
    return code, env["data"] if env["ok"] else env["error"]


def test_the_commands_as_json(capsys, lib):
    pdm.init(lib)
    code, data = run(capsys, "pdm", "auto-snapshots", str(lib))
    assert code == 0 and data["action"] == "auto_snapshots"
    assert data["auto_snapshots"] == {
        "settings": AutoSnapshots().to_json(),
        "changed": False,
        "snapshots": 0,
        "files": 0,
        "used_bytes": 0,
    }
    code, data = run(capsys, "pdm", "auto-snapshots", str(lib), "--on", "--when", "save", "--keep", "1")
    assert code == 0 and data["auto_snapshots"]["changed"]
    assert data["auto_snapshots"]["settings"] == {
        "on": True,
        "when": "save",
        "keep": 1,
        "keep_days": 14,
        "max_mb": 5120,
    }
    part = lib / "Jobs" / "1042" / "model.x_b"
    shutil.copyfile(XB_A, part)
    pdm.open(lib).checkin([lib / "Jobs"], "first")
    shutil.copyfile(XB_B, part)
    bump(part)
    pdm.snapshot_saved(part)
    code, data = run(capsys, "pdm", "log", str(part))
    assert [v["automatic"] for v in data["log"]["versions"]] == ["save", None]
    code, data = run(capsys, "pdm", "show", str(part), "v2")
    assert data["show"]["automatic"] == "save"
    code, data = run(capsys, "pdm", "prune", str(lib))
    assert code == 0 and data["action"] == "prune" and data["prune"]["applied"] is False
    assert data["prune"]["snapshots"] == 1 and data["prune"]["removed"] == []
    code, data = run(capsys, "pdm", "prune", str(lib), "--apply")
    assert code == 0 and data["prune"]["applied"] is True
    code, data = run(capsys, "pdm", "auto-snapshots", str(lib), "--off")
    assert data["auto_snapshots"]["settings"]["on"] is False and data["auto_snapshots"]["snapshots"] == 1
    code, data = run(capsys, "pdm", "auto-snapshots", str(lib), "--keep", "1001")
    assert code == 2 and data["code"] == "invalid_argument"


def test_the_commands_in_plain_words(capsys, lib):
    pdm.init(lib)
    assert cli.main(["pdm", "auto-snapshots", str(lib)]) == 0
    assert "automatic snapshots: off" in capsys.readouterr().out
    assert cli.main(["pdm", "auto-snapshots", str(lib), "--on", "--keep", "0", "--keep-days", "0"]) == 0
    out = capsys.readouterr().out
    assert "on, at each catalog scan and when a save is noticed" in out and "keep the 0 newest" in out
    vault = pdm.open(lib)
    vault.checkin([lib / "Jobs"], "first")
    take_many(vault, lib, 1)
    assert cli.main(["pdm", "log", str(lib / "Jobs" / "1042" / "bracket.sldprt")]) == 0
    assert "automatic snapshot, taken when a save was noticed" in capsys.readouterr().out
    assert cli.main(["pdm", "prune", str(lib)]) == 0
    assert "nothing to remove (1 automatic snapshots kept)" in capsys.readouterr().out
    assert cli.main(["pdm", "auto-snapshots", str(lib), "--keep", "-1"]) == 2
    assert "expected a whole number" in capsys.readouterr().err


# --------------------------------------------------------------------------- locks
# A program that takes the automatic snapshots' lock and holds it until it is killed.
HOLDER = """
import sys, time
from solidseas import pdm

lib, ready = sys.argv[1:3]
with pdm.open(lib).auto.lock():
    open(ready, "w").close()
    time.sleep(600)
"""


def test_prune_and_taking_wait_for_another_program_but_a_checkin_does_not(lib, tmp_path, monkeypatch):
    from solidseas.pdm import vault as vault_mod

    vault = opted_in(lib, keep=0, keep_days=0)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    take_many(vault, lib, 1)
    ready = tmp_path / "ready"
    holder = python_child(HOLDER, lib, ready)
    try:
        wait_for([ready])
        monkeypatch.setattr(vault_mod, "LOCK_WAIT_SECONDS", 0.5)
        with pytest.raises(BusyError) as err:
            vault.prune(apply=True)
        assert err.value.detail["rule"] == "store_locked"
        edit(part, "while it is held", seconds=10)
        result = vault.auto_snapshot(part, trigger="save")
        assert result.taken == [] and [f["code"] for f in result.failed] == ["busy"]
        assert vault.checkin([part], "a check-in goes on").data()["stored"] == 1
        assert vault.prune().applied is False  # a dry run takes no lock
    finally:
        holder.kill()
        holder.communicate(timeout=60)
    assert vault.prune(apply=True).applied


def test_a_checkin_completes_while_a_prune_holds_the_lock(lib, monkeypatch):
    from solidseas.pdm import vault as vault_mod

    vault = opted_in(lib, keep=100, keep_days=100)
    take_many(vault, lib, 3)
    part = lib / "Jobs" / "1042" / "bracket.sldprt"
    later = datetime.datetime.now(datetime.UTC) + 365 * DAY
    rule = AutoSnapshots(on=True, keep=0, keep_days=0)
    inside, go_on = threading.Event(), threading.Event()
    real = autosnap._remove_file

    def paused(path):
        inside.set()
        assert go_on.wait(60)
        return real(path)

    monkeypatch.setattr(autosnap, "_remove_file", paused)
    out = {}

    def prune():
        out["r"] = vault.prune(apply=True, rule=rule, now=later)

    pruner = threading.Thread(target=prune)
    pruner.start()
    try:
        assert inside.wait(60)
        edit(part, "checked in during the prune", seconds=30)
        t0 = time.perf_counter()
        data = vault.checkin([part], "during the prune").data()
        assert data["stored"] == 1 and time.perf_counter() - t0 < 5
        monkeypatch.setattr(vault_mod, "LOCK_WAIT_SECONDS", 0.3)
        edit(part, "taken during the prune", seconds=40)
        result = pdm.open(lib).auto_snapshot(part, trigger="save")
        assert result.taken == [] and [f["code"] for f in result.failed] == ["busy"]
    finally:
        go_on.set()
        pruner.join(60)
    assert len(out["r"].removed) == 2
    rows = vault.log(part)["versions"]
    assert rows[0]["note"] == "during the prune" or rows[0]["source"] == "working"
    assert all(v["available"] for v in rows if v["source"] == "vault")
    assert [v["note"] for v in rows if v["source"] == "vault" and not v["automatic"]] == [
        "during the prune",
        "first",
    ]
