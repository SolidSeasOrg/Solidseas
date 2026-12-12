"""The viewer's folder listing: names first, then each document as its read ends, read in
the listing's worker processes (``solidseas_app.viewer.listingpool``), never in the
window's own process, and the window answering throughout.

What it fixes: the listing read one document at a time in the window's threads and
made each thumbnail there, so a folder of thousands of documents showed nothing for a
while and then held the window for seconds at a time (bead SolidSeas-aum), and a
crafted part whose preview inflates to hundreds of megabytes inflated in the window's
own process (security review, finding 73). The crafted parts here are made by the
tests themselves.
"""

import json
import os
import shutil
import struct
import sys
import threading
import time
from pathlib import Path

import pytest

from builders import rebuild
from solidseas import listing as listing_mod
from solidseas.errors import WorkerCrashedError
from solidseas.workers import WorkerResult
from support import FIXTURES, fixture_path, within

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError:  # the window tests need the [app] extra
    HAVE_QT = False
else:
    HAVE_QT = True

pytestmark = pytest.mark.skipif(not HAVE_QT, reason="PySide6 is not installed: the viewer is not tested")

DOCUMENTS = sorted(
    p.name for p in FIXTURES.iterdir() if p.suffix.upper() in {".SLDPRT", ".SLDASM", ".SLDDRW"}
)
PNG = b"\x89PNG\r\n\x1a\n"


def _png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == PNG
    return struct.unpack(">II", data[16:24])


def _folder(tmp_path: Path, copies: int = 2) -> Path:
    """The fixture documents, ``copies`` times over in subfolders."""
    root = tmp_path / "jobs"
    for k in range(copies):
        d = root / f"group{k}"
        d.mkdir(parents=True)
        for name in DOCUMENTS:
            shutil.copyfile(fixture_path(name), d / name)
    return root


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _wait(app, condition, timeout: float = 60.0) -> None:
    end = time.monotonic() + within(timeout)
    while not condition():
        assert time.monotonic() < end, "timed out waiting for the viewer"
        app.processEvents()
        time.sleep(0.005)


def _run(work) -> tuple[list[list], dict]:
    """Run a listing's work as the window would, showing each batch at once."""
    batches: list[list] = []

    def emit(value):
        rows, shown = value
        batches.append(rows)
        shown.set()

    return batches, work(emit, lambda: False)


# --------------------------------------------------------------------------- the worker's job
def test_the_job_reads_a_batch_and_draws_each_thumbnail_at_the_size_asked(tmp_path):
    from solidseas import jobs
    from solidseas_app.viewer import listingjobs, listingpool

    folder = _folder(tmp_path, 1)
    jobs.configure(
        {"roots": [], "refuse_hard_links": False, "max_file_bytes": None, "formats": None, "limits": None}
    )
    names = DOCUMENTS[:5]
    files = [
        {
            "path": str(folder / "group0" / n),
            "rel": f"group0/{n}",
            "name": n,
            "file": None,
            "within": str(folder),
            "include": ["preview_data"],
            "thumb": [96, 72],
        }
        for n in names
    ]
    data, payload = listingjobs.entries({"files": files})
    assert [e["path"] for e in data["entries"]] == [f"group0/{n}" for n in names]
    results = listingpool._split(WorkerResult(data, payload), len(names))
    assert results is not None
    for r in results:
        if r.payload is not None:
            w, h = _png_size(r.payload)
            assert w <= 96 and h <= 72 and (w == 96 or h == 72)
    assert any(r.payload is not None for r in results)
    with pytest.raises(Exception, match="thumb"):
        listingjobs.entries({"files": [{**files[0], "thumb": [96, 5000]}]})
    with pytest.raises(Exception, match="files"):
        listingjobs.entries({"files": files * 4})


# --------------------------------------------------------------------------- batches
class FakeModels:
    """Stands in for the listing pool's workers: answers the batch job from ``read``, and
    records each call's documents."""

    def __init__(self, read) -> None:
        self.read = read
        self.calls: list[list[str]] = []
        self.lock = threading.Lock()

    def call(self, job, params, *, timeout=None):
        paths = [f["path"] for f in params["files"]]
        with self.lock:
            self.calls.append(paths)
        return self.read(paths)

    def close(self):
        pass


def _answer(paths, image=b"png"):
    entries = [{"path": p, "status": "ok"} for p in paths]
    return WorkerResult({"entries": entries, "images": [len(image)] * len(paths)}, image * len(paths))


def _pool(read, batch=4):
    from solidseas_app.viewer.listingpool import ListingPool

    pool = ListingPool(workers=2, batch=batch)
    pool.pool = FakeModels(read)
    return pool


def _read_all(pool, paths, thumb=(128, 96)):
    reader = pool.reader(thumb)
    out: dict[str, object] = {}

    def one(p):
        try:
            out[p] = reader.call("listing_entry", {"path": p}, timeout=5)
        except Exception as exc:
            out[p] = exc

    threads = [threading.Thread(target=one, args=(p,)) for p in paths]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    return out


def test_calls_from_the_scan_s_threads_go_to_a_worker_a_batch_at_a_time():
    from solidseas_app.viewer.listingpool import Thumbnail

    pool = _pool(_answer)
    paths = [f"d{k}.SLDPRT" for k in range(10)]
    out = _read_all(pool, paths)
    assert sorted(out) == paths
    for p, r in out.items():
        assert r.data == {"path": p, "status": "ok"} and isinstance(r.payload, Thumbnail)
    calls = pool.pool.calls
    assert sorted(p for c in calls for p in c) == paths
    assert max(len(c) for c in calls) == 4 and len(calls) <= 5  # at most a batch, mostly whole ones
    assert isinstance(_read_all(_pool(_answer), ["x.SLDPRT"], thumb=None)["x.SLDPRT"].payload, bytes)


