"""Section 15.7 of the generation specification: a part whose body is imported.

Analysis side of the clean room (docs/CLEANROOM.md): these tests read the
SOLIDWORKS-made fixtures o09 (a STEP file imported) and o10 (the same import cut
through), and the designed parts, to prove 15.7's listings and its amendments to the
listings of the member table (15.7.8). Only verdicts and specification-level
descriptions of a difference go to the implementation.
"""

import re

import pytest

from solidseas.formats.solidworks import parasolid as P
from swnative import listing as L
from swnative.speccases import cut as CUT
from swnative.speccases import fixture
from swnative.speccases import full as F
from swnative.speccases import imported as I

SPEC = L.SPEC
IMPORTED = L.LISTINGS / I.IMPORT_DIR


def test_every_amendment_names_a_line_that_is_there():
    """15.7.9: each amendment's line has the text it names, and every block parsed."""
    blocks = re.findall(r"^```srl\n# amend ", I.SECTION.read_text(encoding="utf-8"), re.M)
    found = I.amendments()
    assert sum(len(v) for v in found.values()) == len(blocks) == 25
    for name in found:
        I.amended(name)  # raises when a line has moved or changed


@pytest.mark.parametrize("member", sorted(I.member_table()) + [I.LOCALBODIES])
def test_o09_is_given_whole(member):
    """15.7.8: every member of o09 that the generator writes, byte for byte."""
    res = I.results(I.slots("o09"))[member]
    assert L.first_difference(res, fixture("o09")[member]) is None


@pytest.mark.parametrize("member", sorted(set(I.member_table()) - {I.CONFIG, I.FEATURES}) + [I.LOCALBODIES])
def test_o10s_members_but_two_are_given_whole(member):
    res = I.results(I.slots("o10"))[member]
    assert L.first_difference(res, fixture("o10")[member]) is None


def test_o10s_config_0_is_given_but_for_its_tail_size_and_mass_cache():
    """15.7.8: o10's Contents/Config-0 with the four bytes of its tail size and its mass
    properties cache (15.4.11) left out of the comparison."""
    res = I.results(I.slots("o10"))[I.CONFIG]
    got, want = res.data, fixture("o10")[I.CONFIG]
    lines = (L.LISTINGS / "config-0.srl").read_text(encoding="utf-8").splitlines()
    size = next(r.offset for r in res.runs if r.source == "config-0.srl" and "tail_size" in lines[r.line - 1])
    (a, b), (a2, b2) = I.mass_cache(got), I.mass_cache(want)
    assert a == a2 and len(want) - b2 == len(got) - b
    assert got[:size] == want[:size] and got[size + 4 : a] == want[size + 4 : a2]
    assert got[b:] == want[b2:]


def test_o10s_feature_stream_is_given_up_to_the_cuts_imported_faces():
    """15.7.8: o10's feature stream, the import's records and the sketch included, byte for
    byte up to the cut's first entry naming one of the import's faces (15.5.13)."""
    res = I.results(I.slots("o10"))[I.FEATURES]
    want = fixture("o10")[I.FEATURES]
    cut_start = next(r.offset for r in res.runs if r.source == CUT.CUT)
    diff = next(k for k in range(len(res.data)) if res.data[k] != want[k])
    assert diff > cut_start
    entry = want.find(b"moSimpleSurfIdRep_c")
    assert cut_start < entry and diff == entry - 2  # the class name's length, in the first such entry
    import_start = next(r.offset for r in res.runs if r.source == "import-feature.srl")
    assert import_start < cut_start


@pytest.mark.parametrize("name", F.PARTS)
def test_the_amendments_leave_the_designed_parts_alone(name):
    """15.7.6: with 15.7's slots as a part with no import has them, the amended listings
    give each designed part's members byte for byte, as the listings themselves do."""
    fx = fixture(name)
    for member, res in I.results(I.designed(name)).items():
        assert L.first_difference(res, fx[member]) is None, member


def test_the_import_adds_its_folders_and_properties():
    """15.7.4 to 15.7.6: the import's creation number lies 12 above its folders', the next
    feature takes the one after it, and its five properties are marked."""
    s9, s10 = I.slots("o09"), I.slots("o10")
    imp = next(f for f in s9["features"] if f["imported"])
    assert imp["id"] == 38 and s9["hdr"]["next_id"] == 38
    sketch = next(f for f in s10["features"] if f["sketch"])
    assert sketch["id"] == imp["id"] + 1
    assert [p["name"] for p in s9["props"]] == [n for n, _v in I.STEP_PROPERTIES]
    kw = {g["id"]: g["type"] for g in s9["meta"]["kw_features"]}
    assert kw[38] == "Multi_CAD_Imported" and kw[26] == "Surface Bodies" and kw[37] == "Folder"


def _transmit(name: str) -> P.XtTransmit:
    return P.parse_binary(I.transmit(name))


def _fields(xt: P.XtTransmit):
    lay = {t: [f[0] for f in xt.layouts[t]] for t in xt.layouts}

    def get(nd, field):
        return nd.vals[lay[nd.type].index(field)]

    return get


