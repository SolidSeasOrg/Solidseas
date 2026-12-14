"""Re-pathing a stored reference and renaming a file with every reference to it
(``docs/PDM.md`` 10): ``solidseas pdm repath`` and ``pdm rename``.

The change itself is SOLIDWORKS' (``ReplaceReferencedDocument`` through the CAD Bridge),
so these tests give a stand-in bridge (:class:`StandIn`) that records each request and
rewrites the crafted assembly as SOLIDWORKS would, or fails in a chosen way. SolidSeas'
own reader then reads the result back, as it does after the real bridge. The assemblies
are crafted as in ``test_pdm_check.py`` (``builders.resolving_assembly``) beside copies
of o02 claiming a chosen creation time; stored paths use the drive letter ``Q:``, which
the gateway is told does not exist.

Opt-in, on Windows with SOLIDWORKS: ``SOLIDSEAS_SWAPI_SOLIDWORKS=1``, with
``SOLIDSEAS_SWAPI_BUILD_CHECK=1`` or ``SOLIDSEAS_SWBRIDGE`` as for ``test_swapi.py``,
runs the real bridge on copies of the fixtures o08 (o02 placed twice) and o02: the
dependencies, a rename of the part with the assembly re-pathed and read back, and the
bridge's refusals.
"""

import functools
import hashlib
import json
import ntpath
import os
import shutil
import sys
from pathlib import Path

import pytest

from builders import TreeXml, part_with_creation_time, resolving_assembly
from jsonschema_subset import validate
from solidseas import cli, model, pdm, policy
from solidseas.errors import (
    BusyError,
    FeatureDisabledError,
    InvalidArgumentError,
    LinkRefusedError,
    OutputRefusedError,
)
from solidseas.pdm import repath
from solidseas.resolve import gateway as gateway_mod
from solidseas.swapi.bridge import BridgeRequestError, BridgeTimeoutError

CT = 1_700_000_000
WINDOWS = sys.platform == "win32"


@pytest.fixture(autouse=True)
def fake_drive_q(monkeypatch):
    """Drive Q: does not exist, whatever this machine has: stored Q:\\ paths are never touched."""
    real = gateway_mod._drive_type

    def drive_type(root: str) -> int:
        return gateway_mod.DRIVE_NO_ROOT_DIR if root.upper().startswith("Q:") else real(root)

    monkeypatch.setattr(gateway_mod, "_drive_type", drive_type)


@functools.cache
def part(ct: int = CT) -> bytes:
    return part_with_creation_time(ct)


def assembly(refs) -> bytes:
    """A top assembly using one instance of each stored path in ``refs``, file keys "2",
    "3"... in order."""
    t = TreeXml()
    t.top("m1")
    for i, stored in enumerate(refs, start=2):
        t.file(str(i), stored, swCreationTime=str(CT))
        t.model(f"m{i}", str(i))
        t.ref("m1", f"c{i}", 1, f"m{i}")
    return resolving_assembly(t)


def write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


P_OLD = "Q:\\Old\\A\\parts\\p.SLDPRT"
Q_OLD = "Q:\\Old\\A\\parts\\q.SLDPRT"


@pytest.fixture
def lib(tmp_path):
    root = tmp_path / "CAD"
    (root / "Library").mkdir(parents=True)
    a = root / "Jobs" / "A"
    write(a / "parts" / "p.SLDPRT", part())
    write(a / "parts" / "q.SLDPRT", part())
    write(a / "parts" / "r.SLDPRT", part())
    write(a / "asm.SLDASM", assembly([P_OLD, Q_OLD]))
    write(a / "other.SLDASM", assembly([Q_OLD]))
    pdm.init(root)
    pdm.open(root).checkin([str(root)], "first")
    return root


def stored_paths(path) -> list[str]:
    doc = repath.read_references(str(path), os.path.dirname(str(path)))
    return sorted(r.stored_path for r in doc.references if r.stored_path)


