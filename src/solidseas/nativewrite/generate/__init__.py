"""The clean-room generator: a ``ParametricDocumentIR`` part to a native ``.sldprt``.

Written from the generation specification alone (``docs/sldprt-spec/``,
section 15 of ``docs/NATIVE_SLDPRT_WRITER.md``) under the rules of
``docs/CLEANROOM.md``. The interface is section 15.0.7:

- :func:`plan` turns a design into the slot dict (15.6), or refuses it; a part
  whose one feature is a body imported from STEP follows 15.7;
- :func:`assemble` turns a slot dict into the 35 members of 15.0.1, and the
  members an imported body adds (15.7.2), by running the specification's
  listings with the amendments of 15.7.9, compiled into :mod:`._listings`;
- :func:`write_part` is ``plan``, then ``assemble``, then the container
  (15.1.1);
- ``SPEC_CONSTANTS`` is every constant run longer than 31 bytes the listings
  give, for the clean-room test.

Nothing here opens a file while it runs.
"""

from collections.abc import Mapping
from functools import cache

from .. import ir
from ..container import Member, build_container
from . import _listings, listing
from .listing import ListingError
from .slots import TRANSMIT_FLAG, Identity, NativeWriteUnsupported, Plan, plan

__all__ = [
    "Identity",
    "ListingError",
    "NativeWriteUnsupported",
    "Plan",
    "SPEC_CONSTANTS",
    "assemble",
    "container_key",
    "internal_attr",
    "members_of",
    "plan",
    "write_part",
]

MEMBERS = tuple(m for m, _section, _file in _listings.MEMBERS)  # spec 15.0.1
IMPORT_MEMBERS = tuple(m for m, _section, _file in _listings.IMPORT_MEMBERS)  # spec 15.7.2, 15.7.3
# The feature stream goes on with the archive Config-0 leaves (15.0.4, 15.6.1).
CONTINUES = {"Contents/Config-0-ResolvedFeatures": "Contents/Config-0"}  # spec 15.6.1
DOS_TIME = 0xB719  # spec 15.1.1.2: every member but Header2
DOS_TIME_HEADER2 = 0xB6C4  # spec 15.1.1.2: Header2
DOS_DATE = 0x1A6D  # spec 15.1.1.2: every member
RAND_MUL, RAND_ADD = 214013, 2531011  # spec 15.1.1.1, FORMAT.md 2.7: MSVC rand()
RAND_MASK = 0x7FFF  # spec 15.1.1.1: output (state >> 16) & 0x7FFF
KEY_INDICES = range(1, 1000)  # spec 15.1.1.1: k from 1 to 999
CONSTANT_RUN = 32  # spec 15.0.7, CLEANROOM.md 4: runs longer than 31 bytes
_BINARY_BYTES = frozenset([*range(0, 7), *range(14, 26), *range(28, 32)])  # spec 15.1.1.2
_TEXT_BYTES = frozenset([9, 10, 13, *range(32, 256)])  # spec 15.1.1.2


def is_xml(member: str) -> bool:
    """Whether ``member`` is one of the XML listings whose ``${...}`` are escaped (15.1.2)."""
    return member.endswith((".xml", ".rels")) or member.startswith("swXmlContents/")


def members_of(slots: Mapping) -> tuple[str, ...]:
    """The members a part holds: the 35 of section 15.0.1, and with an imported body
    (``model.imported``) the members 15.7.2 adds, all sorted by their names' UTF-8 bytes as
    15.1.1.2 orders them."""
    try:
        imported = bool(listing.lookup(slots, "model.imported"))
    except KeyError:
        imported = False  # a slot dict without it: the listings that read it say so
    names = MEMBERS + (IMPORT_MEMBERS if imported else ())
    return tuple(sorted(names, key=lambda n: n.encode("utf-8")))  # spec 15.1.1.2


def assemble(slots: Mapping) -> dict[str, bytes]:
    """Every member of the part, by name and in the order of 15.1.1.2, from a complete slot
    dict: the 35 of section 15.0.1, and for a part with an imported body those of 15.7.2."""
    out: dict[str, bytes] = {}
    archives: dict[str, listing.Archive | None] = {}
    for name in members_of(slots):
        prev = archives.get(CONTINUES.get(name, ""))
        result = listing.run(_listings.LISTINGS[name], slots, archive=prev, xml=is_xml(name))
        out[name] = result.data
        archives[name] = result.archive
    return out