def test_a_batch_that_fails_is_read_again_one_document_at_a_time():
    def read(paths):
        if "bad.SLDPRT" in paths:
            raise WorkerCrashedError("the worker stopped")
        return _answer(paths)

    pool = _pool(read)
    paths = ["a.SLDPRT", "b.SLDPRT", "bad.SLDPRT", "c.SLDPRT"]
    out = _read_all(pool, paths)
    assert isinstance(out["bad.SLDPRT"], WorkerCrashedError)  # the bad file's own entry only
    for p in ("a.SLDPRT", "b.SLDPRT", "c.SLDPRT"):
        assert out[p].data["status"] == "ok", p
    assert ["bad.SLDPRT"] in pool.pool.calls


def test_a_document_out_of_memory_in_a_batch_and_an_answer_out_of_turn_are_read_again_alone():
    def read(paths):
        if len(paths) > 1 and "big.SLDPRT" in paths:
            answer = _answer(paths)
            entries = answer.data["entries"]
            entries[paths.index("big.SLDPRT")] = {"status": "error", "error": {"code": "limit_exceeded"}}
            return answer
        if len(paths) > 1 and "odd.SLDPRT" in paths:
            return WorkerResult({"entries": [], "images": []}, None)  # not one of its documents
        return _answer(paths)

    for odd in ("big.SLDPRT", "odd.SLDPRT"):
        pool = _pool(read)
        paths = ["a.SLDPRT", "b.SLDPRT", odd, "c.SLDPRT"]
        out = _read_all(pool, paths)
        assert all(out[p].data["status"] == "ok" for p in paths), odd
        assert [odd] in pool.pool.calls


# --------------------------------------------------------------------------- the listing
def test_the_listing_reads_every_solidworks_document_in_its_workers_names_first(app, tmp_path, monkeypatch):
    """Nothing in this process opens a document: the library's in-process read fails the
    test if it is called. The first rows are the names, each document pending."""
    from solidseas_app.viewer.listingpool import ListingPool
    from solidseas_app.viewer.workers import listing_work

    def refused(*args, **kwargs):
        raise AssertionError("a document was read in the window's process")

    monkeypatch.setattr(listing_mod, "read_entry", refused)
    folder = _folder(tmp_path)
    pool = ListingPool(workers=2)
    try:
        batches, result = _run(listing_work(str(folder), (128, 96), formats="all", pool=pool))
    finally:
        pool.close()
    assert result["ok"] and result["counts"]["ok"] == 2 * len(DOCUMENTS) and result["counts"]["error"] == 0
    rows = [row for batch in batches for row in batch]
    first = batches[0]
    assert first and all(e["status"] == listing_mod.PENDING for e, _ in first)
    read = {e["path"]: thumb for e, thumb in rows if e["status"] != listing_mod.PENDING}
    assert len(read) == 2 * len(DOCUMENTS)
    thumbs = [t for t in read.values() if t is not None]
    assert thumbs and all(
        type(t) is bytes and max(_png_size(t)[0] / 128, _png_size(t)[1] / 96) == 1 for t in thumbs
    )


def _bomb(size: int) -> bytes:
    """A part whose stored preview inflates to ``size`` bytes from a few hundred kilobytes."""
    return rebuild(fixture_path("o02_boxA.SLDPRT"), {"PreviewPNG": PNG + bytes(size - len(PNG))})


@pytest.mark.skipif(sys.platform == "win32", reason="peak memory is read with the resource module")
def test_parts_whose_preview_inflates_to_hundreds_of_megabytes_cost_the_workers_not_the_window(app, tmp_path):
    import resource

    from solidseas_app.viewer.listingpool import ListingPool
    from solidseas_app.viewer.workers import listing_work

    folder = tmp_path / "crafted"
    folder.mkdir()
    bomb = _bomb(200 << 20)
    for k in range(4):
        (folder / f"bomb{k}.SLDPRT").write_bytes(bomb)
    for name in DOCUMENTS[:4]:
        shutil.copyfile(fixture_path(name), folder / name)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    pool = ListingPool(workers=2)
    try:
        batches, result = _run(listing_work(str(folder), formats="solidworks", pool=pool))
    finally:
        pool.close()
    grown = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - peak
    if sys.platform != "darwin":
        grown *= 1024  # kilobytes on Linux
    assert grown < 150 << 20, f"the window's process grew by {grown >> 20} MB"
    read = {e["path"]: (e, t) for b in batches for e, t in b if e["status"] != listing_mod.PENDING}
    assert len(read) == 8 and result["ok"]
    for name in DOCUMENTS[:4]:
        assert read[name][0]["status"] == "ok", name


# --------------------------------------------------------------------------- the list's rows
def _entry(path: str, status: str) -> dict:
    from solidseas import model

    file = model.file_object(path.rpartition("/")[2], 10, 0)
    return model.listing_entry(path, "file", status, file=file)