class StandIn:
    """An in-process CAD Bridge. Called, it is the factory the PDM starts it with. It
    records every request, lists a document's references as SolidSeas' reader reads them,
    and answers ``replace_reference`` by writing the crafted assembly again with the
    reference changed, as ``ReplaceReferencedDocument`` does, unless ``behaviour`` says
    otherwise: ``fail`` (the API returned false), ``timeout`` (the file is half written,
    then the request times out), ``other_changed`` (another reference changes too),
    ``nothing`` (success said, nothing written), ``saved_meanwhile`` (the document is saved
    after it was stored) or ``start_fails``."""

    def __init__(self, behaviour: str = "ok", *, fail_on: int = 1) -> None:
        self.behaviour = behaviour
        self.fail_on = fail_on  # the first replace_reference request that misbehaves, counted from 1
        self.requests: list[tuple[str, dict]] = []
        self.started = 0
        self.closed = 0
        self.replaces = 0

    def __call__(self):
        self.started += 1
        return self

    def ops(self) -> list[str]:
        return [op for op, _ in self.requests]

    def _refs(self, document: str) -> list[str]:
        doc = repath.read_references(document, os.path.dirname(document))
        refs = sorted(doc.references, key=lambda r: int(r.key))
        return [r.stored_path for r in refs]

    def request(self, op, args=None, *, timeout=None):
        args = dict(args or {})
        self.requests.append((op, args))
        if op == "start_solidworks":
            if self.behaviour == "start_fails":
                raise BridgeRequestError("SOLIDWORKS did not start", code="start_failed", op=op)
            return {"pid": 4242, "revision": "32.1.0"}
        if op == "document_dependencies":
            document = args["document"]
            if self.behaviour == "saved_meanwhile":
                st = os.stat(document)
                os.utime(document, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
            deps = [{"name": ntpath.basename(p), "path": p} for p in self._refs(document)]
            return {"document": document, "dependencies": deps}
        if op == "replace_reference":
            self.replaces += 1
            document, old, new = args["document"], args["old"], args["new"]
            refs = self._refs(document)
            assert old in refs, (old, refs)
            misbehave = self.replaces >= self.fail_on
            if misbehave and self.behaviour == "fail":
                raise BridgeRequestError(
                    "ReplaceReferencedDocument returned false", code="replace_failed", op=op
                )
            if misbehave and self.behaviour == "timeout":
                with open(document, "r+b") as fh:
                    fh.truncate(100)
                raise BridgeTimeoutError("replace_reference had no reply in 300 s", op=op)
            if not (misbehave and self.behaviour == "nothing"):
                changed = [new if r == old else r for r in refs]
                if misbehave and self.behaviour == "other_changed":
                    changed = [r if r == new else "Q:\\Elsewhere\\" + ntpath.basename(r) for r in changed]
                with open(document, "wb") as fh:
                    fh.write(assembly(changed))
            after = [{"name": ntpath.basename(p), "path": p} for p in self._refs(document)]
            return {
                "document": document,
                "old": old,
                "new": new,
                "replaced": True,
                "changed": True,
                "after": after,
            }
        raise AssertionError(f"unexpected request {op}")

    def close(self):
        self.closed += 1


def run(capsys, *argv) -> tuple[int, dict]:
    code = cli.main([*argv, "--json"])
    out, err = capsys.readouterr()
    assert err == "", err
    env = json.loads(out)
    assert validate(env, model.envelope_schema(env["kind"]), strict=True) == []
    return code, env


def snapshot(folder: Path) -> dict[str, bytes]:
    """Every file below ``folder`` outside the vault's own folder, with its content."""
    return {
        p.relative_to(folder).as_posix(): p.read_bytes()
        for p in folder.rglob("*")
        if p.is_file() and ".solidseas" not in p.relative_to(folder).parts
    }


# --------------------------------------------------------------------------- repath: dry run and refusals
def test_repath_dry_run_says_what_would_change(lib):
    before = snapshot(lib)
    vault = pdm.open(lib)
    checkins = len(vault.checkins())
    asm = lib / "Jobs" / "A" / "asm.SLDASM"
    new = lib / "Jobs" / "A" / "parts" / "r.SLDPRT"
    data = repath.repath(vault, asm, "p.SLDPRT", new)
    assert data["apply"] is False and data["run"] is None
    assert data["document"] == "Jobs/A/asm.SLDASM"
    assert data["reference"] == {"key": "2", "stored_path": P_OLD, "file_name": "p.SLDPRT"}
    assert data["new"] == str(new) and data["new_path"] == "Jobs/A/parts/r.SLDPRT"
    assert data["references_before"] == sorted([P_OLD, Q_OLD])
    assert data["references_expected"] == sorted([str(new), Q_OLD])
    assert data["open_in_solidworks"] is False
    if not WINDOWS:
        assert data["bridge"] == {
            "available": False,
            "reason": "The CAD Bridge runs on Windows, with SOLIDWORKS installed.",
        }
    assert snapshot(lib) == before and len(pdm.open(lib).checkins()) == checkins


def test_repath_apply_needs_the_bridge(lib, capsys, monkeypatch):
    monkeypatch.setattr(policy, "current", lambda: policy.Policy(extensions_disabled=True))
    assert repath.cad_bridge() == (None, "Set by your administrator: the CAD Bridge is off.")
    before = snapshot(lib)
    asm = lib / "Jobs" / "A" / "asm.SLDASM"
    new = lib / "Jobs" / "A" / "parts" / "r.SLDPRT"
    with pytest.raises(FeatureDisabledError) as exc:
        repath.repath(pdm.open(lib), asm, "p.SLDPRT", new, apply=True)
    assert exc.value.detail["rule"] == "cad_bridge"
    code, env = run(capsys, "pdm", "repath", str(asm), "p.SLDPRT", str(new), "--apply")
    assert code == 3 and env["kind"] == "error" and env["error"]["code"] == "feature_disabled"
    assert env["error"]["detail"]["rule"] == "cad_bridge"
    assert snapshot(lib) == before


@pytest.mark.parametrize(
    "old,new,rule",
    [
        ("nothing.SLDPRT", "parts/r.SLDPRT", "no_such_reference"),
        ("Q:\\Old\\A\\parts\\nothing.SLDPRT", "parts/r.SLDPRT", "no_such_reference"),
        ("p.SLDPRT", "asm.SLDASM", "extension"),
        ("p.SLDPRT", "parts/p.SLDPRT", None),  # the reference's own path: fine, it differs from Q:
    ],
)
def test_repath_checks_its_arguments(lib, old, new, rule):
    a = lib / "Jobs" / "A"
    if rule is None:
        assert repath.repath(pdm.open(lib), a / "asm.SLDASM", old, a / new)["run"] is None
        return
    with pytest.raises(InvalidArgumentError) as exc:
        repath.repath(pdm.open(lib), a / "asm.SLDASM", old, a / new)
    assert exc.value.detail["rule"] == rule


def test_repath_refuses_an_ambiguous_name_and_a_reference_inside_a_subassembly(lib):
    a = lib / "Jobs" / "A"
    write(a / "twice.SLDASM", assembly([P_OLD, "Q:\\Elsewhere\\p.SLDPRT"]))
    with pytest.raises(InvalidArgumentError) as exc:
        repath.repath(pdm.open(lib), a / "twice.SLDASM", "p.SLDPRT", a / "parts" / "r.SLDPRT")
    assert exc.value.detail["rule"] == "ambiguous_reference"
    # The whole stored path names one of them.
    data = repath.repath(pdm.open(lib), a / "twice.SLDASM", "q:/elsewhere/P.sldprt", a / "parts" / "r.SLDPRT")
    assert data["reference"]["stored_path"] == "Q:\\Elsewhere\\p.SLDPRT"
    t = TreeXml()
    t.top("m1")
    t.file("2", "Q:\\Old\\A\\sub.SLDASM", "ASSEMBLY", swCreationTime=str(CT))
    t.model("m2", "2")
    t.ref("m1", "c2", 1, "m2")
    t.file("3", P_OLD, swCreationTime=str(CT))
    t.model("m3", "3")
    t.ref("m2", "c3", 1, "m3")
    write(a / "nested.SLDASM", resolving_assembly(t))
    with pytest.raises(InvalidArgumentError) as exc:
        repath.repath(pdm.open(lib), a / "nested.SLDASM", "p.SLDPRT", a / "parts" / "r.SLDPRT")
    assert exc.value.detail["rule"] == "inside_subassembly"


def test_repath_refuses_an_untracked_or_missing_document(lib):
    a = lib / "Jobs" / "A"
    with pytest.raises(InvalidArgumentError):
        repath.repath(pdm.open(lib), a / "parts" / "nope.txt", "p.SLDPRT", a / "parts" / "r.SLDPRT")
    with pytest.raises(FileNotFoundError):
        repath.repath(pdm.open(lib), a / "gone.SLDASM", "p.SLDPRT", a / "parts" / "r.SLDPRT")
    with pytest.raises(FileNotFoundError):
        repath.repath(pdm.open(lib), a / "asm.SLDASM", "p.SLDPRT", a / "parts" / "missing.SLDPRT")


def test_repath_refuses_a_document_open_in_solidworks(lib):
    a = lib / "Jobs" / "A"
    write(a / "~$asm.SLDASM", b"lock")
    before = snapshot(lib)
    bridge = StandIn()
    data = repath.repath(pdm.open(lib), a / "asm.SLDASM", "p.SLDPRT", a / "parts" / "r.SLDPRT")
    assert data["open_in_solidworks"] is True
    with pytest.raises(BusyError) as exc:
        repath.repath(
            pdm.open(lib), a / "asm.SLDASM", "p.SLDPRT", a / "parts" / "r.SLDPRT", apply=True, bridge=bridge
        )
    assert exc.value.detail["rule"] == "open_in_solidworks"
    assert bridge.requests == [] and snapshot(lib) == before


# --------------------------------------------------------------------------- repath: applied
def test_repath_stores_first_changes_through_the_bridge_and_checks(lib):
    a = lib / "Jobs" / "A"
    asm, new = a / "asm.SLDASM", a / "parts" / "r.SLDPRT"
    original = asm.read_bytes()
    bridge = StandIn()
    data = repath.repath(pdm.open(lib), asm, "p.SLDPRT", new, apply=True, bridge=bridge)
    run_ = data["run"]
    assert run_["ok"] is True and run_["failed"] is None and run_["put_back"] == []
    assert bridge.ops() == ["start_solidworks", "document_dependencies", "replace_reference"]
    assert bridge.requests[2][1] == {
        "document": str(asm),
        "old": P_OLD,
        "new": str(new),
        "allow_network": False,
    }
    assert bridge.started == 1 and bridge.closed == 1
    assert run_["solidworks"] == {"revision": "32.1.0", "pid": 4242}
    assert stored_paths(asm) == sorted([str(new), Q_OLD])
    [row] = run_["changed"]
    assert row["verified"] and row["replaced"] and row["old"] == P_OLD and row["new"] == str(new)
    # The document as it was is a version in the vault, and the result is checked in.
    vault = pdm.open(lib)
    versions = vault.log(asm)["versions"]
    assert {v["sha256"] for v in versions if v.get("sha256")} >= {
        hashlib.sha256(original).hexdigest(),
        hashlib.sha256(asm.read_bytes()).hexdigest(),
    }
    note = vault.checkins()[-1].note
    assert run_["checkin"] is not None and run_["checkin"]["note"] == note
    assert note == f"Re-pathed p.SLDPRT in Jobs/A/asm.SLDASM: it now names {new}"
    assert vault.status().counts["changed"] == 0


@pytest.mark.parametrize("behaviour", ["fail", "timeout", "other_changed", "nothing", "saved_meanwhile"])
def test_a_failed_repath_puts_the_document_back(lib, behaviour):
    a = lib / "Jobs" / "A"
    asm, new = a / "asm.SLDASM", a / "parts" / "r.SLDPRT"
    before = snapshot(lib)
    bridge = StandIn(behaviour)
    data = repath.repath(pdm.open(lib), asm, "p.SLDPRT", new, apply=True, bridge=bridge)
    run_ = data["run"]
    assert run_["ok"] is False and run_["checkin"] is None
    step = {"fail": "repath", "timeout": "repath", "saved_meanwhile": "repath"}.get(behaviour, "verify")
    assert run_["failed"]["step"] == step and run_["failed"]["path"] == "Jobs/A/asm.SLDASM"
    code = {"fail": "replace_failed", "timeout": "timeout", "saved_meanwhile": "busy"}.get(
        behaviour, "verify_failed"
    )
    assert run_["failed"]["code"] == code
    wrote = behaviour in ("timeout", "other_changed")
    assert run_["put_back"] == (
        [{"path": "Jobs/A/asm.SLDASM", "action": "restored", "ok": True, "message": None}] if wrote else []
    )
    after = snapshot(lib)
    assert after == before  # every file as it was
    assert bridge.closed >= 1
    if wrote:  # the failed state was stored as a version before the restore
        assert len(pdm.open(lib).log(asm)["versions"]) >= 3


def test_repath_command_text_and_json(lib, capsys, monkeypatch):
    a = lib / "Jobs" / "A"
    bridge = StandIn("nothing")
    monkeypatch.setattr(repath, "default_factory", lambda exe=None: bridge)
    argv = ["pdm", "repath", str(a / "asm.SLDASM"), P_OLD, str(a / "parts" / "r.SLDPRT")]
    assert cli.main(argv) == 0
    out = capsys.readouterr().out
    assert "reference  " + P_OLD in out and "dry run: nothing was changed" in out
    code, env = run(capsys, *argv, "--apply")
    assert code == 1 and env["data"]["action"] == "repath"
    assert env["data"]["repath"]["run"]["failed"]["code"] == "verify_failed"
    assert cli.main([*argv, "--apply", "--solidworks", "C:\\SW\\SLDWORKS.exe"]) == 1
    out = capsys.readouterr().out
    assert "failed while reading the document back in Jobs/A/asm.SLDASM (verify_failed)" in out
    assert bridge.requests[-3] == ("start_solidworks", {"exe": "C:\\SW\\SLDWORKS.exe"})
    bridge.behaviour = "ok"
    code, env = run(capsys, *argv, "--apply")
    assert code == 0 and env["data"]["repath"]["run"]["ok"] is True


# --------------------------------------------------------------------------- rename
def test_rename_dry_run_finds_every_reference(lib):
    a = lib / "Jobs" / "A"
    write(lib / "Jobs" / "B" / "uses_new.SLDASM", assembly(["Q:\\Old\\A\\parts\\z.SLDPRT"]))
    pdm.open(lib).checkin([str(lib)], "b")
    before = snapshot(lib)
    data = repath.rename(pdm.open(lib), a / "parts" / "q.SLDPRT", "z.SLDPRT")
    assert data["renames"] == [
        {
            "path": "Jobs/A/parts/q.SLDPRT",
            "new_name": "z.SLDPRT",
            "new_path": "Jobs/A/parts/z.SLDPRT",
            "references": 2,
        }
    ]
    target = str(a / "parts" / "z.SLDPRT")
    assert [(d["path"], [(c["old"], c["new"]) for c in d["changes"]]) for d in data["documents"]] == [
        ("Jobs/A/asm.SLDASM", [(Q_OLD, target)]),
        ("Jobs/A/other.SLDASM", [(Q_OLD, target)]),
    ]
    assert data["will_find"] == [
        {
            "document": "Jobs/B/uses_new.SLDASM",
            "key": "2",
            "stored_path": "Q:\\Old\\A\\parts\\z.SLDPRT",
            "new_path": "Jobs/A/parts/z.SLDPRT",
        }
    ]
    # Every SOLIDWORKS document is read, the parts too: a part can refer to another.
    assert data["documents_read"] == 6 and data["unreadable"] == [] and data["run"] is None
    assert snapshot(lib) == before


def test_rename_renames_and_repaths_every_document(lib):
    a = lib / "Jobs" / "A"
    q = a / "parts" / "q.SLDPRT"
    q_bytes = q.read_bytes()
    bridge = StandIn()
    data = repath.rename(pdm.open(lib), q, "Кронштейн.SLDPRT", apply=True, bridge=bridge)
    run_ = data["run"]
    assert run_["ok"] is True, run_["failed"]
    target = a / "parts" / "Кронштейн.SLDPRT"
    assert not q.exists() and target.read_bytes() == q_bytes
    assert run_["renamed"] == [{"path": "Jobs/A/parts/q.SLDPRT", "new_path": "Jobs/A/parts/Кронштейн.SLDPRT"}]
    assert stored_paths(a / "asm.SLDASM") == sorted([P_OLD, str(target)])
    assert stored_paths(a / "other.SLDASM") == [str(target)]
    assert bridge.ops() == [
        "start_solidworks",
        "document_dependencies",
        "replace_reference",
        "document_dependencies",
        "replace_reference",
    ]
    assert [c["verified"] for c in run_["changed"]] == [True, True]
    vault = pdm.open(lib)
    record = vault.checkins()[-1]
    assert record.note.startswith(
        "Renamed Jobs/A/parts/q.SLDPRT to Кронштейн.SLDPRT and re-pathed 2 documents"
    )
    files = {f.path: f for f in record.files}
    assert files["Jobs/A/parts/q.SLDPRT"].removed and not files["Jobs/A/parts/Кронштейн.SLDPRT"].removed
    assert {"Jobs/A/asm.SLDASM", "Jobs/A/other.SLDASM"} <= set(files)
    assert vault.status().files == []


def test_rename_with_no_reference_needs_no_bridge(lib):
    a = lib / "Jobs" / "A"
    data = repath.rename(pdm.open(lib), a / "parts" / "r.SLDPRT", "R2.SLDPRT", apply=True)
    assert data["documents"] == [] and data["run"]["ok"] is True and data["run"]["solidworks"] is None
    assert (a / "parts" / "R2.SLDPRT").is_file() and not (a / "parts" / "r.SLDPRT").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="making a symbolic link needs a privilege on Windows")
