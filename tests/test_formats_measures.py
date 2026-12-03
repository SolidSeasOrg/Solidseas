"""A mesh file's size and volume in ``model_summary`` (``docs/API.md`` 5.16): ``info``
prints the box and the enclosed volume of an STL or a 3MF, from meshes written by code
(``tests/model_writers.py``, ``tests/mesh_writers.py``)."""

import json
import math

import pytest

import mesh_writers as mw
from jsonschema_subset import validate
from model_writers import QUARTER_Z, Item, Mesh, Scene, box, stl_ascii, stl_binary, two_object_assembly
from solidseas import cli, model
from solidseas.formats import open_model
from support import fixture_path

C, S = math.cos(math.pi / 4), math.sin(math.pi / 4)
EIGHTH_Z = ((C, -S, 0.0), (S, C, 0.0), (0.0, 0.0, 1.0))  # 45 degrees about Z


def _info(capsys, path) -> dict:
    code = cli.main(["info", str(path), "--json"])
    out, err = capsys.readouterr()
    assert code == 0 and err == ""
    env = json.loads(out)
    assert env["kind"] == "model_summary"
    assert validate(env, model.envelope_schema("model_summary"), strict=True) == []
    return env["data"]["measures"]


def _measures(data: bytes, name: str, **kwargs) -> dict:
    with open_model(data, name=name) as doc:
        summary = model.build_model_summary(doc, include=("measures",), **kwargs)
    assert validate(model.envelope("model_summary", summary), model.envelope_schema("model_summary")) == []
    return summary


def _approx(values, expected):
    return list(values) == pytest.approx(list(expected), abs=1e-4)


def test_a_binary_stl_gives_its_box_and_volume(tmp_path, capsys):
    path = tmp_path / "block.stl"
    path.write_bytes(stl_binary(box(10, 20, 30, origin=(-5.0, 0.0, 2.0))))
    m = _info(capsys, path)
    assert m["measured"] and m["reason"] is None and m["closed"] and m["complete"]
    assert _approx(m["box_mm"]["min"], (-5, 0, 2)) and _approx(m["box_mm"]["max"], (5, 20, 32))
    assert _approx(m["box_mm"]["size"], (10, 20, 30))
    assert m["volume_mm3"] == pytest.approx(6000.0, rel=1e-6)
    assert cli.main(["info", str(path)]) == 0
    out = capsys.readouterr().out
    assert "size:            10.000 x 20.000 x 30.000 mm" in out
    assert "bounds:          from (-5.000, 0.000, 2.000) to (5.000, 20.000, 32.000) mm" in out
    assert "volume:          6,000.000 mm3, 6.000 cm3\n" in out


def test_the_solidworks_stl_fixture_measures_as_its_box():
    with open_model(fixture_path("o02_boxA.STL")) as doc:
        m = model.build_model_summary(doc, include=("measures",))["measures"]
    assert m["measured"] and m["closed"] and m["volume_mm3"] == pytest.approx(6000.0, rel=1e-6)


def test_several_solids_in_one_stl_add_up_and_share_one_box():
    scene = two_object_assembly()
    for data in (stl_binary(scene), stl_ascii(scene)):
        m = _measures(data, "a.stl")["measures"]
        assert m["closed"] and m["volume_mm3"] == pytest.approx(20000.0, rel=1e-6)
        assert _approx(m["box_mm"]["min"], (0, 0, 0)) and _approx(m["box_mm"]["max"], (50, 80, 30))


def test_a_3mf_measures_what_its_build_places(tmp_path, capsys):
    """Each item placed, turned a quarter (corners suffice) or an eighth (every vertex
    is turned) about Z; volumes add once per item."""
    scene = Scene(
        [box(10, 10, 10, origin=(-5.0, -5.0, 0.0))],
        [
            Item(0, translation_mm=(0.0, 0.0, 0.0)),
            Item(0, QUARTER_Z, (100.0, 0.0, 0.0)),
            Item(0, EIGHTH_Z, (0.0, 100.0, 0.0)),
        ],
    )
    path = tmp_path / "plate.3mf"
    path.write_bytes(mw.threemf(scene))
    m = _info(capsys, path)
    half = 5 * math.sqrt(2)
    assert m["closed"] and m["volume_mm3"] == pytest.approx(3000.0, rel=1e-6)
    assert _approx(m["box_mm"]["min"], (-half, -5, 0)) and _approx(m["box_mm"]["max"], (105, 100 + half, 10))


