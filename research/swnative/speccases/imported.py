"""Cases for section 15.7: a part whose body is imported, proved on o09 (a STEP file imported
and nothing else) and o10 (the same import with a hole cut through it).

Section 15.7 does not change the listings of the member table, which the generator compiles.
It adds listings of its own (``listings/imported``) and gives each change to an existing
listing as an amendment: a fenced ``srl`` block in the section's Markdown whose first line,
``# amend <listing> <line>: <text>``, names the listing, the line and the line's text without
its comment, and whose other lines replace that line. :func:`amendments` reads them from the
section, :func:`amended` applies them, and every case assembles the amended listings, so the
text of 15.7 is what the tests prove.

The design slots are written down from what each fixture is: one body imported from a STEP
file (the box of o02, 10 by 20 by 30 mm) and, in o10, a circle sketch and a cut through all.
The properties the import adds are the STEP file's product data (15.7.6). Identity and free
slots are read from the fixture by the sections' readers, with the amended listings. Two
values of the import are read from the fixture although they describe the source file, not
the session: its path, which names a folder on the machine that made it, and its last write
time. No value read from a fixture is stored in this file.
"""

from __future__ import annotations

import copy
import re
import struct
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache

from solidseas.formats.solidworks.localbodies import iter_local_bodies
from solidseas.nativewrite import ir

from .. import listing as L
from . import archive as A
from . import cut as CUT
from . import design as D
from . import exchange as E
from . import fixture
from . import full as F
from . import headers as H
from . import text as T

SECTION = L.SPEC / "15.7-imported-body.md"
IMPORT_DIR = "imported"
CONFIG, FEATURES = A.CONFIG, A.FEATURES
LOCALBODIES = "Config-0-FeatureBodies/LocalBodies"

# The sub-folders an import holds (15.7.4), as the keys of the import item's ``folders``.
FOLDERS = (
    "surface",
    "solid",
    "axes",
    "axes_end",
    "planes",
    "planes_end",
    "graphics",
    "graphics_end",
    "sketches",
    "sketches_end",
    "curves",
    "curves_end",
)


# ------------------------------------------------------------------ amendments
@dataclass(frozen=True)
class Amendment:
    listing: str  # the listing changed
    line: int  # the line replaced, numbered from 1
    old: str  # its text without the comment
    new: tuple[L.Line, ...]  # the lines that replace it, numbered as lines of the section


_HEAD = re.compile(r"#\s*amend\s+(\S+)\s+(\d+):\s*(.*?)\s*\Z")


@cache
def amendments() -> dict[str, dict[int, Amendment]]:
    """Every amendment of section 15.7, by listing and line."""
    out: dict[str, dict[int, Amendment]] = {}
    text = SECTION.read_text(encoding="utf-8").splitlines()
    i = 0
    while i < len(text):
        if text[i].strip() != "```srl":
            i += 1
            continue
        j = i + 1
        while text[j].strip() != "```":
            j += 1
        m = _HEAD.match(text[i + 1].strip()) if i + 1 < j else None
        if m:
            new = tuple(L.Line(SECTION.name, n + 1, text[n]) for n in range(i + 2, j))
            a = Amendment(m.group(1), int(m.group(2)), m.group(3), new)
            out.setdefault(a.listing, {})[a.line] = a
        i = j + 1
    return out


def _bare(text: str) -> str:
    return " ".join(L._tokens(text))


def amended(name: str) -> list[L.Line]:
    """Listing ``name`` with section 15.7's amendments applied, and the listings it includes
    that 15.7 amends expanded in place, amended too."""
    changes = amendments().get(name, {})
    lines = L.load(L.LISTINGS / name)
    out: list[L.Line] = []
    for ln in lines:
        a = changes.get(ln.number)
        if a is not None:
            if _bare(ln.text) != _bare(a.old):
                raise L.ListingError(
                    f"{name}:{ln.number}: 15.7 amends {a.old!r}, the line is {ln.text.strip()!r}"
                )
            out += a.new
            continue
        toks = L._tokens(ln.text)
        if toks[:1] == ["@include"] and toks[1] in amendments():
            out += amended(toks[1])
        else:
            out.append(ln)
    return out


def assemble(name: str, slots: dict, archive: L.Archive | None = None) -> L.Result:
    return L.assemble(amended(name), copy.deepcopy(slots), archive)


# ------------------------------------------------------------------ the design
SOURCE = "o02_boxA.step"  # the file both parts imported (tests/fixtures), and its product data
IMPORT_NAME = SOURCE + "<1>"
BOX = ((0.0, 0.0, 0.0), (0.01, 0.02, 0.03))