@pytest.mark.parametrize("name", ["o09", "o10"])
def test_the_local_body_is_a_neutral_binary_transmit_of_one_body(name):
    """15.7.7: the form, the header, the root and the node ids."""
    raw = I.transmit(name)
    assert raw[:4] == b"PS\x00\x00"
    xt = P.parse_binary(raw)
    assert xt.modeller == ": TRANSMIT FILE created by modeller version 3501251"
    assert xt.schema == "SCH_3501251_35102_13006" and xt.max_types == 231 and xt.usfld == 0
    get = _fields(xt)
    root = xt.nodes[0]
    assert root.index == 1 and root.type == 12 and get(root, "body_type") == 1
    lay = {t: [f[0] for f in xt.layouts[t]] for t in xt.layouts}
    ids = [nd.vals[0] for nd in xt.nodes if lay[nd.type][:1] == ["node_id"]]
    assert len(ids) == len(set(ids)) and get(root, "highest_node_id") == max(ids)
    assert P.write_binary(xt) == raw  # every field is held, so the writer's model is enough


def test_the_local_body_has_an_exterior_region_and_its_chains():
    """15.7.7: the topology SOLIDWORKS writes, as the transmit writer must."""
    xt = _transmit("o09")
    get = _fields(xt)
    by = {nd.index: nd for nd in xt.nodes}
    body = xt.nodes[0]
    ext = by[get(body, "region")]
    solid = by[get(ext, "next")]
    assert (get(ext, "type"), get(solid, "type")) == ("V", "S")
    assert get(solid, "previous") == ext.index
    shell, outer = by[get(solid, "shell")], by[get(ext, "shell")]
    assert get(body, "shell") == shell.index and get(shell, "body") == 1 and get(outer, "body") == 0
    faces = [nd for nd in xt.nodes if nd.type == 14]
    assert {(get(f, "shell"), get(f, "front_shell")) for f in faces} == {(shell.index, outer.index)}

    def chain(head, field="next"):
        out = []
        while head:
            out.append(head)
            head = get(by[head], field)
        return out

    assert len(chain(get(shell, "face"))) == len(chain(get(outer, "front_face"), "next_front")) == 6
    for head, ntype in (
        ("edge", 16),
        ("vertex", 18),
        ("boundary_surface", 50),
        ("boundary_curve", 30),
        ("boundary_point", 29),
    ):
        assert sorted(chain(get(body, head))) == sorted(nd.index for nd in xt.nodes if nd.type == ntype), head
    owners = {t: {by[get(nd, "owner")].type for nd in xt.nodes if nd.type == t} for t in (16, 18, 29, 30, 50)}
    assert owners == {16: {12}, 18: {12}, 29: {18}, 30: {16}, 50: {14}}
    fins = [nd for nd in xt.nodes if nd.type == 17]
    assert sum(1 for f in fins if get(f, "next_at_vx")) == 16 and len(fins) == 24
    assert all(get(v, "halfedge") for v in xt.nodes if v.type == 18)
    assert (get(body, "res_size"), get(body, "res_linear")) == (1000.0, 1e-08)
    assert (get(body, "state"), get(body, "nom_geom_state")) == (1, 1)
    assert all(get(nd, "tolerance") == P.NULL_DOUBLE for nd in xt.nodes if nd.type in (14, 16, 18))


def test_the_face_ids_number_the_faces_in_transmit_order():
    """15.7.7: FACE_ID_2001 numbers the faces from 0 in transmit order, after the import's
    creation number and creation time, the numbers by which o10's cut names faces (15.5.13)."""
    xt = _transmit("o09")
    get = _fields(xt)
    by = {nd.index: nd for nd in xt.nodes}
    s = I.slots("o09")
    imp = next(f for f in s["features"] if f["imported"])
    numbers = []
    for face in (nd for nd in xt.nodes if nd.type == 14):
        a = get(face, "attributes_features")
        while a:
            att = by[a]
            ident = by[get(by[get(att, "definition")], "identifier")].vals[0]
            if ident == "FACE_ID_2001":
                first = next(list(by[x].vals[0]) for x in get(att, "fields") if x)  # the first integers
                assert first[1:4] == [imp["id"], s["doc"]["created"], 0]
                numbers.append(first[4])
            a = get(att, "next")
    assert numbers == list(range(6))
    assert {e["face"] for e in CUT._ring("o10")} <= set(numbers)


def test_section_15_7_names_every_slot_its_listings_read():
    """15.7.6 (or the shared table of README 15.0.2, or section 15.6) names every slot the
    listings of listings/imported and the amendments read."""
    text = (
        I.SECTION.read_text(encoding="utf-8")
        + (SPEC / "README.md").read_text(encoding="utf-8")
        + (SPEC / "15.6-design-to-slots.md").read_text(encoding="utf-8")
    )
    named = set(re.findall(r"`([a-z_][\w.<>]*)`", text))
    lines = [ln for p in IMPORTED.glob("*.srl") for ln in p.read_text(encoding="utf-8").splitlines()]
    lines += [ln.text for a in I.amendments().values() for x in a.values() for ln in x.new]
    toks = [L._tokens(ln) for ln in lines]
    local = {t[2] for t in toks if t[:1] == ["@sized"]}
    loops = {"f", "p", "b", "g", "s"}
    missing = set()
    for tok in (tok for t in toks for tok in t):
        for ref in re.findall(r"\$\{?=?([A-Za-z_][\w.]*)", tok):
            parts = [x for x in ref.rstrip(".").split(".") if not x.isdigit()]
            if parts[0] in local or parts[0].endswith("_index"):
                continue
            if parts[0] in loops:
                if len(parts) > 1 and not any(n == parts[1] or n.startswith(parts[1] + ".") for n in named):
                    missing.add(".".join(parts[:2]))
                continue
            path = ".".join(parts)
            if not any(".".join(parts[:k]) in named for k in range(min(2, len(parts)), len(parts) + 1)):
                missing.add(path)
    assert sorted(missing) == []