def test_rename_and_repath_refuse_a_file_below_a_linked_folder(lib, tmp_path):
    outside = tmp_path / "outside"
    write(outside / "user.SLDPRT", part())
    write(outside / "user.SLDASM", assembly([P_OLD]))
    a = lib / "Jobs" / "A"
    os.symlink(outside, a / "linked")
    before = snapshot(outside)
    with pytest.raises(LinkRefusedError):
        repath.rename(pdm.open(lib), a / "linked" / "user.SLDPRT", "renamed.SLDPRT", apply=True)
    with pytest.raises(LinkRefusedError):
        repath.rename(pdm.open(lib), a / "linked" / "user.SLDPRT", "renamed.SLDPRT")
    with pytest.raises(LinkRefusedError):
        repath.repath(pdm.open(lib), a / "linked" / "user.SLDASM", "p.SLDPRT", a / "parts" / "r.SLDPRT")
    assert snapshot(outside) == before


def test_a_rename_that_differs_only_in_case(lib):
    a = lib / "Jobs" / "A"
    data = repath.rename(pdm.open(lib), a / "parts" / "r.SLDPRT", "R.sldprt", apply=True)
    assert data["run"]["ok"] is True
    assert [p.name for p in (a / "parts").iterdir() if p.name.lower() == "r.sldprt"] == ["R.sldprt"]


