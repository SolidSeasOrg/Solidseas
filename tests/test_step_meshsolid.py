"""STEP of a mesh file's triangles (``solidseas.step.meshsolid``): each closed shell a solid
of planar faces, a shell inside another a void of it, open shells sheets, coplanar
neighbouring triangles one face and points in line along an edge dropped.

Each STEP written is checked by the tests' own Part 21 checker and read back by
SolidSeas' own STEP reader, whose volume, area and faces must be the mesh's.
"""

import math

import pytest

import mesh_writers as mw
import step_support as T
from model_writers import IDENTITY, Item, Mesh, Scene, box, holed_block, stl_binary, two_object_assembly
from solidseas import cli
from solidseas.errors import NothingToExportError, NotRepresentableError, SldLimitError
from solidseas.formats import open_any
from solidseas.formats.base import open_model
from solidseas.step import step_bytes, step_model
from support import FIXTURES

BOTH = ("solid", "sheet")


def _model(data: bytes, name: str = "part.stl", **options):
    with open_model(data, name=name) as doc:
        return step_model(doc, **options)


def _back(model) -> dict:
    """The STEP of ``model``, checked and read back: its solids, sheets and faces as the
    STEP export maps it again, and its volume (mm3) and area (mm2) as the reader's
    triangles measure them."""
    data = step_bytes(model)
    check = T.file_check(data)
    assert check["problems"] == [], check["problems"]
    with open_model(data, name="back.step") as doc:
        again = step_model(doc, body_types=BOTH)
        scene = doc.scene()
    measured = [o.measures() for o in scene.objects]
    return {
        "solids": again.counts["solids"],
        "sheets": again.counts["sheets"],
        "faces": again.counts["faces"],
        "edges": again.counts["edges"],
        "vertices": again.counts["vertices"],
        "volume": sum(m["volume_m3"] for m in measured) * 1e9,
        "area": sum(m["area_m2"] for m in measured) * 1e6,
        "text": data.decode("ascii"),
    }


def _area(m: Mesh) -> float:
    total = 0.0
    p = m.vertices
    for a, b, c in m.triangles:
        u = [p[b][k] - p[a][k] for k in range(3)]
        v = [p[c][k] - p[a][k] for k in range(3)]
        cr = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        total += 0.5 * math.sqrt(sum(x * x for x in cr))
    return total


def _join(*meshes: Mesh, name: str = "part") -> Mesh:
    """One mesh of several, as one object of an STL."""
    v, t = [], []
    for m in meshes:
        base = len(v)
        v += m.vertices
        t += [(a + base, b + base, c + base) for a, b, c in m.triangles]
    return Mesh(name, v, t)


def _turned(m: Mesh) -> Mesh:
    """``m`` with every triangle facing the other way."""
    return Mesh(m.name, m.vertices, [(a, c, b) for a, b, c in m.triangles])


def holed_plate(a: float = 15.0, r: float = 5.0, h: float = 8.0, n: int = 16) -> Mesh:
    """A 2a x 2a x h plate with a round hole of radius r through it, faceted with n sides:
    the square's sides cut by the rays to the hole's corners, so each side is in triangles."""
    outer, inner = [], []
    for i in range(n):
        t = 2.0 * math.pi * i / n
        c, s = math.cos(t), math.sin(t)
        k = a / max(abs(c), abs(s))
        outer.append((k * c, k * s))
        inner.append((r * c, r * s))
    v = [(x, y, 0.0) for x, y in outer] + [(x, y, 0.0) for x, y in inner]
    v += [(x, y, h) for x, y in outer] + [(x, y, h) for x, y in inner]
    ob, ib, ot, it = 0, n, 2 * n, 3 * n
    tris = []
    for i in range(n):
        j = (i + 1) % n
        tris += [(ot + i, ot + j, it + j), (ot + i, it + j, it + i)]  # top, +z
        tris += [(ob + i, ib + j, ob + j), (ob + i, ib + i, ib + j)]  # bottom, -z
        tris += [(ob + i, ob + j, ot + j), (ob + i, ot + j, ot + i)]  # outer sides, outwards
        tris += [(ib + i, it + j, ib + j), (ib + i, it + i, it + j)]  # the hole's sides
    return Mesh("plate", v, tris)


# --------------------------------------------------------------------------- one solid
def test_a_box_is_a_solid_of_six_planar_faces():
    b = box(10, 20, 30)
    m = _model(stl_binary(b), "box.stl")
    assert m.source_format == "stl" and m.exact and not m.partial and m.name == "box"
    c = m.counts
    assert (c["solids"], c["sheets"], c["faces"], c["edges"], c["vertices"]) == (1, 0, 6, 12, 8)
    got = _back(m)
    assert (got["solids"], got["faces"], got["edges"], got["vertices"]) == (1, 6, 12, 8)
    assert got["volume"] == pytest.approx(b.volume_mm3(), rel=1e-9) == pytest.approx(6000.0)
    assert got["area"] == pytest.approx(_area(b), rel=1e-9)
    assert got["text"].count("PLANE(") == 6 and "LINE(" in got["text"]


