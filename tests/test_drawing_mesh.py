"""Drawings of meshes (``docs/drawings/meshes.md``): the planes, cylinders, cones,
spheres and tori and the sharp edges a drawing needs, found in the triangles of an STL,
3MF or other mesh, and the drawing made from them, which says it is for reference only.

The synthetic parts of the golden set and the turned parts are tessellated here and
written as binary STL in millimetres, as an exporter does, so the drawing from the
triangles can be held to the drawing from the solid; the box fixture SOLIDWORKS
exported as STL and 3MF is held to its .SLDPRT. Every other mesh is written by code."""

import math
import struct
from collections import Counter
from dataclasses import replace

import pytest

import drawing_golden_support as G
import drawing_parts as D
import mesh_writers as mw
import turned_parts as TP
from drawing_support import fixture
from model_writers import IDENTITY, Item, Mesh, Scene, box, stl_binary
from solidseas.drawing import make_drawing, pipeline
from solidseas.drawing import source as src
from solidseas.drawing.limits import DEFAULT_LIMITS
from solidseas.drawing.meshmodel import model_of_mesh
from solidseas.drawing.plan.notes import MESH_NOTE
from solidseas.drawing.types import DrawingOptions
from solidseas.errors import DrawingTooComplexError
from solidseas.formats.base import open_model
from solidseas.tessellate import tessellate_transmit

MM = 1e-3
OPTIONS = DrawingOptions(units="mm")
SYNTHETIC = [g for g in G.GOLDENS if g.kind == "synthetic"]


