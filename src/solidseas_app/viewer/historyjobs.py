"""The History tab's worker jobs (run in :class:`.history.HistoryController`'s own
:class:`.modelpool.ModelPool`): a stored version's preview, and what changed between two
versions.

A version's content comes from a Git repository or a snapshot store, and so may have
come from anyone: a repository cloned from someone else, a project folder copied with its
store. Its document is parsed, and its stored image decoded, only in these workers, with
the viewer's caps for files it did not make (:mod:`.modelpool`: a spawned process below
normal priority, a memory cap of 2 GiB, a deadline, and on Windows no other process it
may start but the OCCT backend's helper), as the listing's documents are (security
review, finding 73). A version is read whole, at most
:data:`solidseas.versions.DEFAULT_MAX_VERSION_BYTES`, and opened with the library's
default bounds. What comes back is JSON and a PNG the worker drew, never a pickle.

* :func:`preview` is one version's stored preview, scaled to fit ``width`` x ``height``.
* :func:`diff` is ``version_diff`` data from one version to another
  (:func:`solidseas.versions.compare`).

A version is named by an object of ``ref`` (``working``, or a commit or snapshot id) and
the history it belongs to: ``kind`` (``commit``, ``snapshot``, ``vault`` or
``working``), with ``library`` for a version in a PDM library and ``project`` for a
snapshot in a project's own store (:func:`history_options`). Nothing here writes.
"""

from typing import Any

from solidseas.errors import InvalidArgumentError
from solidseas.jobs import _param

PREVIEW_JOB = "viewer_version_preview"
DIFF_JOB = "viewer_version_diff"
JOBS = {PREVIEW_JOB: f"{__name__}:preview", DIFF_JOB: f"{__name__}:diff"}
KINDS = ("commit", "snapshot", "vault", "working")
SIDES = (16, 1024)  # the preview sizes a worker draws, in pixels a side


def history_options(kind: str, library: str | None = None, project: str | None = None) -> dict[str, Any]:
    """The :mod:`solidseas.versions` options that read the history a version of ``kind``
    belongs to: a library's versions with its automatic snapshots, a project's store,
    the user's store, or Git."""
    if kind == "vault":
        if not library:
            raise InvalidArgumentError("a library version names its library", detail={"parameter": "library"})
        from solidseas.pdm import HistoryStore

        return {"source": "snapshots", "store": HistoryStore(library)}
    if kind == "snapshot":
        return {"source": "snapshots", "project": project} if project else {"source": "snapshots"}
    if kind == "commit":
        return {"source": "git"}
    return {}


def _version(params: dict[str, Any], key: str) -> tuple[str, str, str | None, str | None]:
    """``(ref, kind, library, project)`` of the version object ``params[key]``."""
    v = _param(params, key, (dict,), required=True)
    ref = _param(v, "ref", (str,), required=True)
    kind = _param(v, "kind", (str,), required=True)
    if kind not in KINDS:
        raise InvalidArgumentError(f"kind is one of {', '.join(KINDS)}", detail={"parameter": key})
    if not ref or "\0" in ref or (kind == "working") != (ref == "working"):
        raise InvalidArgumentError("ref names the version", detail={"parameter": key})
    return ref, kind, _param(v, "library", (str,)), _param(v, "project", (str,))


def _path(params: dict[str, Any]) -> str:
    path = _param(params, "path", (str,), required=True)
    if not path or "\0" in path:
        raise InvalidArgumentError("path is the file's path", detail={"parameter": "path"})
    return path


def _side(params: dict[str, Any], key: str) -> int:
    value = _param(params, key, (int,), required=True)
    low, high = SIDES
    if not low <= value <= high:
        raise InvalidArgumentError(f"{key} is from {low} to {high}", detail={"parameter": key})
    return value


def preview(params: dict[str, Any]) -> tuple[dict[str, Any], bytes | None]:
    """The stored preview of the version ``version`` of the file at ``path``, scaled to
    fit ``width`` x ``height``, as the binary frame: ``{"stored": False}`` and no frame
    when the version stores none, ``{"stored": True}`` and no frame when its image does
    not decode."""
    from solidseas import versions

    path = _path(params)
    ref, kind, library, project = _version(params, "version")
    size = (_side(params, "width"), _side(params, "height"))
    with versions.open_version(path, ref, **history_options(kind, library, project)) as doc:
        p = doc.preview()
        if p is None:
            return {"stored": False}, None
        from .workers import thumbnail  # Qt, in the worker only

        return {"stored": True}, thumbnail(p.data, size)


def diff(params: dict[str, Any]) -> dict[str, Any]:
    """``version_diff`` data from the version ``older`` to the version ``newer`` of the
    file at ``path``, both read from the history of the one that is not the working
    copy (:func:`solidseas.versions.compare`, which measures geometry that changed)."""
    from solidseas import versions

    path = _path(params)
    older = _version(params, "older")
    newer = _version(params, "newer")
    stored = next((v for v in (newer, older) if v[1] != "working"), newer)
    return versions.compare(path, older[0], newer[0], **history_options(*stored[1:]))


__all__ = ["DIFF_JOB", "JOBS", "KINDS", "PREVIEW_JOB", "diff", "history_options", "preview"]
