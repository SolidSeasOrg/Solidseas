"""What of an assembly its drawing shows (``docs/drawings/assemblies.md``, "Components
left out and simplified").

A drawing's options name components to leave out (``exclude``) and sub-assemblies to
draw as one box (``simplify``), each by case-insensitive shell-style patterns
(``*REF*``, ``case?``, ``[AB]-*``). A pattern names an instance when it matches the
instance's name as the component tree shows it (``RADIO REF-1``), that name without
the number (``RADIO REF``), its document's file name (``radio ref.SLDPRT``) or that
name without the extension, at any depth of the assembly.

- :func:`matching` finds the first pattern that names an instance;
- :func:`box_body` makes the solid box a simplified sub-assembly is drawn as, a
  Parasolid body as every part's is, so the stages after the source draw it as a part;
- :func:`frame_box` measures the box of a sub-assembly's parts in its own axes, for a
  sub-assembly whose assembly stores no box of it;
- :func:`trimmed` takes out of a bill of materials what the drawing leaves out and
  what a simplified sub-assembly holds;
- :func:`choice` gives the source stage what a drawing's options say about this.
"""

from __future__ import annotations

import fnmatch
import math
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

BOX_BODY = "box"  # the name of a simplified sub-assembly's body, after its instance id
MIN_SIDE = 1e-9  # metres: a stored box thinner than this is not drawn as a box