# 15.7.6: the text properties the import adds, from the STEP file's product data: the
# product's name and id, the source of its definition formation, that formation's id and
# the product definition's id, in this order.
STEP_PROPERTIES = (
    ("Nomenclature", "o02_boxA"),
    ("Part Number", "o02_boxA"),
    ("Source", "NOT_KNOWN"),
    ("Revision", "ANY"),
    ("Definition", "UNKNOWN"),
)

FOLDER_NAMES = (
    "Surface Bodies1",
    "Solid Bodies1",
    "Axes1",
    "Axes1___EndTag___",
    "Planes1",
    "Planes1___EndTag___",
    "Graphics Bodies1",
    "Graphics Bodies1___EndTag___",
    "Sketches1",
    "Sketches1___EndTag___",
    "Curves1",
    "Curves1___EndTag___",
)


def import_item(uid: int, used_up: bool) -> dict:
    """The features item of an import (15.7.6): created and modified in the log, its body the
    first, its twelve sub-folders numbered just before it."""
    return {
        "name": IMPORT_NAME,
        "sketch": False,
        "cut": False,
        "fillet": False,
        "imported": True,
        "log_modified": True,
        "id": uid,
        "body_id": 101,
        "body_label": "body1",
        "used_up": used_up,
    }


FOLDER_TYPES = (
    "Surface Bodies",
    "Solid Bodies",
    "Axes",
    "Folder",
    "Planes",
    "Folder",
    "Graphics Bodies",
    "Folder",
    "Sketches",
    "Folder",
    "Curves",
    "Folder",
)


def kw_features(features: list[dict]) -> list[dict]:
    """15.7.5: ``meta.kw_features`` with each import's sub-folders and the import itself."""
    out = T.kw_features([f for f in features if not f.get("imported")])
    for f in features:
        if f.get("imported"):
            out += [
                {"id": f["id"] - 12 + k, "name": n, "type": t, "fillet": False}
                for k, (n, t) in enumerate(zip(FOLDER_NAMES, FOLDER_TYPES, strict=True))
            ]
            out.append({"id": f["id"], "name": f["name"], "type": "Multi_CAD_Imported", "fillet": False})
    return sorted(out, key=lambda g: str(g["id"]))


def _props() -> list[dict]:
    props = [
        {
            "name": n,
            "pid": 3 + k,
            "code": 0,
            "type_id": 30,
            "vt": "lpstr",
            "text": v,
            "xml_text": v,
            "xml_value": v,
            "imported": True,
        }
        for k, (n, v) in enumerate(STEP_PROPERTIES)
    ]
    return props


def design(name: str) -> dict:
    """The design slots of o09 or o10 and the slots derived from them alone."""
    uid = CUT._uid(fixture(name)[FEATURES])[IMPORT_NAME]
    lo, hi = (list(c) for c in BOX)
    centre = [(a + b) / 2 for a, b in zip(lo, hi, strict=True)]
    if name == "o10":
        s = CUT.design_items("o10")
        s["features"] = [
            import_item(uid, True) if f.get("outside") else {"fillet": False, **f, "imported": False}
            for f in s["features"]
        ]
        s["sketches"] = [f for f in s["features"] if f["sketch"]]
        for f in s["features"]:  # the faces the cut names, as 15.5.13 writes a box's (15.7.8)
            if f.get("cut"):
                f["ring"] = CUT._ring("o10")
        built = True
    else:
        item = import_item(uid, False)
        bodies = [
            {
                "id": 101,
                "name": IMPORT_NAME,
                "label": "body1",
                "feature": uid,
                "last": uid,
                "changed": [],
                "live": True,
                "from": [],
                "into": [],
            }
        ]
        sphere, hcentre = D.spheres([(lo, hi)])
        s = {
            "features": [item],
            "sketches": [],
            "bodies": bodies,
            "live_bodies": bodies,
            "body_links": [],
            "builds": [{"feature": uid}],
            "model": {
                "solid": True,
                "min": lo,
                "max": hi,
                "centre": centre,
                "sphere": sphere,
                "origin_refs": 0,
                "back_view": False,
            },
            "planes": D.plane_slots(lo, hi, centre, True),
            "hdr": {"centre": hcentre},
            "meta": {},
        }
        built = False
    real = [f for f in s["features"] if not f.get("imported")]
    s["model"].update(imported=True, built=built, box=any(not f["sketch"] and not f.get("cut") for f in real))
    # 15.7.6: the next node id is one more than the newest node's but the import's own
    s["hdr"]["next_id"] = max([uid - 1] + [f["id"] for f in real]) + 1
    s["meta"].update(
        kw_extrusions=T.kw_extrusions(real),
        kw_sketches=T.kw_sketches(real),
        kw_features=kw_features(s["features"]),
    )
    s["import"] = {"stem": SOURCE.rsplit(".", 1)[0], "format": "STEP", "protocol": "AP203"}
    s["props"] = _props()
    s["props_by_name"] = D.props_by_name(s["props"])
    return s