# ------------------------------------------------------------------ the container (15.1.1)
@cache
def _rand_low_bytes() -> bytes:
    """R[0] to R[16 * 999 + 15]: the low bytes of MSVC rand() from its default start, 1."""
    state = 1  # spec 15.1.1.1: the default seed of rand()
    out = bytearray()
    for _ in range(16 * KEY_INDICES[-1] + 16):
        state = (state * RAND_MUL + RAND_ADD) % 2**32
        out.append(((state >> 16) & RAND_MASK) & 0xFF)  # spec 15.1.1.1: the low byte of each output
    return bytes(out)


def container_key(k: int) -> tuple[bytes, tuple[bytes, bytes, bytes]]:
    """The key and the (local, directory, end) signatures for key index ``k`` (15.1.1.1)."""
    if k not in KEY_INDICES:
        raise ValueError(f"key index {k} is outside 1 to 999")
    r = _rand_low_bytes()
    b = 16 * k
    key = r[b : b + 4]
    sigs = (r[b + 4 : b + 8][::-1], r[b + 8 : b + 12][::-1], r[b + 12 : b + 16][::-1])
    return key, sigs


def internal_attr(data: bytes) -> int:
    """15.1.1.2: 1 when the member holds no binary control byte and at least one text byte."""
    seen = set(data)
    return int(bool(seen) and not seen & _BINARY_BYTES and bool(seen & _TEXT_BYTES))


def write_part(doc: ir.Document, *, identity: Identity | None = None, allow_partial: bool = False) -> bytes:
    """The whole ``.sldprt`` for ``doc``: :func:`plan`, :func:`assemble`, then the container."""
    p = plan(doc, identity=identity, allow_partial=allow_partial)
    members = assemble(p.slots)
    key, signatures = container_key(p.identity.key_index)
    return build_container(
        [
            Member(
                name=name,
                data=data,
                dos_time=DOS_TIME_HEADER2 if name == "Header2" else DOS_TIME,
                dos_date=DOS_DATE,
                internal_attr=internal_attr(data),
            )
            for name, data in members.items()
        ],
        key=key,
        signatures=signatures,
    )


# ------------------------------------------------------------------ SPEC_CONSTANTS (15.0.7)
def _box(n: int, x0: float, y0: float, x1: float, y1: float, depth: float) -> list:
    pts = [ir.Point(f"p{n}{i}", x, y) for i, (x, y) in enumerate(((x0, y0), (x1, y0), (x1, y1), (x0, y1)))]
    lines = [ir.Curve(f"l{n}{i}", "line", [pts[i].id, pts[(i + 1) % 4].id]) for i in range(4)]
    sk = ir.Sketch(f"s{n}", f"Sketch{n}", ir.Plane.named("xy"), pts, lines)
    return [sk, ir.Extrude(f"e{n}", f"Extrude{n}", sk.id, depth)]


def _hole(n: int, cx: float, cy: float, r: float) -> list:
    """A circle on the Front Plane cut through all in both directions (15.6.2)."""
    centre = ir.Point(f"c{n}", cx, cy)
    circle = ir.Curve(f"k{n}", "circle", [centre.id], radius=r)
    sk = ir.Sketch(f"s{n}", f"Sketch{n}", ir.Plane.named("xy"), [centre], [circle])
    cut = ir.Extrude(f"e{n}", f"Cut{n}", sk.id, 0.0, operation="cut", end="through_all", direction="midplane")
    return [sk, cut]