def test_a_read_document_takes_its_pending_row_s_place_even_in_the_same_batch(app):
    from solidseas_app.viewer.documents import GEOMETRY_UNREADABLE, STATUS, DocumentModel

    m = DocumentModel()
    changed: list[tuple[int, int]] = []
    m.dataChanged.connect(lambda a, b, *_: changed.append((a.row(), b.row())))
    rows, replaced = m.merge([(_entry(f"p{k}.STL", listing_mod.PENDING), None) for k in range(4)])
    assert len(rows) == 4 and replaced == [] and m.pending == 4
    rows, replaced = m.merge(
        [
            (_entry("p1.STL", "ok"), None),
            (_entry("p2.STL", "ok"), None),
            (_entry("new.STL", listing_mod.PENDING), None),
            (_entry("new.STL", "ok"), b"png"),  # read before its pending row was shown
        ]
    )
    assert [r.entry["path"] for r in rows] == ["new.STL"] and rows[0].thumb == b"png"
    assert [(o.entry["status"], n.entry["path"]) for o, n in replaced] == [
        (listing_mod.PENDING, "p1.STL"),
        (listing_mod.PENDING, "p2.STL"),
    ]
    assert (1, 2) in changed  # one signal for the two rows next to each other
    assert m.rowCount() == 5 and m.pending == 2
    m.mark_unusable(0, "no faces")  # the details panel read it while the listing still was
    m.merge([(_entry("p0.STL", "ok"), None)])
    assert m.rows[0].unusable and m.rows[0].display[STATUS] == GEOMETRY_UNREADABLE
    settled = m.settle_pending()
    assert [n.entry["reason"] for _, n in settled] == ["not_read"] and m.pending == 0
    assert m.rows[3].display[STATUS] == "Not read, listing stopped"


# --------------------------------------------------------------------------- the window
def test_the_window_tests_run_on_qts_main_thread():
    """conftest.py makes this process's main thread Qt's before the job tests above make
    thumbnails in threads; otherwise, on Windows, closing a window below waits for good."""
    from PySide6.QtCore import QThread

    assert QThread.isMainThread()


class SlowPool:
    """A listing pool whose listing reads wait until :attr:`go` is set, then read in this
    process; the details panel's reads run in this process at once."""

    def __init__(self) -> None:
        self.go = threading.Event()
        self.threads, self.timeout_s = 4, 30.0

    def reader(self, thumb_size):
        return self

    def call(self, job, params, *, timeout=None):
        from solidseas.listing import read_entry
        from solidseas_app.viewer import listingjobs
        from solidseas_app.viewer.listingpool import DETAILS_JOB

        if job == DETAILS_JOB:
            return WorkerResult(*listingjobs.details(params))
        self.go.wait(30)
        entry, image = read_entry(
            params["path"],
            params["rel"],
            params["name"],
            params["file"],
            within=params["within"],
            include=params["include"],
        )
        return WorkerResult(entry, image)

    def close(self):
        self.go.set()


@pytest.fixture
def window(app):
    from solidseas_app.viewer.window import MainWindow

    w = MainWindow()
    w.show()
    real = w.listing_workers
    w.listing_workers = SlowPool()
    yield w
    w.listing_workers.go.set()
    w.shutdown()
    real.close()
    w.close()
    w.deleteLater()
    app.processEvents()


def test_the_window_lists_every_name_before_a_document_is_read(app, window, tmp_path):
    from solidseas_app.viewer.documents import STATUS

    folder = _folder(tmp_path)
    window.open_folder(str(folder))
    model = window.model
    _wait(app, lambda: model.rowCount() == 2 * len(DOCUMENTS))
    assert model.pending == 2 * len(DOCUMENTS) and window.listing_info is None
    assert {r.display[STATUS] for r in model.rows} == {"Reading"}
    assert "still to read" in window.status_label.text()
    first = model.rows[0]
    window.listing_workers.go.set()
    _wait(app, lambda: window.listing_info is not None)
    assert model.rowCount() == 2 * len(DOCUMENTS) and model.pending == 0  # replaced in place
    assert model.rows[0].entry["path"] == first.entry["path"] and model.rows[0].entry["status"] == "ok"
    assert window.listing_info["counts"]["ok"] == 2 * len(DOCUMENTS)
    root = window._folders[""].text(0)
    assert f"({2 * len(DOCUMENTS)})" in root  # every document counted once


def test_a_document_shown_while_it_is_read_follows_the_read_and_a_stopped_listing_says_so(
    app, window, tmp_path
):
    from solidseas_app.viewer.documents import STATUS

    folder = _folder(tmp_path, 1)
    window.open_folder(str(folder))
    _wait(app, lambda: window.model.rowCount() == len(DOCUMENTS))
    name = DOCUMENTS[0]
    generation = window.generation
    done: list[int] = []
    window.detailsFinished.connect(done.append)
    assert window.select_document(name)
    _wait(app, lambda: any(g > generation for g in done))  # read for the details panel meanwhile
    shown = window._entry
    assert shown["status"] == listing_mod.PENDING
    window.cancel_listing()
    window.listing_workers.go.set()
    _wait(app, lambda: window.listing_info is not None)
    assert window.listing_info["cancelled"]
    rows = window.model.rows
    stopped = [r for r in rows if r.entry.get("reason") == "not_read"]
    assert window.model.pending == 0
    assert all(r.display[STATUS] == "Not read, listing stopped" for r in stopped)
    assert all(r.entry["status"] in ("ok", "error", "skipped") for r in rows)
    assert window._entry is not shown or window._entry["status"] != listing_mod.PENDING
    if stopped:
        assert window._worth_reading(stopped[0].entry)  # read when it is selected