@pytest.mark.parametrize("behaviour", ["fail", "timeout", "other_changed", "start_fails"])
def test_a_failed_rename_puts_everything_back(lib, behaviour):
    a = lib / "Jobs" / "A"
    before = snapshot(lib)
    # The second document fails after the first changed; other.SLDASM has one reference only, so
    # another one changing is tried on the first.
    bridge = StandIn(behaviour, fail_on=1 if behaviour == "other_changed" else 2)
    data = repath.rename(pdm.open(lib), a / "parts" / "q.SLDPRT", "z.SLDPRT", apply=True, bridge=bridge)
    run_ = data["run"]
    assert run_["ok"] is False and run_["checkin"] is None
    if behaviour == "start_fails":
        assert run_["failed"]["step"] == "start" and run_["renamed"] == [] and run_["put_back"] == []
    else:
        assert (
            run_["renamed"]
            and {"path": "Jobs/A/parts/q.SLDPRT", "action": "renamed_back", "ok": True, "message": None}
            in run_["put_back"]
        )
        restored = {b["path"] for b in run_["put_back"] if b["action"] == "restored"}
        assert "Jobs/A/asm.SLDASM" in restored and all(b["ok"] for b in run_["put_back"])
    assert snapshot(lib) == before


def test_rename_checks_every_row_before_anything(lib):
    a = lib / "Jobs" / "A"
    vault = pdm.open(lib)
    write(a / "parts" / "Taken.SLDPRT", part())
    vault.checkin([str(lib)], "taken")
    before = snapshot(lib)
    cases = [
        ([("Jobs/A/parts/q.SLDPRT", "taken.sldprt")], OutputRefusedError, "exists"),
        ([("Jobs/A/parts/q.SLDPRT", "q.STEP")], InvalidArgumentError, "extension"),
        ([("Jobs/A/parts/q.SLDPRT", "sub/q2.SLDPRT")], InvalidArgumentError, "bad_name"),
        ([("Jobs/A/parts/q.SLDPRT", "q.SLDPRT")], InvalidArgumentError, "same_name"),
        (
            [("Jobs/A/parts/q.SLDPRT", "a.SLDPRT"), ("Jobs/A/parts/q.SLDPRT", "b.SLDPRT")],
            InvalidArgumentError,
            "plan",
        ),
        (
            [("Jobs/A/parts/q.SLDPRT", "a.SLDPRT"), ("Jobs/A/parts/r.SLDPRT", "A.sldprt")],
            InvalidArgumentError,
            "plan",
        ),
        # Another row's file is still there when this row is checked: rename in two runs.
        (
            [("Jobs/A/parts/q.SLDPRT", "r.SLDPRT"), ("Jobs/A/parts/r.SLDPRT", "s.SLDPRT")],
            OutputRefusedError,
            "exists",
        ),
        ([("Jobs/A/notes.txt", "n.txt")], InvalidArgumentError, "not_tracked"),
    ]
    for rows, error, rule in cases:
        with pytest.raises(error) as exc:
            repath.rename(vault, plan=rows, apply=True, bridge=StandIn())
        assert exc.value.detail["rule"] == rule, rows
    assert snapshot(lib) == before


