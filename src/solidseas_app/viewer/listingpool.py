"""The window's worker processes for the SOLIDWORKS documents of the folder it lists.

The listing (:func:`.workers.listing_work`) reads every SOLIDWORKS document of the
folder in these workers, never in the window's own process, as files of other
formats are read in :mod:`.modelpool`'s: a crafted document whose preview inflates to
hundreds of megabytes costs a worker, held to :data:`.modelpool.MEMORY_MB` and
:data:`.modelpool.TIMEOUT_S`, never the window (security review, finding 73). Each
worker is a spawned process below normal priority that may start no other process
(on Windows, through its Job Object); what comes back is JSON and a thumbnail PNG
the worker drew, never a pickle, and the document's own image is decoded only there.
The parsing and the thumbnails then run on other cores, below the window's priority
and outside its interpreter lock: read in the window's own threads, a listing of
thousands of documents held the window for seconds at a time.

On a network share most of a document's time is round trips to the server, so each
worker reads :data:`BATCH` documents at once, in threads (the job
:func:`.listingjobs.entries`): :data:`WORKERS` workers keep that many times more reads
in flight, and on a local disk they parse on as many cores.

:meth:`ListingPool.reader` is what a listing passes to :func:`solidseas.scan` as its
``pool``: it takes the ``listing_entry`` calls the scan makes from its threads, one
document each, and the pool sends them to a worker a batch at a time. When a batch
fails as a whole (a document that hangs past the deadline, a worker that crashes, an
answer too long) or a document in it runs out of memory, each of those documents is
read again alone, so a bad file costs its own entry only.

The details panel reads the SOLIDWORKS document the person selects in these workers
too (:data:`DETAILS_JOB`, :func:`.reading.read_document_pooled`), each read by itself:
a call waits only for the batches already waiting for a worker. So do File > Export
Parasolid and Export Preview Image (:data:`EXPORT_JOB`, :func:`.reading.export_pooled`):
the worker opens the document and writes the files, and answers only what it wrote.

An assembly's or a drawing's references need an index of the opened folder. Each
worker kept its own, so on a file share the first such read in each worker walked the
folder again, which takes seconds over a slow link. The first worker to walk it now
writes the index to a file of the pool's (:meth:`ListingPool.index_file`), in a folder
of its own in the temporary folder, and the others read it there
(:func:`.listingjobs.details`). The window never reads that file; a worker reads it as
data from elsewhere, bounded in size and checked
(:meth:`solidseas.resolve.index.FolderIndex.from_data`).

The window starts the pool once it shows (:meth:`ListingPool.start`, in a thread of
its own, so the window never waits for it), and it ends with the window. Each worker
imports the jobs' module, and with it Qt, as it starts: started ahead, the first
listing's first thumbnail comes as soon as its document is read. A call made before
then starts the pool itself. Nothing here imports Qt; :mod:`.listingjobs`, which runs
in the workers, does.
"""

import hashlib
import os
import shutil
import tempfile
import threading
from typing import Any

from solidseas.errors import WorkerCrashedError
from solidseas.listing import MAX_THREADS
from solidseas.workers import WorkerResult

from .modelpool import MEMORY_MB, TIMEOUT_S, ModelPool

