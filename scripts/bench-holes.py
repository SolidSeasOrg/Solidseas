"""Time the 2D triangulator on plates with many holes.

Each case is a rectangular plate with round holes (32 sides) or polygonal ones
(squares, hexagons and slots), laid in a grid or scattered without overlap, at
50, 100, 200, 400 and 800 holes. The script prints the time ``earcut`` takes for
each, the triangle count and whether the triangles cover the plate (every one
counter-clockwise, their area the plate's less the holes').

    PYTHONPATH=src python scripts/bench-holes.py [--sizes 50,100,200] [--repeat 3] [--json]
"""

import argparse
import json
import math
import random
import sys
import time

from solidseas.tessellate import triangulate as tri
from solidseas.tessellate.topology import Clock

SIZES = (50, 100, 200, 400, 800)


def _round(cx: float, cy: float, r: float, k: int = 32) -> list[tuple[float, float]]:
    angles = [2 * math.pi * j / k for j in range(k)]
    return [(cx + r * math.cos(a), cy + r * math.sin(a)) for a in angles]


def _polygon(cx: float, cy: float, r: float, kind: int) -> list[tuple[float, float]]:
    if kind == 0:  # a square
        return [(cx - r, cy - r), (cx + r, cy - r), (cx + r, cy + r), (cx - r, cy + r)]
    if kind == 1:  # a hexagon
        return [(cx + r * math.cos(math.pi * j / 3), cy + r * math.sin(math.pi * j / 3)) for j in range(6)]
    # a slot: two half circles joined by straight sides
    w, half = 0.5 * r, 0.5 * r
    pts = [(cx + w + half * math.cos(a), cy + half * math.sin(a)) for a in _arc(-math.pi / 2, math.pi / 2)]
    pts += [(cx - w + half * math.cos(a), cy + half * math.sin(a)) for a in _arc(math.pi / 2, 1.5 * math.pi)]
    return pts


def _arc(a0: float, a1: float, k: int = 8) -> list[float]:
    return [a0 + (a1 - a0) * j / k for j in range(k + 1)]


def plate(holes: int, shape: str, layout: str, seed: int = 1):
    """``(xy, outer, hole_rings, pid)`` for a plate with ``holes`` holes."""
    cols = math.ceil(math.sqrt(holes))
    rows = math.ceil(holes / cols)
    pitch = 10.0
    W, H = cols * pitch, rows * pitch
    rng = random.Random(seed)
    centres = []
    if layout == "grid":
        for k in range(holes):
            i, j = divmod(k, rows)
            centres.append(((i + 0.5) * pitch, (j + 0.5) * pitch))
    else:  # scattered, no two closer than a pitch
        cell = pitch / 1.5  # one centre a cell at most; a pitch is within two cells
        taken: dict[tuple[int, int], tuple[float, float]] = {}
        while len(centres) < holes:
            x, y = rng.uniform(pitch / 2, W * 1.5 - pitch / 2), rng.uniform(pitch / 2, H * 1.5 - pitch / 2)
            gx, gy = int(x / cell), int(y / cell)
            near = (taken.get((gx + a, gy + b)) for a in range(-2, 3) for b in range(-2, 3))
            if any(p is not None and math.dist(p, (x, y)) < pitch for p in near):
                continue
            taken[(gx, gy)] = (x, y)
            centres.append((x, y))
        W, H = W * 1.5, H * 1.5
    # the outer ring: a rectangle with its sides sampled, as a plate's edges are
    outer_pts = []
    for k in range(cols * 4):
        outer_pts.append((W * k / (cols * 4), 0.0))
    for k in range(rows * 4):
        outer_pts.append((W, H * k / (rows * 4)))
    for k in range(cols * 4):
        outer_pts.append((W - W * k / (cols * 4), H))
    for k in range(rows * 4):
        outer_pts.append((0.0, H - H * k / (rows * 4)))
    rings = [outer_pts]
    for n, (x, y) in enumerate(centres):
        if shape == "round":
            ring = _round(x, y, 0.3 * pitch)
        else:
            ring = _polygon(x, y, 0.3 * pitch, n % 3)
        rings.append(ring[::-1] if n % 2 else ring)  # either way round
    xy, idx = [], []
    for r in rings:
        idx.append(list(range(len(xy), len(xy) + len(r))))
        xy.extend(r)
    return xy, idx[0], idx[1:], list(range(len(xy)))


def run(holes: int, shape: str, layout: str, repeat: int) -> dict:
    xy, outer, hole_rings, pid = plate(holes, shape, layout)
    best = math.inf
    for _ in range(repeat):
        t0 = time.perf_counter()
        tris, complete = tri.earcut(xy, outer, hole_rings, pid, Clock(600))
        best = min(best, time.perf_counter() - t0)
    rings = [outer, *hole_rings]
    return {
        "holes": holes,
        "shape": shape,
        "layout": layout,
        "points": len(xy),
        "seconds": round(best, 4),
        "triangles": len(tris),
        "complete": complete,
        "covers": tri.check(xy, rings, tris),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sizes", default=",".join(map(str, SIZES)))
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    sizes = [int(s) for s in args.sizes.split(",") if s]
    rows = []
    for shape in ("round", "polygon"):
        for layout in ("grid", "scattered"):
            for n in sizes:
                row = run(n, shape, layout, args.repeat)
                rows.append(row)
                if not args.json:
                    print(
                        f"{shape:8s} {layout:10s} {n:5d} holes {row['points']:6d} points "
                        f"{row['seconds']:8.3f} s {row['triangles']:6d} triangles "
                        f"{'complete' if row['complete'] else 'INCOMPLETE'} "
                        f"{'covers' if row['covers'] else 'DOES NOT COVER'}",
                        flush=True,
                    )
    if args.json:
        json.dump(rows, sys.stdout, indent=1)
        print()
    return 0 if all(r["complete"] and r["covers"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
