"""The PDM's common-parts library (``docs/PDM.md`` 6) on temporary folders and synthetic
files: candidates, add, list, use, updates and update, the records they write, and
``solidseas pdm library`` printing one strict JSON document per action."""

import json
import os
import sys
import time

import pytest

from jsonschema_subset import validate
from solidseas import cli, model, pdm
from solidseas.errors import (
    BusyError,
    InvalidArgumentError,
    LinkRefusedError,
    OutputRefusedError,
    PathRefusedError,
)
from solidseas.pdm.library import parse_item, parse_link, valid_item_id


def write(path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode() if isinstance(data, str) else data)


def bump(path, seconds: float = 2.0) -> None:
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + int(seconds * 1e9)))


@pytest.fixture
def lib(tmp_path):
    root = tmp_path / "CAD"
    write(root / "Jobs" / "1042" / "bolt.sldprt", "bolt one")
    write(root / "Jobs" / "1042" / "bracket.sldprt", "bracket")
    write(root / "Jobs" / "1043" / "sub" / "bolt.sldprt", "bolt one")  # the same bolt
    write(root / "Jobs" / "1043" / "washer.sldprt", "washer")
    write(root / "Jobs" / "1044" / "bolt copy.sldprt", "bolt one")  # again, under another name
    write(root / "Jobs" / "1044" / "washer.sldprt", "washer")
    write(root / "Jobs" / "1044" / "plate.step", "bolt one")  # not a SOLIDWORKS document
    write(root / "Jobs" / "1044" / "SOLIDWORKS Data" / "hex.sldprt", "hex")  # Toolbox
    write(root / "Jobs" / "1045" / "SOLIDWORKS Data" / "hex.sldprt", "hex")
    write(root / "Jobs" / "1045" / "bracket.sldprt", "bracket, but longer")
    (root / "Library").mkdir()
    pdm.init(root)
    return root


def files_of(folder) -> dict[str, bytes]:
    return {
        p.relative_to(folder).as_posix(): p.read_bytes()
        for p in folder.rglob("*")
        if p.is_file() and ".solidseas" not in p.parts
    }


# --------------------------------------------------------------------------- candidates
def test_candidates_most_widely_shared_first(lib):
    c = pdm.open(lib).library.candidates()
    rows = [(r["name"], r["projects"], [x["path"] for x in r["copies"]]) for r in c["candidates"]]
    assert rows == [
        (
            "bolt.sldprt",
            3,
            ["Jobs/1042/bolt.sldprt", "Jobs/1043/sub/bolt.sldprt", "Jobs/1044/bolt copy.sldprt"],
        ),
        ("washer.sldprt", 2, ["Jobs/1043/washer.sldprt", "Jobs/1044/washer.sldprt"]),
    ]
    assert c["candidates"][0]["names"] == ["bolt copy.sldprt", "bolt.sldprt"]
    assert c["total"] == 2 and c["documents"] == 7  # the Toolbox parts and the STEP file are left out
    assert c["hashed"] == 5  # only the files that share a size with another


def test_candidates_read_only_files_that_changed_since_their_version(lib, monkeypatch):
    vault = pdm.open(lib)
    vault.scan()
    calls = []
    real = pdm.Vault._hash
    monkeypatch.setattr(pdm.Vault, "_hash", lambda self, full: calls.append(full) or real(self, full))
    c = vault.library.candidates()
    assert c["hashed"] == 0 and calls == [] and c["total"] == 2


def test_candidates_leave_out_what_the_library_holds(lib):
    write(lib / "Library" / "std" / "washer.sldprt", "washer")
    vault = pdm.open(lib)
    assert [r["name"] for r in vault.library.candidates()["candidates"]] == ["bolt.sldprt"]
    assert vault.library.candidates(limit=0)["candidates"] == []


