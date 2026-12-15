"""Circular patterns of faces (``docs/DRAWINGS.md`` 9): equal planar faces repeated
about an axis at an equal angular step all the way round, such as the flanks of a
toothed wheel or the flats of a splined shaft.

A turn about an axis keeps three things of a planar face: the cosine between its
normal and the axis, its distance from the axis and its area. Faces are grouped on the
first two about each axis a round feature has (a hole's, a boss's or a groove's) that
runs along a frame direction. Within a group, a set is every face whose normal's angle
round the axis, reduced modulo a whole turn over N, is the same: N faces at an equal
step all the way round. The group must split into such sets whole (the two flanks of
each tooth are two sets), at the largest N that does it. A set of faces of one area
(within :data:`AREA_SHARE`) holding :data:`MIN_MEMBERS` angled faces or more is a
pattern. A face of the set square to a
frame axis is counted but keeps its own feature (a step, or a position the plan
locates), so it is no member, as a hole on a centre line is the first of its pitch
circle and needs no angle.

An arc of faces, a set with a gap (a face cut away), or a group with a face that fits
no set is no pattern: its faces are stated one by one, as before.
"""

from __future__ import annotations

import math

from .. import keys
from ..facegraph import BrepModel, Plane
from ..types import AngledFace, Axis, FacePattern, Frame
from ._common import AXIS_NAMES, dot
from .patterns import _plane_axes, _turn

MIN_MEMBERS = 3  # angled faces in a set that make a pattern
ANGLE_TOL = 1e-6  # radians: the angles round the axis of a set's faces agree to this
COS_TOL = 1e-6  # the cosines between a set's normals and the axis agree to this
AREA_SHARE = 0.01  # a set's faces are equal when their areas agree to this share
MAX_FACES = 720  # faces in one group past which it is not searched (a turn in half degrees)
MAX_TRIES = 64  # steps tried for one group, so a group of faces at odd angles costs little


def recognise_face_patterns(
    model: BrepModel, frame: Frame, angled: list[AngledFace], first_index: int, hubs: tuple[Axis, ...]
) -> list[FacePattern]:
    """Circular patterns of the angled faces ``angled``, whose indices in the feature set
    start at ``first_index``, about the axes ``hubs`` of the part's round features."""
    if len(angled) < MIN_MEMBERS:
        return []
    tol = max(model.diagonal * 1e-5, 1e-9)
    member_of = {a.face: first_index + k for k, a in enumerate(angled)}
    taken: set[int] = set()
    out: list[FacePattern] = []
    for axis in _axes(frame, hubs, tol):
        a = axis.direction
        u, v = _plane_axes(a, frame)
        groups: dict[tuple[int, int], list[tuple[float, int]]] = {}
        for f in model.faces:
            s = f.surface
            if not isinstance(s, Plane) or f.index in taken:
                continue
            c = dot(s.normal, a)
            if abs(c) > 1.0 - COS_TOL:
                continue  # square to the axis: a turn about it moves nothing
            d = dot(tuple(s.origin[i] - axis.point[i] for i in range(3)), s.normal)
            theta = math.atan2(dot(s.normal, v), dot(s.normal, u)) % (2 * math.pi)
            groups.setdefault((round(c / COS_TOL), round(d / tol)), []).append((theta, f.index))
        for (_c, _d), faces in sorted(groups.items()):
            if not MIN_MEMBERS <= len(faces) <= MAX_FACES:
                continue
            if sum(1 for _t, i in faces if i in member_of) < MIN_MEMBERS:
                continue
            for found in _sets(sorted(faces)):
                areas = [model.faces[i].area for _t, i in found]
                if max(areas) - min(areas) > AREA_SHARE * max(areas):
                    continue
                members = [(t, i) for t, i in found if i in member_of]
                if len(members) < MIN_MEMBERS:
                    continue
                n = len(found)
                step = 2 * math.pi / n
                low = min(_turn(t, step) for t, _i in members)
                first_t, _first = min((t, i) for t, i in members if _turn(t, step) <= low + ANGLE_TOL)
                ordered = sorted(members, key=lambda m: ((m[0] - first_t) % (2 * math.pi), m[1]))
                indices = tuple(member_of[i] for _t, i in ordered)
                first = model.faces[ordered[0][1]].surface
                distance = abs(dot(tuple(first.origin[i] - axis.point[i] for i in range(3)), first.normal))
                along = zip(AXIS_NAMES, frame.directions, strict=True)
                axes = "".join(name for name, dd in along if abs(dot(dd, a)) > 0.5)
                desc = keys.descriptor(
                    "FacePattern",
                    {"kind": "circular", "count": n, "distance": distance, "tilt": abs(dot(first.normal, a))},
                    {"axis": axes},
                    angled[indices[0] - first_index].descriptor.position,
                )
                out.append(
                    FacePattern(
                        tuple(sorted(i for _t, i in members)),
                        desc,
                        True,
                        "circular",
                        indices,
                        n,
                        axis,
                        step,
                        first_t,
                        distance,
                    )
                )
                taken.update(i for _t, i in found)
    return out


