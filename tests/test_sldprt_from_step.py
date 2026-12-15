"""A SOLIDWORKS part of a STEP file's one solid, written by SolidSeas with no SOLIDWORKS
(SolidSeas-d0d4.4): solidseas.nativewrite.fromstep, the native backend's pair, the CLI."""

from __future__ import annotations

import datetime
import json
import os

import pytest

import p21_writers as W
from solidseas import cli, convert, open_document
from solidseas.errors import UnsupportedOperationError
from solidseas.formats import open_any
from solidseas.nativewrite.fromstep import step_part

AP203 = "CONFIG_CONTROL_DESIGN"


def _file(items, **kw) -> bytes:
    f, _ids = W.part_file(items, **kw)
    return f.bytes()


def _part(data: bytes, name: str = "bracket.step", **kw):
    with open_any(data, name=name) as doc:
        return step_part(doc, **kw)


def _read(blob: bytes, name: str = "bracket"):
    with open_document(blob, name=name + ".sldprt") as d:
        return d.doc_type, [(b.body_type, b.source, b.feature) for b in d.parasolid().bodies]


def test_a_step_box_becomes_a_part_whose_one_feature_is_the_imported_body():
    p = _part(W.box_file())
    assert _read(p.data) == ("part", [("solid", "local-bodies", "bracket.step<1>")])
    r = p.report
    assert (r["solids"], r["sheets"], r["faces"], r["file_name"]) == (1, 0, 6, "bracket.step")
    assert r["box_m"] == [[0.0, 0.0, 0.0], [0.01, 0.02, 0.03]]  # exact, from the vertices
    assert (r["schema"], r["recorded_as"]) == ("AP214", "STEP AP203")


def test_a_step_file_of_any_schema_is_recorded_as_an_ap203_import():
    for schema, variant in ((AP203, "AP203"), ("AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF", "AP242")):
        p = _part(_file(lambda f: [W.box_brep(f)], schema=schema))
        assert (p.report["schema"], p.report["recorded_as"]) == (variant, "STEP AP203")
        assert _read(p.data)[0] == "part"


def test_a_curved_body_is_boxed_past_its_edges():
    p = _part(_file(lambda f: [W.cylinder_brep(f, r=5.0, h=20.0)]))
    (lo, hi) = p.report["box_m"]
    for side in (-lo[0], hi[0], -lo[1], hi[1]):  # it holds the surface, at most a chord loose
        assert 0.005 <= side <= 0.005 + 1e-4
    assert (lo[2], hi[2]) == pytest.approx((0.0, 0.02))
    assert _read(p.data)[1] == [("solid", "local-bodies", "bracket.step<1>")]


def test_the_part_keeps_the_file_name_alone_and_its_last_write_time(tmp_path):
    folder = tmp_path / "private folder"
    folder.mkdir()
    src = folder / "Bracket A.STEP"
    src.write_bytes(W.box_file())
    when = datetime.datetime(2026, 3, 1, 8, 30, 15, 250000, tzinfo=datetime.UTC)
    os.utime(src, (when.timestamp(), when.timestamp()))
    with open_any(str(src)) as doc:
        p = step_part(doc)
    assert (p.report["file_name"], p.report["modified"]) == ("Bracket A.STEP", "2026-03-01T08:30:15.250000Z")
    for text in (str(folder), "private folder"):
        assert text.encode() not in p.data and text.encode("utf-16-le") not in p.data
    with open_document(p.data, name="Bracket A.sldprt") as d:
        report = d.path_report()
    assert report.complete and report.paths == () and report.hosts == ()
    # a file read from memory is named for the stem it was given, and is dated now
    q = _part(W.box_file(), name="memory.step", modified=when.replace(tzinfo=None))
    assert (q.report["file_name"], q.report["modified"]) == ("memory.step", "2026-03-01T08:30:15.250000Z")


def test_the_part_keeps_the_step_products_texts():
    p = _part(_file(lambda f: [W.box_brep(f)], name="Shaft collar"))
    with open_document(p.data, name="bracket.sldprt") as d:
        values = {pr.value for pr in d.properties}
    assert {"Shaft collar", "NOT_KNOWN", "design"} <= values


@pytest.mark.parametrize(
    "items, said",
    [
        (lambda f: [W.box_brep(f, name="a"), W.box_brep(f, origin=(20, 0, 0), name="b")], "2 solid bodies"),
        (lambda f: [W.box_brep(f), W.cornered_square_sheet(f)], "1 surface body"),
    ],
    ids=["two solids", "a sheet beside"],
)
def test_anything_but_one_solid_is_refused(items, said):
    with pytest.raises(UnsupportedOperationError) as exc:
        _part(_file(items))
    assert exc.value.detail["rule"] == "one_solid" and said in str(exc.value)


def test_a_file_that_is_not_step_is_refused():
    with open_any(W.box_file(), name="b.step") as step:
        from solidseas.parasolid import model_parasolid

        xb = model_parasolid(step).x_b()
    with open_any(xb, name="b.x_b") as doc, pytest.raises(UnsupportedOperationError) as exc:
        step_part(doc)
    assert exc.value.detail["rule"] == "model_file"


def test_the_engine_converts_a_step_file_to_a_part_without_solidworks(tmp_path):
    src = tmp_path / "bracket.step"
    src.write_bytes(W.box_file())
    result = convert.convert(src, tmp_path / "bracket.sldprt", "sldprt")
    assert (result.format, result.backend) == ("solidworks", "native")
    assert _read((tmp_path / "bracket.sldprt").read_bytes())[0] == "part"
    data = convert.backend("native").convert_bytes(W.box_file(), "step", "solidworks", name="held")
    assert data.report["file_name"] == "held.step" and _read(data.data, "held")[0] == "part"


def test_the_cli_converts_a_step_file_to_a_part(tmp_path, capsys):
    (tmp_path / "in").mkdir()
    src = tmp_path / "in" / "bracket.step"
    src.write_bytes(W.box_file())
    out = tmp_path / "out"
    out.mkdir()
    assert cli.main(["--json", "convert", str(src), "--format", "sldprt", "-o", str(out)]) == 0
    said = json.loads(capsys.readouterr().out)
    written = out / "bracket.sldprt"
    assert written.is_file() and _read(written.read_bytes())[0] == "part"
    assert said["ok"] is True