def test_candidates_on_many_files_are_quick(lib, monkeypatch):
    for k in range(3000):
        write(lib / "Jobs" / f"p{k % 30:02d}" / f"part{k:04d}.sldprt", f"{k:05d}")  # one size, all different
    vault = pdm.open(lib)
    with monkeypatch.context() as m:
        m.setattr(os, "fsync", lambda fd: None)
        vault.scan()
    t0 = time.perf_counter()
    c = vault.library.candidates()
    assert c["hashed"] == 0 and c["total"] == 2
    assert time.perf_counter() - t0 < 20  # well under a second on the development VM


# --------------------------------------------------------------------------- add and list
def test_add_copies_into_the_library_and_leaves_the_source(lib):
    vault = pdm.open(lib)
    before = files_of(lib / "Jobs")
    r = vault.library.add(lib / "Jobs" / "1042" / "bolt.sldprt", description="M6 bolt")
    assert r["item"]["item"] == "SS-00001" and r["copied"] and r["item"]["path"] == "Library/bolt.sldprt"
    assert r["item"]["source"] == "Jobs/1042/bolt.sldprt" and r["version"]["number"] == 1
    assert (lib / "Library" / "bolt.sldprt").read_bytes() == b"bolt one"
    assert files_of(lib / "Jobs") == before
    assert r["checkin"]["note"] == "Added to the library as SS-00001: M6 bolt"
    (record,) = (lib / ".solidseas" / "vault" / "library" / "items").iterdir()
    assert record.name == "SS-00001.json"
    item = parse_item(record.read_bytes(), record.name)
    assert (item.id, item.description, item.path) == ("SS-00001", "M6 bolt", "Library/bolt.sldprt")
    # a second item takes the next number; one given is kept
    r2 = vault.library.add(lib / "Jobs" / "1043" / "washer.sldprt")
    r3 = vault.library.add(lib / "Jobs" / "1045" / "bracket.sldprt", item="BR-1")
    assert (r2["item"]["item"], r3["item"]["item"]) == ("SS-00002", "BR-1")
    assert [i.id for i in vault.library.items()] == ["BR-1", "SS-00001", "SS-00002"]


def test_add_refuses_what_it_would_replace_or_repeat(lib):
    vault = pdm.open(lib)
    vault.library.add(lib / "Jobs" / "1042" / "bolt.sldprt", item="B1")
    with pytest.raises(OutputRefusedError) as e:  # Library/bolt.sldprt is there now
        vault.library.add(lib / "Jobs" / "1043" / "sub" / "bolt.sldprt")
    assert e.value.detail["rule"] == "exists"
    with pytest.raises(OutputRefusedError) as e:
        vault.library.add(lib / "Jobs" / "1043" / "washer.sldprt", item="b1")
    assert e.value.detail["rule"] == "item_exists"
    with pytest.raises(OutputRefusedError) as e:
        vault.library.add(lib / "Library" / "bolt.sldprt")
    assert e.value.detail["rule"] == "already_an_item"
    for bad in ("", "../x", "a b", "-x", "x" * 41, "CON", "x."):
        assert not valid_item_id(bad)
        with pytest.raises(InvalidArgumentError):
            vault.library.add(lib / "Jobs" / "1043" / "washer.sldprt", item=bad)
    with pytest.raises(InvalidArgumentError):
        vault.library.add(lib / "Jobs" / "1043" / "washer.sldprt", description="two\nlines")
    write(lib / "Jobs" / "1043" / "notes.txt", "not CAD")
    with pytest.raises(InvalidArgumentError):
        vault.library.add(lib / "Jobs" / "1043" / "notes.txt")
    assert not (lib / "Library" / "washer.sldprt").exists()


def test_a_file_already_in_the_library_section_is_recorded_where_it_is(lib):
    write(lib / "Library" / "std" / "nut.sldprt", "nut")
    vault = pdm.open(lib)
    r = vault.library.add(lib / "Library" / "std" / "nut.sldprt", description="M6 nut")
    assert not r["copied"] and r["item"]["path"] == "Library/std/nut.sldprt" and r["item"]["source"] is None
    (row,) = vault.library.list()["items"]
    assert (row["item"], row["exists"], row["stored"], row["copies"]) == ("SS-00001", True, True, 0)
    assert row["version"]["number"] == 1