def test_rename_command_with_a_plan(lib, capsys, monkeypatch, tmp_path):
    from solidseas.pdm import names

    a = lib / "Jobs" / "A"
    plan = tmp_path / "plan.csv"
    names.write_plan(
        plan,
        [
            {"path": "Jobs/A/parts/q.SLDPRT", "new_name": "Крышка.SLDPRT"},
            {"path": str(a / "parts" / "r.SLDPRT"), "new_name": "Плита.SLDPRT"},
        ],
    )
    bridge = StandIn()
    monkeypatch.setattr(repath, "default_factory", lambda exe=None: bridge)
    code, env = run(capsys, "pdm", "rename", "--plan", str(plan), "--library", str(lib))
    assert code == 0 and env["data"]["rename"]["run"] is None
    assert [r["references"] for r in env["data"]["rename"]["renames"]] == [2, 0]
    assert bridge.requests == []
    code, env = run(capsys, "pdm", "rename", "--plan", str(plan), "--library", str(lib), "--apply")
    assert code == 0 and env["data"]["rename"]["run"]["ok"] is True
    assert (a / "parts" / "Крышка.SLDPRT").is_file() and (a / "parts" / "Плита.SLDPRT").is_file()
    assert cli.main(["pdm", "rename", str(a / "parts" / "Плита.SLDPRT")]) == 2
    capsys.readouterr()


