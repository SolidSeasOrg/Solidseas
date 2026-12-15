"""Equal angles are stated once (docs/DRAWINGS.md 10.1): angled faces at one angle to one
principal plane, whose meet lines run along one frame axis, get one angle with its count,
nX, as equal chamfers and fillets do. Faces at one angle to different planes (slopes that
are complements of each other) keep an angle each, so none is read from the wrong plane.
Equal bosses on one axis likewise get one diameter with their count."""

import math

import drawing_parts as P
from drawing_golden_support import settings, source_stage
from solidseas.drawing import display as D
from solidseas.drawing import pipeline
from solidseas.drawing.types import AngledFace, DrawingOptions, FacePattern

MM = 1e-3
OPTIONS = DrawingOptions(units="mm")


def _draw(name: str, profile, height: float = 15 * MM) -> pipeline.Run:
    xt, truth = P.build(P.prism(profile, height))
    return pipeline.run(
        None, options=OPTIONS, settings=settings(), stages={"source": source_stage(name, xt, truth)}
    )


def _angles(run: pipeline.Run) -> list[tuple[str, float]]:
    dims = run.orchestrated.planned.plan.dimensions
    return sorted((d.prefix, round(math.degrees(d.value), 3)) for d in dims if d.kind == "angle")


def test_equal_angles_are_stated_once_with_their_count():
    r = 30 * MM
    hexagon = [
        (r + r * math.cos(math.radians(60 * k)), r + r * math.sin(math.radians(60 * k))) for k in range(6)
    ]
    run = _draw("hexagon", hexagon)
    assert sum(isinstance(f, AngledFace) for f in run.features.features) == 4
    assert _angles(run) == [("4X ", 30.0)]
    (need,) = [n for n in run.orchestrated.planned.detail.req.needs if n.kind == "angle"]
    assert need.count == 4 and len(need.req.features) == 4 and len(need.faces) == 4
    # its leader may start at any of the four meet lines, the first's or the others'
    assert len({need.anchor, *need.anchors}) == 4


def test_equal_bosses_are_sized_once_with_their_count():
    # four 6 mm bosses at no pattern's pitch and one of 10 mm, on a plate
    p = P.box(60 * MM, 40 * MM, 8 * MM)
    for k, (x, y) in enumerate(((8, 8), (50, 9), (12, 31), (47, 33))):
        p = P.add_boss(p, (x * MM, y * MM, 8 * MM), "+z", 6 * MM, 5 * MM, f"b{k}")
    p = P.add_boss(p, (30 * MM, 20 * MM, 8 * MM), "+z", 10 * MM, 5 * MM, "big")
    xt, truth = P.build(p)
    stages = {"source": source_stage("bosses", xt, truth)}
    run = pipeline.run(None, options=OPTIONS, settings=settings(), stages=stages)
    dims = run.orchestrated.planned.plan.dimensions
    assert sorted(d.prefix for d in dims if d.kind == "diameter") == ["4X Ø", "Ø"]
    (need,) = [n for n in run.orchestrated.planned.detail.req.needs if n.kind == "diameter" and n.count == 4]
    assert len({need.anchor, *need.anchors}) == 4  # its leader may start at any of the four


def test_a_radius_starts_on_an_arc_measured_from_that_arcs_centre():
    # two corners of R6 (the general note's radius) and two of R10, stated as 2X R10: its
    # leader starts on one of the R10 arcs, and the dimension's centre is that arc's own
    corners = [(0.0, 0.0), (60 * MM, 0.0), (60 * MM, 40 * MM), (0.0, 40 * MM)]
    run = _draw("rounded", P.rounded(corners, [6 * MM, 6 * MM, 10 * MM, 10 * MM]), 8 * MM)
    sheet = run.drawing.sheet
    (dim,) = [a for a in sheet.annotations if isinstance(a, D.Dimension) and a.kind == "radius"]
    centre, start = dim.points[:2]
    radius = math.dist(centre, start)

    def on(arc, p) -> bool:
        turn = math.degrees(math.atan2(p[1] - arc.centre[1], p[0] - arc.centre[0]))
        on_circle = abs(math.dist(arc.centre, p) - arc.radius) < 1e-3  # a micron on paper
        return on_circle and (turn - arc.start_deg) % 360.0 <= arc.sweep() + 1e-6

    arcs = [g for g in sheet.geometry if isinstance(g, D.Arc) and abs(g.radius - radius) < 1e-3]
    assert len(arcs) >= 2
    assert any(on(a, start) and math.dist(a.centre, centre) < 1e-3 for a in arcs)


