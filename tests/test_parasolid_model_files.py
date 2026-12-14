"""Parasolid written from parts that other readers build as Parasolid bodies in memory: STEP
files, ACIS SAB files, Alibre Design parts and mesh files (``solidseas.parasolid.model_parasolid``,
and the conversion engine's ``parasolid`` target).

Each file written is read back by SolidSeas' own transmit reader: it must pass the reader's
structural check and hold the faces, the bodies, their names and the volume of what it was
written from. Whether a Parasolid kernel loads these files is not known here."""

import json

import pytest

import alibre_writers as A
import p21_writers as W
import sab_writers as S
from model_writers import Mesh, box, stl_binary
from solidseas import cli, convert
from solidseas.errors import NothingToExportError, NotRepresentableError, UnsupportedOperationError
from solidseas.formats import open_any, open_model
from solidseas.formats.solidworks.parasolid import read_file, validate
from solidseas.parasolid import MADE_BY, RES_LINEAR, RES_SIZE, SCHEMA, model_parasolid, write_parasolid
from solidseas.step import step_model
from solidseas.tessellate import tessellate_transmit
from support import FIXTURES

BOTH = ("solid", "sheet")


def _model(data: bytes, name: str, **options):
    with open_model(data, name=name) as doc:
        return model_parasolid(doc, **options)


def _volume(data: bytes, name: str) -> float:
    """The volume in mm3 of the file ``data`` as SolidSeas reads and tessellates it."""
    with open_model(data, name=name) as doc:
        return sum(o.measures()["volume_m3"] for o in doc.scene().objects) * 1e9


def _built(data: bytes, name: str) -> list:
    """The transmits the reader of the model file ``data`` builds of its bodies."""
    with open_model(data, name=name) as doc:
        return [b.transmit for b in doc.bodies()]


# What the writer fills that the readers leave unset (docs/sldprt-spec 15.7.7), by node type.
FILLED = {
    12: {"res_size", "res_linear", "region", "edge", "vertex", "highest_node_id", "state", "nom_geom_state"}
    | {"boundary_surface", "boundary_curve", "boundary_point"},
    19: {"next", "previous"},
    14: {"front_shell", "next_front", "previous_front"},
    16: {"owner", "next", "previous"},
    18: {"owner", "next", "previous", "halfedge"},
    17: {"next_at_vx"},
}
GEOMETRY_FILLED = {"owner", "next", "previous"}


def _same_nodes(source, written) -> None:
    """``written`` holds ``source``'s nodes at their indices, as they are but for the fields
    the writer fills, and the nodes it adds after them."""
    have = {n.index: n for n in written.nodes}
    for a in source.nodes:
        b = have[a.index]
        assert b.type == a.type, a.index
        names = source.field_names(a.type)
        filled = FILLED.get(a.type, GEOMETRY_FILLED if a.type in range(29, 140) else set())
        for name, x, y in zip(names, a.vals, b.vals, strict=True):
            if name not in filled and not (name == "node_id" and not x):
                assert x == y, (a.tname, a.index, name)
    assert min(n.index for n in written.nodes if n.index not in {a.index for a in source.nodes}) > max(
        a.index for a in source.nodes
    )


def _back(m, rel: float = 1e-9) -> dict:
    """``m`` written as .x_b and as .x_t and read back: each passes the reader's check and
    holds the faces and volume of the other; the binary one's reading."""
    seen = []
    for data, name in ((m.x_b(), "back.x_b"), (m.x_t(), "back.x_t")):
        xt = read_file(data)
        report = validate(xt)
        assert report["ok"], report
        assert xt.schema == SCHEMA and xt.trailing == 0
        faces = sum(1 for nd in xt.nodes if nd.type == 14)
        seen.append({"faces": faces, "volume": _volume(data, name), "root": xt.by_index()[1].tname, "xt": xt})
    binary, text = seen
    assert text["faces"] == binary["faces"] and text["root"] == binary["root"]
    assert text["volume"] == pytest.approx(binary["volume"], rel=max(rel, 1e-6))
    return binary