def test_the_window_starts_its_listing_workers_once_it_shows_without_waiting_for_them(
    app, tmp_path, monkeypatch
):
    """The workers start in a thread of their own once the window shows (bead
    SolidSeas-q10b), once, and the first listing then reads in them: it starts no other."""
    from solidseas_app.viewer import listingpool
    from solidseas_app.viewer.window import MainWindow

    monkeypatch.setattr(listingpool, "START_WITH_WINDOW", True)
    w = MainWindow()
    pool = w.listing_workers.pool
    starts: list[bool] = []
    real = pool.start

    def start():
        starts.append(threading.current_thread() is threading.main_thread())
        return real()

    pool.start = start
    try:
        assert not w._workers_started  # nothing starts before the window shows
        w.show()
        _wait(app, lambda: bool(starts))
        assert starts == [False]  # in a thread of its own: the window never waits for it
        _wait(app, lambda: pool.alive() == pool.workers)
        w.hide()
        w.show()
        app.processEvents()
        assert starts == [False] and pool.started == 1  # once
        folder = _folder(tmp_path, 1)
        w.open_folder(str(folder))
        _wait(app, lambda: w.listing_info is not None)
        assert w.listing_info["counts"]["ok"] == len(DOCUMENTS)
        assert pool.started == 1  # the listing read in the workers started ahead
    finally:
        w.shutdown()
        w.close()
        w.deleteLater()
        app.processEvents()


# --------------------------------------------------------------------------- workers that do not start
def test_a_listing_whose_workers_do_not_start_says_so_once_with_the_reason_and_tries_again(
    app, tmp_path, monkeypatch
):
    """Every SOLIDWORKS document of the listing is an error then, as the listing never reads
    one in the window's process (finding 73): the rows' Status and the status line say why,
    once, the pool is not tried again for every document, and the listing is not kept as
    the folder's index (bead SolidSeas-iq5b)."""
    from solidseas import workers
    from solidseas_app.viewer import modelpool, savedindex
    from solidseas_app.viewer.documents import STATUS
    from solidseas_app.viewer.window import MainWindow

    tries: list[int] = []
    real = workers.WorkerPool

    class NoStart:
        def __init__(self, *args, **kwargs):
            tries.append(1)
            raise WorkerCrashedError("a worker process ended as it started (exit code 3)")

    monkeypatch.setattr(workers, "WorkerPool", NoStart)
    w = MainWindow()
    w.show()
    try:
        assert w.settings.keep_index  # the default: a listing is kept as the folder's index
        folder = _folder(tmp_path, 1)
        w.open_folder(str(folder))
        _wait(app, lambda: w.listing_info is not None)
        docs = [r for r in w.model.rows if r.entry["type"] == "file"]
        assert len(docs) == len(DOCUMENTS)
        assert {r.display[STATUS] for r in docs} == {"Not read: workers did not start"}
        assert {r.entry["error"]["code"] for r in docs} == {"busy"}  # it passes: tried again
        text = w.status_label.text()
        assert text.startswith("Documents could not be read: the worker processes that read them did not")
        assert text.count("did not start") == 1
        assert "(a worker process ended as it started (exit code 3))" in text
        assert f"{len(DOCUMENTS):,} could not be read" in text and "F5" in text
        assert len(tries) == 1  # once for the listing, not once a document
        assert w._worth_reading(docs[0].entry)  # read again when it is selected
        done: list[int] = []
        w.detailsFinished.connect(done.append)
        assert w.select_document(docs[0].entry["path"])  # read in the same workers: said there too
        _wait(app, lambda: bool(done))
        said = w.details.pages["Overview"].message_text
        assert "the worker processes that read documents did not start" in said and "exit code 3" in said
        assert len(tries) == 1
        app.processEvents()

        def saved():
            return savedindex.load(str(folder), w._formats(), w.settings.thumbnail_pixels)

        assert saved() is None

        monkeypatch.setattr(workers, "WorkerPool", real)
        monkeypatch.setattr(modelpool, "RETRY_AFTER_S", 0.0)  # its 30 s are over
        w.open_folder(str(folder))
        _wait(app, lambda: w.listing_info is not None)
        assert w.listing_info["counts"]["ok"] == len(DOCUMENTS)
        assert "did not start" not in w.status_label.text()
        assert all(r.display[STATUS] != "Not read: workers did not start" for r in w.model.rows)
        _wait(app, lambda: saved() is not None)  # as every listing that read its documents is
    finally:
        w.shutdown()
        w.close()
        w.deleteLater()
        app.processEvents()


# --------------------------------------------------------------------------- the details panel
def _same_sections(local: list, pooled: list, name: str) -> None:
    """``pooled`` (read in a worker) says what ``local`` (read here) says, but for each
    section's time and the preview's image, which the worker draws again as a PNG."""
    from solidseas_app.viewer.workers import PREVIEW_MAX

    assert [n for n, _ in pooled] == [n for n, _ in local], name
    for (section, a), (_, b) in zip(local, pooled, strict=True):
        assert a["ok"] == b["ok"], (name, section)
        if not a["ok"]:
            assert a["error"]["code"] == b["error"]["code"], (name, section)
            continue
        here, there = dict(a["data"]), dict(b["data"])
        if section == "preview" and here.get("image") is not None:
            stored, drawn = here.pop("image"), there.pop("image")
            assert there.pop("bytes") == len(stored), name
            assert max(_png_size(drawn)) <= PREVIEW_MAX, name
        assert here == there, (name, section)