# ------------------------------------------------------------------ identity and free slots
IMPORT_READ = ("f.folders.*.time", "f.map_counter", "import.time")
HEADER_READ = {"import.path"}


def stand_in(archive: L.Archive) -> None:
    """o10's cut names the import's faces and writes an external object of its own, where a
    cut through a box names the extrusion's (15.5.13); section 15.7 leaves that form open
    (15.7.10). A label stands in for the extrusion's object so that the stream assembles,
    and the o10 cases compare the records before the cut."""
    archive.labels.setdefault("ext_obj", 0)


def _feature_stream(fx, s: dict) -> dict:
    """``s`` with the identity and free slots of 15.4, 15.5 and 15.7.4 read from ``fx``, as
    ``archive.read_identity`` reads them, through the amended listings."""
    s = copy.deepcopy(s)
    c0 = fx[CONFIG]
    at = c0.find(b"moCThreadRefMgr_c") + len("moCThreadRefMgr_c") + 23
    s.setdefault("config0", {}).update(
        mass_block=struct.unpack_from("<I", c0, at)[0] != 0,
        length_memo=0.0,
        curvature_time=0,
        sketch_blocks_time=0,
        mass=[0.0] * 12,
    )
    for key in A.FIXED_TIMES:
        s.setdefault("fixed", {}).setdefault(key, {})["time"] = 0
    s["fixed"]["origin"]["regen"] = 0
    for f in s["features"]:  # placeholders the reader replaces
        f.update(time=0, cache_memo=0.0)
        if f.get("imported"):
            f.update(counter_marks=0, map_counter=0, folders={k: {"time": 0} for k in FOLDERS})
        elif f["sketch"]:
            f.update(regen=0)
        else:
            f.update(counter_marks=0, counter_face1=0, counter_face2=0, counter_end=0)
    for b in s["bodies"]:
        b["regen"] = 0
    s["import"]["time"] = 0

    def run(sl, notes):
        archive = None
        for name, member in (("config-0.srl", CONFIG), ("config-0-resolvedfeatures.srl", FEATURES)):
            a = A._Probe(archive or L.Archive(), L.LISTINGS, notes)
            a.member = member
            a.run(amended(name), dict(sl))
            archive = a.archive
            stand_in(archive)

    return A.extract(fx, s, [], assemble=run, read=A.READ + IMPORT_READ)