# --------------------------------------------------------------------------- use, updates and update
@pytest.fixture
def used(lib):
    vault = pdm.open(lib)
    vault.library.add(lib / "Jobs" / "1042" / "bolt.sldprt", description="M6 bolt")
    write(lib / "Jobs" / "1046" / "asm.sldasm", "assembly")
    r = vault.library.use("ss-00001", lib / "Jobs" / "1046")
    return vault, r


def test_use_copies_the_current_version_and_writes_a_link(lib, used):
    vault, r = used
    dest = lib / "Jobs" / "1046" / "bolt.sldprt"
    assert dest.read_bytes() == b"bolt one" and r["path"] == "Jobs/1046/bolt.sldprt"
    assert r["project"]["path"] == "Jobs/1046" and r["version"]["number"] == 1
    assert r["checkin"]["note"] == "Copied library item SS-00001 v1 into Jobs/1046"
    (link,) = vault.library.links()
    assert (link.item, link.project, link.path, link.how) == ("SS-00001", "Jobs/1046", r["path"], "use")
    assert link.sha256 == link.item_sha256
    r2 = vault.library.use("SS-00001", lib / "Jobs" / "1046" / "asm.sldasm", to="parts/hardware")
    assert (lib / "Jobs" / "1046" / "parts" / "hardware" / "bolt.sldprt").read_bytes() == b"bolt one"
    assert r2["path"] == "Jobs/1046/parts/hardware/bolt.sldprt"
    with pytest.raises(OutputRefusedError) as e:
        vault.library.use("SS-00001", lib / "Jobs" / "1042")  # 1042 has a bolt.sldprt of its own
    assert e.value.detail["rule"] == "exists"
    for bad in ("../x", "/abs", "C:\\x", "a/../../b"):
        with pytest.raises(InvalidArgumentError):
            vault.library.use("SS-00001", lib / "Jobs" / "1043", to=bad)
    with pytest.raises(InvalidArgumentError) as e:
        vault.library.use("SS-99999", lib / "Jobs" / "1043")
    assert e.value.detail["rule"] == "unknown_item"
    with pytest.raises(InvalidArgumentError) as e:
        vault.library.use("SS-00001", lib / "Library")
    assert e.value.detail["rule"] == "not_a_project"
    assert vault.status().counts["new"] == 10  # the copies were checked in; the rest never was


