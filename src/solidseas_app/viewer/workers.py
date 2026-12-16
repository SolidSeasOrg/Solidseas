"""Background jobs: every file read runs here, never on the UI thread.

A :class:`Job` runs a function in a ``QThreadPool`` and reports through Qt
signals, which reach the window on the UI thread as queued calls. The function
gets ``emit`` (send a progress value) and ``cancelled`` (true once the window
no longer wants the result) and returns the final value. An exception becomes
``{"ok": False, "error": ...}`` instead of escaping the thread.
"""

import threading
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QDataStream,
    QIODevice,
    QObject,
    QRunnable,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import QImage, QImageReader

from solidseas import model, scan

from .listingpool import Thumbnail

THUMB_WIDTH, THUMB_HEIGHT = 128, 96  # the default thumbnail size; Settings can change it
PREVIEW_MAX = 1600  # the Preview tab's image is scaled to fit this square, off the UI thread
_BATCH_ROWS, _BATCH_SECONDS = 64, 0.15
_MAX_ROWS = 128  # the most a listing sends at once: the window shows them in a few tens of ms
# Documents a listing reads at once without a listing pool, and thumbnails it makes at once:
# on a network share a document's time is mostly round trips to the server, which overlap
# (solidseas.scan threads). The window reads them in its listing pool (.listingpool).
LISTING_THREADS = 8
THUMBNAIL_THREADS = 4


class JobSignals(QObject):
    progress = Signal(object)
    finished = Signal(object)


class Job(QRunnable):
    """``work(emit, cancelled)`` in a pool thread; ``finished`` carries its result."""

    def __init__(self, work: Callable[[Callable[[Any], None], Callable[[], bool]], Any]) -> None:
        super().__init__()
        self.setAutoDelete(False)  # the window keeps the Python object until it has finished
        self.signals = JobSignals()
        self._work = work
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def run(self) -> None:
        try:
            result = self._work(self.signals.progress.emit, self._cancel.is_set)
        except Exception as exc:  # never let an exception end the pool thread
            result = {"ok": False, "error": model.error_info(exc)}
        self.signals.finished.emit(result)


def start_job(
    jobs: set[Job],
    pool: QThreadPool,
    job: Job,
    on_progress: Callable[[Any], None] | None = None,
    on_finished: Callable[[Any], None] | None = None,
) -> Job:
    """Start ``job`` in ``pool``, its progress and its result going to ``on_progress`` and
    ``on_finished`` on the UI thread. ``jobs`` keeps the Python object until its result has
    been handled: the window's set of jobs, or a File Explorer job's (:mod:`.quickjob`)."""
    jobs.add(job)
    if on_progress is not None:
        job.signals.progress.connect(on_progress)

    def finished(result: Any) -> None:
        try:
            if on_finished is not None:
                on_finished(result)
        finally:
            QTimer.singleShot(0, lambda: jobs.discard(job))

    job.signals.finished.connect(finished)
    pool.start(job)
    return job


def _decode(image: bytes, width: int, height: int) -> QImage:
    """``image`` decoded and scaled down to fit ``width`` x ``height``; a null image
    when it does not decode.

    Through ``QImageReader``, whose ``read`` lets go of the interpreter lock:
    ``QImage.fromData`` keeps it, and an 8000 x 8000 preview decoding in a worker
    then held the window for half a second.

    The reader reads the buffer a ``QDataStream`` makes for itself, never a ``QBuffer``
    made here. Qt finds the image's format under a lock of its own, reading the device as
    it does, and the first call of each of its methods into a QBuffer made in Python takes
    the interpreter lock. With PySide6 6.12.1 that deadlocked: the UI thread, painting an
    icon for the first time, held the interpreter lock and waited for Qt's."""
    stream = QDataStream(QByteArray(image))  # owns the device, so it lives until the read ends
    reader = QImageReader(stream.device())
    size = reader.size()  # from the header, without decoding
    if size.isValid() and (size.width() > width or size.height() > height):
        reader.setScaledSize(size.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatio))
    return reader.read()