@pytest.mark.parametrize(
    ("items", "faces", "volume", "names"),
    [
        (lambda f: [W.box_brep(f)], 6, 6000.0, ["box"]),
        (lambda f: [W.cylinder_brep(f, split=False)], 3, None, ["cylinder"]),
        (lambda f: [W.void_box_brep(f)], 12, None, ["void box"]),
        (
            lambda f: [W.box_brep(f, name="a"), W.box_brep(f, origin=(20, 0, 0), name="b")],
            12,
            12000.0,
            ["a", "b"],
        ),
    ],
    ids=["box", "cylinder", "void", "two_bodies"],
)
def test_a_step_part_is_written_from_the_bodies_the_reader_built(items, faces, volume, names):
    f, _ids = W.part_file(items)
    data = f.bytes()
    m = _model(data, "part.step")
    assert m.source_format == "step" and m.name == "part" and m.valid
    assert list(m.bodies) == names and m.counts["bodies"] == m.counts["solids"] == len(names)
    assert m.counts["faces"] == faces and m.counts["sheets"] == 0
    got = _back(m)
    assert got["faces"] == faces
    built = _built(data, "part.step")
    want = volume or sum(tessellate_transmit(x).measures()["volume"] for x in built) * 1e9
    assert got["volume"] == pytest.approx(want, rel=1e-9)
    if len(names) == 1:
        assert got["root"] == "BODY"
        _same_nodes(built[0], got["xt"])
    else:  # as SOLIDWORKS writes a multi-body part: an assembly of its bodies where they lie
        assert got["root"] == "ASSEMBLY"
        with open_model(m.x_b(), name="two.x_b") as doc:
            tree = doc.tree()
        assert [n.name for n in tree.nodes] == ["part", *names]
    for nd in got["xt"].nodes:
        if nd.type == 12:  # every BODY has Parasolid's own size box and resolution
            fields = got["xt"].field_names(12)
            assert nd.vals[fields.index("res_size")] == RES_SIZE
            assert nd.vals[fields.index("res_linear")] == RES_LINEAR


def _walk(xt, first: int, link: str) -> list:
    idx = xt.by_index()
    out, i = [], first
    while i and len(out) <= len(xt.nodes):
        out.append(idx[i])
        i = idx[i].vals[xt.field_names(idx[i].type).index(link)]
    return out


def test_a_written_body_carries_what_the_xt_format_has_a_body_carry():
    """The contract of docs/sldprt-spec 15.7.7, on a box and a box with a cavity: the void
    exterior region first, a void shell holding each solid shell's faces as front faces,
    edges and vertices chained in the body and owned by it, the fins at each vertex
    chained, the geometry chained and owned by what uses it, unique node ids."""
    for items, regions in ((lambda f: [W.box_brep(f)], "VS"), (lambda f: [W.void_box_brep(f)], "VSV")):
        f, _ids = W.part_file(items)
        xt = read_file(_model(f.bytes(), "part.step").x_b())
        idx = xt.by_index()
        fn = xt.field_names

        def get(nd, name, fn=fn):
            return nd.vals[fn(nd.type).index(name)]

        body = idx[1]
        chain = _walk(xt, get(body, "region"), "next")
        assert "".join(get(r, "type") for r in chain) == regions
        assert all(get(r, "body") == 1 for r in chain)
        faces = [nd for nd in xt.nodes if nd.type == 14]
        for r in chain:
            for sh in _walk(xt, get(r, "shell"), "next"):
                if get(r, "type") == "S":
                    assert get(sh, "body") == 1 and get(sh, "front_face") == 0
                else:  # a void shell: the same faces seen from the void
                    front = _walk(xt, get(sh, "front_face"), "next_front")
                    assert get(sh, "body") == 0 and front and get(sh, "face") == 0
                    assert all(get(face, "front_shell") == sh.index for face in front)
        assert all(get(face, "front_shell") and get(face, "shell") for face in faces)
        edges = _walk(xt, get(body, "edge"), "next")
        vertices = _walk(xt, get(body, "vertex"), "next")
        assert sorted(e.index for e in edges) == sorted(nd.index for nd in xt.nodes if nd.type == 16)
        assert sorted(v.index for v in vertices) == sorted(nd.index for nd in xt.nodes if nd.type == 18)
        assert all(get(e, "owner") == 1 for e in edges) and all(get(v, "owner") == 1 for v in vertices)
        for v in vertices:  # three fins end at each corner of a box
            fins = _walk(xt, get(v, "halfedge"), "next_at_vx")
            assert len(fins) == 3 and all(get(fin, "vertex") == v.index for fin in fins)
        for head, used_by in (("boundary_surface", 14), ("boundary_curve", 16), ("boundary_point", 18)):
            geometry = _walk(xt, get(body, head), "next")
            assert geometry and all(idx[get(g, "owner")].type == used_by for g in geometry), head
        ids = [nd.vals[0] for nd in xt.nodes if fn(nd.type)[:1] == ["node_id"]]
        assert len(set(ids)) == len(ids) and 0 not in ids and get(body, "highest_node_id") == max(ids)
        assert (get(body, "state"), get(body, "nom_geom_state")) == (1, 1)