def _rounds(box: list, hole: list, rf: float, rh: float) -> list:
    """o11's fillets on a box at the origin and its hole (15.6.2, 15.0.7).

    A fillet of radius ``rf`` on the box's four edges along its depth, right after the box,
    then the hole, then a fillet of radius ``rh`` on the hole's edge on the box's far face.
    Each edge is named by a point on it: halfway up each corner of the rectangle, and on
    the hole's +x side on the far face.
    """
    sk, ex = box
    low, high = sk.points[0], sk.points[2]  # the rectangle's first and opposite corners (_box)
    depth = ex.depth
    corners = ((low.x, low.y), (high.x, low.y), (high.x, high.y), (low.x, high.y))
    on_box = [ir.EdgeRef((x, y, depth / 2)) for x, y in corners]
    centre, circle = hole[0].points[0], hole[0].curves[0]
    on_hole = [ir.EdgeRef((centre.x + circle.radius, centre.y, depth))]
    return [
        *box,
        ir.Fillet("r1", "Round1", on_box, rf),
        *hole,
        ir.Fillet("r2", "Round2", on_hole, rh),
    ]


def _imported(file_name: str, modified: str, size: tuple, texts: tuple) -> ir.ImportedBody:
    """The imported shape's body (15.0.7): one solid of box ``size`` at the origin, from a
    STEP file of protocol AP203, with the five property texts of 15.7.6 in their order."""
    nomenclature, part_number, source, revision, definition = texts
    return ir.ImportedBody(
        "i1",
        "Imported1",
        file_name,
        modified,
        "STEP",  # spec 15.0.7, 15.7.6: a STEP file
        "AP203",  # spec 15.0.7, 15.7.6: of protocol AP203
        TRANSMIT_FLAG,  # spec 15.0.7: a stand-in; LocalBodies is left out of the comparison
        (0.0, 0.0, 0.0),
        size,
        nomenclature=nomenclature,
        part_number=part_number,
        source=source,
        revision=revision,
        definition=definition,
    )


def _shapes() -> list[tuple[tuple[ir.Document, Identity], ...]]:
    """The shapes SPEC_CONSTANTS is measured on, each in two variants.

    An empty part, one box, two boxes and one box with a hole (15.6.8's examples), each
    made once with 15.6.8's sizes and once with other sizes, and each with its own
    identity. The two identities give texts of the same lengths (the same weekday and
    month name lengths, one-digit hours), so the members line up byte for byte. The
    hole is a circle inside the box's rectangle, cut through all in both directions; in
    the two variants its centre and radius differ and the box's depth is written with
    the same number of digits, so its members line up too.

    The last shape is one box with five file custom properties, one of each form of
    15.6.9 in order: a text, a whole number, a real number, a date and yes or no. In
    the two variants each name and each value as typed has the same length and differs
    from the first character on, the yes or no property is true in both, and the names
    sort by ``props_by_name`` in the design's order.

    The fillet shape is one box with o11's fillets (15.0.7): a fillet on the box's four
    edges along its depth, the hole, and a fillet on the hole's edge on the far face. In
    its two variants every size and radius differs, and each fillet's radius as millimetre
    text has the same length and another last digit, none of them o11's 3 and 1.

    The imported shape is one solid body from a STEP file of protocol AP203 (15.0.7, 15.7).
    In its two variants the body's box, the file's name and last write time and the five
    property texts differ, each text of the same length and differing at every character
    (in the file's name, all but the point before its extension). The transmit is the
    design's input, not output: ``Config-0-FeatureBodies/LocalBodies``, the one member that
    carries it, is left out of the comparison, so both variants hold the same stand-in, the
    flag a transmit begins with (15.7.7) and nothing else.
    """
    from datetime import UTC, datetime

    def ident(when: datetime, k: int, digit: str, stem: str) -> Identity:
        guid = f"{digit * 8}-{digit * 4}-4{digit * 3}-8{digit * 3}-{digit * 12}"
        return Identity(when, k, "{" + guid.upper() + "}", *[guid] * 5, file_stem=stem)

    first = ident(datetime(2015, 6, 15, 9, 12, 34, tzinfo=UTC), 3, "a", "shapeA")  # spec 15.0.7
    second = ident(datetime(2018, 7, 27, 3, 45, 51, tzinfo=UTC), 4, "b", "shapeB")  # spec 15.0.7
    one_a, one_b = _box(1, 0.0, 0.0, 0.01, 0.02, 0.03), _box(1, 0.0, 0.0, 0.025, 0.05, 0.07)
    two_a, two_b = _box(2, 0.03, 0.0, 0.04, 0.02, 0.01), _box(2, 0.04, 0.005, 0.06, 0.03, 0.02)
    hole_a = _hole(2, 0.005, 0.01, 0.0025)  # spec 15.6.8: the box with a hole's circle
    hole_b = _hole(2, 0.0125, 0.03, 0.004)  # spec 15.0.7: another circle inside one_b's rectangle
    rounds_a = _rounds(one_a, hole_a, 0.002, 0.0015)  # spec 15.0.7: radii 2 mm and 1.5 mm
    rounds_b = _rounds(one_b, hole_b, 0.004, 0.0026)  # spec 15.0.7: radii 4 mm and 2.6 mm
    forms = ("text", "number", "number", "date", "yesno")  # spec 15.0.7: one of each form of 15.6.9
    names_a, names_b = ("Apex", "Bolt", "Core", "Dial", "Edge"), ("Knob", "Lens", "Mast", "Note", "Oval")
    values_a = ("Steel", 42, 3.25, "2015-06-15", True)  # spec 15.0.7
    values_b = ("Brass", 87, 6.81, "2018-07-27", True)  # spec 15.0.7
    props_a = [ir.Property(*x) for x in zip(names_a, values_a, forms, strict=True)]
    props_b = [ir.Property(*x) for x in zip(names_b, values_b, forms, strict=True)]
    texts_a = ("Axle", "AB1234", "MADE", "A1", "design")  # spec 15.0.7: the five texts of 15.7.6
    texts_b = ("Knob", "CD5678", "KEPT", "B2", "layout")  # spec 15.0.7: each as long, each character other
    import_a = _imported("axle.step", "2015-06-15T08:10:20Z", (0.01, 0.02, 0.03), texts_a)  # spec 15.0.7
    import_b = _imported("KNOB.STEP", "2018-07-27T02:43:39Z", (0.025, 0.05, 0.07), texts_b)  # spec 15.0.7
    return [
        ((ir.Document("empty"), first), (ir.Document("empty"), second)),
        ((ir.Document("one", one_a), first), (ir.Document("one", one_b), second)),
        ((ir.Document("two", one_a + two_a), first), (ir.Document("two", one_b + two_b), second)),
        ((ir.Document("hole", one_a + hole_a), first), (ir.Document("hole", one_b + hole_b), second)),
        ((ir.Document("fillets", rounds_a), first), (ir.Document("fillets", rounds_b), second)),
        (
            (ir.Document("props", one_a, properties=props_a), first),
            (ir.Document("props", one_b, properties=props_b), second),
        ),
        ((ir.Document("imported", [import_a]), first), (ir.Document("imported", [import_b]), second)),
    ]