def test_a_box_s_sides_cut_into_many_triangles_are_still_six_faces_and_twelve_edges():
    """Points along an edge where only two faces meet are dropped, from both faces."""
    m = _model(stl_binary(holed_plate()), "plate.stl")  # each side of the square cut by four rays
    c = m.counts
    # top and bottom (each with a hole), four sides, sixteen facets of the hole
    assert (c["solids"], c["faces"], c["edges"], c["vertices"]) == (1, 22, 60, 40)
    got = _back(m)
    assert (got["faces"], got["edges"], got["vertices"]) == (22, 60, 40)
    assert got["text"].count("FACE_BOUND(") == 2  # the hole's loop in the top and in the bottom
    n, r, a, h = 16, 5.0, 15.0, 8.0
    want = h * (4 * a * a - 0.5 * n * r * r * math.sin(2 * math.pi / n))
    assert got["volume"] == pytest.approx(want, rel=1e-9)


def test_a_block_with_a_square_hole_keeps_its_loops():
    b = holed_block()
    m = _model(stl_binary(b), "block.stl")
    c = m.counts
    assert (c["solids"], c["faces"], c["edges"], c["vertices"]) == (1, 10, 24, 16)
    got = _back(m)
    assert got["volume"] == pytest.approx(b.volume_mm3(), rel=1e-9)
    assert got["text"].count("FACE_BOUND(") == 2


def test_a_hollow_box_is_one_solid_with_a_void_whichever_way_its_inside_faces():
    outer, inner = box(10, 10, 10), box(4, 4, 4, origin=(3, 3, 3))
    for cavity in (_turned(inner), inner):  # as it should be (into the void), and the wrong way
        m = _model(stl_binary(_join(outer, cavity)), "hollow.stl")
        assert m.counts["solids"] == 1 and m.counts["faces"] == 12
        got = _back(m)
        assert "BREP_WITH_VOIDS" in got["text"] and got["solids"] == 1
        assert got["volume"] == pytest.approx(1000.0 - 64.0, rel=1e-9)


def test_a_ball_in_a_hollow_box_is_a_solid_of_its_own():
    outer, inner, ball = box(10, 10, 10), box(6, 6, 6, origin=(2, 2, 2)), box(2, 2, 2, origin=(4, 4, 4))
    m = _model(stl_binary(_join(outer, inner, ball)), "rattle.stl")
    assert m.counts["solids"] == 2
    got = _back(m)
    assert got["volume"] == pytest.approx(1000.0 - 216.0 + 8.0, rel=1e-9)


def test_two_boxes_side_by_side_are_two_solids():
    m = _model(stl_binary(_join(box(10, 10, 10), box(5, 5, 5, origin=(20, 0, 0)))), "two.stl")
    assert m.counts["solids"] == 2 and m.counts["faces"] == 12
    assert [b.name for b in m.bodies] == ["two", "two (2)"]
    assert _back(m)["volume"] == pytest.approx(1125.0, rel=1e-9)


def test_triangles_facing_the_wrong_way_are_turned():
    b = box(10, 20, 30)
    flipped = [(a, c, bb) if k in (1, 4, 9) else (a, bb, c) for k, (a, bb, c) in enumerate(b.triangles)]
    for mesh in (Mesh("box", b.vertices, flipped), _turned(b)):
        m = _model(stl_binary(mesh), "box.stl")
        assert m.counts["solids"] == 1 and m.counts["faces"] == 6
        assert _back(m)["volume"] == pytest.approx(6000.0, rel=1e-9)


# --------------------------------------------------------------------------- sheets and refusals
def test_an_open_mesh_is_a_sheet_written_only_when_sheets_are_asked_for():
    b = box(10, 20, 30)
    data = stl_binary(Mesh("open", b.vertices, b.triangles[2:]))  # the bottom left out
    with pytest.raises(NothingToExportError) as info:
        _model(data, "open.stl")
    assert info.value.detail["rule"] == "sheets_not_asked"
    m = _model(data, "open.stl", body_types=BOTH)
    assert (m.counts["solids"], m.counts["sheets"], m.counts["faces"]) == (0, 1, 5)
    got = _back(m)
    assert got["sheets"] == 1 and got["faces"] == 5 and "OPEN_SHELL" in got["text"]
    assert got["area"] == pytest.approx(_area(b) - 200.0, rel=1e-9)


