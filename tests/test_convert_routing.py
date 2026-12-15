"""The conversion engine (``solidseas.convert``, ``docs/ARCHITECTURE.md`` section 5): each
backend declares the pairs of formats it converts, and a conversion takes the best route
the backends available here declare, by source and target together.

None of these tests needs Open CASCADE. The OCCT backend is left unavailable (as
``conftest.py`` leaves it for every test), so the native backend's routes run for real,
and stand-in backends show how the engine chooses between routes and falls back.
"""

import json

import pytest

import sab_writers as S
from jsonschema_subset import validate
from solidseas import cli, convert, model
from solidseas.convert import Backend, Converted, native, occt
from solidseas.errors import (
    FormatNotSupportedError,
    NotRepresentableError,
    UnsupportedOperationError,
)
from solidseas.formats import open_model
from solidseas.step import MESH_FILE_FORMATS as MESHES
from solidseas.step import MODEL_FILE_FORMATS
from support import fixture_path

STEP_FIXTURE = fixture_path("o02_boxA.step")
XB_FIXTURE = fixture_path("o02_boxA.x_b")


def _volume(path) -> float:
    with open_model(str(path)) as doc:
        return doc.scene().objects[0].measures()["volume_m3"]


class StandIn(Backend):
    """A backend that converts what it is told to, from bytes, and records what it was given."""

    def __init__(self, name, pairs, *, why=None, refuse=False) -> None:
        self.name, self.title = name, f"the {name} stand-in"
        self._pairs = frozenset(pairs)
        self.why, self.refuse, self.given = why, refuse, []

    def pairs(self):
        return self._pairs

    def unavailable(self):
        return self.why

    def convert_bytes(self, data, format_id, target, *, name=None):
        self.given.append((format_id, target, name))
        if self.refuse:
            raise UnsupportedOperationError(f"{self.name} refuses it", detail={"rule": "model_file"})
        return Converted(target, f"{self.name}:{format_id}>{target}".encode(), {"by": self.name})


@pytest.fixture
def stand_ins(monkeypatch):
    """Put stand-in backends beside the native one: ``install(*backends)``."""

    def install(*extra: Backend) -> None:
        found = {native.BACKEND.name: native.BACKEND, **{b.name: b for b in extra}}
        monkeypatch.setattr(convert, "_backends", lambda: dict(found))

    return install


# --------------------------------------------------------------------------- what is declared
def test_the_native_backend_declares_what_solidseas_writes_itself():
    b = convert.backend("native")
    assert b is native.BACKEND and b.unavailable() is None
    assert native.READS == {"solidworks", *MODEL_FILE_FORMATS}
    assert b.writes == {"step", "parasolid", "solidworks"}
    # Parasolid of what its readers build as bodies; a SOLIDWORKS part's own are Export Parasolid's
    assert native.PARASOLID_READS == set(MODEL_FILE_FORMATS) - {"parasolid"}
    parasolid = {(s, "parasolid") for s in native.PARASOLID_READS}
    # a SOLIDWORKS part of a STEP file's one solid, as an imported body
    assert b.pairs() == {(s, "step") for s in native.READS} | parasolid | {("step", "solidworks")}
    # in the order of convert.ORDER
    assert list(convert.backends()) == ["native", "occt", "solidworks"]
    assert convert.ORDER == ("native", "occt", "cadquery", "solidworks")


