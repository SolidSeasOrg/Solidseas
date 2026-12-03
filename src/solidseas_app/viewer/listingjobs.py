"""The jobs the listing's worker processes run (:mod:`.listingpool`).

* :func:`entries` reads a batch of a listed folder's SOLIDWORKS documents, in threads
  of the worker, and draws each one's thumbnail at the list's size.
* :func:`details` reads sections of the details panel for the SOLIDWORKS document the
  person selects (:func:`.reading.read_sections`), and draws its preview at the
  Preview tab's size. The opened folder's index for reference resolution is walked
  once for the pool: the first worker to need it writes it to the pool's file, and the
  others read it there.
* :func:`export` writes File > Export Parasolid's or Export Preview Image's files for
  that document (:func:`.reading.export_parasolid`, :func:`.reading.export_preview`)
  and answers what it wrote, never the files' bytes.

Each job runs in a :class:`solidseas.workers.WorkerPool` worker: a process of its own,
below normal priority, with a memory cap and a deadline, that answers in JSON and at
most one binary frame. A listed document is opened as the library's own jobs open one
(:func:`solidseas.jobs.listing_entry`), and the selected one read-only within the
folder the window names (:func:`.reading.opened`), as the details panel always read it
and the exports always opened it.

This module imports Qt, to draw the images, and a worker imports every module of its
job table as it starts, before it says it is ready: a pool started ahead of the first
listing (:meth:`.listingpool.ListingPool.start`) has nothing left to import when the
first document comes.
"""

import json
import os
from typing import Any

from solidseas.errors import InvalidArgumentError
from solidseas.jobs import _param

from .listingpool import MAX_BATCH, THUMB_SIDES
from .workers import preview_png, thumbnail

_threads = None  # a worker's threads for a batch's documents, made on its first batch
_index: "_Kept | None" = None  # the folder index cache the details job keeps for a cache key
MAX_NESTED = 16  # nested documents, one inside the next, that a details read follows
# The longest shared folder index a worker reads: an index of the resolution's bound,
# 250,000 entries, with paths of 200 characters.
MAX_INDEX_BYTES = 64 << 20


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


class _Kept:
    """The folder index cache :func:`details` keeps for one cache key, and whether the
    opened folder's index in it is shared already: read from the pool's file, or written
    to it by this worker. ``file`` is the pool's file of the key, which the cache's
    loader reads (:func:`_take_shared`)."""

    __slots__ = ("cache", "file", "key", "shared")

    def __init__(self, key: str | None) -> None:
        from solidseas.resolve import IndexCache

        self.key, self.shared, self.file = key, False, None
        self.cache = IndexCache(load=self._load)

    def _load(self, root):
        return _take_shared(self, root) if self.file is not None else None


def _folder_index(key: str | None) -> _Kept:
    """The folder index cache :func:`details` resolves references with: one kept between
    calls for ``key`` (the window names a folder it opened), made again for another key,
    and a new one each call without a key."""
    global _index

    if key is None:
        return _Kept(None)
    if _index is None or _index.key != key:
        _index = _Kept(key)
    return _index


def _take_shared(kept: _Kept, root):
    """The index of ``root`` (the opened folder) that another worker of the pool wrote to
    the key's file, asked for by reference resolution when it needs the index and the
    cache has none, so this worker does not walk the folder again. None when the file is
    not there, is longer than :data:`MAX_INDEX_BYTES` or is not an index of that folder
    (:meth:`.FolderIndex.from_data`): the worker then walks the folder itself, as it
    always did."""
    from solidseas.resolve.index import FolderIndex

    if kept.shared:
        return None
    try:
        with open(kept.file, "rb") as fh:
            raw = fh.read(MAX_INDEX_BYTES + 1)
        if len(raw) > MAX_INDEX_BYTES:
            return None
        index = FolderIndex.from_data(root, json.loads(raw))
    except Exception:  # not there yet, unreadable, or no index of this folder: walk
        return None
    kept.shared = True
    return index


def _share(kept: _Kept, folder: str) -> None:
    """After a details read: the opened folder's index this worker walked for it, written
    to the key's file for the pool's other workers, through a new temporary file and a
    rename, once. A write that fails is not tried again: the others then walk, as they
    always did."""
    from solidseas.resolve import IndexCache

    from . import reading

    index = kept.cache.indexes.get(IndexCache.key_of(next(iter(reading.roots_for(folder)))))
    if kept.shared or index is None or kept.file is None:
        return
    kept.shared = True
    part = f"{kept.file}.{os.getpid()}.part"
    try:
        with open(part, "x", encoding="utf-8") as fh:
            json.dump(index.to_data(), fh, ensure_ascii=False, separators=(",", ":"))
        os.replace(part, kept.file)
    except Exception:
        try:
            os.remove(part)
        except OSError:
            pass


