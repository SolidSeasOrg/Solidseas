"""Garbled file names (``docs/PDM.md`` 10): ``solidseas pdm names`` finding names a code
page mix-up garbled, reading them back only through exact round trips, and writing the
plan ``pdm rename --plan`` takes. Every garbled name here is made up and made by the
very round trip it is read back through; no real file name is used."""

import json
import os
import sys

import pytest

from jsonschema_subset import validate
from solidseas import cli, model, pdm
from solidseas.errors import InvalidArgumentError, OutputRefusedError
from solidseas.pdm import names
from solidseas.pdm.names import _decode, judge


def garble(name: str, written: str, read: str) -> str:
    """``name``'s bytes in the code page ``written``, read as the code page ``read``."""
    return _decode(name.encode(written), read)


def write(path, data: str = "content") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8")


def run(capsys, *argv) -> tuple[int, dict]:
    code = cli.main([*argv, "--json"])
    out, err = capsys.readouterr()
    assert err == "", err
    env = json.loads(out)
    assert validate(env, model.envelope_schema(env["kind"]), strict=True) == []
    return code, env


PAIRS = [(w, r) for w, r in names.READINGS]


# --------------------------------------------------------------------------- one name
@pytest.mark.parametrize("written,read", PAIRS)
@pytest.mark.parametrize("word", ["Корпус", "Сборка 2", "Вал-шестерня", "Крышка", "Кронштейн"])
def test_each_round_trip_reads_back_the_name(word, written, read):
    try:
        g = garble(word + ".SLDPRT", written, read)
    except UnicodeDecodeError:
        pytest.skip("those bytes are no text in that code page")
    f = judge(g)
    assert f is not None and f.status == "recovered", (g, f)
    assert f.recovered == word + ".SLDPRT"
    assert f.chosen is not None and f.chosen.text == f.recovered
    assert f.chosen_by in names.CHOSEN_BY


def test_a_name_and_its_garbled_forms_are_valid_unicode():
    # The garbling happened before the name reached Windows: what is on disk is valid
    # UTF-16 made of the wrong characters, and both forms are shown.
    g = garble("Деталь.SLDPRT", "cp866", "cp437")
    assert g == "äÑΓá½∞.SLDPRT"
    g.encode("utf-16-le")  # no lone surrogate
    data = judge(g).data()
    assert data["name"] == g and data["name_escaped"] == "\\u00e4\\u00d1\\u0393\\u00e1\\u00bd\\u221e.SLDPRT"
    assert data["recovered"] == "Деталь.SLDPRT"
    assert data["recovered_escaped"] == "\\u0414\\u0435\\u0442\\u0430\\u043b\\u044c.SLDPRT"
    assert data["reading"] == "cp866 read as cp437" and data["chosen_by"] == "only_reading"


@pytest.mark.parametrize(
    "name",
    [
        "Bracket.SLDPRT",  # ASCII
        "Деталь.SLDPRT",  # Cyrillic as it should be
        "Größe.SLDPRT",  # accented Latin: every reading mixes scripts in a word
        "Café 2.SLDASM",
        "Ñandú.step",
    ],
)
def test_names_that_are_not_garbled_are_not_listed(name):
    assert judge(name) is None


def test_a_utf8_reading_wins_over_the_same_bytes_garbled_twice():
    g = garble("Корпус.SLDPRT", "utf-8", "cp1252")
    f = judge(g)
    texts = {r.text for r in f.readings if r.plausible}
    assert "Корпус.SLDPRT" in texts and len(texts) == 2  # the other is cp1251 read as cp1252
    assert f.recovered == "Корпус.SLDPRT" and f.chosen_by == "utf8"


def test_letter_case_decides_between_two_readings():
    g = garble("Ящик.SLDPRT", "cp866", "cp437")
    f = judge(g)
    assert {r.text for r in f.readings if r.plausible} == {"Ящик.SLDPRT", "џйЁЄ.SLDPRT"}
    assert f.recovered == "Ящик.SLDPRT" and f.chosen_by == "letter_case"


def test_a_name_with_two_natural_readings_is_ambiguous_alone():
    g = garble("Деталь.SLDPRT", "cp1251", "cp1252")
    f = judge(g)
    assert f.status == "unrecoverable" and f.reason == "ambiguous" and f.recovered is None
    assert f.data()["candidates"] == ["Деталь.SLDPRT", "ОЖХЕЙБ.SLDPRT"]


def test_a_name_with_no_exact_round_trip_is_unrecoverable():
    # Characters of cp437 (Γ) and cp1252 (€) together: no single code page holds both.
    f = judge("äÑΓ€½.SLDPRT")
    assert f.status == "unrecoverable" and f.reason == "no_round_trip" and f.readings == []