def test_a_mirrored_or_scaled_item_keeps_a_positive_volume():
    mirror = ((-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    double = ((2.0, 0.0, 0.0), (0.0, 2.0, 0.0), (0.0, 0.0, 2.0))
    scene = Scene([box(1, 2, 3)], [Item(0, mirror), Item(0, double, (10.0, 0.0, 0.0))])
    m = _measures(mw.threemf(scene), "m.3mf")["measures"]
    assert m["volume_mm3"] == pytest.approx(6.0 + 48.0, rel=1e-6)
    assert _approx(m["box_mm"]["min"], (-1, 0, 0)) and _approx(m["box_mm"]["max"], (12, 4, 6))


def test_a_3mf_in_inches_is_measured_in_millimetres():
    m = _measures(mw.threemf(box(1, 2, 3), unit="inch"), "i.3mf")["measures"]
    assert _approx(m["box_mm"]["size"], (25.4, 50.8, 76.2))
    assert m["volume_mm3"] == pytest.approx(6 * 25.4**3, rel=1e-6)


def test_an_open_mesh_is_flagged_and_its_sum_still_given(tmp_path, capsys):
    whole = box(10, 10, 10)
    path = tmp_path / "open.stl"
    path.write_bytes(stl_binary(Mesh("open", whole.vertices, whole.triangles[:-1])))
    m = _info(capsys, path)
    assert m["measured"] and m["closed"] is False and m["volume_mm3"] > 0
    assert cli.main(["info", str(path)]) == 0
    assert "(the mesh is not closed, so this is not the volume of a solid)" in capsys.readouterr().out


def test_a_mesh_turned_inside_out_still_gives_its_volume():
    whole = box(10, 10, 10)
    inside_out = Mesh("in", whole.vertices, [(a, c, b) for a, b, c in whole.triangles])
    m = _measures(stl_binary(inside_out), "in.stl")["measures"]
    assert m["closed"] and m["volume_mm3"] == pytest.approx(1000.0, rel=1e-6)


def test_the_bounds_stop_the_read_and_say_why():
    data = stl_binary(box(1, 1, 1))
    m = _measures(data, "b.stl", measure_triangles=5)["measures"]
    assert (m["measured"], m["reason"], m["box_mm"], m["volume_mm3"]) == (False, "max_triangles", None, None)
    m = _measures(data, "b.stl", measure_seconds=1e-9)["measures"]
    assert (m["measured"], m["reason"]) == (False, "seconds")


def test_an_unreadable_mesh_is_a_warning_not_a_failure(tmp_path, capsys):
    path = tmp_path / "bad.stl"
    path.write_bytes(b"solid x\nfacet normal 0 0 1\nouter loop\nvertex 0 0 zero\n")
    m = _info(capsys, path)
    assert (m["measured"], m["reason"]) == (False, "unreadable")
    assert cli.main(["info", str(path)]) == 0
    out = capsys.readouterr().out
    assert "size:            not measured (unreadable)" in out and "warning: mesh_unreadable:" in out


def test_a_missing_buffer_file_is_unreadable_and_its_path_is_not_sent(tmp_path, capsys):
    data, _files = mw.gltf(box(1, 1, 1), buffer="file")  # scene.bin is left unwritten
    path = tmp_path / "s.gltf"
    path.write_bytes(data)
    m = _info(capsys, path)
    assert (m["measured"], m["reason"]) == (False, "unreadable")
    assert cli.main(["info", str(path), "--json"]) == 0
    warnings = json.loads(capsys.readouterr().out)["data"]["warnings"]
    (said,) = [w["message"] for w in warnings if w["code"] == "mesh_unreadable"]
    assert str(tmp_path) not in said and "scene.bin" not in said


def test_an_empty_mesh_has_nothing_to_measure():
    m = _measures(b"solid empty\nendsolid empty\n", "e.stl")["measures"]
    assert (m["measured"], m["reason"]) == (False, "no_triangles")


def test_measures_is_null_unless_asked_and_for_b_rep_files():
    with open_model(stl_binary(box(1, 1, 1)), name="b.stl") as doc:
        assert doc.summary()["measures"] is None
        assert doc.summary(include=model.MODEL_SUMMARY_PARTS)["measures"]["measured"]
    with open_model(fixture_path("o02_boxA.x_t")) as doc:
        assert doc.kind == "brep"
        assert doc.summary(include=model.MODEL_SUMMARY_PARTS)["measures"] is None