def test_routes_are_chosen_by_source_and_target():
    def table(source):  # x_t and x_b are Parasolid, said as text or binary
        return {
            t: [r.backends for r in convert.routes(source, f)]
            for t, f in convert.TARGETS.items()
            if t not in ("x_t", "x_b")
        }

    for source in ("solidworks", "parasolid", "acis", "alibre"):
        part = {"solidworks": [], "parasolid": [("solidworks",), ("native", "solidworks")]}
        assert table(source) == {
            "step": [("native",)],
            "iges": [("native", "occt")],
            "brep": [("native", "occt")],
            "parasolid": [("native",)] if source in ("acis", "alibre") else [],
            "sldprt": part.get(source, [("native", "solidworks")]),
        }, source
    assert table("step") == {
        "step": [("native",), ("occt",)],
        "iges": [("occt",)],
        "brep": [("occt",)],
        "parasolid": [("native",)],
        "sldprt": [("native",), ("solidworks",)],  # SOLIDWORKS first only where it runs
    }
    assert table("iges") == {
        "step": [("occt",)],
        "iges": [("occt",)],
        "brep": [("occt",)],
        "parasolid": [("occt", "native")],
        "sldprt": [("solidworks",), ("occt", "native"), ("occt", "solidworks")],
    }
    assert table("occt_brep") == {
        "step": [("occt",)],
        "iges": [("occt",)],
        "brep": [("occt",)],
        "parasolid": [("occt", "native")],
        "sldprt": [("occt", "native"), ("occt", "solidworks")],
    }
    for source in MESHES:  # a solid of planar faces, written by SolidSeas, then SOLIDWORKS' import of it
        assert table(source) == {
            "step": [("native",)],
            "iges": [("native", "occt")],
            "brep": [("native", "occt")],
            "parasolid": [("native",)],
            "sldprt": [("native", "solidworks")],
        }, source
    assert table("vrml") == {"step": [], "iges": [], "brep": [], "parasolid": [], "sldprt": []}
    r = convert.routes("solidworks", "iges")[0]
    assert (r.source, r.target) == ("solidworks", "iges")
    assert [(h.source, h.target) for h in r.hops] == [("solidworks", "step"), ("step", "iges")]
    every = {"solidworks", "parasolid", "step", "acis", "alibre", "iges", "occt_brep", *MESHES}
    assert convert.sources("occt_brep") == convert.sources("iges") == every
    assert convert.sources("step") == every and convert.sources("stl") == set()
    assert convert.sources("parasolid") == every - {"solidworks", "parasolid"}
    # a SOLIDWORKS part is never made a SOLIDWORKS part again through STEP
    assert convert.sources("solidworks") == every - {"solidworks"}


def test_the_route_taken_is_the_first_whose_backends_are_all_here():
    assert convert.route("solidworks", "step").backends == ("native",)
    assert convert.route("parasolid", "step").backends == ("native",)
    assert convert.route("step", "step").backends == ("native",)
    with pytest.raises(FormatNotSupportedError) as exc:
        convert.route("solidworks", "iges")
    assert exc.value.detail == {"rule": "needs_extension", "value": "iges"}
    assert str(exc.value) == f"Writing IGES from SOLIDWORKS files needs the OCCT backend. {occt.NOT_ADDED}"
    assert convert.route("stl", "step").backends == ("native",)
    with pytest.raises(UnsupportedOperationError) as exc:
        convert.route("vrml", "occt_brep")
    assert exc.value.detail == {"rule": "model_file", "value": "vrml"}
    assert str(exc.value) == (
        "VRML files cannot be converted to BREP: only SOLIDWORKS, Parasolid, STEP, ACIS, Alibre Design, "
        "IGES, BREP, 3MF, AMF, glTF, OBJ, OFF, PLY and STL files can"
    )
    with pytest.raises(UnsupportedOperationError, match="SolidSeas has no backend that writes them"):
        convert.route("step", "stl")


def test_the_order_decides_between_backends_and_an_unknown_one_comes_last(stand_ins):
    cq = StandIn("cadquery", {("step", "iges")})
    other = StandIn("other", {("step", "iges")})
    oc = StandIn("occt", {("step", "iges")}, why="the OCCT stand-in is switched off")
    stand_ins(other, cq, oc)
    assert [r.backends for r in convert.routes("step", "iges")] == [("occt",), ("cadquery",), ("other",)]
    assert convert.route("step", "iges").backends == ("cadquery",)  # the OCCT stand-in is not here
    # two backends meet in STEP when no one backend converts the pair
    assert [r.backends for r in convert.routes("parasolid", "iges")] == [
        ("native", "occt"),
        ("native", "cadquery"),
        ("native", "other"),
    ]
    # a backend that converts the pair alone comes before any two that meet in STEP
    sw = StandIn("solidworks", {("parasolid", "iges")})
    stand_ins(sw, cq)
    found = [r.backends for r in convert.routes("parasolid", "iges")]
    assert found == [("solidworks",), ("native", "cadquery")]