def test_one_angle_to_two_planes_is_stated_for_each():
    # two slopes of 33.69 degrees, one to the horizontal and one to the vertical
    profile = [
        (0.0, 0.0),
        (60 * MM, 0.0),
        (60 * MM, 20 * MM),
        (45 * MM, 30 * MM),
        (10 * MM, 30 * MM),
        (0.0, 15 * MM),
    ]
    run = _draw("two-slopes", profile)
    assert sum(isinstance(f, AngledFace) for f in run.features.features) == 2
    assert _angles(run) == [("", 33.69), ("", 33.69)]


def _wheel(teeth: int, bore: bool = True) -> pipeline.Run:
    """A wheel 8 mm thick with ``teeth`` straight-sided teeth, tips on a 60 mm circle and
    roots on a 52 mm one, round a 10 mm bore unless ``bore`` is False."""
    c, tip, root = 35 * MM, 30 * MM, 26 * MM
    pts = []
    for k in range(2 * teeth):
        r = tip if k % 2 == 0 else root
        a = math.pi * k / teeth + 0.1  # off the frame's axes, so most flanks are angled faces
        pts.append((c + r * math.cos(a), c + r * math.sin(a)))
    p = P.prism(pts, 8 * MM)
    if bore:
        p = P.cut_hole(p, (c, c, 8 * MM), "-z", [("bore", 10 * MM, None)], "bore")
    xt, truth = P.build(p)
    stages = {"source": source_stage(f"wheel{teeth}", xt, truth)}
    return pipeline.run(None, options=OPTIONS, settings=settings(), stages=stages)


def test_a_wheels_flanks_are_a_circular_pattern_stated_once():
    # 24 teeth: two flanks each, one family of 24 a side of the teeth, every face of a
    # family the same distance from the bore's axis, 15 degrees apart all the way round
    run = _wheel(24)
    fs = run.features
    found = [f for f in fs.features if isinstance(f, FacePattern)]
    assert sorted(f.count for f in found) == [24, 24]
    angled = {k for k, f in enumerate(fs.features) if isinstance(f, AngledFace)}
    members = [m for f in found for m in f.members]
    assert len(members) == len(set(members)) and set(members) <= angled
    # a flank square to a frame axis is counted in its pattern but keeps its own feature
    assert sum(f.count - len(f.members) for f in found) == 48 - len(members)
    for f in found:
        assert math.isclose(f.step, 2 * math.pi / 24, abs_tol=1e-9)
    # one angle a family, with the count of faces, and no flank's angle on its own
    assert [p for p, _a in _angles(run)] == ["24X ", "24X "]
    checks = run.drawing.checks
    assert not [c for c in checks if c.code in ("R4.members", "R11.collisions")]
    assert not [c for c in checks if c.code == "R4.complete" and c.message.startswith("the angle of")]
    named = zip(run.orchestrated.planned.detail.ctx.ids, fs.features, strict=True)
    ids = {fid for fid, f in named if f in found}
    keys = {d.key for d in run.orchestrated.planned.plan.dimensions if d.kind == "angle"}
    assert keys == {f"angle/{fid}" for fid in ids}


def test_a_face_patterns_count_is_checked():
    from dataclasses import replace

    from solidseas.drawing import checks as C

    run = _wheel(24)
    d = run.drawing
    first = next(x for x in d.dimensions if x.kind == "angle")
    wrong = replace(d, dimensions=tuple(replace(x, prefix="23X ") if x is first else x for x in d.dimensions))
    done = run.orchestrated
    checks = C.run_checks(wrong, planned=done.planned, layout=done.result)
    (said,) = [c for c in checks if c.code == "R4.members"]
    assert said.item == first.id
    assert said.message.endswith("says 23X but the pattern has 24 faces round its axis")


def test_faces_round_no_axis_or_not_all_the_way_round_are_no_pattern():
    # with no bore there is no round feature's axis for the teeth to turn about, and the
    # equal angles are stated as they always were
    plain = _wheel(24, bore=False)
    assert not [f for f in plain.features.features if isinstance(f, FacePattern)]
    assert all(p != "24X " for p, _a in _angles(plain))
    # an arc of faces is not all the way round
    from solidseas.drawing.features.facepatterns import _sets

    step = 2 * math.pi / 24
    arc = [(0.3 + step * k, 10 + k) for k in range(20)]
    assert _sets(arc) == []
    full = [(0.3 + step * k, 10 + k) for k in range(24)]
    other = [(0.31 + step * k, 50 + k) for k in range(24)]
    assert [len(s) for s in _sets(sorted(full + other))] == [24, 24]  # a side of each tooth
    assert _sets(sorted(full + other[1:])) == []  # one flank cut away
    assert _sets(sorted([*full, (0.35, 99)])) == []  # a face that fits no set
