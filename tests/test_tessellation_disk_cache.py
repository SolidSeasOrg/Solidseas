"""Parts' tessellations kept on disk from one run to the next (``solidseas.tessdisk``).

``solidseas drawing new`` keeps each part body it tessellates in the user's cache folder,
so the next drawing of the same assembly, or of another that uses the same parts,
takes them from there. These tests check that a drawing made from the cache is the one
made without it; that what is read back is what was written; that the key follows the
document, the configuration and the settings; that a damaged or foreign file is
dropped and the part tessellated again; the size bound; several writers at once; the
``--no-cache`` switch; a folder that is not safe to use; and display geometry with a
disk cache.

Every test that reads files checks that none of them changed (``conftest``).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import os
import shutil
import struct
import threading
from array import array
from pathlib import Path

import pytest

from builders import build_modern, fixture_streams
from drawing_support import fixture
from solidseas import cli, open_document, tesscache, tessdisk
from solidseas import geometry as geo
from solidseas import tessellate as tess
from solidseas.drawing import facegraph, pipeline, svg
from solidseas.drawing.source import open_source
from solidseas.drawing.types import DrawingOptions
from solidseas.errors import InvalidArgumentError
from solidseas.formats.solidworks.mesh import Mesh
from solidseas.tesscache import DEFAULT_SETTINGS, CachedBody, CachedTessellation, TessellationCache
from solidseas.tessdisk import BadEntry, DiskTessellationCache, NewerEntry, decode, encode
from support import fixture_path

O08, O16 = "o08_asm_2x_boxA.SLDASM", "o16_asm_features.SLDASM"
BOX, CURVED = "o02_boxA.SLDPRT", "o11_curved.SLDPRT"
O16_PARTS = 5  # o16's distinct drawn part bodies
OPTIONS = DrawingOptions(detail="simplified", units="in", view_sheets=(("isometric", 2),))


@pytest.fixture
def made(monkeypatch):
    """The part bodies the drawing pipeline tessellated."""
    calls = []
    real = facegraph.tessellate_body
    monkeypatch.setattr(
        facegraph, "tessellate_body", lambda body, **kw: calls.append(body) or real(body, **kw)
    )
    return calls


def _sheets(cache=None, name: str = O16, options: DrawingOptions = OPTIONS) -> list[str]:
    with tesscache.using(cache):
        run = pipeline.run(fixture(name), options=options)
    return svg.to_svgs(run.drawing.sheet)


def _files(folder: Path) -> list[Path]:
    return sorted(folder.rglob("*" + tessdisk.SUFFIX))


def _same(a, b, path: str = "") -> None:
    """``a`` and ``b`` hold the same values, field by field and bit for bit."""
    if dataclasses.is_dataclass(a):
        assert type(a) is type(b), path
        for f in dataclasses.fields(a):
            _same(getattr(a, f.name), getattr(b, f.name), f"{path}.{f.name}")
    elif isinstance(a, Mesh):
        for k in ("positions", "normals", "triangles", "faces", "stream", "dropped_degenerate"):
            _same(getattr(a, k), getattr(b, k), f"{path}.{k}")
    elif isinstance(a, dict):
        assert list(a) == list(b), path
        for k in a:
            _same(a[k], b[k], f"{path}[{k!r}]")
    elif isinstance(a, (list, tuple)):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            _same(x, y, f"{path}[{i}]")
    elif isinstance(a, array):
        assert a.typecode == b.typecode and a.tobytes() == b.tobytes(), path
    elif isinstance(a, float):
        assert a == b or (math.isnan(a) and math.isnan(b)), path
    else:
        assert type(a) is type(b) and a == b, (path, a, b)


def _body(name: str = CURVED):
    (placed,) = open_source(fixture(name)).selected_bodies()
    return getattr(placed, "body", placed)


def _reseal(data: bytes) -> bytes:
    """``data`` with its header's length and checksum made right again."""
    payload = data[tessdisk._HEAD.size :]
    head = tessdisk._HEAD.pack(
        tessdisk.MAGIC, tessdisk.FORMAT, data[6], len(payload), hashlib.sha256(payload).digest()
    )
    return head + payload


def _meta(data: bytes) -> dict:
    """The JSON header of a cache file."""
    head = tessdisk._HEAD.size
    (n,) = struct.unpack_from("<I", data, head)
    return json.loads(data[head + 4 : head + 4 + n])