def test_the_transmit_alone_is_neutral_binary_with_no_header():
    m = _model(W.box_file(), "box.step")
    data = m.transmit_bytes()
    after_header = m.x_b().split(b"**END_OF_HEADER", 1)[1].split(b"\n", 1)[1]
    assert data.startswith(b"PS\x00\x00") and data == after_header
    assert validate(read_file(data))["ok"]


def test_the_header_says_solidseas_made_the_bodies():
    m = _model(W.box_file(), "box.step")
    head = m.x_t("box").split(b"**END_OF_HEADER", 1)[0].decode("ascii")
    assert f"FRU={MADE_BY};" in head and "APPL=SolidSeas;" in head
    assert "FORMAT=text;" in head and "KEY=box;" in head and "FILE=box.x_t;" in head
    assert "SCH=SCH_1300000_13006;" in head
    assert b"FORMAT=binary;" in m.x_b("box")


def test_the_box_solidworks_exported_as_step_stl_and_3mf_is_its_own_six_faces():
    for name in ("o02_boxA.step", "o02_boxA.STL", "o02_boxA.3mf"):
        with open_any(str(FIXTURES / name)) as doc:
            m = model_parasolid(doc)
        assert (m.counts["bodies"], m.counts["solids"], m.counts["faces"]) == (1, 1, 6), name
        assert _back(m)["volume"] == pytest.approx(6000.0, rel=1e-6), name


@pytest.mark.parametrize(
    ("make", "faces"),
    [(lambda: S.cube(1.0), 6), (S.cylinder, 3), (S.ring_torus, 1)],
    ids=["cube", "cylinder", "torus"],
)
def test_an_acis_sab_file_is_written_from_its_bodies(make, faces):
    data = make().sab()
    m = _model(data, "shape.sab")
    assert m.source_format == "acis" and m.counts["faces"] == faces
    (built,) = _built(data, "shape.sab")
    got = _back(m)
    assert got["volume"] == pytest.approx(tessellate_transmit(built).measures()["volume"] * 1e9, rel=1e-9)
    _same_nodes(built, got["xt"])


def test_an_alibre_part_is_written_from_its_acis_body_and_an_assembly_is_refused():
    m = _model(A.part(), "cube.AD_PRT")
    assert m.source_format == "alibre" and m.bodies == ("cube",) and m.counts["faces"] == 6
    assert _back(m)["root"] == "BODY"
    with pytest.raises(UnsupportedOperationError) as exc:
        _model(A.assembly([A.Placed(A.CUBE_GUID)]), "pair.AD_ASM")
    assert exc.value.detail == {"rule": "model_assembly", "value": "alibre"}


def test_what_the_step_export_refuses_is_refused_here_too():
    with pytest.raises(UnsupportedOperationError) as exc:
        _model(W.assembly_file(), "asm.step")
    assert exc.value.detail == {"rule": "model_assembly", "value": "step"}
    f, _ids = W.part_file(
        lambda f: [W.box_brep(f, name="whole"), W.box_brep(f, (5, 5, 5), (30, 0, 0), name="cut")]
    )
    text = f.bytes()
    at = text.index(b"PLANE('',", text.index(b"MANIFOLD_SOLID_BREP('whole'"))
    text = text[:at] + b"HYPERBOLIC_THING(''," + text[at + len(b"PLANE('',") :]
    with pytest.raises(NotRepresentableError) as exc:
        _model(text, "damaged.step")
    assert exc.value.detail == {"rule": "faces_left_out", "value": 1}
    m = _model(text, "damaged.step", allow_partial=True)
    assert m.bodies == ("whole",) and "parasolid_bodies_left_out" in {w.code for w in m.warnings}
    assert _back(m)["faces"] == 6


def test_a_mesh_is_written_as_solids_and_sheets_of_planar_faces():
    b = box(10, 20, 30)
    m = _model(stl_binary(b), "box.stl")
    assert m.source_format == "stl" and m.bodies == ("box",)
    assert (m.counts["solids"], m.counts["faces"]) == (1, 6)
    assert _back(m)["volume"] == pytest.approx(6000.0, rel=1e-9)
    # an open mesh is a sheet, written only when sheets are asked for
    open_box = stl_binary(Mesh("open", b.vertices, b.triangles[2:]))
    m = _model(open_box, "open.stl")
    assert (m.counts["solids"], m.counts["sheets"], m.counts["faces"]) == (0, 1, 5)
    with pytest.raises(NothingToExportError) as exc:
        _model(open_box, "open.stl", body_types=("solid",))
    assert exc.value.detail["rule"] == "sheets_not_asked"
    # a side of three triangles has no inside: refused unless left out
    fin = Mesh("fin", [*b.vertices, (5.0, -5.0, 0.0)], [*b.triangles, (0, 1, 8)])
    with pytest.raises(NotRepresentableError) as exc:
        _model(stl_binary(fin), "fin.stl")
    assert exc.value.detail["rule"] == "non_manifold"


