"""Every bound of a drawing in one place: ``DrawingLimits`` (``docs/DRAWINGS.md`` 17.1).

A stage reads its bounds from here and nowhere else, so a hostile or huge part meets
the same limits in the viewer, the command line and a test. The defaults are the
design's; a caller may lower any of them (tests do), never raise one past its
ceiling. The bounds whose ceiling is above their default (:data:`RAISABLE`) are the
ones a person raises for a large part or assembly: the command line's ``--limits``
and ``--max-*`` switches and Drawing Settings' limits (:func:`limits_from`,
:func:`with_seconds`). The others are fixed bounds of the file format and its
writers.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, fields, replace
from typing import Any

from ..errors import DrawingTooComplexError, InvalidArgumentError

# (default, ceiling) of each bound; seconds are per stage, ``seconds_total`` the whole run.
_BOUNDS: dict[str, tuple[float, float]] = {
    "bodies": (64, 1024),
    "instances": (1000, 10_000),
    "faces": (50_000, 200_000),
    "edges": (150_000, 600_000),
    "triangles": (400_000, 5_000_000),
    "child_memory_mb": (3072, 65_536),
    "visibility_queries": (2_000_000, 20_000_000),
    "seconds_source": (30.0, 600.0),
    "seconds_tessellation": (30.0, 600.0),
    "seconds_features": (20.0, 600.0),
    "seconds_views": (90.0, 1800.0),
    "seconds_plan": (20.0, 600.0),
    "seconds_layout": (20.0, 600.0),
    "seconds_total": (150.0, 3600.0),
    "extent_min_m": (1e-6, 1e-6),
    "extent_max_m": (100.0, 100.0),
    "requirements": (5000, 50_000),
    "dimensions": (2000, 20_000),
    "balloons": (500, 5000),
    "views": (12, 24),
    "sheets": (16, 64),
    "title_chars": (256, 256),
    "note_chars": (2000, 2000),
    "string_chars": (4096, 4096),
    "settings_bytes": (256 * 1024, 256 * 1024),
    "drawing_bytes": (16 * 1024 * 1024, 16 * 1024 * 1024),
    "sheet_bytes": (12 * 1024 * 1024, 12 * 1024 * 1024),
    "unknown_bytes": (1024 * 1024, 1024 * 1024),
    "logo_bytes": (512 * 1024, 512 * 1024),
    "logo_pixels": (1200, 1200),
    "output_bytes": (64 * 1024 * 1024, 64 * 1024 * 1024),
    "json_depth": (32, 32),
}

# The bounds a person may raise, up to their ceilings, in the order of 17.1.
RAISABLE: tuple[str, ...] = tuple(name for name, (default, ceiling) in _BOUNDS.items() if ceiling > default)
# Each stage's seconds; ``seconds_total`` is the whole drawing's.
STAGE_SECONDS: tuple[str, ...] = (
    "seconds_source",
    "seconds_tessellation",
    "seconds_features",
    "seconds_views",
    "seconds_plan",
    "seconds_layout",
)
# The command line's switch for a bound, where it has one beside --limits FILE.
SWITCHES: dict[str, str] = {
    "bodies": "--max-bodies",
    "instances": "--max-instances",
    "seconds_total": "--max-seconds",
    **dict.fromkeys(STAGE_SECONDS, "--max-seconds"),
}
# What makes a laid-out sheet, or the drawing file holding it, smaller: neither bound can
# be raised, since a drawing file larger than they allow is refused when it is read.
SMALLER_DRAWING = (
    "draw it on another sheet size (--sheet), with fewer views (--views), at the simplified "
    "detail level (--detail simplified) or with components left out (--exclude)"
)
MAX_LIMIT_NAMES = 64  # names a --limits file or a settings group may hold


def ceiling(name: str) -> float:
    """The most bound ``name`` may be raised to (its default for a fixed bound)."""
    return _BOUNDS[name][1]


def _number_text(value: float, name: str) -> str:
    text = f"{int(value):,}" if float(value).is_integer() else f"{value:,.6g}"
    if name.startswith("seconds_"):
        return f"{text} s"
    if name == "child_memory_mb":
        return f"{text} MB"
    return text


@dataclass(frozen=True)
class DrawingLimits:
    """The bounds of one drawing run (DRAWINGS.md 17.1). Every field is checked when it
    is made: a number, more than nought (the extent's minimum excepted) and no more
    than its ceiling."""

    bodies: int = 64
    instances: int = 1000  # an assembly's part instances drawn; its bodies count once a part
    faces: int = 50_000
    edges: int = 150_000
    triangles: int = 400_000
    child_memory_mb: int = 3072
    visibility_queries: int = 2_000_000
    seconds_source: float = 30.0
    seconds_tessellation: float = 30.0
    seconds_features: float = 20.0
    seconds_views: float = 90.0
    seconds_plan: float = 20.0
    seconds_layout: float = 20.0
    seconds_total: float = 150.0
    extent_min_m: float = 1e-6
    extent_max_m: float = 100.0
    requirements: int = 5000
    dimensions: int = 2000
    balloons: int = 500  # the balloons and leaders balloon_each may give an assembly's drawing
    views: int = 12
    sheets: int = 16  # a drawing's sheets: the first, and those a long parts list goes on to
    title_chars: int = 256
    note_chars: int = 2000
    string_chars: int = 4096
    settings_bytes: int = 256 * 1024
    drawing_bytes: int = 16 * 1024 * 1024
    sheet_bytes: int = 12 * 1024 * 1024
    unknown_bytes: int = 1024 * 1024
    logo_bytes: int = 512 * 1024
    logo_pixels: int = 1200
    output_bytes: int = 64 * 1024 * 1024
    json_depth: int = 32

    def __post_init__(self) -> None:
        for f in fields(self):
            value = getattr(self, f.name)
            _default, ceiling = _BOUNDS[f.name]
            whole = f.type in ("int", int)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or (whole and not isinstance(value, int))
            ):
                raise InvalidArgumentError(f"{f.name} must be a number", detail={"parameter": f.name})
            if not 0 < value <= ceiling:
                raise InvalidArgumentError(
                    f"{f.name} must be more than 0 and at most {ceiling:g}", detail={"parameter": f.name}
                )

    def remedy(self, name: str) -> str | None:
        """What raises bound ``name``, in words: Drawing Settings' limits and the command
        line's switch, up to its ceiling; that it is at its ceiling already; None for a
        fixed bound."""
        default, top = _BOUNDS[name]
        if top <= default:
            return None
        if getattr(self, name) >= top:
            return f"{name} is at its ceiling of {_number_text(top, name)}"
        how = "in Drawing Settings > Limits"
        if name != "child_memory_mb":  # the viewer's drawing process alone has one
            switch = SWITCHES.get(name)
            how += f" or with {switch} or --limits" if switch else " or with --limits"
        return f"raise {name} (at most {_number_text(top, name)}) {how}"

    def exceeded(self, name: str, what: str, *, remedy: str | None = None) -> DrawingTooComplexError:
        """The error for bound ``name`` passed, said as ``what`` and what to do about it
        (``remedy``, by default :meth:`remedy`): code ``drawing_too_complex``, an
        ``SldLimitError`` still. ``detail`` holds the bound's name, its value and the
        remedy."""
        remedy = remedy if remedy is not None else self.remedy(name)
        detail: dict[str, Any] = {"limit": name, "value": getattr(self, name)}
        if remedy:
            detail["remedy"] = remedy
            what = f"{what}; {remedy}"
        return DrawingTooComplexError(what, detail=detail)

    def _too_many(self, name: str, n: int) -> str:
        return f"the part has {n:,} {name}, more than the {getattr(self, name):,} a drawing takes"

    def too_many(self, name: str, n: int) -> DrawingTooComplexError:
        """The error for a part of ``n`` ``name`` (bodies, faces or edges), over its bound."""
        return self.exceeded(name, self._too_many(name, n))

    def refuse(self, *, bodies: int = 0, faces: int = 0, edges: int = 0) -> str | None:
        """Why a part this size is refused before any work starts (17.1), and what raises
        the bound, or None. The wizard says it on its first page; the library raises
        ``drawing_too_complex`` (:meth:`too_many`)."""
        for name, n in (("bodies", bodies), ("faces", faces), ("edges", edges)):
            if n > getattr(self, name):
                remedy = self.remedy(name)
                return self._too_many(name, n) + (f"; {remedy}" if remedy else "")
        return None


def limits_from(
    values: Mapping[str, Any], base: DrawingLimits | None = None, *, parameter: str = "limits"
) -> DrawingLimits:
    """``base`` (the defaults when None) with the bounds ``values`` names, each a number
    checked against its ceiling. A name that is not a bound of :class:`DrawingLimits` is
    refused with ``invalid_argument``, rule ``unknown_limit`` and the names as its value;
    a bad number with the bound's own check. ``parameter`` names the option or setting
    the values came from in the error."""
    base = DEFAULT_LIMITS if base is None else base
    if not isinstance(base, DrawingLimits):
        raise InvalidArgumentError("limits must be DrawingLimits", detail={"parameter": "limits"})
    if not isinstance(values, Mapping):
        raise InvalidArgumentError(
            f"{parameter}: the limits are an object of names to numbers", detail={"parameter": parameter}
        )
    if len(values) > MAX_LIMIT_NAMES:
        raise InvalidArgumentError(
            f"{parameter}: more than {MAX_LIMIT_NAMES} limits", detail={"parameter": parameter}
        )
    unknown = sorted(str(k)[:64] for k in values if k not in _BOUNDS)
    if unknown:
        shown = ", ".join(repr(k) for k in unknown[:5])
        raise InvalidArgumentError(
            f"{parameter}: there is no drawing limit named {shown}",
            detail={"parameter": parameter, "rule": "unknown_limit", "value": ", ".join(unknown[:5])},
        )
    whole = {f.name for f in fields(DrawingLimits) if f.type in ("int", int)}
    changes = {
        k: int(v) if k in whole and isinstance(v, float) and v.is_integer() else v for k, v in values.items()
    }
    try:
        return replace(base, **changes)
    except InvalidArgumentError as exc:
        raise InvalidArgumentError(f"{parameter}: {exc}", detail=exc.detail) from None


def with_seconds(limits: DrawingLimits, total: float) -> DrawingLimits:
    """``limits`` with ``total`` seconds for the whole drawing (``seconds_total``), and each
    stage's seconds that is still its default given the same share of ``total`` as of the
    default total (the default times ``total`` over 150), at most its ceiling. A stage's
    seconds set to anything else is kept: it was set on purpose."""
    if isinstance(total, bool) or not isinstance(total, (int, float)) or not math.isfinite(total):
        raise InvalidArgumentError("seconds_total must be a number", detail={"parameter": "seconds_total"})
    default_total = _BOUNDS["seconds_total"][0]
    changes: dict[str, float] = {"seconds_total": float(total)}
    for name in STAGE_SECONDS:
        default, top = _BOUNDS[name]
        if getattr(limits, name) == default:
            changes[name] = min(top, default * float(total) / default_total)
    return replace(limits, **changes)


DEFAULT_LIMITS = DrawingLimits()

__all__ = [
    "DEFAULT_LIMITS",
    "RAISABLE",
    "SMALLER_DRAWING",
    "STAGE_SECONDS",
    "DrawingLimits",
    "ceiling",
    "limits_from",
    "with_seconds",
]