def test_the_selected_document_is_read_in_a_worker_as_the_window_read_it(app):
    """Every section the details panel shows, and another configuration's components and
    BOM, read in a listing worker (bead SolidSeas-y62r), are what the window read in its
    own process before."""
    from solidseas_app.viewer import reading
    from solidseas_app.viewer.listingpool import ListingPool

    folder = str(FIXTURES)
    pool = ListingPool(workers=2)
    try:
        for name in DOCUMENTS:
            path = str(fixture_path(name))
            local = list(reading.read_document(path, folder))
            pooled = list(reading.read_document_pooled(path, folder, pool, cache_key="one"))
            _same_sections(local, pooled, name)
        path = str(fixture_path("o16_asm_features.SLDASM"))
        for section, read in (("components", reading.read_components), ("bom", reading.read_bom)):
            local = [(section, read(path, folder, "Lite"))]
            pooled = [(section, reading.read_section_pooled(section, path, folder, "Lite", pool))]
            _same_sections(local, pooled, section)
        assert pooled[0][1]["data"]["configuration"] == "Lite"
        broken = list(reading.read_document_pooled(str(FIXTURES / "missing.SLDPRT"), folder, pool))
        assert [n for n, _ in broken] == ["open"] and broken[0][1]["error"]["code"] == "not_found"
    finally:
        pool.close()


class _HeldPool:
    """The window's listing workers, each details read held until :attr:`go` is set."""

    def __init__(self, real) -> None:
        self.real, self.go = real, threading.Event()
        self.calls: list[list[str]] = []

    def __getattr__(self, name):
        return getattr(self.real, name)

    def call(self, job, params, *, timeout=None):
        self.calls.append(params["sections"])
        self.go.wait(30)
        return self.real.call(job, params, timeout=timeout)


def test_the_window_reads_the_selected_document_in_its_workers_saying_reading_meanwhile(
    app, tmp_path, monkeypatch
):
    """Nothing in the window's process opens a document: the in-process reads fail the test
    if they are called. While the worker reads, every tab says Reading and the window
    answers; then every section shows, and another configuration is read there too."""
    from solidseas_app.viewer import reading
    from solidseas_app.viewer.window import MainWindow

    def refused(*args, **kwargs):
        raise AssertionError("a document was opened in the window's process")

    monkeypatch.setattr(reading, "opened", refused)
    monkeypatch.setattr(listing_mod, "read_entry", refused)
    w = MainWindow()
    w.show()
    held = w.listing_workers = _HeldPool(w.listing_workers)
    try:
        w.open_folder(str(_folder(tmp_path, 1)))
        _wait(app, lambda: w.listing_info is not None)
        done: list[int] = []
        w.detailsFinished.connect(done.append)
        assert w.select_document("o16_asm_features.SLDASM")
        _wait(app, lambda: bool(held.calls))
        for _ in range(20):  # the window answers meanwhile
            app.processEvents()
            time.sleep(0.01)
        assert not done and w.details.pages["Overview"].message_text == "Reading..."
        assert w.details.pages["BOM"].message_text == "Reading..."
        held.go.set()
        _wait(app, lambda: bool(done))
        sections = w.details.sections
        assert set(sections) == set(reading.SECTIONS) and all(s["ok"] for s in sections.values())
        assert held.calls == [list(reading.FIRST_SECTIONS), list(reading.LATER_SECTIONS)]
        assert w.details.pages["Preview"].showing_content and w.details.summary_json
        assert w.details.bom_section is not None
        w._configuration_requested("Lite")
        _wait(app, lambda: (sections.get("bom") or {}).get("data", {}).get("configuration") == "Lite")
        _wait(app, lambda: w.details.bom_section is not None)
        assert held.calls[2:] == [["components"], ["bom"]] and sections["components"]["ok"]
    finally:
        held.go.set()
        w.shutdown()
        w.close()
        w.deleteLater()
        app.processEvents()


@pytest.mark.skipif(sys.platform == "win32", reason="peak memory is read with the resource module")
def test_a_selected_part_whose_preview_inflates_to_hundreds_of_megabytes_costs_a_worker_not_the_window(
    app, tmp_path
):
    """The details read of a crafted part, made here, whose PNG preview inflates to 200 MB
    (security review, finding 73). Read in the window's process it took the peak up by
    about 400 MB; read in a worker, the window's process stays small and gets every section,
    the preview being the other image the part stores, drawn there as a PNG that fits the
    Preview tab."""
    import resource

    from solidseas_app.viewer import reading
    from solidseas_app.viewer.listingpool import ListingPool
    from solidseas_app.viewer.workers import PREVIEW_MAX

    folder = tmp_path / "crafted"
    folder.mkdir()
    (folder / "bomb.SLDPRT").write_bytes(_bomb(200 << 20))
    pool = ListingPool(workers=1)
    try:
        pool.start().join()
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        sections = dict(reading.read_document_pooled(str(folder / "bomb.SLDPRT"), str(folder), pool))
        grown = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - peak
    finally:
        pool.close()
    if sys.platform != "darwin":
        grown *= 1024  # kilobytes on Linux
    assert grown < 150 << 20, f"the window's process grew by {grown >> 20} MB"
    assert list(sections) == list(reading.SECTIONS) and all(s["ok"] for s in sections.values())
    preview = sections["preview"]["data"]
    assert preview["stream"] != "PreviewPNG" and preview["bytes"] < 1 << 20
    assert len(preview["image"]) < 8 << 20 and max(_png_size(preview["image"])) <= PREVIEW_MAX