def _agreeing_runs(a: bytes, b: bytes) -> list[bytes]:
    """The maximal runs of 32 or more bytes where ``a`` and ``b`` agree at the same offsets."""
    runs, start = [], 0
    n = min(len(a), len(b))
    for i in range(n + 1):
        if i == n or a[i] != b[i]:
            if i - start >= CONSTANT_RUN:
                runs.append(a[start:i])
            start = i + 1
    return runs


def _constant_runs() -> tuple[bytes, ...]:
    """Every run of 32 or more bytes that is the same whatever the design's values and the identity.

    Section 15.0.7: assemble each shape in its variants and keep, member by member,
    the runs that agree at the same offsets. A member whose variants differ in length
    is compared up to the shorter one. The members of 15.0.1 are compared; those an
    imported body adds (``IMPORT_MEMBERS``, LocalBodies) carry the design's transmit and
    are left out.
    """
    seen: dict[bytes, None] = {}
    for (doc_a, id_a), (doc_b, id_b) in _shapes():
        ma = assemble(plan(doc_a, identity=id_a).slots)
        mb = assemble(plan(doc_b, identity=id_b).slots)
        for name in MEMBERS:  # spec 15.0.7: LocalBodies left out
            for run in _agreeing_runs(ma[name], mb[name]):
                seen.setdefault(run)
    return tuple(seen)


@cache
def spec_constants() -> tuple[bytes, ...]:
    """``SPEC_CONSTANTS``, measured once on first use."""
    return _constant_runs()


def __getattr__(name: str):
    if name == "SPEC_CONSTANTS":
        return spec_constants()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