JOB = "viewer_listing_entries"
DETAILS_JOB = "viewer_document_details"
EXPORT_JOB = "viewer_document_export"
JOBS = {  # not imported here: the workers import them
    JOB: "solidseas_app.viewer.listingjobs:entries",
    DETAILS_JOB: "solidseas_app.viewer.listingjobs:details",
    EXPORT_JOB: "solidseas_app.viewer.listingjobs:export",
}
# The deadline of a details call that reads an assembly's references and BOM, which open
# other files: the REST service's for a BOM. Every other call has the pool's.
DETAILS_SECONDS = 120.0
# An export's deadline: a large part's .x_t is written as text, which takes longer than
# reading it. The window had none for an export before it ran here.
EXPORT_SECONDS = 120.0
EXPORT_ANSWER_BYTES = 1 << 20  # what an export answers is a list of the files it wrote
INDEX_PREFIX = "solidseas-index-"  # the temporary folder of a pool's shared folder indexes
WORKERS = max(2, min(4, (os.cpu_count() or 2) // 2))
BATCH = 4  # documents a worker reads at once
MAX_BATCH = 16
GATHER_SECONDS = 0.05  # how long a call waits for others to fill its batch before it goes alone
THUMB_SIDES = (16, 1024)  # the thumbnail sizes a worker draws, in pixels a side
# Whether the window starts the pool as it opens (tests/conftest.py turns it off, so a
# test's window starts workers only when it lists a folder or reads a document).
START_WITH_WINDOW = True


class Thumbnail(bytes):
    """A thumbnail PNG a listing worker drew, of the size the listing asked for: shown as it
    is, not made into a thumbnail again."""


def _split(result: WorkerResult, n: int) -> list[WorkerResult] | None:
    """The answer of :func:`.listingjobs.entries` as one result a document; None when the
    answer is not one of ``n`` documents."""
    data, payload = result.data, result.payload or b""
    if not isinstance(data, dict):
        return None
    found, sizes = data.get("entries"), data.get("images")
    if not isinstance(found, list) or not isinstance(sizes, list) or len(found) != n or len(sizes) != n:
        return None
    if not all(isinstance(e, dict) for e in found):
        return None
    if not all(s is None or (type(s) is int and s >= 0) for s in sizes):
        return None
    if sum(s or 0 for s in sizes) != len(payload):
        return None
    out, at = [], 0
    for entry, size in zip(found, sizes, strict=True):
        image = None if size is None else payload[at : at + size]
        at += size or 0
        out.append(WorkerResult(entry, image))
    return out


def _out_of_memory(entry: dict[str, Any]) -> bool:
    error = entry.get("error")
    return (
        entry.get("status") == "error" and isinstance(error, dict) and error.get("code") == "limit_exceeded"
    )


class _Call:
    __slots__ = ("alone", "done", "error", "params", "result")

    def __init__(self, params: dict[str, Any]) -> None:
        self.params = params
        self.done = threading.Event()
        self.result: WorkerResult | None = None
        self.error: BaseException | None = None
        self.alone = False  # read it again by itself


class ListingPool:
    """The listing's workers (see the module notes). :meth:`reader` gives what a listing
    scans with; :meth:`close` ends the workers with the window."""

    def __init__(
        self,
        *,
        workers: int = WORKERS,
        batch: int = BATCH,
        memory_mb: int = MEMORY_MB,
        timeout_s: float = TIMEOUT_S,
    ) -> None:
        if not 1 <= batch <= MAX_BATCH:
            raise ValueError(f"batch is 1 to {MAX_BATCH}")
        self.batch = batch
        self.timeout_s = timeout_s  # a call's deadline, unless it names its own
        # Twice the reads in flight, so a worker's next batch is waiting when it answers.
        self.threads = max(1, min(MAX_THREADS, workers * batch * 2))
        # SOLIDWORKS documents need no helper program: these workers may start none.
        self.pool = ModelPool(
            workers=workers,
            memory_mb=memory_mb,
            timeout_s=timeout_s,
            helpers=0,
            jobs=JOBS,
        )
        self._lock = threading.Lock()
        self._waiting: list[_Call] = []
        self._index_lock = threading.Lock()
        self._index_dir: str | None = None  # made on first use, removed by close
        self._index_name: str | None = None
        self._closed = False

    @property
    def running(self) -> bool:
        return self.pool.running

    def alive(self) -> int:
        return self.pool.alive()

    def worker_pids(self) -> list[int]:
        return self.pool.worker_pids()

    def call(
        self,
        job: str,
        params: dict[str, Any],
        *,
        timeout: float | None = None,
        max_result_bytes: int | None = None,
    ) -> WorkerResult:
        """Run ``job`` in a worker by itself (:meth:`.ModelPool.call`): the details panel's
        reads (:data:`DETAILS_JOB`) and the exports (:data:`EXPORT_JOB`)."""
        return self.pool.call(job, params, timeout=timeout, max_result_bytes=max_result_bytes)

    def start(self) -> threading.Thread:
        """Start the workers now, in a thread of their own, unless they run: what the first
        call would do, done ahead so the first listing finds them ready. Returns the thread;
        a start that fails is kept as a call's would be (:meth:`.ModelPool.start`)."""
        thread = threading.Thread(target=self.pool.start, name="solidseas-listing-start", daemon=True)
        thread.start()
        return thread

    def close(self) -> None:
        self.pool.close()
        with self._index_lock:
            self._closed = True
            folder, self._index_dir = self._index_dir, None
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)

    def index_file(self, key: str | None) -> str | None:
        """Where the workers share the opened folder's index for the cache key ``key``
        (:func:`.listingjobs.details`): a file in a folder of this pool's own, made in the
        temporary folder on first use, private to this user, and removed by :meth:`close`.
        A new key (a folder opened again) removes the old key's file, which indexed the
        folder as it was. None without a key, after :meth:`close`, or when the folder
        cannot be made: each worker then indexes the folder itself."""
        if key is None:
            return None
        name = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32] + ".json"
        with self._index_lock:
            if self._closed:
                return None
            if self._index_dir is None:
                try:
                    self._index_dir = tempfile.mkdtemp(prefix=INDEX_PREFIX)
                except OSError:
                    return None
            folder = self._index_dir
            if name != self._index_name:
                self._index_name = name
                try:
                    old = [n for n in os.listdir(folder) if n != name]
                except OSError:
                    old = []
                for n in old:
                    try:
                        os.remove(os.path.join(folder, n))
                    except OSError:
                        pass
        return os.path.join(folder, name)

    def reader(self, thumb_size: tuple[int, int] | None = None) -> "Reader":
        """What one listing passes to :func:`solidseas.scan` as its ``pool``, with the
        thumbnails it shows drawn in the workers at ``thumb_size``."""
        return Reader(self, thumb_size)

    def read(self, params: dict[str, Any], *, timeout: float | None = None) -> WorkerResult:
        """One document's entry (``params`` as the ``listing_entry`` job takes them, and
        ``thumb``), read in a batch with others waiting: ``params`` waits up to
        :data:`GATHER_SECONDS` for them. Raises what :meth:`.ModelPool.call` raises."""
        mine = _Call(params)
        with self._lock:
            self._waiting.append(mine)
            batch = self._claim(mine, full=True)
        if batch is None and not mine.done.wait(GATHER_SECONDS):
            with self._lock:
                batch = self._claim(mine, full=False)
        if batch is not None:
            self._send(batch, timeout)
        mine.done.wait()
        if mine.alone:
            single = _Call(params)
            self._send([single], timeout)
            mine = single
        if mine.error is not None:
            raise mine.error
        assert mine.result is not None
        return mine.result

    def _claim(self, mine: _Call, *, full: bool) -> list[_Call] | None:
        """Under the lock: ``mine`` and the oldest calls waiting with it, for its caller to
        send; None when another caller took it already, or when ``full`` and there are
        fewer than a batch."""
        if mine not in self._waiting or (full and len(self._waiting) < self.batch):
            return None
        batch = [mine, *[c for c in self._waiting if c is not mine][: self.batch - 1]]
        for c in batch:
            self._waiting.remove(c)
        return batch

    def _send(self, batch: list[_Call], timeout: float | None) -> None:
        """Read ``batch`` in one worker. Alone, a call gets the result or the error; in a
        batch that failed, or that ran out of memory, a call is marked to be read alone."""
        try:
            try:
                answer = self.pool.call(JOB, {"files": [c.params for c in batch]}, timeout=timeout)
                results = _split(answer, len(batch))
                if results is None:
                    raise WorkerCrashedError("the listing worker's answer did not hold its documents")
            except Exception as exc:
                if len(batch) == 1:  # the entry's error, as the scan makes it
                    batch[0].error = exc
                return  # each is read alone, so only a bad file gets an error
            for c, r in zip(batch, results, strict=True):
                if len(batch) > 1 and _out_of_memory(r.data):  # another read may have used it up
                    continue
                drawn = r.payload is not None and c.params.get("thumb") is not None
                c.result = WorkerResult(r.data, Thumbnail(r.payload)) if drawn else r
        finally:
            for c in batch:
                if c.result is None and c.error is None:
                    c.alone = True
                c.done.set()


class Reader:
    """One listing's view of a :class:`ListingPool`, what :func:`solidseas.scan` takes as a
    ``pool``: its ``listing_entry`` calls are read in batches, with thumbnails of
    ``thumb_size``; any other job runs alone."""

    def __init__(self, pool: ListingPool, thumb_size: tuple[int, int] | None) -> None:
        self._pool = pool
        self.thumb = list(thumb_size) if thumb_size is not None else None
        self.threads = pool.threads
        self.timeout_s = pool.timeout_s

    def call(self, job: str, params: dict[str, Any], *, timeout: float | None = None) -> WorkerResult:
        if job != "listing_entry":
            return self._pool.pool.call(job, params, timeout=timeout)
        return self._pool.read({**params, "thumb": self.thumb}, timeout=timeout)


__all__ = [
    "BATCH",
    "DETAILS_JOB",
    "DETAILS_SECONDS",
    "EXPORT_ANSWER_BYTES",
    "EXPORT_JOB",
    "EXPORT_SECONDS",
    "JOB",
    "JOBS",
    "WORKERS",
    "ListingPool",
    "Reader",
    "Thumbnail",
]