def test_a_stored_preview_that_does_not_decode_is_said_so_and_an_answer_out_of_shape_is_refused(
    app, monkeypatch
):
    from solidseas_app.viewer import listingjobs, reading
    from solidseas_app.viewer.window import MainWindow

    stored = {"image": b"not an image", "reason": None, "mime": "image/png", "width": 9, "height": 9}
    monkeypatch.setattr(reading, "_preview", lambda doc: {**stored, "stream": "PreviewPNG"})
    params = {"path": str(fixture_path(DOCUMENTS[0])), "folder": str(FIXTURES), "within": str(FIXTURES)}
    data, payload = listingjobs.details({**params, "sections": ["preview"]})
    assert payload is None
    got = reading._details_answer(json.loads(json.dumps(data)), payload, ("preview",))
    preview = got[0][1]
    assert preview["data"]["image"] is None and preview["data"]["reason"] == "unreadable"
    assert preview["data"]["bytes"] == len(stored["image"])
    w = MainWindow()
    try:
        w.details.set_section("preview", preview)
        assert w.details.pages["Preview"].message_text == "The stored preview image could not be shown."
    finally:
        w.close()
        w.deleteLater()
    # A worker's answer is data: one that is not what the job gives for the sections asked
    # for is refused, never shown.
    drawn = {"sections": [["preview", {"ok": True, "data": {"image": None, "bytes": 5, "reason": None}}]]}
    assert reading._details_answer(drawn, PNG + b"...", ("preview",)) is not None
    assert reading._details_answer(drawn, b"GIF89a", ("preview",)) is None  # not a PNG
    assert reading._details_answer(drawn, None, ("preview",)) is None
    assert reading._details_answer(drawn, PNG, ("summary",)) is None  # not asked for
    assert reading._details_answer({"sections": []}, None, ("summary",)) is None
    assert reading._details_answer({"sections": [["summary", {"ok": "yes"}]]}, None, ("summary",)) is None
    with pytest.raises(Exception, match="sections"):
        listingjobs.details({**params, "sections": ["preview", "everything"]})
    with pytest.raises(Exception, match="nested"):
        listingjobs.details({**params, "nested": ["a"] * 17})


# --------------------------------------------------------------------------- one folder index
def test_the_workers_share_the_folder_index_the_first_one_to_need_it_made(tmp_path, monkeypatch):
    """Each listing worker indexed the opened folder for reference resolution itself, so on
    a file share the first assembly each one read walked the whole folder again (bead
    SolidSeas-tcu1). The first worker to walk it writes the index to the file the pool
    names for the folder, and another reads it there instead of walking. A file that is
    not an index of that folder, or is too long, is not taken: that worker walks."""
    from solidseas.resolve import gateway as gateway_mod
    from solidseas_app.viewer import listingjobs

    walks: list[str] = []
    real = gateway_mod._Walk

    def walk(*args, **kwargs):
        walks.append(args[0])
        return real(*args, **kwargs)

    monkeypatch.setattr(gateway_mod, "_Walk", walk)
    folder = _folder(tmp_path, 1)
    shared = tmp_path / "pool" / "index.json"
    shared.parent.mkdir()
    params = {
        "path": str(folder / "group0" / "o16_asm_features.SLDASM"),
        "folder": str(folder),
        "within": str(folder),
        "cache_key": "one",
        "index_file": str(shared),
        "sections": ["references", "bom"],
    }

    taken: list[str] = []
    take = listingjobs._take_shared

    def take_shared(kept, root):
        taken.append(root.path)
        return take(kept, root)

    monkeypatch.setattr(listingjobs, "_take_shared", take_shared)

    def read_as_another_worker(**more) -> list:
        monkeypatch.setattr(listingjobs, "_index", None)  # a worker that has kept no index
        data, _ = listingjobs.details({**params, **more})
        return [(name, section["ok"], section.get("data")) for name, section in data["sections"]]

    first = read_as_another_worker()
    assert all(ok for _, ok, _ in first) and len(walks) == 1 and shared.is_file()
    assert json.loads(shared.read_text(encoding="utf-8"))["root"] == os.path.abspath(folder)
    part = read_as_another_worker(path=str(folder / "group0" / "o02_boxA.SLDPRT"))
    assert all(ok for _, ok, _ in part) and taken == [str(folder)]  # a part needs no index: not read
    same = read_as_another_worker() == first
    assert same and len(walks) == 1, "the second worker walked the folder, or read it otherwise"
    assert len(taken) == 2
    listingjobs.details(params)  # the same worker again: its own index, nothing read or written
    assert len(walks) == 1 and len(taken) == 2
    shared.write_text('{"version": 1}', encoding="utf-8")  # not an index of the folder
    same = read_as_another_worker() == first
    assert same and len(walks) == 2
    assert json.loads(shared.read_text(encoding="utf-8"))["folders"]  # written again, whole
    monkeypatch.setattr(listingjobs, "MAX_INDEX_BYTES", 100)  # longer than a worker reads
    same = read_as_another_worker() == first
    assert same and len(walks) == 3
    monkeypatch.setattr(listingjobs, "MAX_INDEX_BYTES", 64 << 20)
    shared.unlink()
    params.pop("index_file")  # the window names no file: each worker keeps its own, as before
    read_as_another_worker()
    assert len(walks) == 4 and not shared.exists()


def test_the_pool_names_one_private_index_file_a_folder_and_removes_them_as_it_closes(tmp_path):
    from solidseas_app.viewer import reading
    from solidseas_app.viewer.listingpool import ListingPool

    folder = _folder(tmp_path, 1)
    asm = str(folder / "group0" / "o16_asm_features.SLDASM")
    pool = ListingPool(workers=2)
    try:
        assert pool.index_file(None) is None
        one = pool.index_file("folder-1")
        assert one == pool.index_file("folder-1") and not os.path.exists(one)
        if sys.platform != "win32":
            assert os.stat(os.path.dirname(one)).st_mode & 0o777 == 0o700  # this user's alone
        for _ in range(3):  # both workers read it: the first to need the index writes it
            sections = dict(reading.read_document_pooled(asm, str(folder), pool, cache_key="folder-1"))
            assert all(s["ok"] for s in sections.values())
        other = reading.read_section_pooled("bom", asm, str(folder), "Lite", pool, cache_key="folder-1")
        assert other["ok"] and os.path.isfile(one)
        two = pool.index_file("folder-2")  # a folder opened again: the old index goes
        assert two != one and not os.path.exists(one) and os.path.dirname(two) == os.path.dirname(one)
    finally:
        pool.close()
    assert not os.path.exists(os.path.dirname(one))
    assert pool.index_file("folder-3") is None  # closed: no new folder