def test_rename_command_text(lib, capsys):
    a = lib / "Jobs" / "A"
    assert cli.main(["pdm", "rename", str(a / "parts" / "q.SLDPRT"), "z.SLDPRT"]) == 0
    out = capsys.readouterr().out
    assert "rename      Jobs/A/parts/q.SLDPRT to z.SLDPRT (2 references)" in out
    assert "  in Jobs/A/asm.SLDASM" in out and "5 documents read" in out
    assert "--apply needs the CAD Bridge" in out or "--apply makes the change" in out


def test_the_stand_in_goes_through_the_real_client(lib, tmp_path):
    """The PDM against ``swbridge_fake.py`` through :class:`~solidseas.swapi.bridge.Bridge`:
    the requests as the bridge receives them, and a bridge error as the client raises it."""
    from solidseas.swapi.bridge import Bridge

    fake = Path(__file__).resolve().parent / "swbridge_fake.py"
    a = lib / "Jobs" / "A"
    asm = a / "asm.SLDASM"
    replacement = tmp_path / "replacement.SLDASM"
    replacement.write_bytes(assembly([str(a / "parts" / "r.SLDPRT"), Q_OLD]))
    behaviour = {"replace_reference": {"write": str(replacement)}, "dependencies": [P_OLD, Q_OLD]}

    def factory():
        return Bridge(command=[sys.executable, str(fake), "--behaviour", json.dumps(behaviour)])

    data = repath.repath(pdm.open(lib), asm, "p.SLDPRT", a / "parts" / "r.SLDPRT", apply=True, bridge=factory)
    assert data["run"]["ok"] is True, data["run"]["failed"]
    assert stored_paths(asm) == sorted([str(a / "parts" / "r.SLDPRT"), Q_OLD])
    behaviour["replace_reference"] = {"error": "replace_failed"}
    data = repath.repath(pdm.open(lib), asm, Q_OLD, a / "parts" / "p.SLDPRT", apply=True, bridge=factory)
    assert data["run"]["failed"]["code"] == "replace_failed"
    assert stored_paths(asm) == sorted([str(a / "parts" / "r.SLDPRT"), Q_OLD])


