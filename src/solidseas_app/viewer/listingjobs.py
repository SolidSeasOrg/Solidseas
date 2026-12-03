"""The jobs the listing's worker processes run (:mod:`.listingpool`).

* :func:`entries` reads a batch of a listed folder's SOLIDWORKS documents, in threads
  of the worker, and draws each one's thumbnail at the list's size.

Each job runs in a :class:`solidseas.workers.WorkerPool` worker: a process of its own,
below normal priority, with a memory cap and a deadline, that answers in JSON and at
most one binary frame. The documents are opened as the library's own jobs open them
(:func:`solidseas.jobs.listing_entry`).

This module imports Qt, to draw the images, and a worker imports every module of its
job table as it starts, before it says it is ready: a pool started ahead of the first
listing (:meth:`.listingpool.ListingPool.start`) has nothing left to import when the
first document comes.
"""

from typing import Any

from solidseas.errors import InvalidArgumentError
from solidseas.jobs import _param

from .listingpool import MAX_BATCH, THUMB_SIDES
from .workers import thumbnail

_threads = None  # a worker's threads for a batch's documents, made on its first batch


def _thumb_size(value: Any) -> tuple[int, int] | None:
    if value is None:
        return None
    low, high = THUMB_SIDES
    if (
        not isinstance(value, list)
        or len(value) != 2
        or not all(type(v) is int and low <= v <= high for v in value)
    ):
        raise InvalidArgumentError(
            f"thumb is a width and a height from {low} to {high}", detail={"parameter": "thumb"}
        )
    return value[0], value[1]


def _read(params: dict[str, Any]) -> tuple[dict[str, Any], bytes | None]:
    """One document's entry (the library's ``listing_entry`` job) and, when ``thumb`` (a
    width and a height) is given, its image as a thumbnail of that size."""
    from solidseas.jobs import listing_entry

    params = dict(params)
    size = _thumb_size(params.pop("thumb", None))
    entry, image = listing_entry(params)
    if image is not None and size is not None:
        image = thumbnail(image, size)
    return entry, image


def entries(params: dict[str, Any]) -> tuple[dict[str, Any], bytes | None]:
    """The listing entries of ``files`` (each the parameters of the library's
    ``listing_entry`` job, with ``thumb``, a thumbnail's width and height), read at once in
    threads of this worker: ``entries`` in their order, and ``images``, the length of each
    one's image (a thumbnail PNG when ``thumb`` is given) in the binary frame, which holds
    them one after another (None: no image)."""
    global _threads
    files = _param(params, "files", (list,), required=True)
    if not 1 <= len(files) <= MAX_BATCH or not all(isinstance(f, dict) for f in files):
        raise InvalidArgumentError(
            f"files holds 1 to {MAX_BATCH} documents' parameters", detail={"parameter": "files"}
        )
    if len(files) == 1:
        read = [_read(files[0])]
    else:
        if _threads is None:
            from concurrent.futures import ThreadPoolExecutor

            # The worker's own threads, kept for its life: Qt's image classes keep data
            # for each thread that uses them, which a thread made for one batch left behind.
            _threads = ThreadPoolExecutor(MAX_BATCH, thread_name_prefix="solidseas-listing")
        read = list(_threads.map(_read, files))
    images = [image for _, image in read if image is not None]
    data = {
        "entries": [entry for entry, _ in read],
        "images": [None if i is None else len(i) for _, i in read],
    }
    return data, b"".join(images) if images else None


__all__ = ["entries"]