def _nested(params: dict[str, Any]) -> list[str]:
    nested = _param(params, "nested", (list,), [])
    if len(nested) > MAX_NESTED or not all(isinstance(n, str) for n in nested):
        raise InvalidArgumentError(
            f"nested is a list of at most {MAX_NESTED} stream names", detail={"parameter": "nested"}
        )
    return nested


def details(params: dict[str, Any]) -> tuple[dict[str, Any], bytes | None]:
    """``sections`` (of :data:`.reading.SECTIONS`; every one by default) of the details
    panel for the SOLIDWORKS document at ``path``, opened within ``within`` (``nested``,
    the nested documents to follow inside it), with ``folder`` the opened folder that
    reference resolution searches, and outside it when ``outside``; ``configuration`` the
    components' and the BOM's (:func:`.reading.read_sections`). ``cache_key`` keeps the
    folder index between calls (:func:`_folder_index`), and with it ``index_file``, the
    pool's file for that folder (:meth:`.listingpool.ListingPool.index_file`), shares it
    between the workers: the first to walk the folder writes it there (:func:`_share`),
    and the others read it instead of walking (:func:`_take_shared`), when a resolution
    first needs it.

    Answers ``sections``, the ``[name, section]`` pairs, or a single ``open`` pair when the
    document does not open. The summary comes without its JSON text, which the window
    makes from it. The preview's stored image is replaced by a PNG drawn here, scaled to
    fit the Preview tab, as the binary frame: its section holds ``bytes``, the stored
    image's length, and ``reason`` ``unreadable`` when it does not decode."""
    from . import reading

    path = _param(params, "path", (str,), required=True)
    folder = _param(params, "folder", (str,), required=True)
    within = _param(params, "within", (str,), required=True)
    nested = _nested(params)
    names = _param(params, "sections", (list,), list(reading.SECTIONS))
    if not names or not all(isinstance(n, str) and n in reading.SECTIONS for n in names):
        raise InvalidArgumentError(
            "sections names sections of the details panel", detail={"parameter": "sections"}
        )
    key = _param(params, "cache_key", (str,))
    kept = _folder_index(key)
    shared = _param(params, "index_file", (str,))
    if key is not None and shared is not None and os.path.isabs(shared):
        kept.file = shared  # the file belongs to a key, and only the pool's names one
    sections = reading.read_sections(
        path,
        folder,
        sections=tuple(names),
        configuration=_param(params, "configuration", (str,)),
        cache=kept.cache,
        within=within,
        nested=tuple(nested),
        outside=_param(params, "outside", (bool,), True),
    )
    out: list[list[Any]] = []
    image = None
    for name, section in sections:
        data = section.get("data") if section.get("ok") else None
        if name == "summary" and data is not None:
            data.pop("json", None)
        elif name == "preview" and data is not None and data.get("image") is not None:
            stored = data.pop("image")
            image = preview_png(stored)
            data.update(image=None, bytes=len(stored), reason=None if image is not None else "unreadable")
            del stored
        out.append([name, section])
    _share(kept, folder)
    return {"sections": out}, image


def export(params: dict[str, Any]) -> dict[str, Any]:
    """File > Export Parasolid (``kind`` ``parasolid``, with ``text`` the ``.x_t`` files
    too) or Export Preview Image (``preview``) of the SOLIDWORKS document at ``path``,
    opened within ``within`` (``nested`` as for :func:`details`), written here into
    ``out_dir`` through the command line's write guards, with ``folder`` the opened folder
    they keep out of and an existing file replaced only with ``overwrite``
    (:func:`.reading.export_parasolid`, :func:`.reading.export_preview`).

    Answers the ``parasolid_result`` or ``file_written`` data. The files are written here,
    not sent: a stored preview may inflate to 256 MiB and a body to 1 GiB, which would
    otherwise cross the pipe and sit in the window's memory."""
    from . import reading

    kind = _param(params, "kind", (str,), required=True)
    if kind not in reading.EXPORTS:
        raise InvalidArgumentError("kind is parasolid or preview", detail={"parameter": "kind"})
    path = _param(params, "path", (str,), required=True)
    folder = _param(params, "folder", (str,), required=True)
    out_dir = _param(params, "out_dir", (str,), required=True)
    overwrite = _param(params, "overwrite", (bool,), False)
    where = {"within": _param(params, "within", (str,), required=True), "nested": tuple(_nested(params))}
    if kind == "parasolid":
        text = _param(params, "text", (bool,), False)
        return reading.export_parasolid(path, folder, out_dir, text=text, overwrite=overwrite, **where)
    return reading.export_preview(path, folder, out_dir, overwrite=overwrite, **where)


__all__ = ["details", "entries", "export"]