def test_a_solidworks_part_is_made_by_solidworks_where_it_runs_else_by_solidseas(stand_ins):
    """SolidSeas-d0d4.4: the target's own program first while it can run here."""
    sw = StandIn("solidworks", {("step", "solidworks"), ("acis", "solidworks")}, why="not here")
    stand_ins(sw)
    assert [r.backends for r in convert.routes("step", "solidworks")] == [("native",), ("solidworks",)]
    assert convert.route("step", "solidworks").backends == ("native",)
    sw.why = None
    assert [r.backends for r in convert.routes("step", "solidworks")] == [("solidworks",), ("native",)]
    assert convert.route("step", "solidworks").backends == ("solidworks",)
    # only a STEP file's solid is written by SolidSeas: the rest wait for SOLIDWORKS
    sw.why = "not here"
    with pytest.raises(FormatNotSupportedError):
        convert.route("acis", "solidworks")


def test_the_readers_ask_the_engine_which_backend_turns_a_format_into_step(stand_ins):
    assert convert.reader("iges") is occt.BACKEND and convert.reader("occt_brep") is occt.BACKEND
    assert convert.reader("stl") is native.BACKEND  # it writes STEP of an STL's triangles
    with pytest.raises(KeyError):
        convert.reader("vrml")
    assert convert.unavailable("iges") == occt.NOT_ADDED
    assert convert.unavailable("stl") == "SolidSeas has no backend that reads STL files"
    cq = StandIn("cadquery", {("iges", "step")})
    stand_ins(StandIn("occt", {("iges", "step")}, why="off"), cq)
    assert convert.reader("iges") is cq and convert.unavailable("iges") is None


# --------------------------------------------------------------------------- native STEP, nothing added
def test_a_parasolid_file_and_a_step_part_go_to_step_without_the_occt_backend(tmp_path, capsys):
    """SolidSeas-bx4r: STEP SolidSeas writes itself no longer waits for the OCCT extension."""
    out = tmp_path / "out"
    out.mkdir()
    assert occt.BACKEND.unavailable() is not None
    result = convert.convert(XB_FIXTURE, out / "box.step", "step")
    assert (result.format, result.backend, result.source_format, result.route) == (
        "step",
        "native",
        "parasolid",
        ("native",),
    )
    assert (result.report["solids"], result.report["faces"], result.report["exact"]) == (1, 6, True)
    assert result.report["left_out"] == [] and result.report["partial"] is False
    assert _volume(result.path) == pytest.approx(_volume(STEP_FIXTURE), rel=1e-9)
    again = convert.convert(STEP_FIXTURE, out / "again.step", "step")
    assert (again.backend, again.source_format) == ("native", "step")
    assert _volume(again.path) == pytest.approx(_volume(STEP_FIXTURE), rel=1e-9)
    # an ACIS part too, which convert did not take before
    sab = tmp_path / "cube.sab"
    sab.write_bytes(S.cube(1.0).sab())
    cube = convert.convert(sab, out / "cube.step", "step")
    assert (cube.backend, cube.source_format, cube.report["solids"], cube.report["faces"]) == (
        "native",
        "acis",
        1,
        6,
    )
    # the command line, with the file_written envelope naming the backend
    code = cli.main(["convert", str(XB_FIXTURE), "--format", "step", "-o", str(out), "--json"])
    env = json.loads(capsys.readouterr().out)
    assert code == 0 and env["kind"] == "file_written" and env["data"]["source"] == "native"
    assert env["data"]["output"] == str(out / "o02_boxA.step") and env["data"]["mime"] == "model/step"
    assert validate(env, model.envelope_schema("file_written"), strict=True) == []
    code = cli.main(["convert", str(XB_FIXTURE), "--format", "step", "-o", str(out), "--force"])
    assert code == 0 and "STEP written by SolidSeas: 1 solid(s), 6 face(s)" in capsys.readouterr().out
    # IGES still needs the backend, and says which and what to add before anything is written
    empty = tmp_path / "empty"
    empty.mkdir()
    code = cli.main(["convert", str(XB_FIXTURE), "--format", "iges", "-o", str(empty), "--json"])
    env = json.loads(capsys.readouterr().out)
    assert code == 1 and env["error"]["detail"] == {"rule": "needs_extension", "value": "iges"}
    assert cli.main(["convert", str(XB_FIXTURE), "--format", "brep", "-o", str(empty)]) == 1
    err = capsys.readouterr().err
    assert "Writing BREP from Parasolid files needs the OCCT backend" in err and occt.NOT_ADDED in err
    assert list(empty.iterdir()) == []