def test_updates_and_update(lib, used):
    vault, _r = used
    vault.library.use("SS-00001", lib / "Jobs" / "1043")  # in 1043's top folder
    assert vault.library.updates()["links"] == []
    assert vault.library.updates()["counts"]["current"] == 2
    write(lib / "Library" / "bolt.sldprt", "bolt two")  # the library part changes
    bump(lib / "Library" / "bolt.sldprt")
    write(lib / "Jobs" / "1043" / "bolt.sldprt", "bolt one, edited in the project")
    up = vault.library.updates()
    rows = {r["project"]: r for r in up["links"]}
    assert set(rows) == {"Jobs/1043", "Jobs/1046"}
    assert rows["Jobs/1046"]["behind"] and rows["Jobs/1046"]["copy"] == "unchanged"
    assert rows["Jobs/1046"]["item_changed"] and rows["Jobs/1046"]["number"] == 1
    assert rows["Jobs/1043"]["copy"] == "edited"
    assert vault.library.updates(lib / "Jobs" / "1046")["scope"] == "Jobs/1046"
    r = vault.library.update(lib / "Jobs" / "1046", "SS-00001")
    assert (lib / "Jobs" / "1046" / "bolt.sldprt").read_bytes() == b"bolt two"
    assert r["version"]["number"] == 2 and r["copies"][0]["written"]
    assert r["copies"][0]["stored_first"]["new"] is False  # it already was a version
    assert r["checkin"]["note"] == "Updated from library item SS-00001 v2"
    with pytest.raises(OutputRefusedError) as e:
        vault.library.update(lib / "Jobs" / "1043", "SS-00001")
    assert e.value.detail["rule"] == "edited"
    assert (lib / "Jobs" / "1043" / "bolt.sldprt").read_bytes() == b"bolt one, edited in the project"
    r = vault.library.update(lib / "Jobs" / "1043", "SS-00001", force=True)
    assert r["copies"][0]["stored_first"]["new"] is True
    assert (lib / "Jobs" / "1043" / "bolt.sldprt").read_bytes() == b"bolt two"
    log = vault.log(lib / "Jobs" / "1043" / "bolt.sldprt")
    assert len([v for v in log["versions"] if v["source"] == "vault"]) == 3  # copy, edit, update
    up = vault.library.updates()
    assert up["links"] == [] and up["counts"]["current"] == 2
    with pytest.raises(InvalidArgumentError) as e:
        vault.library.update(lib / "Jobs" / "1044", "SS-00001")
    assert e.value.detail["rule"] == "not_linked"
    (lib / "Jobs" / "1043" / "bolt.sldprt").unlink()
    assert {r["copy"] for r in vault.library.updates()["links"]} == {"gone"}
    r = vault.library.update(lib / "Jobs" / "1043", "SS-00001")
    assert r["copies"][0]["copy"] == "gone" and not r["copies"][0]["written"]
    assert not (lib / "Jobs" / "1043" / "bolt.sldprt").exists()  # a copy that is gone stays gone


def test_dot_named_folders_follow_the_vault_s_rule(lib):
    """A file below a folder whose name starts with a dot can be added, and --to may name
    such a folder, as the vault tracks them (SolidSeas-lu3y.24). A tool's folder is
    refused, and with skip_hidden every dot name is."""
    tool = ".g" + "it"
    write(lib / "Jobs" / ".1047" / "nut.sldprt", "nut")
    write(lib / "Library" / ".spares" / "pin.sldprt", "pin")
    write(lib / "Jobs" / "1042" / tool / "x.sldprt", "in a tool's folder")
    vault = pdm.open(lib)
    nut = vault.library.add(lib / "Jobs" / ".1047" / "nut.sldprt", description="M6 nut")
    assert nut["copied"] and nut["item"]["path"] == "Library/nut.sldprt"
    assert nut["item"]["source"] == "Jobs/.1047/nut.sldprt"
    pin = vault.library.add(lib / "Library" / ".spares" / "pin.sldprt")
    assert not pin["copied"] and pin["item"]["path"] == "Library/.spares/pin.sldprt"
    assert [i.path for i in vault.library.items()] == ["Library/nut.sldprt", "Library/.spares/pin.sldprt"]
    used = vault.library.use(pin["item"]["item"], lib / "Jobs" / "1042", to=".old/parts")
    assert used["path"] == "Jobs/1042/.old/parts/pin.sldprt"
    assert (lib / "Jobs" / "1042" / ".old" / "parts" / "pin.sldprt").read_bytes() == b"pin"
    assert vault.library.updates()["counts"]["current"] == 1
    with pytest.raises(PathRefusedError) as e:
        vault.library.add(lib / "Jobs" / "1042" / tool / "x.sldprt")
    assert e.value.detail["rule"] == "hidden"
    with pytest.raises(PathRefusedError) as e:
        vault.library.use(nut["item"]["item"], lib / "Jobs" / "1043", to=f"parts/{tool}")
    assert e.value.detail == {"rule": "hidden", "parameter": "to"}
    assert not (lib / "Jobs" / "1043" / "parts").exists()
    settings = lib / ".solidseas" / "vault" / "vault.json"
    settings.write_text(json.dumps(dict(json.loads(settings.read_text()), skip_hidden=True)))
    vault = pdm.open(lib)
    write(lib / "Jobs" / ".1048" / "cap.sldprt", "cap")
    with pytest.raises(PathRefusedError) as e:
        vault.library.add(lib / "Jobs" / ".1048" / "cap.sldprt")
    assert e.value.detail["rule"] == "hidden"
    with pytest.raises(PathRefusedError):
        vault.library.use(nut["item"]["item"], lib / "Jobs" / "1043", to=".old")
    assert not (lib / "Library" / "cap.sldprt").exists() and not (lib / "Jobs" / "1043" / ".old").exists()