# The corners of each side of a unit box, counter-clockwise seen from outside, with the
# side's outward normal and an X axis in its plane.
_SIDES = (
    (((0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)), (0.0, 0.0, -1.0), (1.0, 0.0, 0.0)),
    (((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)),
    (((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)), (0.0, -1.0, 0.0), (1.0, 0.0, 0.0)),
    (((0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0)), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)),
    (((0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0)), (-1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    (((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
)


def choice(options: Any) -> dict[str, Any]:
    """The keyword arguments of :func:`~solidseas.drawing.source.open_source` that a
    drawing's options (:class:`~solidseas.drawing.types.DrawingOptions`) give: only
    those set, so a source stage that takes none of them is called as before."""
    out: dict[str, Any] = {}
    if getattr(options, "exclude", ()):
        out["exclude"] = tuple(options.exclude)
    if getattr(options, "simplify", ()):
        out["simplify"] = tuple(options.simplify)
    if getattr(options, "show_hidden", False):
        out["show_hidden"] = True
    return out


def _names(info: Any) -> list[str]:
    names = [info.name, info.component, info.file_name]
    if info.file_name and "." in info.file_name:
        names.append(info.file_name.rsplit(".", 1)[0])
    return [n.casefold() for n in names if n]


def matching(patterns: Iterable[str], info: Any) -> str | None:
    """The first of ``patterns`` that names the instance ``info`` (a
    :class:`~solidseas.geometry.ComponentInfo`), or None: see the module notes."""
    names = None
    for p in patterns:
        if names is None:
            names = _names(info)
        folded = p.strip().casefold()
        if any(fnmatch.fnmatchcase(n, folded) for n in names):
            return p
    return None


def usable_box(box: Any) -> bool:
    """Whether ``box`` (low and high corners, metres) can be drawn as a box: finite, and
    at least :data:`MIN_SIDE` along each axis."""
    if box is None:
        return False
    lo, hi = box
    return all(
        math.isfinite(a) and math.isfinite(b) and b - a >= MIN_SIDE for a, b in zip(lo, hi, strict=True)
    )


def box_body(lo, hi, name: str = BOX_BODY):
    """A solid box from corner ``lo`` to corner ``hi`` (metres) as a
    :class:`~solidseas.formats.solidworks.parasolid.ParasolidBody`: six planar faces,
    twelve straight edges, its faces looking out, as the tessellator and the drawing's
    model stage read a part's."""
    from ..formats.acis._xt import XtWriter
    from ..formats.limits import DEFAULT_LIMITS
    from ..formats.solidworks.parasolid import ParasolidBody

    w = XtWriter(DEFAULT_LIMITS)

    def point(c) -> tuple[float, float, float]:
        return (hi[0] if c[0] else lo[0], hi[1] if c[1] else lo[1], hi[2] if c[2] else lo[2])

    vertices: dict[tuple, int] = {}
    edges: dict[tuple, int] = {}
    fins: dict[tuple, list[int]] = {}
    for corners, normal, x_axis in _SIDES:
        face = w.face(w.plane(point(corners[0]), normal, x_axis), "+")
        loop, keys = [], []
        for k in range(4):
            c0, c1 = corners[k], corners[(k + 1) % 4]
            key = (c0, c1) if c0 < c1 else (c1, c0)
            if key not in edges:
                a, b = point(key[0]), point(key[1])
                d = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
                n = math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2])
                edges[key] = w.edge(w.line(a, (d[0] / n, d[1] / n, d[2] / n)))
            if c1 not in vertices:
                vertices[c1] = w.vertex(point(c1))
            loop.append((edges[key], "+" if (c0, c1) == key else "-", vertices[c1]))
            keys.append(key)
        made = w.loop(face, loop)
        for key, fin in zip(keys, w.fins_of(made), strict=True):
            fins.setdefault(key, []).append(fin)
    for pair in fins.values():
        w.pair(pair)
    return ParasolidBody(name, 0, None, "simplified", None, "solid", w.transmit())


def frame_box(outer: Any, placed: Iterable[tuple[Any, Any]]):
    """The box, in the axes of the sub-assembly placed at ``outer`` (a
    :class:`~solidseas.formats.solidworks.components.Placement`, rigid), of the parts
    ``placed``: (placement in the top assembly's frame, box in the part's own
    coordinates) each, the eight corners of each box carried through. None when there
    are none."""
    r, t = outer.rotation, outer.translation_m
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    for placement, (blo, bhi) in placed:
        for x in (blo[0], bhi[0]):
            for y in (blo[1], bhi[1]):
                for z in (blo[2], bhi[2]):
                    q = placement.apply((x, y, z))
                    d = (q[0] - t[0], q[1] - t[1], q[2] - t[2])
                    for i in range(3):  # the transpose of the rotation turns it back
                        v = r[0][i] * d[0] + r[1][i] * d[1] + r[2][i] * d[2]
                        lo[i] = min(lo[i], v)
                        hi[i] = max(hi[i], v)
    if lo[0] == math.inf:
        return None
    return (tuple(lo), tuple(hi))


def _prefixes(instance: str) -> list[str]:
    parts = instance.split("/")
    return ["/".join(parts[: k + 1]) for k in range(len(parts))]


def within(instance: str, ids: Mapping[str, Any] | set[str] | frozenset[str]) -> bool:
    """Whether ``instance`` (a component tree id) is one of ``ids`` or inside one."""
    return any(p in ids for p in _prefixes(instance))


def container(instance: str, ids: Mapping[str, Any] | set[str] | frozenset[str]) -> str | None:
    """The one of ``ids`` that ``instance`` lies inside (the highest), or None."""
    return next((p for p in _prefixes(instance)[:-1] if p in ids), None)


def inside(instance: str, ids: Mapping[str, Any] | set[str] | frozenset[str]) -> bool:
    """Whether ``instance`` lies inside one of ``ids`` (and is not one of them)."""
    return container(instance, ids) is not None


def _quantity(row: Any, kept: list[str], dropped: int) -> int:
    if row.level == 0:
        return max(0, int(row.quantity) - dropped)
    # an indented row counts its instances under one instance of its parent
    per: dict[str, int] = {}
    for i in kept:
        parent = i.rsplit("/", 1)[0]
        per[parent] = per.get(parent, 0) + 1
    return max(per.values()) if per else 0


def trimmed(bom: Any, gone: set[str], simplified: Mapping[str, Any], others: Iterable[Any] = ()) -> Any:
    """``bom`` (a :class:`solidseas.bom.Bom`) without the instances the drawing leaves
    out (``gone``, with everything inside them) and without what simplified
    sub-assemblies hold (``simplified``, by instance id): a row none of whose instances
    is left is taken out, and one that lost some counts the rest. In a parts-only BOM,
    which lists no sub-assembly, each simplified sub-assembly gets a row of its own
    after the parts (one per file and configuration), taken from its row in one of
    ``others`` (BOMs of the other types). The items are kept as they were: the parts
    list numbers its lines as shown."""
    if not gone and not simplified:
        return bom
    rows = []
    for r in bom.rows:
        dropped = [i for i in r.instances if within(i, gone) or inside(i, simplified)]
        if not dropped:
            rows.append(r)
            continue
        out = set(dropped)
        kept = [i for i in r.instances if i not in out]
        if not kept:
            continue
        rows.append(
            replace(
                r,
                instances=tuple(kept),
                quantity=_quantity(r, kept, len(dropped)),
                total_quantity=max(0, int(r.total_quantity) - len(dropped)),
            )
        )
    if bom.type == "parts" and simplified:
        rows.extend(_simplified_rows(bom, simplified, gone, others))
    return replace(bom, rows=tuple(rows))


def _simplified_rows(bom: Any, simplified: Mapping[str, Any], gone: set[str], others: Iterable[Any]) -> list:
    """A parts-only BOM's rows for the simplified sub-assemblies: one per file and
    configuration, numbered after the BOM's own items."""
    source: dict[str, Any] = {}
    for other in others:
        for r in other.rows:
            for i in r.instances:
                if i in simplified and i not in source:
                    source[i] = r
    groups: dict[tuple, list[str]] = {}
    for ident in simplified:
        r = source.get(ident)
        if r is None or inside(ident, simplified) or within(ident, gone):
            continue
        groups.setdefault((r.file, r.configuration), []).append(ident)
    out = []
    taken = {r.item for r in bom.rows}
    n = len(bom.rows)
    for ids in groups.values():
        n += 1
        while str(n) in taken:
            n += 1
        out.append(
            replace(
                source[ids[0]],
                item=str(n),
                level=0,
                parent=None,
                instances=tuple(ids),
                quantity=len(ids),
                total_quantity=len(ids),
            )
        )
    return out


__all__ = [
    "BOX_BODY",
    "box_body",
    "choice",
    "container",
    "frame_box",
    "inside",
    "matching",
    "trimmed",
    "usable_box",
    "within",
]
