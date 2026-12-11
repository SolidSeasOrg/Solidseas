"""The limits one drawing run keeps to (``docs/DRAWINGS.md`` 17.1): raised or lowered
for the run by Drawing Settings, a ``--limits`` file or the command line's switches,
seen by every stage and by the edits of the drawing made, and the refusals saying what
raises the bound, or makes the drawing smaller, when one is passed."""

from __future__ import annotations

import argparse
import functools
import json
import time
from dataclasses import replace

import pytest

import drawing_parts
from drawing_golden_support import settings as company_settings
from drawing_golden_support import source_stage
from drawing_parts import MM, box
from solidseas import cli
from solidseas.drawing import document, edit, orchestrate, pipeline, release
from solidseas.drawing import limits as L
from solidseas.drawing import settings as S
from solidseas.drawing import types as T
from solidseas.drawing.limits import DEFAULT_LIMITS, DrawingLimits
from solidseas.errors import DrawingTooComplexError, InvalidArgumentError
from test_drawing_assembly import _synthetic_assembly
from test_drawing_cli import data_of, error_of, place, run  # noqa: F401 (place is a fixture)

FIELDS = {"drawn_by": "Ann Example"}
RAISE_BODIES = "raise bodies (at most 1,024) in Drawing Settings > Limits or with --max-bodies or --limits"