# --------------------------------------------------------------------------- the real bridge (opt-in)
def _real_reason() -> str | None:
    from solidseas.swapi import bridge, build

    if not WINDOWS:
        return "the CAD Bridge runs on Windows"
    if os.environ.get("SOLIDSEAS_SWAPI_SOLIDWORKS") != "1":
        return "set SOLIDSEAS_SWAPI_SOLIDWORKS=1 (with the build check) to start SolidSeas' own SOLIDWORKS"
    if not bridge.DEFAULT_SOLIDWORKS_EXE.is_file():
        return "SOLIDWORKS is not installed in its usual folder"
    if os.environ.get(bridge.ENV_BRIDGE):
        return None
    if os.environ.get("SOLIDSEAS_SWAPI_BUILD_CHECK") != "1":
        return "set SOLIDSEAS_SWAPI_BUILD_CHECK=1 or SOLIDSEAS_SWBRIDGE as for test_swapi.py"
    if not build.default_csc().is_file() or not bridge.interop_folder().is_dir():
        return "needs csc.exe and the SOLIDWORKS interop assemblies"
    return None


REAL_REASON = _real_reason()
with_solidworks = pytest.mark.skipif(REAL_REASON is not None, reason=REAL_REASON or "")


@pytest.fixture(scope="module")
def real_exe(tmp_path_factory):
    from solidseas.swapi import bridge, build

    given = os.environ.get(bridge.ENV_BRIDGE)
    if given:
        return Path(given)
    return build.build_bridge(tmp_path_factory.mktemp("swbridge"))


@pytest.fixture
def real_lib(tmp_path):
    """A library holding copies of o08 (o02 placed twice) and o02, as SOLIDWORKS saved them."""
    from support import fixture_path

    root = tmp_path / "CAD"
    (root / "Library").mkdir(parents=True)
    job = root / "Jobs" / "A"
    job.mkdir(parents=True)
    shutil.copyfile(fixture_path("o08_asm_2x_boxA.SLDASM"), job / "o08_asm_2x_boxA.SLDASM")
    shutil.copyfile(fixture_path("o02_boxA.SLDPRT"), job / "o02_boxA.SLDPRT")
    pdm.init(root)
    pdm.open(root).checkin([str(root)], "copies")
    return root


def _real_factory(real_exe):
    from solidseas.swapi.bridge import Bridge

    return lambda: Bridge(real_exe)