def test_updates_read_each_item_s_versions_once(lib, used, monkeypatch):
    """Listing the copies numbers each item's versions once, not once per copy, so the
    Library window opens as quickly with a thousand copies as with ten."""
    vault, _r = used
    for job in ("1043", "1044", "1045"):
        vault.library.use("SS-00001", lib / "Jobs" / job, to="parts")
    write(lib / "Library" / "bolt.sldprt", "bolt two")
    bump(lib / "Library" / "bolt.sldprt")
    vault.checkin([lib / "Library"], "bolt two")
    reads: list[str] = []
    real = pdm.VaultStore.snapshots
    monkeypatch.setattr(
        pdm.VaultStore, "snapshots", lambda self, path: reads.append(path) or real(self, path)
    )
    up = vault.library.updates(all_links=True)
    assert len(up["links"]) == 4 and {(r["number"], r["newest_number"]) for r in up["links"]} == {(1, 2)}
    assert len(reads) == 1
    reads.clear()
    listed = vault.library.list()["items"]
    assert [(i["copies"], i["projects"], i["version"]["number"]) for i in listed] == [(4, 4, 2)]
    assert len(reads) == 1


def test_update_never_touches_a_file_it_did_not_copy(lib, used):
    vault, _r = used
    write(lib / "Library" / "bolt.sldprt", "bolt two")
    vault.library.update(lib / "Jobs" / "1046", "SS-00001")
    assert (lib / "Jobs" / "1042" / "bolt.sldprt").read_bytes() == b"bolt one"  # the item's source


def test_malformed_records_are_skipped(lib, used):
    vault, _r = used
    items = lib / ".solidseas" / "vault" / "library" / "items"
    links = lib / ".solidseas" / "vault" / "library" / "links"
    (link,) = links.iterdir()
    good = json.loads(link.read_bytes())
    (items / "SS-00002.json").write_bytes(b"{broken")
    (items / "X.json").write_text(
        json.dumps({**json.loads((items / "SS-00001.json").read_bytes()), "item": "Y"})
    )
    bad = dict(good, path="Jobs/other/bolt.sldprt")  # not inside its project
    (links / "29990101T000000000000Z-ffffffffffff.json").write_text(json.dumps(bad))
    (links / "29990101T000000000000Z-eeeeeeeeeeee.json").write_text(json.dumps(dict(good, how="magic")))
    assert [i.id for i in vault.library.items()] == ["SS-00001"]
    assert [link.id for link in vault.library.links()] == [good["id"]]
    assert parse_link(link.read_bytes(), "20000101T000000000000Z-" + good["id"] + ".json") is None
    assert parse_item(b"[]", "SS-00001.json") is None


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need a privilege on Windows")
def test_links_are_never_written_through(lib, used, tmp_path):
    vault, _r = used
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, lib / "Jobs" / "1043" / "linked")
    with pytest.raises(LinkRefusedError):
        vault.library.use("SS-00001", lib / "Jobs" / "1043", to="linked")
    assert list(outside.iterdir()) == []
    os.symlink(outside / "x.sldprt", lib / "Jobs" / "1043" / "bolt.sldprt")
    with pytest.raises(OutputRefusedError):
        vault.library.use("SS-00001", lib / "Jobs" / "1043")
    assert not (outside / "x.sldprt").exists()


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