def test_only_model_files_are_written_this_way():
    with open_any(str(FIXTURES / "o02_boxA.x_b")) as doc:
        with pytest.raises(UnsupportedOperationError) as exc:
            model_parasolid(doc)
    assert exc.value.detail["rule"] == "model_file"
    with pytest.raises(Exception) as exc:
        _model(W.box_file(), "box.step", body_types=("wire",))
    assert exc.value.detail == {"parameter": "body_types"}


def test_a_written_file_is_a_new_file(tmp_path):
    m = _model(W.box_file(), "box.step")
    path, size = write_parasolid(m, tmp_path / "box.x_b")
    assert size == len(m.x_b("box")) and read_file((tmp_path / "box.x_b").read_bytes()).nodes
    from solidseas.errors import OutputRefusedError

    with pytest.raises(OutputRefusedError):
        write_parasolid(m, tmp_path / "box.x_b")


# --------------------------------------------------------------------------- the engine and the command
def test_the_engine_writes_parasolid_of_what_its_readers_build_text_unless_binary_is_asked(tmp_path):
    from solidseas.convert import native

    assert ("stl", "parasolid") in native.BACKEND.pairs() and ("step", "parasolid") in native.BACKEND.pairs()
    assert ("solidworks", "parasolid") not in native.BACKEND.pairs()  # its own bodies: Export Parasolid
    assert [r.backends for r in convert.routes("step", "parasolid")] == [("native",)]
    assert [r.backends for r in convert.routes("iges", "parasolid")] == [("occt", "native")]
    assert convert.routes("solidworks", "parasolid") == []
    assert convert.target_format("x_b") == convert.target_format("parasolid") == "parasolid"
    assert convert.target_name("parasolid") == "Parasolid"
    src = tmp_path / "box.step"
    src.write_bytes(W.box_file())
    asked = (("parasolid", "a.x_t", False), ("parasolid", "b.x_b", True), ("x_b", "c.x_t", True))
    for fmt, name, binary in asked:
        result = convert.convert(src, tmp_path / name, fmt)
        data = (tmp_path / name).read_bytes()
        assert (result.format, result.backend, result.source_format) == ("parasolid", "native", "step")
        assert result.report["solids"] == 1 and result.report["faces"] == 6
        body = data.split(b"**END_OF_HEADER", 1)[1].lstrip(b"*\r\n")
        assert body.startswith(b"PS") == binary, name
        assert validate(read_file(data))["ok"]


def test_the_command_line_converts_a_step_part_to_parasolid(tmp_path, capsys):
    src = tmp_path / "in" / "box.step"
    src.parent.mkdir()
    src.write_bytes(W.box_file())
    out = tmp_path / "out"
    out.mkdir()
    code = cli.main(["convert", str(src), "--format", "x_b", "-o", str(out), "--json"])
    env = json.loads(capsys.readouterr().out)
    assert code == 0, env
    assert (out / "box.x_b").is_file() and read_file((out / "box.x_b").read_bytes()).nodes
    code = cli.main(["convert", str(src), "--format", "parasolid", "-o", str(out / "box.x_t")])
    said = capsys.readouterr()
    assert code == 0 and "Parasolid written by SolidSeas: 1 solid(s), 6 face(s)" in said.err + said.out
    code = cli.main(["convert", str(src), "--format", "x_t", "-o", str(out / "wrong.x_b"), "--json"])
    env = json.loads(capsys.readouterr().out)
    assert code != 0 and env["error"]["detail"]["rule"] == "output_extension"


def test_the_step_export_and_the_parasolid_agree_on_the_faces():
    f, _ids = W.part_file(lambda f: [W.box_brep(f, name="a"), W.void_box_brep(f)])
    with open_model(f.bytes(), name="pair.step") as doc:
        step = step_model(doc).counts
        m = model_parasolid(doc)
    assert m.counts["faces"] == step["faces"] and m.counts["solids"] == step["solids"]