def thumbnail(image: bytes, size: tuple[int, int] = (THUMB_WIDTH, THUMB_HEIGHT)) -> bytes | None:
    """A preview image scaled to fit ``size`` (the thumbnail size setting), as PNG
    bytes (small, so a listing of thousands of documents keeps little memory);
    None when it does not decode."""
    width, height = size
    img = _decode(image, width, height)
    if img.isNull():
        return None
    if img.width() < width and img.height() < height:  # a small preview fills the tile
        img = img.scaled(
            width,
            height,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def preview_image(image: bytes) -> QImage:
    """The Preview tab's image, decoded here in the worker and scaled down to fit
    :data:`PREVIEW_MAX`, so the UI thread only wraps it in a pixmap: decoding an
    8000 x 8000 preview there held the window for 0.6 s. A null image when it
    does not decode."""
    return _decode(image, PREVIEW_MAX, PREVIEW_MAX)


def preview_png(image: bytes) -> bytes | None:
    """A document's stored preview as the Preview tab shows it, scaled down to fit
    :data:`PREVIEW_MAX` and saved as a PNG: what a listing worker sends the window
    (:func:`.listingjobs.details`), so the window decodes no image the document stores.
    None when it does not decode."""
    img = _decode(image, PREVIEW_MAX, PREVIEW_MAX)
    if img.isNull():
        return None
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def listing_work(
    folder: str,
    thumb_size: tuple[int, int] = (THUMB_WIDTH, THUMB_HEIGHT),
    *,
    formats: str = "solidworks",
    pool=None,
    foreign_pool=None,
) -> Callable[[Callable[[Any], None], Callable[[], bool]], dict[str, Any]]:
    """The recursive listing of ``folder`` through ``solidseas.scan``, names first, with
    thumbnails of ``thumb_size``.

    ``formats`` is ``solidworks`` (SOLIDWORKS documents only) or ``all`` (every 3D
    file SolidSeas knows, :mod:`solidseas.formats.registry`). SOLIDWORKS documents are
    read in ``pool`` (the window's :class:`.listingpool.ListingPool`), :attr:`threads
    <.listingpool.ListingPool.threads>` at a time, and a file of another format in
    ``foreign_pool`` (the window's :class:`.modelpool.ModelPool`), never in this process;
    without a ``pool`` (tests) SOLIDWORKS documents are read here, :data:`LISTING_THREADS`
    at a time.

    Progress values are ``(rows, shown)``: ``rows`` a list of ``(entry, thumbnail_png)``
    (:meth:`solidseas.listing.Scan.unordered`), first an entry for every name the walk
    finds, a document still to be read having status ``pending``, then each document's
    entry, with the same path, as its read ends; ``shown`` a :class:`threading.Event` the
    window sets once it has shown them. The next rows wait for it, gathering meanwhile,
    and go at 64 entries or 0.15 s, at most 128 at once: the window takes them a batch
    at a time, painting and answering the person in between, however fast the walk
    finds names. A thumbnail
    PNG is drawn in the pool's worker, or for a file of another format from its image in
    a pool of :data:`THUMBNAIL_THREADS` threads here (``QImageReader`` lets go of the
    interpreter lock while it decodes); the listing keeps no image."""

    def work(emit: Callable[[Any], None], cancelled: Callable[[], bool]) -> dict[str, Any]:
        from concurrent.futures import Future, ThreadPoolExecutor

        t = time.perf_counter()
        options: dict[str, Any] = {"threads": LISTING_THREADS}
        if pool is not None:
            reader = pool.reader(thumb_size)  # draws SOLIDWORKS documents' thumbnails in its workers
            options = {"pool": reader, "file_timeout": reader.timeout_s, "threads": reader.threads}
        if formats != "solidworks":
            options.update(formats=formats, foreign_pool=foreign_pool)
        listing = scan(folder, recursive=True, include=("preview_data",), **options)
        thumbs = ThreadPoolExecutor(THUMBNAIL_THREADS, thread_name_prefix="solidseas-thumbnails")
        batch: list[tuple[dict[str, Any], Future | bytes | None]] = []
        last = time.monotonic()
        stopped = False
        shown = threading.Event()
        shown.set()

        def send() -> None:
            shown.clear()
            rows = [(entry, f.result() if isinstance(f, Future) else f) for entry, f in batch[:_MAX_ROWS]]
            del batch[:_MAX_ROWS]
            emit((rows, shown))

        items = listing.unordered()
        try:
            for item in items:
                if cancelled():
                    stopped = True
                    break
                if item is not None:
                    entry, image = item
                    if isinstance(image, Thumbnail):  # drawn in the listing's worker
                        batch.append((entry, bytes(image)))
                    else:
                        batch.append((entry, thumbs.submit(thumbnail, image, thumb_size) if image else None))
                due = len(batch) >= _BATCH_ROWS or time.monotonic() - last >= _BATCH_SECONDS
                if batch and due and shown.is_set():
                    send()
                    last = time.monotonic()
            while batch:
                send()
        finally:
            items.close()  # reads still queued are dropped; nothing waits for those under way
            thumbs.shutdown(wait=False, cancel_futures=True)  # every thumbnail sent was waited for
        return {
            "ok": True,
            "counts": dict(listing.counts),
            "truncated_reason": listing.truncated_reason,
            "cancelled": stopped,
            "seconds": time.perf_counter() - t,
        }

    return work