def test_a_name_whose_round_trips_are_not_names_is_unrecoverable():
    f = judge("░▒▓.SLDPRT")  # box-drawing shades
    assert f.status == "unrecoverable" and f.reason == "implausible"
    assert f.readings and not any(r.plausible for r in f.readings)


def test_a_name_that_is_not_unicode_is_unrecoverable():
    f = judge("\udcff\udcfe.SLDPRT")  # undecodable bytes as a POSIX file system gives them
    assert f.status == "unrecoverable" and f.reason == "not_unicode"


def test_plausible_names():
    assert names.plausible("Деталь 2-1 (копия).SLDPRT")
    assert names.plausible("Болт М8 «ГОСТ».SLDPRT")
    assert not names.plausible("Детаl.SLDPRT")  # a word of two scripts
    assert not names.plausible("Дет«аль.SLDPRT")  # « right after a letter
    assert not names.plausible("a░b")
    assert not names.plausible("\U00020000.SLDPRT")  # past the Basic Multilingual Plane


# --------------------------------------------------------------------------- a library
@pytest.fixture
def lib(tmp_path):
    root = tmp_path / "CAD"
    (root / "Library").mkdir(parents=True)
    pdm.init(root)
    return root


def test_other_names_decide_an_ambiguous_one(lib):
    folder = lib / "Jobs" / "A"
    for word in ("Корпус", "Крышка", "Деталь"):
        write(folder / (garble(word, "cp1251", "cp1252") + ".SLDPRT"))
    data = names.garbled_names(pdm.open(lib), folder)
    by = {f["recovered"]: f for f in data["findings"]}
    assert set(by) == {"Корпус.SLDPRT", "Крышка.SLDPRT", "Деталь.SLDPRT"}
    assert by["Деталь.SLDPRT"]["chosen_by"] == "other_names"
    assert by["Деталь.SLDPRT"]["reading"] == "cp1251 read as cp1252"
    assert data["counts"] == {"recovered": 3, "unrecoverable": 0, "planned": 3}


def test_conflicts_are_reported_and_not_planned(lib):
    folder = lib / "Jobs" / "B"
    write(folder / (garble("Деталь", "cp866", "cp437") + ".SLDPRT"))
    write(folder / "деталь.sldprt")  # the recovered name, in another case, is taken
    write(folder / (garble("Крышка", "cp866", "cp437") + ".SLDPRT"))
    write(folder / (garble("Крышка", "utf-8", "cp1252") + ".SLDPRT"))  # recovers to the same name
    data = names.garbled_names(pdm.open(lib), folder)
    got = {f["name"]: (f["recovered"], f["conflict"], f["planned"]) for f in data["findings"]}
    assert got[garble("Деталь", "cp866", "cp437") + ".SLDPRT"] == ("Деталь.SLDPRT", "exists", False)
    assert got[garble("Крышка", "cp866", "cp437") + ".SLDPRT"] == ("Крышка.SLDPRT", "duplicate", False)
    assert got[garble("Крышка", "utf-8", "cp1252") + ".SLDPRT"] == ("Крышка.SLDPRT", "duplicate", False)
    assert data["counts"]["planned"] == 0


def test_folders_and_untracked_files_are_reported_not_planned(lib):
    folder = lib / "Jobs" / garble("Сборка", "cp866", "cp437")
    write(folder / (garble("Плита", "cp866", "cp437") + ".SLDPRT"))
    write(folder / (garble("Заметки", "cp866", "cp437") + ".txt"))
    data = names.garbled_names(pdm.open(lib))
    got = {f["recovered"]: (f["kind"], f["tracked"], f["planned"]) for f in data["findings"]}
    assert got == {
        "Сборка": ("folder", False, False),
        "Плита.SLDPRT": ("file", True, True),
        "Заметки.txt": ("file", False, False),
    }
    assert data["scope"] == "" and data["looked_at"] == 5  # Library, Jobs, the folder and two files


def test_names_never_change_the_library(lib):
    folder = lib / "Jobs" / "C"
    write(folder / (garble("Деталь", "cp866", "cp437") + ".SLDPRT"))
    before = sorted(p.relative_to(lib).as_posix() for p in lib.rglob("*"))
    names.garbled_names(pdm.open(lib))
    assert sorted(p.relative_to(lib).as_posix() for p in lib.rglob("*")) == before