def plates(n: int):
    """A source stage: an assembly of ``n`` small plates, one body each."""
    parts = [
        (
            str(k + 1),
            f"plate{k + 1:03d}",
            box(20 * MM, 10 * MM, 5 * MM),
            ((k % 8) * 25 * MM, (k // 8) * 15 * MM, 0),
        )
        for k in range(n)
    ]
    return _synthetic_assembly(parts)


@functools.cache
def block_stage():
    xt, truth = drawing_parts.build(box(40 * MM, 30 * MM, 10 * MM))
    return source_stage("block", xt, truth)


@functools.cache
def over_the_default_bodies():
    """65 plates, one body more than a drawing takes by default, drawn with Drawing
    Settings that raise the bound."""
    settings = S.with_value(company_settings(), "limits", "bodies", 128)
    return pipeline.run(None, settings=settings, fields=FIELDS, stages={"source": plates(65)})


# --------------------------------------------------------------------------- raising a bound


def test_a_model_over_the_default_bodies_is_refused_with_what_raises_the_bound():
    with pytest.raises(DrawingTooComplexError) as info:
        pipeline.run(None, settings=company_settings(), stages={"source": plates(65)}, until="model")
    detail = info.value.detail
    assert detail == {"limit": "bodies", "value": 64, "remedy": RAISE_BODIES}
    assert str(info.value) == f"the part has 65 bodies, more than the 64 a drawing takes; {RAISE_BODIES}"


def test_raised_bodies_in_drawing_settings_draw_the_model():
    made = over_the_default_bodies()
    assert len(made.source.bodies) == 65 and len(made.model.bodies) == 65
    assert made.drawing is not None and made.drawing.sheet is not None
    assert edit.live_for(made.drawing).limits.bodies == 128, "the run's limits are kept for its edits"


def test_raised_bodies_given_to_the_run_draw_the_model_too():
    made = pipeline.run(
        None,
        settings=company_settings(),
        limits=DrawingLimits(bodies=65),
        stages={"source": plates(65)},
        until="model",
    )
    assert len(made.model.bodies) == 65


# --------------------------------------------------------------------------- every stage sees them


def _spies(seen: dict) -> dict:
    """Every stage, the real one, noting the limits it was given."""

    def spy(name, real):
        def stage(*args, **kw):
            seen[name] = args[7] if name == "plan" else kw.get("limits")
            return real(*args, **kw)

        return stage

    out = {"source": spy("source", block_stage())}
    for name, path in pipeline.STAGES:
        if name != "source":
            out[name] = spy(name, pipeline.resolve(name, path))
    return out


LOWERED = DrawingLimits(visibility_queries=1_500_000, requirements=4000, dimensions=1500, seconds_total=140.0)


def test_every_stage_keeps_to_the_limits_given_to_the_run():
    seen: dict = {}
    pipeline.run(None, settings=company_settings(), limits=LOWERED, stages=_spies(seen))
    assert list(seen) == [name for name, _path in pipeline.STAGES]
    assert all(limits is LOWERED for limits in seen.values()), seen


def test_every_stage_keeps_to_the_limits_of_drawing_settings():
    settings = company_settings()
    for key, value in (("requirements", 4000), ("dimensions", 1500), ("seconds_total", 140.0)):
        settings = S.with_value(settings, "limits", key, value)
    seen: dict = {}
    pipeline.run(None, settings=settings, stages=_spies(seen))
    expected = replace(DEFAULT_LIMITS, requirements=4000, dimensions=1500, seconds_total=140.0)
    assert S.drawing_limits(settings) == expected
    assert list(seen) == [name for name, _path in pipeline.STAGES]
    assert all(limits == expected for limits in seen.values()), seen


def test_an_edit_keeps_to_the_limits_the_drawing_was_made_with(monkeypatch):
    made = pipeline.run(None, settings=company_settings(), limits=LOWERED, stages={"source": block_stage()})
    assert edit.live_for(made.drawing).limits is LOWERED
    seen = []
    real = orchestrate.run
    monkeypatch.setattr(orchestrate, "run", lambda *a, **k: seen.append(a[7]) or real(*a, **k))
    edit.set_sheet(made.drawing, "C")
    assert seen and all(limits is LOWERED for limits in seen)


# --------------------------------------------------------------------------- what the refusals say


def test_a_stage_over_its_seconds_names_the_switch_that_raises_them():
    def features(_m):
        time.sleep(0.05)
        return T.FeatureSet()

    with pytest.raises(DrawingTooComplexError) as info:
        pipeline.run(
            None,
            settings=company_settings(),
            limits=DrawingLimits(seconds_features=0.01),
            stages={"source": block_stage(), "features": features},
            until="features",
        )
    detail = info.value.detail
    remedy = (
        "raise seconds_features (at most 600 s) in Drawing Settings > Limits "
        "or with --max-seconds or --limits"
    )
    assert detail["limit"] == "seconds_features" and detail["remedy"] == remedy
    assert str(info.value).startswith("the features stage took ") and str(info.value).endswith(remedy)


def test_a_sheet_too_large_for_a_drawing_file_says_how_to_make_it_smaller():
    made = pipeline.run(None, settings=company_settings(), stages={"source": block_stage()})
    with pytest.raises(DrawingTooComplexError) as info:
        document.dumps(made.drawing, limits=DrawingLimits(sheet_bytes=1000))
    detail = info.value.detail
    assert detail["limit"] == "sheet_bytes" and detail["remedy"] == L.SMALLER_DRAWING
    for words in ("--sheet", "--views", "--detail simplified", "--exclude"):
        assert words in str(info.value)
    with pytest.raises(DrawingTooComplexError) as info:
        document.dumps(made.drawing, limits=DrawingLimits(drawing_bytes=1000))
    assert info.value.detail["limit"] == "drawing_bytes" and info.value.detail["remedy"] == L.SMALLER_DRAWING


def test_the_remedy_names_the_ceiling_and_nothing_for_a_fixed_bound():
    assert DEFAULT_LIMITS.remedy("title_chars") is None
    assert DEFAULT_LIMITS.exceeded("title_chars", "too long").detail == {"limit": "title_chars", "value": 256}
    assert DrawingLimits(bodies=1024).remedy("bodies") == "bodies is at its ceiling of 1,024"
    assert DEFAULT_LIMITS.remedy("child_memory_mb") == (
        "raise child_memory_mb (at most 65,536 MB) in Drawing Settings > Limits"
    )
    assert DEFAULT_LIMITS.remedy("seconds_total") == (
        "raise seconds_total (at most 3,600 s) in Drawing Settings > Limits or with --max-seconds or --limits"
    )
    assert (
        DEFAULT_LIMITS.refuse(bodies=65)
        == f"the part has 65 bodies, more than the 64 a drawing takes; {RAISE_BODIES}"
    )


# --------------------------------------------------------------------------- limits from names and numbers


def test_limits_from_names_checks_each_against_its_ceiling():
    raised = L.limits_from({"bodies": 512, "seconds_total": 900, "faces": 100_000.0})
    assert (raised.bodies, raised.seconds_total, raised.faces) == (512, 900, 100_000)
    assert isinstance(raised.faces, int)
    assert L.limits_from({"instances": 2000}, raised).bodies == 512, "the base's other bounds are kept"
    with pytest.raises(InvalidArgumentError) as info:
        L.limits_from({"bodys": 100, "pages": 2}, parameter="--limits")
    assert info.value.detail == {"parameter": "--limits", "rule": "unknown_limit", "value": "bodys, pages"}
    assert str(info.value) == "--limits: there is no drawing limit named 'bodys', 'pages'"
    for bad in ({"bodies": 1025}, {"bodies": 0}, {"bodies": 2.5}, {"bodies": True}, {"seconds_views": "90"}):
        with pytest.raises(InvalidArgumentError) as info:
            L.limits_from(bad, parameter="--limits")
        assert str(info.value).startswith("--limits: ")
    with pytest.raises(InvalidArgumentError):
        L.limits_from({f"x{k}": 1 for k in range(L.MAX_LIMIT_NAMES + 1)})
    with pytest.raises(InvalidArgumentError):
        L.limits_from([("bodies", 100)])


def test_more_seconds_in_all_give_each_stage_at_its_default_the_same_share():
    longer = L.with_seconds(DEFAULT_LIMITS, 600)
    assert longer.seconds_total == 600.0
    assert (longer.seconds_source, longer.seconds_tessellation, longer.seconds_views) == (120.0, 120.0, 360.0)
    assert (longer.seconds_features, longer.seconds_plan, longer.seconds_layout) == (80.0, 80.0, 80.0)
    most = L.with_seconds(DEFAULT_LIMITS, 3600)
    assert most.seconds_views == 1800.0 and most.seconds_source == 600.0, "each stage stops at its ceiling"
    kept = L.with_seconds(DrawingLimits(seconds_views=200.0), 600)
    assert kept.seconds_views == 200.0 and kept.seconds_source == 120.0, "a stage set on purpose is kept"
    fewer = L.with_seconds(DEFAULT_LIMITS, 75)
    assert fewer.seconds_total == 75.0 and fewer.seconds_views == 45.0
    with pytest.raises(InvalidArgumentError):
        L.with_seconds(DEFAULT_LIMITS, 3601)


# --------------------------------------------------------------------------- Drawing Settings


def test_drawing_settings_take_every_raisable_limit_up_to_its_ceiling():
    group = S.DrawingSettings().limits
    for name in L.RAISABLE:
        assert getattr(group, name) == getattr(DEFAULT_LIMITS, name), name
    assert S.drawing_limits(S.DrawingSettings()) is DEFAULT_LIMITS
    raised = S.DrawingSettings()
    for name in L.RAISABLE:
        raised = S.with_value(raised, "limits", name, L.ceiling(name))
    assert S.drawing_limits(raised) == replace(DEFAULT_LIMITS, **{n: L.ceiling(n) for n in L.RAISABLE})
    data = S.to_dict(raised)
    data["limits"]["bodies"] = 5000
    data["limits"]["sheets"] = 12
    read, problems = S.from_dict(data)
    assert read.limits.bodies == 64 and read.limits.sheets == 12
    assert [p for p in problems if "bodies" in p], problems


def test_raising_a_limit_in_drawing_settings_leaves_signatures_alone():
    made = pipeline.run(None, settings=company_settings(), stages={"source": block_stage()})
    before = release.content_digest(made.drawing)
    raised = replace(made.drawing, settings=S.with_value(made.drawing.settings, "limits", "bodies", 512))
    assert release.content_digest(raised) == before
    memory = replace(
        made.drawing, settings=S.with_value(made.drawing.settings, "limits", "child_memory_mb", 4096)
    )
    assert release.content_digest(memory) != before, "the two settings covered before are covered still"


def test_a_drawing_file_holds_a_selection_of_as_many_instances_as_a_drawing_takes():
    made = pipeline.run(None, settings=company_settings(), stages={"source": block_stage()})
    names = tuple(f"plate{k:03d}-1" for k in range(100))
    drawing = replace(made.drawing, options=replace(made.drawing.options, bodies=names))
    read, problems = document.loads(document.dumps(drawing))
    assert read.options.bodies == names
    assert not [p for p in problems if "bodies" in p], problems


# --------------------------------------------------------------------------- the command line


def _args(**kw) -> argparse.Namespace:
    values = {"limits": None, "max_bodies": None, "max_instances": None, "max_seconds": None}
    return argparse.Namespace(**{**values, **kw})


def test_switches_win_over_the_limits_file_and_the_file_over_drawing_settings(tmp_path):
    settings = S.with_value(
        S.with_value(S.DrawingSettings(), "limits", "bodies", 100), "limits", "faces", 60_000
    )
    assert cli._drawing_limits(_args(), settings) == replace(DEFAULT_LIMITS, bodies=100, faces=60_000)
    file = tmp_path / "limits.json"
    file.write_text(json.dumps({"bodies": 200, "instances": 3000, "seconds_views": 300}), encoding="utf-8")
    from_file = cli._drawing_limits(_args(limits=str(file)), settings)
    assert (from_file.bodies, from_file.instances, from_file.faces, from_file.seconds_views) == (
        200,
        3000,
        60_000,
        300,
    )
    both = cli._drawing_limits(
        _args(limits=str(file), max_bodies=300, max_instances=4000, max_seconds=600), settings
    )
    assert (both.bodies, both.instances, both.seconds_total) == (300, 4000, 600.0)
    assert both.seconds_views == 300.0 and both.seconds_source == 120.0, "the file's stage seconds are kept"


def test_a_limits_file_is_checked(tmp_path):
    file = tmp_path / "limits.json"
    for text, words in (
        ('{"bodys": 100}', "there is no drawing limit named 'bodys'"),
        ('{"bodies": 5000}', "bodies must be more than 0 and at most 1024"),
        ("[64]", "one JSON object"),
        ('{"bodies": NaN}', ""),
        (" " * (cli.LIMITS_FILE_BYTES + 1), "larger than 16 KiB"),
    ):
        file.write_text(text, encoding="utf-8")
        with pytest.raises(InvalidArgumentError) as info:
            cli._drawing_limits(_args(limits=str(file)), S.DrawingSettings())
        assert words in str(info.value), (text[:20], str(info.value))
    with pytest.raises(InvalidArgumentError) as info:
        cli._drawing_limits(_args(max_bodies=5000), S.DrawingSettings())
    assert str(info.value) == "--max-bodies: bodies must be more than 0 and at most 1024"
    with pytest.raises(InvalidArgumentError) as info:
        cli._drawing_limits(_args(max_seconds=4000.0), S.DrawingSettings())
    assert str(info.value).startswith("--max-seconds: ")


def test_drawing_new_keeps_to_the_limits_given_on_the_command_line(capsys, place):  # noqa: F811
    part = place.part()
    place.settings()
    file = place.root / "limits.json"
    file.write_text('{"faces": 5}', encoding="utf-8")
    code, env = run(capsys, "new", part, "--out", str(place.out), "--limits", str(file))
    err = error_of(env)
    assert code == 1 and err["code"] == "drawing_too_complex"
    assert err["detail"]["limit"] == "faces" and err["detail"]["value"] == 5
    assert err["detail"]["remedy"].startswith("raise faces (at most 200,000)")
    code, env = run(capsys, "new", part, "--out", str(place.out), "--max-bodies", "2000")
    assert code == 2 and error_of(env)["detail"]["parameter"] == "bodies"
    code, env = run(capsys, "check", part, "--limits", str(file))
    assert error_of(env)["detail"]["limit"] == "faces"
    code, env = run(capsys, "new", part, "--out", str(place.out), "--max-seconds", "600")
    assert code == 0 and data_of(env)["files"]