def test_every_library_action_as_json(capsys, lib):
    code, env = run(capsys, "pdm", "library", "candidates", str(lib))
    data = check(env, "pdm_result")
    assert code == 0 and data["action"] == "library_candidates"
    assert data["library_candidates"]["total"] == 2 and data["status"] is None
    code, env = run(
        capsys, "pdm", "library", "add", str(lib / "Jobs" / "1042" / "bolt.sldprt"), "-d", "M6 bolt"
    )
    data = check(env, "pdm_result")["library_add"]
    assert code == 0 and data["item"]["item"] == "SS-00001"
    code, env = run(capsys, "pdm", "library", "use", "SS-00001", str(lib / "Jobs" / "1043"), "--to", "hw")
    data = check(env, "pdm_result")["library_use"]
    assert code == 0 and data["path"] == "Jobs/1043/hw/bolt.sldprt"
    code, env = run(capsys, "pdm", "library", "list", str(lib))
    data = check(env, "pdm_result")["library_list"]
    assert code == 0 and data["items"][0]["copies"] == 1
    write(lib / "Library" / "bolt.sldprt", "bolt two")
    code, env = run(capsys, "pdm", "library", "updates", str(lib))
    data = check(env, "pdm_result")["library_updates"]
    assert code == 0 and [r["behind"] for r in data["links"]] == [True]
    code, env = run(capsys, "pdm", "library", "update", str(lib / "Jobs" / "1043"), "SS-00001")
    data = check(env, "pdm_result")["library_update"]
    assert code == 0 and data["copies"][0]["written"]
    code, env = run(capsys, "pdm", "library", "use", "SS-00001", str(lib / "Jobs" / "1043"), "--to", "hw")
    assert code != 0 and check(env, "error")["code"] == "output_refused"


def test_library_plain_words(capsys, lib):
    assert cli.main(["pdm", "library", "candidates", str(lib)]) == 0
    out = capsys.readouterr().out
    assert "3 projects" in out and "Jobs/1044/bolt copy.sldprt" in out
    assert cli.main(["pdm", "library", "add", str(lib / "Jobs" / "1042" / "bolt.sldprt"), "-d", "M6"]) == 0
    assert "SS-00001" in capsys.readouterr().out
    assert cli.main(["pdm", "library", "use", "SS-00001", str(lib / "Jobs" / "1043")]) == 0
    assert "copied SS-00001 v1 to Jobs/1043/bolt.sldprt" in capsys.readouterr().out
    assert cli.main(["pdm", "library", "list", str(lib)]) == 0
    assert "SS-00001" in capsys.readouterr().out
    assert cli.main(["pdm", "library", "updates", str(lib)]) == 0
    assert "every copy is up to date" in capsys.readouterr().out