def _display_entry(floats: int = 30) -> CachedTessellation:
    mesh = Mesh("Contents/DisplayLists")
    mesh.positions = array("f", [i / 7 for i in range(floats)])
    mesh.triangles = array("I", [0, 1, 2] * (floats // 9))
    return CachedTessellation("Default", "Contents/Config-0-Partition", mesh, (), 1e-4)


# --------------------------------------------------------------------------- the drawing


def test_a_drawing_made_from_the_cache_is_the_drawing_made_without_it(tmp_path, made):
    plain = _sheets()
    assert len(made) == O16_PARTS
    cold = DiskTessellationCache(tmp_path / "cache")
    assert _sheets(cold) == plain
    assert len(made) == 2 * O16_PARTS and len(_files(tmp_path / "cache")) == O16_PARTS
    assert cold.stats()["written"] == O16_PARTS and cold.misses == O16_PARTS and cold.problem is None
    # The next run (a new cache over the same folder) tessellates nothing.
    warm = DiskTessellationCache(tmp_path / "cache")
    assert _sheets(warm) == plain
    assert len(made) == 2 * O16_PARTS
    assert (warm.disk_hits, warm.misses, warm.written, warm.bad) == (O16_PARTS, 0, 0, 0)


def test_drawings_in_one_run_share_what_each_kept(made):
    cache = TessellationCache()
    first = _sheets(cache)
    again = _sheets(cache, options=DrawingOptions(units="mm", hidden=True))
    assert len(made) == O16_PARTS and cache.hits == O16_PARTS  # the second drawing took every part
    assert _sheets(cache) == first == _sheets()  # nothing the first kept was changed by drawing it
    assert again == _sheets(options=DrawingOptions(units="mm", hidden=True))


def test_another_quality_is_tessellated_again(tmp_path, made):
    cache = DiskTessellationCache(tmp_path)
    _sheets(cache)
    fine = DrawingOptions(detail="simplified", units="in", quality="fine")
    assert _sheets(DiskTessellationCache(tmp_path), options=fine) == _sheets(options=fine)
    assert len(made) == 3 * O16_PARTS and len(_files(tmp_path)) == 2 * O16_PARTS


def test_a_kept_tessellation_larger_than_the_bounds_is_made_again(tmp_path, made):
    cache = DiskTessellationCache(tmp_path)
    body = _body(CURVED)
    with open_document(fixture_path(CURVED)) as doc:
        cache.note_bodies(doc, None, [body])
    opts = {"detail": True, "chord_m": 1e-4, "max_faces": 1000, "max_triangles": 10**6}
    whole = facegraph._tessellated(body, dict(opts), cache)
    assert facegraph._tessellated(body, dict(opts), cache) is whole and len(made) == 1
    few = facegraph._tessellated(body, {**opts, "max_triangles": 50}, cache)
    assert len(made) == 2 and few.truncated == ("max_triangles",)


def test_assemblies_of_about_the_same_size_share_their_parts(made):
    # o08 and o15 both use o02_boxA; their diagonals differ by 2 %, and both are
    # tessellated at the same step of the chord
    cache = TessellationCache()
    _sheets(cache, name=O08)
    assert len(made) == 1
    _sheets(cache, name="o15_sub_asm.SLDASM")
    assert cache.hits == 1 and len(made) == 2  # only o15's other part was tessellated
    for chord in (1e-3, 9.99e-4, 7e-5, 7.14e-5, 3e-6, 1e-6):
        step = facegraph.assembly_chord(chord)
        assert chord / 2 < step <= chord  # never coarser than the assembly's own share
    assert facegraph.assembly_chord(7e-5) == facegraph.assembly_chord(7.14e-5) == tess.CHORD_MAX / 16


# --------------------------------------------------------------------------- the files


def test_what_is_read_back_is_what_was_written():
    body = _body(CURVED)
    t = tess.tessellate_body(body, body_types=("solid", "sheet"), detail=True, chord_m=1e-4)
    assert t.detail is not None and t.detail.edges and t.mesh.n_triangles > 100
    _same(decode(encode("k", CachedBody(t)), "k"), CachedBody(t))
    plain = tess.tessellate_body(body, body_types=("solid",))  # no detail
    _same(decode(encode("k", CachedBody(plain)), "k"), CachedBody(plain))
    shown = CachedTessellation("Default", "Contents/Config-0-Partition", t.mesh, (), t.chord_m, t.welded())
    _same(decode(encode("k", shown), "k"), shown)
    assert encode("k", object()) is None  # not an entry this format holds
    with pytest.raises(BadEntry):
        decode(encode("k", shown), "another key")


def test_the_key_follows_the_document_the_configuration_and_the_settings(tmp_path):
    cache = DiskTessellationCache(tmp_path)
    body = _body(BOX)
    settings = tesscache.settings_key({"detail": True, "chord_m": 1e-4})
    with open_document(fixture_path(BOX)) as doc:
        cache.note_bodies(doc, None, [body])
        first = cache.body_key(body, settings)
        assert first[:2] == ("body", tesscache.document_digest(doc))
        cache.note_bodies(doc, "Another", [body])
        other_configuration = cache.body_key(body, settings)
    bare = tmp_path / "bare.SLDPRT"  # saved again without its display mesh: another document
    streams = fixture_streams(fixture_path(BOX))
    bare.write_bytes(build_modern({n: d for n, d in streams.items() if n != "Contents/DisplayLists"}))
    with open_document(bare) as doc:
        cache.note_bodies(doc, None, [body])
        saved_again = cache.body_key(body, settings)
    keys = [first, other_configuration, saved_again, first[:4] + (tesscache.settings_key({"chord_m": 2e-4}),)]
    names = {tessdisk.file_name(tessdisk.key_text(k)) for k in keys}
    assert len(names) == 4 and other_configuration[2] == "Another"
    assert tessdisk.key_text(("body", object())) is None  # a key that is not plain data stays in memory
    assert tessdisk.key_text((1.0, float("nan"))) is None


@pytest.mark.parametrize(
    "damage",
    [
        "empty",
        "truncated",
        "a byte changed",
        "another magic",
        "longer than its header says",
        "a triangle past the vertices",
        "an array longer than the file",
        "a header that is not JSON",
        "another kind",
        "an extra array",
    ],
)
def test_a_damaged_entry_is_dropped_and_the_part_tessellated_again(tmp_path, made, damage):
    cache = DiskTessellationCache(tmp_path)
    plain = _sheets(cache)
    files = _files(tmp_path)
    assert len(files) == O16_PARTS
    victim = max(files, key=lambda p: p.stat().st_size)
    data = victim.read_bytes()
    key = _meta(data)["key"]
    head = tessdisk._HEAD.size
    (meta_len,) = struct.unpack_from("<I", data, head)
    arrays_at = head + 4 + meta_len + 4
    if damage == "empty":
        data = b""
    elif damage == "truncated":
        data = data[: len(data) // 2]
    elif damage == "a byte changed":
        data = data[:-10] + bytes([data[-10] ^ 1]) + data[-9:]
    elif damage == "another magic":
        data = b"XXXX" + data[4:]
    elif damage == "longer than its header says":
        data = data + b"\0"
    elif damage == "a triangle past the vertices":
        entry = decode(data, key)
        entry.tessellation.mesh.triangles[0] = 10**6
        data = encode(key, entry)  # whole and sealed, but not consistent
    elif damage == "an array longer than the file":
        code, _n = tessdisk._ARRAY.unpack_from(data, arrays_at)
        rest = data[arrays_at + tessdisk._ARRAY.size :]
        data = _reseal(data[:arrays_at] + tessdisk._ARRAY.pack(code, 1 << 60) + rest)
    elif damage == "a header that is not JSON":
        data = _reseal(data[: head + 4] + b"{" * meta_len + data[head + 4 + meta_len :])
    elif damage == "another kind":
        data = _reseal(data[:6] + bytes([9]) + data[7:])
    elif damage == "an extra array":
        payload = data[head:] + tessdisk._ARRAY.pack(b"d", 0)
        count_at = head + 4 + meta_len
        (count,) = struct.unpack_from("<I", data, count_at)
        payload = bytearray(payload)
        struct.pack_into("<I", payload, count_at - head, count + 1)
        data = _reseal(data[:head] + bytes(payload))
    victim.write_bytes(data)
    again = DiskTessellationCache(tmp_path)
    assert _sheets(again) == plain
    assert len(made) == O16_PARTS + 1  # only the damaged part was tessellated again
    assert (again.bad, again.disk_hits, again.written) == (1, O16_PARTS - 1, 1)
    decode(victim.read_bytes(), key)  # written whole again


def test_a_decoder_checks_counts_before_making_an_array():
    data = encode("k", _display_entry())
    head = tessdisk._HEAD.size
    (meta_len,) = struct.unpack_from("<I", data, head)
    at = head + 4 + meta_len + 4
    code, _n = tessdisk._ARRAY.unpack_from(data, at)
    huge = _reseal(data[:at] + tessdisk._ARRAY.pack(code, (1 << 64) - 1) + data[at + tessdisk._ARRAY.size :])
    with pytest.raises(BadEntry, match="runs past the end"):
        decode(huge, "k")
    with pytest.raises(BadEntry):
        decode(_reseal(data[:head] + struct.pack("<I", 1 << 31) + data[head + 4 :]), "k")


def test_an_entry_of_a_newer_format_is_left_alone(tmp_path):
    cache = DiskTessellationCache(tmp_path)
    key = ("d" * 64, "Default", DEFAULT_SETTINGS)
    assert cache.put(key, _display_entry())
    (path,) = _files(tmp_path)
    data = path.read_bytes()
    newer = data[:4] + struct.pack("<H", tessdisk.FORMAT + 1) + data[6:]
    with pytest.raises(NewerEntry):
        decode(newer, tessdisk.key_text(key))
    path.write_bytes(newer)
    again = DiskTessellationCache(tmp_path)
    assert again.get(key) is None and path.read_bytes() == newer and again.bad == 0


# --------------------------------------------------------------------------- the folder


def test_the_folder_keeps_within_its_bound_letting_the_least_recently_used_go(tmp_path):
    keys = [(c * 64, "Default", DEFAULT_SETTINGS) for c in "abcd"]
    size = len(encode(tessdisk.key_text(keys[0]), _display_entry()))
    cache = DiskTessellationCache(tmp_path, max_disk_bytes=int(3.5 * size))
    for k in keys[:3]:
        assert cache.put(k, _display_entry())
    paths = {k[0][0]: Path(cache._path(tessdisk.key_text(k))) for k in keys}
    for when, c in enumerate("abc"):
        os.utime(paths[c], ns=(10**18 + when * 10**9, 10**18 + when * 10**9))
    later = DiskTessellationCache(tmp_path, max_disk_bytes=int(3.5 * size))
    assert later.get(keys[0]) is not None  # a is used now: b is the least recently used
    assert later.put(keys[3], _display_entry())
    assert set(_files(tmp_path)) == {paths[c] for c in "acd"}
    assert not paths["b"].exists() and later.evicted == 1
    assert sum(p.stat().st_size for p in _files(tmp_path)) <= 3.5 * size
    # an entry larger than the whole bound is kept in memory alone
    small = DiskTessellationCache(tmp_path / "small", max_disk_bytes=size // 2)
    assert small.put(keys[0], _display_entry()) and small.written == 0 and small.get(keys[0]) is not None


def test_a_bound_must_be_a_whole_number():
    for bad in (-1, 1.5, True, "1"):
        with pytest.raises(InvalidArgumentError):
            DiskTessellationCache("x", max_disk_bytes=bad)


def test_runs_writing_at_once_leave_only_whole_entries(tmp_path):
    keys = [(f"{i:064x}", "Default", DEFAULT_SETTINGS) for i in range(6)]
    problems = []
    start = threading.Barrier(4)

    def run(n: int) -> None:
        cache = DiskTessellationCache(tmp_path)  # each a run of its own
        start.wait()
        try:
            for _round in range(15):
                for k in keys:
                    cache.put(k, _display_entry(30 + 9 * n))
                    TessellationCache.clear(cache)
                    found = cache.get(k)
                    if found is not None:  # one run's entry whole, never a mix of two
                        whole = _display_entry(len(found.mesh.positions)).mesh
                        if (found.mesh.positions, found.mesh.triangles) != (whole.positions, whole.triangles):
                            problems.append("a part entry")
                        if len(whole.positions) not in (30, 39, 48, 57):
                            problems.append("an entry no run wrote")
        except Exception as exc:  # noqa: BLE001 - reported below
            problems.append(repr(exc))
        # Windows refuses to rename over a file another run has open: that write is
        # counted in errors and left to the next run, never a damaged entry
        if cache.bad or (cache.errors and os.name != "nt"):
            problems.append(cache.stats())

    threads = [threading.Thread(target=run, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert problems == []
    files = _files(tmp_path)
    assert len(files) == len(keys) and not list(tmp_path.rglob("*.tmp"))
    for k in keys:
        assert DiskTessellationCache(tmp_path).get(k) is not None


def test_a_folder_that_is_not_safe_is_not_used(tmp_path):
    if os.name == "nt":
        pytest.skip("links and permissions of Linux and macOS")
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real, target_is_directory=True)
    key = ("e" * 64, "Default", DEFAULT_SETTINGS)
    for folder in (tmp_path / "link", tmp_path / "open"):
        if folder.name == "open":
            folder.mkdir()
            folder.chmod(0o777)
        cache = DiskTessellationCache(folder)
        assert cache.put(key, _display_entry()) and cache.get(key) is not None  # memory still works
        assert cache.problem and cache.written == 0
    assert list(real.iterdir()) == [] and list((tmp_path / "open").iterdir()) == []
    made = DiskTessellationCache(tmp_path / "new" / "deeper")
    assert made.put(key, _display_entry()) and made.written == 1
    assert (tmp_path / "new" / "deeper").stat().st_mode & 0o777 == 0o700
    assert _files(tmp_path / "new")[0].stat().st_mode & 0o777 == 0o600


# --------------------------------------------------------------------------- the command line


def _new(tmp_path: Path, out: str, *extra: str) -> list[str]:
    (tmp_path / out).mkdir()
    return [
        "drawing",
        "new",
        fixture(O16),
        "--detail",
        "simplified",
        "--isometric-sheet",
        "--units",
        "in",
        "--pdf",
        "--out",
        str(tmp_path / out),
        "--json",
        *extra,
    ]


def test_drawing_new_keeps_parts_in_the_cache_folder_unless_told_not_to(tmp_path, made, monkeypatch, capsys):
    monkeypatch.setenv("SOLIDSEAS_CACHE_DIR", str(tmp_path / "cache"))
    folder = tmp_path / "cache" / tessdisk.FOLDER
    assert cli.main(_new(tmp_path, "off", "--no-cache")) == 0
    assert not folder.exists() and len(made) == O16_PARTS
    assert cli.main(_new(tmp_path, "cold")) == 0
    assert len(_files(folder)) == O16_PARTS and len(made) == 2 * O16_PARTS
    assert cli.main(_new(tmp_path, "warm")) == 0
    assert len(made) == 2 * O16_PARTS
    capsys.readouterr()
    pdfs = [next((tmp_path / out).glob("*.pdf")).read_bytes() for out in ("off", "cold", "warm")]
    assert pdfs[0] == pdfs[1] == pdfs[2]


def test_drawing_new_says_when_the_cache_folder_was_not_used(tmp_path, monkeypatch, capsys):
    if os.name == "nt":
        pytest.skip("links of Linux and macOS")
    (tmp_path / "real").mkdir()
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / tessdisk.FOLDER).symlink_to(tmp_path / "real", target_is_directory=True)
    monkeypatch.setenv("SOLIDSEAS_CACHE_DIR", str(tmp_path / "cache"))
    assert cli.main(_new(tmp_path, "out")) == 0
    env = json.loads(capsys.readouterr().out)
    assert any("tessellation cache" in w and "link" in w for w in env["data"]["warnings"])
    assert list((tmp_path / "real").iterdir()) == []


# --------------------------------------------------------------------------- display geometry


@pytest.fixture
def jobs(tmp_path):
    """o08, whose two instances of o02_boxA are drawn from the part's bodies."""
    folder = tmp_path / "jobs"
    folder.mkdir()
    shutil.copy2(fixture_path(O08), folder / O08)
    streams = fixture_streams(fixture_path(BOX))
    (folder / BOX).write_bytes(
        build_modern({n: d for n, d in streams.items() if n != "Contents/DisplayLists"})
    )
    return folder


def test_display_geometry_takes_a_part_from_the_disk_cache(jobs, tmp_path, monkeypatch):
    count = [0]
    real = tess._run
    monkeypatch.setattr(tess, "_run", lambda *a, **k: count.__setitem__(0, count[0] + 1) or real(*a, **k))
    here = {"sources": ("file", "brep"), "allow_outside_roots": False}
    with open_document(jobs / O08) as doc:
        first = geo.display_geometry(doc, brep_cache=DiskTessellationCache(tmp_path / "cache"), **here)
        warm = DiskTessellationCache(tmp_path / "cache")
        second = geo.display_geometry(doc, brep_cache=warm, **here)
    assert count[0] == 1 and warm.disk_hits == 1
    (a,), (b,) = first.meshes.values(), second.meshes.values()
    assert (a.configuration, a.stream, a.warnings, a.chord_m) == (
        b.configuration,
        b.stream,
        b.warnings,
        b.chord_m,
    )
    assert a.mesh.positions == b.mesh.positions and a.mesh.triangles == b.mesh.triangles
    assert [(i.id, i.placement) for i in first.instances] == [(i.id, i.placement) for i in second.instances]