@cache
def _slots(name: str) -> dict:
    fx = fixture(name)
    s = design(name)
    F._merge(s, T.read_identity(fx))
    F._merge(s, E.read_identity(fx))
    s["fixed"] = {"id_base": s["doc"]["stamp"] - 11 - len(s["features"])}
    for listing, member, read in H.READS:
        H._Reader(fx[member], read | HEADER_READ).run(amended(listing), s)
        for key in ("_archive", "settings_size", "tail_size"):
            s.pop(key, None)
    view = s["def"]["view"]
    view["r"] = [view["r"][str(k)] for k in range(9)]
    view["c"] = [view["c"][str(k)] for k in range(3)]
    for b in s["bodies"]:
        b["time"] = next(x["time"] for x in s["builds"] if x["feature"] == b["feature"])
    F._made(s)
    for f in s["features"]:  # the body itself, which the transmit writer gives (15.7.7)
        if f.get("imported"):
            f["transmit"] = transmit(name)
    s = _feature_stream(fx, s)
    doc = s["doc"]
    doc["iso"] = datetime.fromtimestamp(doc["unix"], UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    doc["filetime"] = (doc["unix"] + 11644473600) * 10_000_000
    F._merge(s["meta"], T.date_texts(doc["unix"], s["meta"]["created_iso"], s["meta"]["utc_offset"]))
    E.derive(s["exch"])
    return s


def slots(name: str) -> dict:
    """The one slot dict of o09 or o10, by section 15.7."""
    return copy.deepcopy(_slots(name))


def transmit(name: str) -> bytes:
    """The transmit of the body fixture ``name`` holds in ``LocalBodies``, unwrapped."""
    ((_name, _k, data),) = iter_local_bodies(fixture(name)[LOCALBODIES])
    return data


# ------------------------------------------------------------------ cases
def member_table() -> dict[str, str]:
    """Member name: listing, from the member table of README 15.0.1."""
    readme = (L.SPEC / "README.md").read_text(encoding="utf-8")
    return dict(re.findall(r"^\| \d+ \| `([^`]+)` \| [\d.]+ \| `([^`]+\.srl)` \|", readme, re.M))


def results(s: dict) -> dict[str, L.Result]:
    """Every member of the member table from one slot dict, the amended listings, the feature
    stream continuing the archive of ``Contents/Config-0``; and ``LocalBodies`` when the part
    has an imported body."""
    out: dict[str, L.Result] = {}
    table = member_table()
    first = sorted(table, key=lambda m: m != CONFIG)  # Config-0 first, for its archive
    for member in first:
        archive = None
        if member == FEATURES:
            archive = copy.deepcopy(out[CONFIG].archive)
            stand_in(archive)
        out[member] = assemble(table[member], s, archive)
    if s["model"].get("imported"):
        out[LOCALBODIES] = assemble(f"{IMPORT_DIR}/localbodies.srl", s)
    return out


def designed(name: str) -> dict:
    """The one slot dict of a designed fixture (:func:`.full.full_slots`) with the slots
    section 15.7 adds, as a part with no import has them (15.7.8)."""
    s = F.full_slots(name)
    s["model"].update(imported=False, built=s["model"]["solid"], box=s["model"]["solid"])
    for f in s["features"]:
        f["imported"] = False
    for p in s["props"]:
        p["imported"] = False
    return s


def mass_cache(data: bytes) -> tuple[int, int]:
    """The span of the mass properties cache in a ``Contents/Config-0`` (15.4.11): from the
    end of ``moCThreadRefMgr_c``'s zero bytes to the class of ``moPrtExplViewManager_c``."""
    start = data.index(b"moCThreadRefMgr_c") + len(b"moCThreadRefMgr_c") + 23
    return start, data.index(b"moPrtExplViewManager_c") - 6


# ------------------------------------------------------------------ the generator's case
# What the generator writes for an imported body alone where SOLIDWORKS' values are the
# session's: the stamps of 15.6.6 and the free counters of 15.7.6.
STAMPS = (115, 103)  # 15.6.6: doc.stamp and doc.stamp2 of an imported body alone
MARKS, MAP_COUNTER = 6, 5071  # 15.7.6: counter_marks and map_counter
BODY_REGEN = 1151  # 15.6.4: the first body's regen


def fixture_import() -> ir.Document:
    """o09's design as the IR gives it: its body and the file it read, that file's name alone
    (``docs/CLEANROOM.md`` section 5, 15.7.6), time, format, protocol and product data, and
    the body's box. The document's name is o09's file stem, as 15.6.6 gives it."""
    s = _slots("o09")
    ticks = s["import"]["time"]
    assert ticks % 10 == 0, "the file's time is kept to the microsecond"
    modified = datetime(1601, 1, 1, tzinfo=UTC) + timedelta(microseconds=ticks // 10)
    props = dict(STEP_PROPERTIES)
    body = ir.ImportedBody(
        id="i1",
        name="Imported1",
        file_name=SOURCE,
        modified=modified.isoformat().replace("+00:00", "Z"),
        format=s["import"]["format"],
        protocol=s["import"]["protocol"],
        transmit=transmit("o09"),
        box_min=BOX[0],
        box_max=BOX[1],
        solids=1,
        sheets=0,
        nomenclature=props["Nomenclature"],
        part_number=props["Part Number"],
        source=props["Source"],
        revision=props["Revision"],
        definition=props["Definition"],
    )
    return ir.Document(s["meta"]["file_stem"], [body])


def generator_slots(ident: D.Identity) -> dict:
    """o09's slot dict with the identity and free slots the generator writes for ``ident``
    (15.6.6, 15.7.6) in place of the session's, and ``import.path`` the file's name alone
    (15.7.6), with the slots derived from them derived again."""
    s = slots("o09")
    g = D.generator_identity(ir.Document(s["meta"]["file_stem"]), ident)
    for path in D.IDENTITY:
        D._put(s, path, copy.deepcopy(D._get(g, path)))
    unix, ft = g["doc"]["unix"], g["cmgr"]["created"]
    s["doc"]["stamp"], s["doc"]["stamp2"] = STAMPS
    s["fixed"]["id_base"] = s["doc"]["stamp"] - 11 - len(s["features"])
    for f in s["features"]:
        f.update(
            created=unix,
            modified=unix,
            time=ft,
            cache_memo=0.0,
            counter_marks=MARKS,
            map_counter=MAP_COUNTER,
            folders={k: {"time": ft} for k in f["folders"]},
        )
    for k, b in enumerate(s["bodies"]):
        b.update(regen=BODY_REGEN + 2 * k, time=ft)
    s["live_bodies"] = [b for b in s["bodies"] if b["live"]]
    for x in s["builds"]:
        x["time"] = ft
    s["import"]["path"] = SOURCE
    doc = s["doc"]
    doc["iso"] = datetime.fromtimestamp(unix, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    doc["filetime"] = ft
    F._merge(s["meta"], T.date_texts(unix, s["meta"]["created_iso"], s["meta"]["utc_offset"]))
    E.derive(s["exch"])
    return s