# --------------------------------------------------------------------------- edits
def test_edit_changes_the_description_and_the_number_and_keeps_the_old_one(lib, used):
    vault, _r = used
    items = lib / ".solidseas" / "vault" / "library" / "items"
    record = (items / "SS-00001.json").read_bytes()
    r = vault.library.edit("SS-00001", description="M6 x 20 bolt")
    assert r["changed"] and r["from"] == {"item": "SS-00001", "description": "M6 bolt"}
    assert r["item"]["item"] == "SS-00001" and r["item"]["description"] == "M6 x 20 bolt"
    assert r["item"]["aliases"] == [] and r["item"]["edited_utc"] is not None
    r = vault.library.edit("ss-00001", number="BOLT-M6")
    assert r["item"]["item"] == "BOLT-M6" and r["item"]["aliases"] == ["SS-00001"]
    assert r["item"]["description"] == "M6 x 20 bolt"
    assert (items / "SS-00001.json").read_bytes() == record  # the item record is never rewritten
    (item,) = vault.library.items()
    assert (item.id, item.first, item.numbers) == ("BOLT-M6", "SS-00001", ("BOLT-M6", "SS-00001"))
    # the link made under the old number still finds its item, by either number
    assert vault.library.item("SS-00001").id == vault.library.item("bolt-m6").id == "BOLT-M6"
    (row,) = vault.library.list()["items"]
    assert row["item"] == "BOLT-M6" and row["copies"] == 1
    assert vault.library.updates(all_links=True)["links"][0]["item"] == "BOLT-M6"
    write(lib / "Library" / "bolt.sldprt", "bolt two")
    bump(lib / "Library" / "bolt.sldprt")
    up = vault.library.update(lib / "Jobs" / "1046", "SS-00001")
    assert up["copies"][0]["written"] and up["item"]["item"] == "BOLT-M6"
    # the old number is never given to another item, and a number taken is refused
    vault.library.add(lib / "Jobs" / "1043" / "washer.sldprt", description="washer")
    assert [i.id for i in vault.library.items()] == ["BOLT-M6", "SS-00002"]
    with pytest.raises(OutputRefusedError) as e:
        vault.library.add(lib / "Jobs" / "1045" / "bracket.sldprt", "ss-00001")
    assert e.value.detail["rule"] == "item_exists"
    for taken in ("SS-00001", "bolt-m6"):
        with pytest.raises(OutputRefusedError) as e:
            vault.library.edit("SS-00002", number=taken)
        assert e.value.detail["rule"] == "item_exists"
    # an item may take back a number it had
    r = vault.library.edit("BOLT-M6", number="SS-00001")
    assert r["item"]["item"] == "SS-00001" and r["item"]["aliases"] == ["BOLT-M6"]
    assert not vault.library.edit("SS-00001", description="M6 x 20 bolt")["changed"]
    for bad in ({}, {"number": "bad name/"}, {"description": "two\nlines"}):
        with pytest.raises(InvalidArgumentError):
            vault.library.edit("SS-00001", **bad)
    with pytest.raises(InvalidArgumentError) as e:
        vault.library.edit("SS-99999", description="x")
    assert e.value.detail["rule"] == "unknown_item"


def test_malformed_and_conflicting_edits_are_skipped(lib, used):
    from solidseas.pdm.library import parse_edit

    vault, _r = used
    vault.library.add(lib / "Jobs" / "1043" / "washer.sldprt", description="washer")
    vault.library.edit("SS-00001", number="BOLT")
    edits = lib / ".solidseas" / "vault" / "library" / "edits"
    (good,) = edits.iterdir()
    obj = json.loads(good.read_bytes())
    later = "29990101T000000000000Z"

    def put(ident: str, **change) -> None:
        when = "2999-01-01T00:00:00.000000Z"
        record = {**obj, "id": ident, "when_utc": when, **change}
        (edits / f"{later}-{ident}.json").write_text(json.dumps(record))

    put("aaaaaaaaaaaa", item="SS-00002", number="BOLT")  # a number another item has
    put("bbbbbbbbbbbb", item="SS-00002", number="SS-00001")  # or had
    put("cccccccccccc", item="SS-77777", number="FREE")  # no such item
    put("dddddddddddd", item="SS-00002", description="x" * 2000)  # too long
    put("eeeeeeeeeeee", item="SS-00002", number="..")  # not a number
    (edits / f"{later}-ffffffffffff.json").write_bytes(b"{broken")
    assert {i.id: i.description for i in vault.library.items()} == {"BOLT": "M6 bolt", "SS-00002": "washer"}
    assert len(vault.library.edits()) == 4  # three that hold up but are skipped, and the first
    assert parse_edit(good.read_bytes(), "20000101T000000000000Z-" + obj["id"] + ".json") is None