def test_a_side_of_three_triangles_is_refused_unless_left_out():
    b = box(10, 10, 10)
    fin = Mesh("fin", [*b.vertices, (5.0, -5.0, 0.0)], [*b.triangles, (0, 1, 8)])  # on the edge 0-1
    data = stl_binary(_join(fin, box(5, 5, 5, origin=(20, 0, 0))))
    with pytest.raises(NotRepresentableError) as info:
        _model(data, "fin.stl")
    assert info.value.detail["rule"] == "non_manifold" and "more than two triangles" in str(info.value)
    # named as any refused body is, for the viewer's question and the command's --json
    assert [(x.reason, x.written, x.source) for x in info.value.bodies] == [("non_manifold", False, "mesh")]
    assert "13 triangles" in info.value.bodies[0].message
    m = _model(data, "fin.stl", allow_partial=True)
    assert m.partial and m.counts["solids"] == 1 and "left out" in m.incomplete
    assert m.counts["bodies_left_out"] == 1 and [x.written for x in m.bodies] == [True, False]
    assert any(w.code == "step_bodies_left_out" for w in m.warnings)
    assert _back(m)["volume"] == pytest.approx(125.0, rel=1e-9)


def test_the_face_limit_holds():
    with pytest.raises(SldLimitError) as info:
        _model(stl_binary(holed_plate()), "plate.stl", max_faces=10)
    assert info.value.detail["limit"] == "max_faces"


# --------------------------------------------------------------------------- every mesh format
@pytest.mark.parametrize(
    ("name", "make"),
    [
        ("scene.stl", lambda s: stl_binary(s)),
        ("scene.3mf", mw.threemf),
        ("scene.obj", lambda s: mw.obj(s, mtl=None)[0]),
        ("scene.ply", mw.ply),
        ("scene.off", mw.off),
        ("scene.gltf", lambda s: mw.gltf(s)[0]),
        ("scene.glb", lambda s: mw.gltf(s, binary=True)[0]),
        ("scene.amf", mw.amf),
    ],
)
def test_every_mesh_format_is_written_with_its_items_placed(name, make):
    """Two boxes (one turned a quarter about Z and moved) and a holed block: three solids,
    20,000 mm3, wherever the file places them."""
    scene = two_object_assembly()
    m = _model(make(scene), name)
    assert m.counts["solids"] == 3 and m.counts["faces"] == 6 + 6 + 10 and m.exact
    got = _back(m)
    assert got["solids"] == 3 and got["volume"] == pytest.approx(scene.volume_mm3(), rel=1e-6)


def test_a_3mf_s_objects_are_bodies_of_one_part_named_as_the_file_names_them():
    scene = Scene(
        [box(10, 20, 30, name="left"), box(5, 5, 5, name="right")],
        [Item(0), Item(1, IDENTITY, (40.0, 0, 0))],
    )
    m = _model(mw.threemf(scene), "plate.3mf")
    assert m.doc_type == "part" and m.counts["products"] == 1 and m.counts["solids"] == 2
    assert [b.name for b in m.bodies] == ["left", "right"]
    got = _back(m)
    assert got["volume"] == pytest.approx(6000.0 + 125.0, rel=1e-9)


def test_a_step_file_of_triangles_is_written_as_solids_of_planar_faces():
    import p21_writers as P

    f, _ids = P.part_file(lambda f: [P.tessellated_box(f)], kind="TESSELLATED_SHAPE_REPRESENTATION")
    m = _model(f.bytes(), "mesh.step")
    assert m.source_format == "step" and m.counts["solids"] == 1 and m.counts["faces"] == 6
    _back(m)


def test_the_box_exported_by_solidworks_as_stl_and_3mf_is_its_own_six_faces():
    with open_any(str(FIXTURES / "o02_boxA.step")) as doc:
        want = step_model(doc).counts
    for name in ("o02_boxA.STL", "o02_boxA.3mf"):
        with open_any(str(FIXTURES / name)) as doc:
            m = step_model(doc)
        for key in ("solids", "faces", "edges", "vertices"):
            assert m.counts[key] == want[key], (name, key)
        assert _back(m)["volume"] == pytest.approx(6000.0, rel=1e-6)


# --------------------------------------------------------------------------- the command line
def test_the_command_line_writes_an_stl_as_step_and_back(tmp_path, capsys):
    import json

    (tmp_path / "models").mkdir()
    src = tmp_path / "models" / "plate.stl"
    src.write_bytes(stl_binary(holed_plate()))
    out, back = tmp_path / "out", tmp_path / "back"
    out.mkdir()
    back.mkdir()
    code = cli.main(["export", str(src), "--format", "step", "-o", str(out / "plate.step"), "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert code == 0 and doc["ok"], doc
    assert doc["data"]["source_format"] == "stl" and doc["data"]["step"]["bodies"][0]["faces"] == 22
    code = cli.main(["convert", str(src), "--format", "step", "-o", str(out / "again.step"), "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert code == 0 and doc["ok"] and doc["data"]["source"] == "native", doc
    # and back to an STL: the same volume
    code = cli.main(["export", str(out / "plate.step"), "--format", "stl", "-o", str(back / "plate.stl")])
    capsys.readouterr()
    assert code == 0
    with open_any(str(back / "plate.stl")) as doc:
        volume = doc.scene().objects[0].measures()["volume_m3"] * 1e9
    with open_any(str(src)) as doc:
        assert volume == pytest.approx(doc.scene().objects[0].measures()["volume_m3"] * 1e9, rel=1e-6)