@with_solidworks
def test_real_bridge_lists_and_refuses(real_exe, real_lib):
    from solidseas.swapi.bridge import Bridge

    job = real_lib / "Jobs" / "A"
    asm = job / "o08_asm_2x_boxA.SLDASM"
    stored = stored_paths(asm)
    assert stored, "o08 stores the path of o02"
    with Bridge(real_exe) as b:
        b.request("start_solidworks")
        deps = b.request("document_dependencies", {"document": str(asm)})["dependencies"]
        print("dependencies:", deps)
        assert any(ntpath.basename(d["path"]).lower() == "o02_boxa.sldprt" for d in deps)
        old = next(d["path"] for d in deps if ntpath.basename(d["path"]).lower() == "o02_boxa.sldprt")
        before = asm.read_bytes()
        refusals = []
        lock = job / ("~$" + asm.name)
        lock.write_bytes(b"lock")
        refusals.append(({"document": str(asm), "old": old, "new": str(job / "o02_boxA.SLDPRT")}, "refused"))
        for args, code in refusals:
            with pytest.raises(BridgeRequestError) as exc:
                b.request("replace_reference", args)
            assert exc.value.code == code
        lock.unlink()
        for args, code in [
            ({"document": str(asm), "old": old, "new": str(asm)}, "invalid_argument"),
            (
                {"document": str(asm), "old": "C:\\nowhere\\x.SLDPRT", "new": str(job / "o02_boxA.SLDPRT")},
                "not_found",
            ),
            ({"document": str(asm), "old": old, "new": str(job / "missing.SLDPRT")}, "not_found"),
        ]:
            with pytest.raises(BridgeRequestError) as exc:
                b.request("replace_reference", args)
            assert exc.value.code == code, args
        os.chmod(asm, 0o444)
        try:
            with pytest.raises(BridgeRequestError) as exc:
                b.request(
                    "replace_reference",
                    {"document": str(asm), "old": old, "new": str(job / "o02_boxA.SLDPRT")},
                )
            assert exc.value.code == "refused"
        finally:
            os.chmod(asm, 0o666)
        assert asm.read_bytes() == before
        b.request("exit_solidworks")


@with_solidworks
def test_real_rename_repaths_the_assembly(real_exe, real_lib):
    job = real_lib / "Jobs" / "A"
    asm = job / "o08_asm_2x_boxA.SLDASM"
    before_refs = repath.read_references(str(asm), str(job))
    dry = repath.rename(pdm.open(real_lib), job / "o02_boxA.SLDPRT", "o02_renamed.SLDPRT")
    print("dry run:", json.dumps(dry, ensure_ascii=False, indent=1))
    assert [d["path"] for d in dry["documents"]] == ["Jobs/A/o08_asm_2x_boxA.SLDASM"]
    data = repath.rename(
        pdm.open(real_lib),
        job / "o02_boxA.SLDPRT",
        "o02_renamed.SLDPRT",
        apply=True,
        bridge=_real_factory(real_exe),
    )
    print("run:", json.dumps(data["run"], ensure_ascii=False, indent=1))
    assert data["run"]["ok"] is True, data["run"]["failed"]
    after = repath.read_references(str(asm), str(job))
    renamed = [
        r.stored_path for r in after.references if r.file_name and r.file_name.lower() == "o02_renamed.sldprt"
    ]
    assert renamed and all(ntpath.dirname(p).lower() == str(job).lower() for p in renamed)
    print("saved with:", before_refs.saved_with, "then", after.saved_with)
    # The renamed copy reads back as the same part, and the assembly still opens read-only in
    # SOLIDWORKS with its component found.
    from solidseas.swapi.bridge import Bridge

    with Bridge(real_exe) as b:
        b.request("start_solidworks")
        opened = b.request("open_document", {"path": str(asm)})
        print("open:", opened)
        assert not opened.get("errors"), opened
        b.request("close_document", {"doc": opened["doc"]})
        b.request("exit_solidworks")


@with_solidworks
def test_real_failure_is_put_back(real_exe, real_lib, monkeypatch):
    """A check that fails after the real change: the document comes back from the vault."""
    job = real_lib / "Jobs" / "A"
    asm = job / "o08_asm_2x_boxA.SLDASM"
    before = asm.read_bytes()
    real_read = repath.read_references
    calls = {"n": 0}

    def read_then_lie(path, within):
        doc = real_read(path, within)
        calls["n"] += 1
        if calls["n"] > 1 and os.path.normcase(path) == os.path.normcase(str(asm)):
            return repath.DocumentReferences(doc.path, (), doc.resolution_input, doc.saved_with)
        return doc

    monkeypatch.setattr(repath, "read_references", read_then_lie)
    data = repath.repath(
        pdm.open(real_lib),
        asm,
        "o02_boxA.SLDPRT",
        job / "o02_boxA.SLDPRT",
        apply=True,
        bridge=_real_factory(real_exe),
    )
    print("run:", json.dumps(data["run"], ensure_ascii=False, indent=1))
    assert data["run"]["ok"] is False and data["run"]["failed"]["step"] == "verify"
    assert asm.read_bytes() == before