def test_edit_on_the_command_line(capsys, lib):
    assert cli.main(["pdm", "library", "add", str(lib / "Jobs" / "1042" / "bolt.sldprt"), "-d", "M6"]) == 0
    capsys.readouterr()
    argv = ["pdm", "library", "edit", "SS-00001", str(lib), "--number", "B-1", "-d", "M6 bolt"]
    code, env = run(capsys, *argv)
    data = check(env, "pdm_result")
    assert code == 0 and data["action"] == "library_edit"
    edit = data["library_edit"]
    assert edit["item"]["item"] == "B-1" and edit["from"]["item"] == "SS-00001" and edit["changed"]
    code, env = run(capsys, "pdm", "library", "list", str(lib))
    assert check(env, "pdm_result")["library_list"]["items"][0]["aliases"] == ["SS-00001"]
    assert cli.main(["pdm", "library", "edit", "SS-00001", str(lib), "-d", "M6 x 20 bolt"]) == 0
    assert "B-1: M6 x 20 bolt" in capsys.readouterr().out
    assert cli.main(["pdm", "library", "edit", "B-1", str(lib), "--number", "B-2"]) == 0
    assert "library item B-1 is B-2 now (B-1 still finds it)" in capsys.readouterr().out
    code, env = run(capsys, "pdm", "library", "edit", "B-2", str(lib))
    assert code != 0 and check(env, "error")["code"] == "invalid_argument"


def test_library_actions_take_their_path_after_the_options(capsys, lib, monkeypatch):
    """PATH may come after the options, as it may before them."""
    assert cli.main(["pdm", "library", "add", str(lib / "Jobs" / "1042" / "bolt.sldprt"), "-d", "M6"]) == 0
    capsys.readouterr()
    monkeypatch.chdir(lib.parent)  # the default PATH, ".", is not in the library
    code, env = run(capsys, "pdm", "library", "edit", "SS-00001", "-d", "M6 bolt", str(lib))
    assert code == 0 and check(env, "pdm_result")["library_edit"]["item"]["description"] == "M6 bolt"
    code, env = run(capsys, "pdm", "library", "edit", "SS-00001", "--number", "B-1", str(lib), "-d", "M6")
    edit = check(env, "pdm_result")["library_edit"]
    assert code == 0 and (edit["item"]["item"], edit["item"]["description"]) == ("B-1", "M6")
    code, env = run(capsys, "pdm", "library", "updates", "--all", str(lib))
    assert code == 0 and check(env, "pdm_result")["action"] == "library_updates"
    code, env = run(capsys, "pdm", "library", "edit", "B-1", "-d", "x", str(lib), "extra")
    assert code == 2 and check(env, "error")["reader_message"] == "unrecognized arguments: extra"


def test_update_leaves_a_copy_saved_while_it_was_stored(lib, used, monkeypatch):
    vault, _r = used
    copy = lib / "Jobs" / "1046" / "bolt.sldprt"
    write(lib / "Library" / "bolt.sldprt", "bolt two")
    real = vault.store.add

    def add_then_save(path, *args, **kwargs):  # a save that lands just after the copy was read
        result = real(path, *args, **kwargs)
        if os.fspath(path) == str(copy) and copy.read_bytes() == b"bolt one":
            write(copy, "saved meanwhile, longer")
        return result

    monkeypatch.setattr(vault.store, "add", add_then_save)
    with pytest.raises(BusyError):
        vault.library.update(lib / "Jobs" / "1046", "SS-00001")
    assert copy.read_text() == "saved meanwhile, longer"


def test_update_writes_only_files_the_vault_tracks(lib, used):
    vault, _r = used
    links = lib / ".solidseas" / "vault" / "library" / "links"
    (link,) = links.iterdir()
    good = json.loads(link.read_bytes())
    notes = lib / "Jobs" / "1046" / "notes.txt"  # in the project, but not a file the vault tracks
    write(notes, "bolt one")
    record = dict(good, id="ffffffffffff", path="Jobs/1046/notes.txt", when_utc="2999-01-01T00:00:00.000000Z")
    (links / "29990101T000000000000Z-ffffffffffff.json").write_text(json.dumps(record))
    write(lib / "Library" / "bolt.sldprt", "bolt two")
    vault.library.update(lib / "Jobs" / "1046", "SS-00001")
    assert notes.read_text() == "bolt one"
    assert (lib / "Jobs" / "1046" / "bolt.sldprt").read_bytes() == b"bolt two"