# --------------------------------------------------------------------------- exports
VIRTUAL = "VirtualComp/Part12-sldprt"  # o16's virtual part, a nested document


def _export_params(folder: Path, path: Path, out: Path, kind: str, **more) -> dict:
    return {
        "kind": kind,
        "path": str(path),
        "folder": str(folder),
        "within": str(folder),
        "out_dir": str(out),
        "overwrite": False,
        **more,
    }


def test_the_export_job_writes_the_files_and_an_answer_out_of_shape_is_refused(tmp_path):
    """Export Parasolid and Export Preview Image as a listing worker runs them (bead
    SolidSeas-d6qx): the worker writes the files and answers what it wrote, never their
    bytes; the window takes only an answer that names files of the document, of the kinds
    it asked for, in the folder it chose."""
    from solidseas.errors import OutputRefusedError
    from solidseas_app.viewer import listingjobs, reading

    folder = _folder(tmp_path, 1)
    part = folder / "group0" / "o02_boxA.SLDPRT"
    out = tmp_path / "out"
    data = listingjobs.export(_export_params(folder, part, out, "parasolid", text=True))
    answer = json.loads(json.dumps(data))
    assert reading._export_answer("parasolid", answer, str(out), "o02_boxA", text=True) == answer
    assert sorted(w["kind"] for w in answer["written"]) == ["x_b", "x_t"]
    assert all(os.path.getsize(w["output"]) == w["bytes"] > 0 for w in answer["written"])
    assert reading._export_answer("parasolid", answer, str(out), "o02_boxA", text=False) is None
    shot = listingjobs.export(_export_params(folder, part, out, "preview"))
    assert Path(shot["output"]).read_bytes()[:8] == PNG and Path(shot["output"]).parent == out
    assert reading._export_answer("preview", shot, str(out), "o02_boxA", text=False) == shot
    with pytest.raises(OutputRefusedError):  # an existing file is replaced only when asked
        listingjobs.export(_export_params(folder, part, out, "preview"))
    with pytest.raises(OutputRefusedError):  # never inside the opened folder
        listingjobs.export(_export_params(folder, part, folder / "x", "preview", overwrite=True))
    asm = folder / "group0" / "o16_asm_features.SLDASM"
    virtual = listingjobs.export(_export_params(folder, asm, out, "parasolid", nested=[VIRTUAL]))
    assert virtual["written"] and all(
        os.path.basename(w["output"]).startswith("o16_asm_features_Part12-sldprt") for w in virtual["written"]
    )
    for key, bad in (("kind", "step"), ("nested", ["a"] * 17), ("overwrite", "yes"), ("out_dir", None)):
        with pytest.raises(Exception, match=key):
            listingjobs.export({**_export_params(folder, part, out, "preview"), key: bad})

    # A worker's answer is data: what does not say it wrote files of this document in the
    # folder chosen is refused, never shown.
    one = answer["written"][0]
    name = os.path.basename(one["output"])
    for written in (
        [{**one, "output": str(tmp_path / name)}],  # outside the folder chosen
        [{**one, "output": str(out / ("other" + name))}],  # not this document's
        [{**one, "kind": "p_b"}],
        [{**one, "bytes": -1}],
        [{**one, "bytes": True}],
        ["x"],
        "x",
    ):
        changed = {**answer, "written": written}
        assert reading._export_answer("parasolid", changed, str(out), "o02_boxA", text=True) is None
    for changed in ({**answer, "problems": [{"error": 3}]}, {**answer, "bodies": -1}, []):
        assert reading._export_answer("parasolid", changed, str(out), "o02_boxA", text=True) is None
    for preview in (
        {**shot, "output": str(tmp_path / "o02_boxA.png")},
        {**shot, "output": str(out / "o02_boxA.exe")},
        {**shot, "width": "wide"},
        {**shot, "bytes": None},
        {**shot, "mime": 5},
        [],
    ):
        assert reading._export_answer("preview", preview, str(out), "o02_boxA", text=False) is None


def _messages(monkeypatch, out: Path) -> list[tuple[str, str]]:
    """The export dialog answered with ``out``, and the messages the window shows, recorded."""
    from solidseas_app.viewer import window as window_module

    shown: list[tuple[str, str]] = []

    def show(_parent, _icon, title: str, text: str) -> None:
        shown.append((title, text))

    monkeypatch.setattr(window_module, "show_message", show)
    monkeypatch.setattr(_Dialog, "folder_text", str(out))
    monkeypatch.setattr(window_module, "ExportDialog", _Dialog)
    return shown


class _Dialog:
    """The export dialog, answered with :attr:`folder_text`, Overwrite off and .x_t ticked."""

    folder_text = ""

    def __init__(self, *args, **kwargs) -> None:
        folder = self.folder_text
        self.folder = type("Line", (), {"text": lambda _self: folder})()
        self.overwrite = type("Box", (), {"isChecked": lambda _self: False})()
        self.text = type("Box", (), {"isChecked": lambda _self: True})()

    def exec(self):
        from solidseas_app.viewer.window import QDialog

        return QDialog.DialogCode.Accepted