def stl_of(xt, *, angle: float = 15.0, chord: float | None = None) -> bytes:
    """A binary STL in millimetres of a transmit's tessellation, as a CAD exporter
    writes one: float32 corners, ``angle`` degrees between facets at most."""
    kw = {"chord_m": chord} if chord else {}
    t = tessellate_transmit(xt, angle_deg=angle, **kw)
    p, tri = t.mesh.positions, t.mesh.triangles
    out = [b"\0" * 80, struct.pack("<I", len(tri) // 3)]
    for k in range(0, len(tri), 3):
        out.append(struct.pack("<3f", 0.0, 0.0, 0.0))
        for i in tri[k : k + 3]:
            out.append(struct.pack("<3f", p[3 * i] * 1000, p[3 * i + 1] * 1000, p[3 * i + 2] * 1000))
        out.append(b"\0\0")
    return b"".join(out)


def stated(run) -> Counter:
    """What a drawing states: each dimension's kind, value (to a micrometre) and text,
    the lines under a callout's value included."""
    return Counter((r.kind, round(r.value * 1e6), r.prefix, tuple(r.suffix)) for r in run.drawing.dimensions)


def _from_stl(data: bytes, g, tmp_path, name: str):
    path = tmp_path / f"{name}.stl"
    path.write_bytes(data)
    return pipeline.run(str(path), options=G.options(g), settings=G.settings())


# --------------------------------------------------------------------------- the same part
@pytest.mark.parametrize("g", SYNTHETIC, ids=lambda g: g.part)
def test_a_part_drawn_from_its_stl_states_what_its_solid_does(g, tmp_path):
    xt, truth = getattr(D, g.part)()
    solid, _stage = G._synthetic(g.part, xt, truth, g)
    mesh = _from_stl(stl_of(xt), g, tmp_path, g.part)
    assert stated(mesh) == stated(solid)
    assert src.is_mesh(mesh.source) and not src.is_mesh(solid.source)


FINE_COUNTERSINKS = pytest.mark.xfail(
    strict=True, reason="at 5 degrees the 82 and 90 degree countersinks are read as plain holes"
)


@pytest.mark.parametrize(
    "angle, chord",
    [(30.0, None), pytest.param(5.0, None, marks=FINE_COUNTERSINKS), (10.0, 1e-5)],
    ids=["coarse", "fine", "very-fine"],
)
def test_coarse_and_fine_triangles_give_the_same_dimensions(angle, chord, tmp_path):
    """An exporter's quality setting changes the triangles, not the drawing: the
    countersinks and the drill point of the hole-kinds plate are found whether a
    cylinder has 12 facets or several hundred."""
    g = next(g for g in SYNTHETIC if g.part == "hole_kinds_plate")
    xt, truth = D.hole_kinds_plate()
    solid, _stage = G._synthetic(g.part, xt, truth, g)
    mesh = _from_stl(stl_of(xt, angle=angle, chord=chord), g, tmp_path, "hole_kinds")
    assert stated(mesh) == stated(solid)


def _pocket():
    corners = D.rounded(D.rect(10 * MM, 10 * MM, 30 * MM, 50 * MM), [4 * MM] * 4)
    return D.cut(D.box(90 * MM, 60 * MM, 20 * MM), corners, 8 * MM)


def _slot():
    return D.cut(D.box(90 * MM, 60 * MM, 20 * MM), D.stadium(45 * MM, 30 * MM, 30 * MM, 12 * MM))


@pytest.mark.parametrize("name, part", [("pocket", _pocket), ("slot", _slot)])
def test_coarse_fillets_and_slot_ends_are_not_taken_for_other_shapes(name, part, tmp_path):
    """At 30 degrees a pocket's 4 mm corner is three facets between two walls; a wall
    and a facet either side lie on some large circle (any isosceles trapezoid does),
    which is not taken for a cylinder. A slot's end, half a circle to within the
    float noise of the file, is not taken for a hole."""
    g = G.Golden(name, "synthetic", name, "mm")
    xt, truth = D.build(part())
    solid, _stage = G._synthetic(name, xt, truth, g)
    mesh = _from_stl(stl_of(xt, angle=30.0), g, tmp_path, name)
    assert stated(mesh) == stated(solid)


def test_the_box_exported_as_stl_and_3mf_is_planned_as_its_sldprt():
    def plan(part):
        d = make_drawing(part, options=OPTIONS, settings=G.settings())
        return sorted((r.key, r.kind, round(r.value, 9), r.prefix) for r in d.dimensions)

    expected = plan(fixture("o02_boxA.SLDPRT"))
    assert expected
    for name in ("o02_boxA.STL", "o02_boxA.3mf"):
        assert plan(fixture(name)) == expected, name


# --------------------------------------------------------------------------- turned parts
def _rounded_disc():
    """A disc, Ø40 by 10, an R2 round on both outer edges."""
    profile = [
        (0.0, 0.0),
        (18 * MM, 0.0),
        TP.Arc((18 * MM, 2 * MM), (20 * MM, 2 * MM)),
        (20 * MM, 8 * MM),
        TP.Arc((18 * MM, 8 * MM), (18 * MM, 10 * MM)),
        (0.0, 10 * MM),
    ]
    return TP.revolve(profile, "rounded_disc")


def _oring_groove():
    """A shaft, Ø20 by 50, with a full-round groove R1.5 at 20 from its end."""
    profile = [
        (0.0, 0.0),
        (10 * MM, 0.0),
        (10 * MM, 20 * MM),
        TP.Arc((10 * MM, 21.5 * MM), (10 * MM, 23 * MM), ccw=False),
        (10 * MM, 50 * MM),
        (0.0, 50 * MM),
    ]
    return TP.revolve(profile, "oring_groove")


def _rounded_bushing():
    """A bushing, Ø30 outside and Ø12 bore by 20, an R3 round on its outer top edge."""
    profile = [
        (6 * MM, 0.0),
        (15 * MM, 0.0),
        (15 * MM, 17 * MM),
        TP.Arc((12 * MM, 17 * MM), (12 * MM, 20 * MM)),
        (6 * MM, 20 * MM),
    ]
    return TP.revolve(profile, "rounded_bushing")


def _ball_end():
    """A shaft, Ø10 by 30, with a hemispherical end."""
    profile = [(0.0, 0.0), (5 * MM, 0.0), (5 * MM, 30 * MM), TP.Arc((0.0, 30 * MM), (0.0, 35 * MM))]
    return TP.revolve(profile, "ball_end")


TURNED = {
    name: getattr(TP, name)
    for name in (
        "solid_shaft",
        "stepped_shaft",
        "filleted_shaft",
        "bored_shaft",
        "bushing",
        "grooved_shaft",
        "small_end_first_shaft",
    )
}
ROUNDED = {"rounded_disc": _rounded_disc, "oring_groove": _oring_groove, "rounded_bushing": _rounded_bushing}


def _turned(name, make, angle, tmp_path, chord=None):
    xt, truth = make()
    g = G.Golden(name, "synthetic", name, "mm")
    solid, _stage = G._synthetic(name, xt, truth, g)
    return solid, _from_stl(stl_of(xt, angle=angle, chord=chord), g, tmp_path, name)


@pytest.mark.parametrize("name", [*TURNED, *ROUNDED])
def test_a_turned_part_drawn_from_its_stl_states_what_its_solid_does(name, tmp_path):
    """A shaft's fillet, a disc's rounds and an O-ring groove are tori in the triangles
    as in the solid, so the turned profile is read whole and the diameters beside them
    are not lost."""
    solid, mesh = _turned(name, {**TURNED, **ROUNDED}[name], 15.0, tmp_path)
    assert stated(mesh) == stated(solid)


@pytest.mark.parametrize("angle, chord", [(30.0, None), (10.0, 1e-5)], ids=["coarse", "very-fine"])
@pytest.mark.parametrize("name", [*ROUNDED, "filleted_shaft"])
def test_rounds_and_grooves_are_found_at_coarse_and_very_fine_triangles(name, angle, chord, tmp_path):
    make = ROUNDED.get(name) or TURNED[name]
    solid, mesh = _turned(name, make, angle, tmp_path, chord)
    assert stated(mesh) == stated(solid)


def test_fillets_rounds_and_grooves_are_read_as_tori_with_their_radii(tmp_path):
    """Each torus has the major and minor radius of the solid's, convex for a round and
    concave for a fillet or a groove. The groove's facets are not a regular grid, so its
    axis from their normals is refined on its corners."""

    def tori(name, make):
        _solid, mesh = _turned(name, make, 15.0, tmp_path)
        return sorted(
            (round(f.surface.major / MM, 4), round(f.surface.minor / MM, 4), f.surface.concave)
            for f in mesh.model.faces
            if f.kind == "torus"
        )

    assert tori("filleted_shaft", TURNED["filleted_shaft"]) == [(10.0, 2.0, True)]
    assert tori("rounded_disc", _rounded_disc) == [(18.0, 2.0, False), (18.0, 2.0, False)]
    assert tori("oring_groove", _oring_groove) == [(10.0, 1.5, True)]
    assert tori("rounded_bushing", _rounded_bushing) == [(12.0, 3.0, False)]


@pytest.mark.xfail(
    strict=True,
    reason="SolidSeas-4ah7: the hemisphere's first facets lie in the plane of the shaft's strips",
)
def test_a_ball_end_drawn_from_its_stl_states_what_its_solid_does(tmp_path):
    solid, mesh = _turned("ball_end", _ball_end, 15.0, tmp_path)
    assert stated(mesh) == stated(solid)


def test_a_ball_end_is_found_at_very_fine_triangles(tmp_path):
    solid, mesh = _turned("ball_end", _ball_end, 10.0, tmp_path, 1e-5)
    assert stated(mesh) == stated(solid)


# --------------------------------------------------------------------------- reference only
@pytest.mark.parametrize(
    "options",
    [OPTIONS, DrawingOptions(units="mm", detail="simplified"), DrawingOptions(units="mm", mode="express")],
    ids=["full", "simplified", "express"],
)
def test_every_mesh_drawing_says_it_is_for_reference_only(options):
    d = make_drawing(fixture("o02_boxA.STL"), options=options, settings=G.settings())
    texts = [n.text for _id, n in d.notes]
    assert texts[0] == MESH_NOTE and MESH_NOTE.startswith("REFERENCE ONLY - NOT FOR MANUFACTURE")
    solid = make_drawing(fixture("o02_boxA.SLDPRT"), options=options, settings=G.settings())
    assert MESH_NOTE not in [n.text for _id, n in solid.notes]


def test_the_note_comes_back_when_the_drawing_is_updated_from_its_mesh(tmp_path):
    from solidseas import drawing

    part = fixture("o02_boxA.STL")
    path = tmp_path / "box.ssdrw"
    drawing.save(make_drawing(part, options=OPTIONS, settings=G.settings()), str(path))
    merged, _report = drawing.regenerate(drawing.load(str(path)), source=part)
    assert [n.text for _id, n in merged.notes][0] == MESH_NOTE


def test_a_mesh_drawing_records_that_it_is_made_from_triangles(tmp_path):
    """The model record says so (a STEP file of triangles has format step), through a
    save and a load; a drawing of a solid's file has no such member at all."""
    import json

    from solidseas import drawing

    mesh = make_drawing(fixture("o02_boxA.STL"), options=OPTIONS, settings=G.settings())
    solid = make_drawing(fixture("o02_boxA.SLDPRT"), options=OPTIONS, settings=G.settings())
    assert mesh.model["mesh"] is True and solid.model.get("mesh") is None
    for d, name in ((mesh, "mesh.ssdrw"), (solid, "solid.ssdrw")):
        drawing.save(d, str(tmp_path / name))
    assert drawing.load(str(tmp_path / "mesh.ssdrw")).model["mesh"] is True
    assert "mesh" not in json.loads((tmp_path / "solid.ssdrw").read_text("utf-8"))["model"]


def test_a_mesh_drawing_that_has_lost_its_reference_note_fails_its_checks():
    from solidseas.drawing import checks

    d = make_drawing(fixture("o02_boxA.STL"), options=OPTIONS, settings=G.settings())
    assert MESH_NOTE.startswith(checks._MESH_NOTE)

    def found(drawing):
        return [c for c in checks.run_checks(drawing, release=True) if c.item == "mesh note"]

    assert found(d) == []
    kept = tuple((i, n) for i, n in d.notes if n.text != MESH_NOTE)
    assert len(kept) == len(d.notes) - 1
    (c,) = found(replace(d, notes=kept))
    assert c.code == "R15.process" and c.level == "error" and c.fixes == ("Edit Notes",)
    # a solid's drawing needs no such note
    solid = make_drawing(fixture("o02_boxA.SLDPRT"), options=OPTIONS, settings=G.settings())
    assert found(solid) == []


def test_a_drawing_updated_from_another_kind_of_model_says_what_it_is_read_from_now():
    from solidseas.drawing import merge

    mesh = make_drawing(fixture("o02_boxA.STL"), options=OPTIONS, settings=G.settings())
    solid = make_drawing(fixture("o02_boxA.SLDPRT"), options=OPTIONS, settings=G.settings())
    assert "mesh" not in merge._identity(mesh.model, solid.model, extents=True)
    assert merge._identity(solid.model, mesh.model, extents=True)["mesh"] is True


def blob(n: int = 24) -> Mesh:
    """A closed, sculpted shape about 60 mm across, mirrored about z = 0 as a modelling
    tool's mirror leaves one: no plane, cylinder, cone or sphere in it."""

    def at(i: int, j: int):
        th, ph = math.pi * i / n, math.pi * j / n
        bump = 0.15 * math.sin(5 * th) * math.cos(3 * ph) + 0.05 * math.sin(11 * ph)
        r = 30.0 * (1 + math.sin(th) ** 2 * bump)
        return (r * math.sin(th) * math.cos(ph), r * math.sin(th) * math.sin(ph), r * math.cos(th))

    index: dict[tuple, int] = {}
    verts: list = []

    def v(i: int, j: int) -> int:
        key = (i, j % (2 * n)) if 0 < i < n else (i, 0)
        if key not in index:
            index[key] = len(verts)
            verts.append(at(*key))
        return index[key]

    tris = []
    for i in range(n):
        for j in range(2 * n):
            a, b, c, d = v(i, j), v(i + 1, j), v(i + 1, j + 1), v(i, j + 1)
            if i < n - 1:
                tris.append((a, b, c))
            if i > 0:
                tris.append((a, c, d))
    return Mesh("blob", verts, tris)


def test_a_sculpted_mesh_is_drawn_with_its_overall_size_and_no_fitted_face(tmp_path):
    """A sculpted mesh's smooth area is left as triangles (its mirror halves the
    freedom its corners seem to give, so a cylinder lying in the mirror plane fits
    some of them: their corners do not stand in rulings as a tessellated cylinder's
    do). It has no envelope widths, so its overall size is stated for reference."""
    path = tmp_path / "blob.stl"
    path.write_bytes(stl_binary(blob()))
    run = pipeline.run(str(path), options=OPTIONS, settings=G.settings())
    assert {f.kind for f in run.model.faces} == {"other"}
    texts = [n.text for _id, n in run.drawing.notes]
    assert texts[0] == MESH_NOTE
    size = next(t for t in texts if t.startswith("OVERALL SIZE (REF): "))
    values = [float(v) for v in size.removeprefix("OVERALL SIZE (REF): ").split(" X ")]
    assert len(values) == 3 and all(55.0 < v < 70.0 for v in values)


# --------------------------------------------------------------------------- the source
def test_each_object_of_a_mesh_is_a_body_of_one_part():
    """A 3MF of several objects (an assembly as the viewer shows it) is drawn as one
    part with a body for each, every one chosen until the wizard leaves some out."""
    scene = Scene(
        [box(10, 20, 30, name="left"), box(5, 5, 5, name="right")],
        [Item(0), Item(1, IDENTITY, (40.0, 0, 0))],
    )
    data = mw.threemf(scene)
    with open_model(data, name="plate.3mf") as doc:
        assert doc.doc_type == "assembly"
        s = src.open_source(doc)
    assert s.kind == "mesh" and s.format == "3mf" and s.material is None
    assert [(b.name, b.type, b.faces, b.selected) for b in s.bodies] == [
        ("left", "solid", 6, True),
        ("right", "solid", 6, True),
    ]
    assert s.units.stated == "mm"  # the 3MF states millimetres
    with open_model(data, name="plate.3mf") as doc:
        one = src.open_source(doc, bodies=["right"])
    assert [b.name for b in one.selected_bodies()] == ["right"]
    # the second body placed where its item puts it
    model = one.selected_bodies()[0].model
    assert [round(v * 1000, 6) for v in model.box[0]] == [40.0, 0.0, 0.0]


def test_an_open_mesh_is_drawn_as_a_sheet_with_a_warning():
    b = box(10, 20, 30)
    data = stl_binary(Mesh("open", b.vertices, b.triangles[2:]))  # the bottom left out
    with open_model(data, name="open.stl") as doc:
        s = src.open_source(doc)
    assert [(x.type, x.faces) for x in s.bodies] == [("sheet", 5)]
    assert any("not closed" in w for w in s.warnings)


def test_a_mesh_of_more_triangles_than_the_bound_is_refused_before_any_face_is_found():
    limits = replace(DEFAULT_LIMITS, triangles=10)
    with open_model(stl_binary(box(10, 20, 30)), name="box.stl") as doc:
        with pytest.raises(DrawingTooComplexError) as info:
            src.open_source(doc, limits=limits)
    assert info.value.detail["limit"] == "triangles"
    with pytest.raises(DrawingTooComplexError):
        model_of_mesh([0.0] * 36, list(range(36)), limits=limits)


def test_the_faces_and_edges_of_a_box_come_out_as_its_solids():
    """A box's six planes and twelve convex lines, whatever triangles cover each face."""
    b = box(10, 20, 30)
    positions = [c * MM for p in b.vertices for c in p]
    model = model_of_mesh(positions, [i for t in b.triangles for i in t], name="box")
    assert Counter(f.kind for f in model.faces) == {"plane": 6}
    assert Counter((e.curve.kind, e.kind) for e in model.edges.values()) == {("line", "convex"): 12}
    assert model.closed and not model.warnings
    lengths = sorted(round(math.dist(e.points[0], e.points[-1]) * 1000, 9) for e in model.edges.values())
    assert lengths == [10.0] * 4 + [20.0] * 4 + [30.0] * 4