def test_a_route_through_step_gives_the_native_step_to_the_next_backend(tmp_path, stand_ins):
    oc = StandIn("occt", {("step", "iges")})
    stand_ins(oc)
    result = convert.convert(XB_FIXTURE, tmp_path / "box.igs", "iges")
    assert (result.backend, result.route, result.source_format) == ("occt", ("native", "occt"), "parasolid")
    assert (tmp_path / "box.igs").read_bytes() == b"occt:step>iges" and result.report == {"by": "occt"}
    assert oc.given == [("step", "iges", "o02_boxA")]
    # an ACIS part's STEP goes the same way, and a name the next backend cannot hold is not sent
    sab = tmp_path / "würfel.sab"
    sab.write_bytes(S.cube(1.0).sab())
    assert convert.convert(sab, tmp_path / "cube.igs", "iges").route == ("native", "occt")
    assert oc.given[-1] == ("step", "iges", None)


# --------------------------------------------------------------------------- a backend that refuses
def test_a_document_one_backend_refuses_goes_to_the_next_route(tmp_path, stand_ins, monkeypatch):
    oc = StandIn("occt", {("step", "step")})
    stand_ins(oc)

    def refuse(*args, **kwargs):
        raise UnsupportedOperationError("an assembly", detail={"rule": "model_assembly", "value": "step"})

    monkeypatch.setattr(native.BACKEND, "convert_document", refuse)
    result = convert.convert(STEP_FIXTURE, tmp_path / "a.step", "step")
    assert (result.backend, result.route) == ("occt", ("occt",))
    assert oc.given == [("step", "step", "o02_boxA")]
    # with no other route left, the first refusal is what is said, and nothing is written
    oc.refuse = True
    with pytest.raises(UnsupportedOperationError, match="an assembly"):
        convert.convert(STEP_FIXTURE, tmp_path / "b.step", "step")
    oc.refuse, oc.why = False, "off"
    with pytest.raises(UnsupportedOperationError, match="an assembly"):
        convert.convert(STEP_FIXTURE, tmp_path / "c.step", "step")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.step"]


def test_geometry_the_native_writer_refuses_goes_to_the_next_route_too(tmp_path, stand_ins, monkeypatch):
    oc = StandIn("occt", {("step", "step")})
    stand_ins(oc)

    def lossy(*args, **kwargs):
        raise NotRepresentableError("a face it cannot write", detail={"rule": "unsupported_surface"})

    monkeypatch.setattr(native.BACKEND, "convert_document", lossy)
    assert convert.convert(STEP_FIXTURE, tmp_path / "a.step", "step").backend == "occt"
    oc.why = "off"
    with pytest.raises(NotRepresentableError):
        convert.convert(STEP_FIXTURE, tmp_path / "b.step", "step")


def test_the_native_backend_converts_bytes_and_refuses_pairs_it_does_not_declare():
    made = native.BACKEND.convert_bytes(XB_FIXTURE.read_bytes(), "parasolid", "step", name="box")
    assert made.format == "step" and made.report["solids"] == 1
    with open_model(made.data, name="box.step") as doc:
        volume = doc.scene().objects[0].measures()["volume_m3"]
    assert volume == pytest.approx(_volume(STEP_FIXTURE), rel=1e-9)
    with pytest.raises(FormatNotSupportedError, match="does not convert"):
        native.BACKEND.convert_bytes(b"x", "iges", "step")
    with pytest.raises(FormatNotSupportedError, match="does not convert"):
        native.BACKEND.convert_bytes(b"x", "parasolid", "iges")