def _axes(frame: Frame, hubs: tuple[Axis, ...], tol: float) -> list[Axis]:
    """The round features' axes along a frame direction, each line once, in a fixed
    order: by the frame direction, then by where the line crosses the plane square to it."""
    seen: dict[tuple, Axis] = {}
    for h in hubs:
        on = [j for j, d in enumerate(frame.directions) if abs(abs(dot(h.direction, d)) - 1.0) <= 1e-9]
        k = on[0] if on else None
        if k is None:
            continue
        d = frame.directions[k]
        u, v = _plane_axes(d, frame)
        key = (k, round(dot(h.point, u) / tol), round(dot(h.point, v) / tol))
        seen.setdefault(key, Axis(h.point, d))
    return [seen[key] for key in sorted(seen)]


def _sets(faces: list[tuple[float, int]]) -> list[list[tuple[float, int]]]:
    """``faces`` (angle round the axis, face index), sorted, split into sets of N faces at
    a step of a whole turn over N that hold every one of them (two flanks of each tooth
    are two sets), the largest N that does; none when no N does, as for an arc of faces
    or a set with a face cut away. The candidates for N are the whole turns over the
    angles from the first face to the others, at most :data:`MAX_TRIES` of them."""
    t0 = faces[0][0]
    counts = set()
    for t, _i in faces[1:]:
        gap = (t - t0) % (2 * math.pi)
        if gap <= ANGLE_TOL:
            continue
        n = round(2 * math.pi / gap)
        if MIN_MEMBERS <= n <= len(faces) and abs(n * gap - 2 * math.pi) <= n * ANGLE_TOL:
            counts.add(n)
    for n in sorted(counts, reverse=True)[:MAX_TRIES]:
        if len(faces) % n:
            continue
        found = _at_step(faces, n)
        if sum(len(group) for group in found) == len(faces):
            return found
    return []


def _at_step(faces: list[tuple[float, int]], n: int) -> list[list[tuple[float, int]]]:
    """The sets of ``n`` faces among ``faces`` at a step of a whole turn over ``n``: the
    faces whose angles reduce alike modulo the step, one at each multiple of it."""
    step = 2 * math.pi / n
    by_turn: list[tuple[float, float, int]] = sorted((_turn(t, step), t, i) for t, i in faces)
    clusters: list[list[tuple[float, float, int]]] = []
    for item in by_turn:
        if clusters and item[0] - clusters[-1][-1][0] <= ANGLE_TOL:
            clusters[-1].append(item)
        else:
            clusters.append([item])
    if len(clusters) > 1 and clusters[0][0][0] + step - clusters[-1][-1][0] <= ANGLE_TOL:
        clusters[0] = clusters.pop() + clusters[0]  # reduced angles either side of nought
    out = []
    for cluster in clusters:
        if len(cluster) != n:
            continue
        slots = {round(((t - cluster[0][1]) % (2 * math.pi)) / step) % n for _r, t, _i in cluster}
        if len(slots) == n:
            out.append(sorted((t, i) for _r, t, i in cluster))
    return out


__all__ = ["recognise_face_patterns"]