@pytest.mark.skipif(sys.platform == "win32", reason="a link needs privileges on Windows")
def test_names_follow_no_link(lib, tmp_path):
    outside = tmp_path / "outside"
    write(outside / (garble("Деталь", "cp866", "cp437") + ".SLDPRT"))
    (lib / "Jobs").mkdir()
    os.symlink(outside, lib / "Jobs" / "linked")
    data = names.garbled_names(pdm.open(lib))
    assert data["findings"] == []


# --------------------------------------------------------------------------- the plan
def test_plan_round_trip(tmp_path):
    rows = [
        {"path": "Jobs/A/x.SLDPRT", "new_name": "Деталь.SLDPRT", "reading": "cp866 read as cp437"},
        {"path": "Jobs/A/y.SLDPRT", "new_name": "-Крышка.SLDPRT", "reading": ""},  # a formula's first sign
        {"path": "Jobs/A/z, 1.SLDPRT", "new_name": 'Вал "1".SLDPRT', "reading": ""},
    ]
    target = tmp_path / "plan.csv"
    assert names.write_plan(target, rows) == str(target)
    raw = target.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw
    assert "'-Крышка.SLDPRT" in raw.decode("utf-8-sig")
    assert names.read_plan(target) == [(r["path"], r["new_name"]) for r in rows]
    with pytest.raises(OutputRefusedError):
        names.write_plan(target, rows)
    assert [p.name for p in tmp_path.iterdir()] == ["plan.csv"]


@pytest.mark.parametrize(
    "content,why",
    [
        (b"", "empty"),
        (b"file,name\r\na,b\r\n", "the first row must name"),
        (b"path,new_name\r\n", "no rows"),
        (b"path,new_name\r\na.SLDPRT,\r\n", "no path or no new_name"),
        (b"path,new_name\r\n\xff\xfe,b\r\n", "not UTF-8"),
    ],
)
def test_a_bad_plan_is_refused(tmp_path, content, why):
    p = tmp_path / "plan.csv"
    p.write_bytes(content)
    with pytest.raises(InvalidArgumentError, match=why):
        names.read_plan(p)


def test_the_plan_takes_extra_columns_in_any_order(tmp_path):
    p = tmp_path / "plan.csv"
    p.write_text("note,New_Name,PATH\r\nx,Деталь.SLDPRT,Jobs/a.SLDPRT\r\n\r\n", encoding="utf-8")
    assert names.read_plan(p) == [("Jobs/a.SLDPRT", "Деталь.SLDPRT")]


# --------------------------------------------------------------------------- the command
def test_names_command_json_and_plan(capsys, lib, tmp_path):
    folder = lib / "Jobs" / "D"
    garbled = garble("Основание", "cp866", "cp437") + ".SLDPRT"
    lost = "äÑΓ€½.SLDPRT"
    write(folder / garbled)
    write(folder / lost)
    plan = tmp_path / "out" / "plan.csv"
    plan.parent.mkdir()
    code, env = run(capsys, "pdm", "names", str(lib), "--write-plan", str(plan))
    assert code == 0 and env["kind"] == "pdm_result"
    data = env["data"]["names"]
    assert env["data"]["action"] == "names"
    assert {f["name"]: f["status"] for f in data["findings"]} == {
        garbled: "recovered",
        lost: "unrecoverable",
    }
    assert data["plan"] == {"path": str(plan), "rows": 1}
    assert names.read_plan(plan) == [("Jobs/D/" + garbled, "Основание.SLDPRT")]


def test_names_command_text_shows_both_forms(capsys, lib):
    folder = lib / "Jobs" / "E"
    garbled = garble("Основание", "cp866", "cp437") + ".SLDPRT"
    write(folder / garbled)
    # Alone, or beside names garbled another way, this one has two readings to choose from.
    write(lib / "Jobs" / "F" / (garble("Деталь", "cp1251", "cp1252") + ".SLDPRT"))
    write(lib / "Jobs" / "F" / (garble("Шкив", "utf-8", "cp1252") + ".SLDPRT"))
    assert cli.main(["pdm", "names", str(folder)]) == 0
    out = capsys.readouterr().out
    assert garbled in out and "Основание.SLDPRT" in out and "cp866 read as cp437" in out
    assert names._escaped(garbled) in out and "the only plausible reading" in out
    assert "1 recovered, 0 cannot be recovered, 1 to rename" in out
    assert cli.main(["pdm", "names", str(lib / "Jobs" / "F")]) == 0
    out = capsys.readouterr().out
    assert "several readings are plausible" in out
    assert "could be   ОЖХЕЙБ.SLDPRT" in out and "could be   Деталь.SLDPRT" in out
    assert "1 recovered, 1 cannot be recovered, 1 to rename" in out