class _Recording:
    """The window's listing workers, each call's job recorded."""

    def __init__(self, real) -> None:
        self.real = real
        self.jobs: list[str] = []

    def __getattr__(self, name):
        return getattr(self.real, name)

    def call(self, job, params, **kwargs):
        self.jobs.append(job)
        return self.real.call(job, params, **kwargs)


def test_export_parasolid_and_preview_run_in_the_listing_workers_never_in_the_window(
    app, tmp_path, monkeypatch
):
    """Nothing in the window's process opens the document: the in-process reads fail the
    test if they are called (security review, finding 73). The dialogs and messages are
    the ones the window always showed, a refusal in the worker included."""
    from solidseas_app.viewer import reading
    from solidseas_app.viewer.listingpool import EXPORT_JOB
    from solidseas_app.viewer.window import MainWindow

    def refused(*args, **kwargs):
        raise AssertionError("a document was opened in the window's process")

    monkeypatch.setattr(reading, "opened", refused)
    monkeypatch.setattr(listing_mod, "read_entry", refused)
    out = tmp_path / "out"
    shown = _messages(monkeypatch, out)
    w = MainWindow()
    w.show()
    workers = w.listing_workers = _Recording(w.listing_workers)
    try:
        w.open_folder(str(_folder(tmp_path, 1)))
        _wait(app, lambda: w.listing_info is not None)
        done: list[int] = []
        w.detailsFinished.connect(done.append)
        assert w.select_document("o02_boxA.SLDPRT")
        _wait(app, lambda: bool(done))
        w.export_parasolid()
        _wait(app, lambda: len(shown) == 1)
        title, text = shown[0]
        assert title == "Export Parasolid" and text.startswith(f"Wrote 2 files to {out}:"), text
        assert sorted(p.suffix for p in out.iterdir()) == [".x_b", ".x_t"]
        w.export_preview()
        _wait(app, lambda: len(shown) == 2)
        title, text = shown[1]
        assert title == "Export Preview Image" and text.startswith("Wrote the ") and str(out) in text, text
        assert (out / "o02_boxA.png").read_bytes()[:8] == PNG
        w.export_preview()  # again, with Overwrite off: refused in the worker, said as always
        _wait(app, lambda: len(shown) == 3)
        text = shown[2][1]
        assert text.startswith("Nothing was written.") and "Tick Overwrite existing files" in text, text
        assert workers.jobs.count(EXPORT_JOB) == 3
    finally:
        w.shutdown()
        w.close()
        w.deleteLater()
        app.processEvents()


@pytest.mark.skipif(sys.platform == "win32", reason="peak memory is read with the resource module")
def test_exporting_a_preview_that_inflates_to_hundreds_of_megabytes_costs_a_worker_not_the_window(
    app, tmp_path
):
    """Export Preview Image of a crafted part, made here, whose PNG preview inflates to
    200 MB (security review, finding 73). Run in the window's process it took the peak up
    by 200 MB; run in a worker, the window gets only the written file's name and size, the
    preview being the other image the part stores, and stays where it was."""
    import resource

    from solidseas_app.viewer import reading
    from solidseas_app.viewer.listingpool import ListingPool

    folder = tmp_path / "crafted"
    folder.mkdir()
    (folder / "bomb.SLDPRT").write_bytes(_bomb(200 << 20))
    out = tmp_path / "out"
    pool = ListingPool(workers=1)
    try:
        pool.start().join()
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        data = reading.export_pooled(
            "preview", str(folder / "bomb.SLDPRT"), str(folder), str(out), pool, overwrite=False
        )
        grown = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - peak
    finally:
        pool.close()
    if sys.platform != "darwin":
        grown *= 1024  # kilobytes on Linux
    assert grown < 50 << 20, f"the window's process grew by {grown >> 20} MB"
    assert data["stream"] != "PreviewPNG" and data["bytes"] < 1 << 20
    assert os.path.getsize(data["output"]) == data["bytes"] and os.path.dirname(data["output"]) == str(out)


class _NotStarted:
    """Listing workers that did not start, as :class:`.modelpool.ModelPool` says it."""

    def __init__(self, real) -> None:
        self.real = real

    def __getattr__(self, name):
        return getattr(self.real, name)

    def call(self, job, params, **kwargs):
        from solidseas_app.viewer.modelpool import WorkersNotStartedError

        raise WorkersNotStartedError(WorkerCrashedError("a worker process ended as it started (exit code 3)"))


def test_an_export_whose_workers_do_not_start_says_so_and_writes_nothing(app, tmp_path, monkeypatch):
    from solidseas_app.viewer.window import MainWindow

    out = tmp_path / "out"
    shown = _messages(monkeypatch, out)
    w = MainWindow()
    w.show()
    real = w.listing_workers
    try:
        w.open_folder(str(_folder(tmp_path, 1)))
        _wait(app, lambda: w.listing_info is not None)
        done: list[int] = []
        w.detailsFinished.connect(done.append)
        assert w.select_document("o02_boxA.SLDPRT")
        _wait(app, lambda: bool(done))
        w.listing_workers = _NotStarted(real)
        w.export_parasolid()
        _wait(app, lambda: len(shown) == 1)
        w.export_preview()
        _wait(app, lambda: len(shown) == 2)
        assert [title for title, _ in shown] == ["Export Parasolid", "Export Preview Image"]
        for _title, text in shown:
            assert text.startswith(
                "Nothing was written: the worker processes that read documents did not start "
                "(a worker process ended as it started (exit code 3))."
            ), text
            assert "30 seconds" in text and "Select another document" not in text
        assert not out.exists()
    finally:
        w.listing_workers = real
        w.shutdown()
        w.close()
        w.deleteLater()
        app.processEvents()
