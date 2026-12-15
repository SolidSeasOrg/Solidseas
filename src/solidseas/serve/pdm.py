"""The service's PDM routes (provisional, ``docs/API.md`` 8.6 and 5.21): a library's
status, a file's history and one of its versions, the recent check-ins, a project's
self-contained check and the files deleted from disk that the vault keeps versions of,
read from the vault (:mod:`solidseas.pdm`) in a worker process.

The functions here run in the worker (:mod:`solidseas.jobs` calls them after its
``within`` check), so the server process never reads the vault or a CAD file. Each
opens the library that holds the requested path, which may be the root, a folder
above it or a folder inside it, and answers with every path relative to the root:

* the library's own folder is given relative to the root, or null when it lies above
  the root;
* a file of the vault outside the root (another project of a library above it) is
  left out, and so is a check-in that names no file below the requested folder;
* a warning whose text names a folder on this machine has that text replaced;
* a file the self-contained check finds is given as a root id and a path when it lies
  in one of the service's roots, and as null (``outside_roots``) when it does not.

Nothing here writes: the vault is opened read-only (``open_vault(..., read_only=True)``),
so even its indexes of newest versions and check-ins are kept in memory and never
written, :func:`solidseas.pdm.check.check_project` opens every document read-only, and
the check's ``plan`` only lists copies (:func:`solidseas.pdm.check.plan_copies`), never
makes them. The check's answer is built by :func:`solidseas.pdm.library.check_report`,
as ``pdm check --json`` is.

Nothing here reads outside the service's roots: a file's Git history is read only from
a repository inside the root, whose every folder lies there too
(:func:`solidseas.versions.gitrepo.find_repository` with ``within``), and the
self-contained check looks up no file outside the roots (``check_project`` with
``within``).
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from ..errors import InvalidArgumentError, PathRefusedError
from ..formats.solidworks._io import relative_parts
from .query import ServiceError

ACTIONS = ("status", "log", "version", "checkins", "check", "deleted")
MAX_CHECKIN_FILES = 100  # the files one check-in lists in an answer; files_total counts them all
WITHHELD = "The text of this warning names a folder on the server, so it is not sent."
# An absolute path in a warning's text: /..., C:\... or \\server\..., at the start of a word.
_ABSOLUTE = re.compile(r"(?:^|[\s'\"(=])(?:/[^\s/]|[A-Za-z]:[\\/]|\\\\)")


def not_a_library() -> ServiceError:
    return ServiceError(
        "not_a_library",
        "the folder is not inside a PDM library: make one with solidseas pdm init",
        detail={"rule": "not_a_library"},
    )


def _below(path: str, folder: str) -> list[str] | None:
    """The components of ``path`` below ``folder`` (empty for the folder itself), or None
    when it is not inside it."""
    if os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(folder)):
        return []
    try:
        return relative_parts(path, folder)
    except PathRefusedError:
        return None


class _Scope:
    """An opened library seen from a root: maps the library's paths to the root's."""

    def __init__(self, vault, within: str) -> None:
        from ..pdm.vault import _folded

        self.vault = vault
        self.within = os.path.abspath(within)
        self._fold = _folded
        above = _below(self.within, vault.root)
        if above is not None:  # the library is the root or a folder above it
            self.root_in_lib: list[str] | None = above
            self.lib_in_root: list[str] | None = None
        else:  # the library is a folder inside the root
            self.root_in_lib = None
            self.lib_in_root = _below(vault.root, self.within)
            if self.lib_in_root is None:  # a library found from a path in the root holds it or lies in it
                raise PathRefusedError(
                    "the library is not where the path is", detail={"rule": "escapes_root"}
                )

    @property
    def library(self) -> str | None:
        """The library folder relative to the root, or None when it lies above the root."""
        if self.lib_in_root is not None:
            return "/".join(self.lib_in_root)
        return "" if not self.root_in_lib else None

    def to_root(self, rel: str) -> str | None:
        """A ``/``-separated path below the library as a path below the root; None for one
        outside the root."""
        parts = rel.split("/") if rel else []
        if self.lib_in_root is not None:
            return "/".join([*self.lib_in_root, *parts])
        n = len(self.root_in_lib or ())
        if n == 0:
            return rel
        if len(parts) < n or self._fold("/".join(parts[:n])) != self._fold("/".join(self.root_in_lib or ())):
            return None
        return "/".join(parts[n:])

    def path_in_root(self, path: str | os.PathLike) -> str | None:
        parts = _below(os.fspath(path), self.within)
        return None if parts is None else "/".join(parts)

    def warnings(self, warnings: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The warnings, with any text that names a folder on this machine replaced."""
        hidden = [h.casefold() for h in (self.vault.root, self.within) if h]
        out = []
        for w in warnings:
            message = str(w.get("message") or "")
            low = message.casefold()
            if any(h in low for h in hidden) or _ABSOLUTE.search(message):
                message = WITHHELD
            out.append({"code": w.get("code"), "stream": w.get("stream"), "message": message})
        return out


def _open(params: dict[str, Any]):
    """The vault holding the request's path, the scope and the path (on this machine)."""
    from .. import pdm

    within = params["within"]
    host = params["path"]
    if not isinstance(host, str) or _below(host, within) is None:
        raise PathRefusedError("the path is not inside the root", detail={"rule": "outside_roots"})
    if pdm.find_library(host) is None:
        raise not_a_library()
    vault = pdm.open_vault(host, read_only=True)
    return vault, _Scope(vault, within), host


def status(params: dict[str, Any]) -> dict[str, Any]:
    vault, scope, host = _open(params)
    st = vault.status(host, unchanged=bool(params.get("unchanged")))
    files = []
    for f in st.files:
        row = f.data()
        rel = scope.to_root(row["path"])
        if rel is not None:
            files.append({**row, "path": rel})
    skipped = []
    for s in st.skipped:
        rel = scope.to_root(s["path"])
        if rel is not None:
            skipped.append({"path": rel, "reason": s["reason"]})
    return {
        "library": scope.library,
        "scope": scope.to_root(st.scope) or "",
        "counts": dict(st.counts),
        "hashed": st.hashed,
        "files": files,
        "skipped": skipped,
    }


def log(params: dict[str, Any]) -> dict[str, Any]:
    vault, scope, host = _open(params)
    data = vault.log(host, within=scope.within)
    git = data["git"]
    return {
        "library": scope.library,
        "path": scope.to_root(data["path"]) or "",
        "name": data["file"]["name"],
        "working": data["working"],
        "git": None if git is None else {"branch": git.get("branch"), "head": git.get("head")},
        "versions": data["versions"],
        "warnings": scope.warnings(data["warnings"]),
    }


def version(params: dict[str, Any]) -> dict[str, Any]:
    vault, scope, host = _open(params)
    data = vault.show(host, params["version"], source=params.get("source") or "vault", within=scope.within)
    out = {
        "library": scope.library,
        "path": scope.path_in_root(host) or "",
        "name": data["file"]["name"],
    }
    out.update({k: v for k, v in data.items() if k != "file"})
    out["source"] = "vault" if data["source"] == "snapshots" else data["source"]  # as the request names it
    out["warnings"] = scope.warnings(data["warnings"])
    return out


def deleted(params: dict[str, Any]) -> dict[str, Any]:
    """The tracked files below the folder (which may be deleted itself), or the one file,
    that are gone from disk and have versions in the vault (:meth:`Vault.deleted`), by
    path; those outside the root are left out."""
    vault, scope, host = _open(params)
    files = []
    for d in vault.deleted(host):
        row = d.data()
        rel = scope.to_root(row["path"])
        if rel is not None:
            files.append({**row, "path": rel})
    return {"library": scope.library, "scope": scope.path_in_root(host) or "", "files": files}


def checkins(params: dict[str, Any]) -> dict[str, Any]:
    """The check-ins that name a file below the folder, newest first, ``limit`` of them
    after the one ``after`` names (its stamp and id, from the previous page)."""
    vault, scope, host = _open(params)
    limit = int(params.get("limit") or 50)
    after = params.get("after")
    scans = bool(params.get("scans"))
    prefix = vault.relative(host)
    fold = scope._fold
    folded_prefix = fold(prefix + "/") if prefix else ""
    page: list[dict[str, Any]] = []
    more = False
    last = None
    for c in reversed(vault.checkins()):
        if c.auto and not scans:
            continue
        key = f"{c.stamp()}-{c.id}"
        if after is not None and key >= after:
            continue
        rows = []
        for f in c.files:
            if folded_prefix and not fold(f.path).startswith(folded_prefix):
                continue
            rel = scope.to_root(f.path)
            if rel is None:
                continue
            rows.append(
                {
                    "path": rel,
                    "sha256": f.sha256,
                    "size": f.size,
                    "version": f.snapshot,
                    "new": f.new,
                    "removed": f.removed,
                }
            )
        if not rows:
            continue
        if len(page) == limit:
            more = True
            break
        page.append(
            {
                **c.brief(),
                "files_total": len(rows),
                "files_truncated": len(rows) > MAX_CHECKIN_FILES,
                "files": rows[:MAX_CHECKIN_FILES],
            }
        )
        last = key
    return {
        "library": scope.library,
        "scope": scope.path_in_root(host) or "",
        "scans": scans,
        "checkins": page,
        "next_after": last if more else None,
    }


def check(params: dict[str, Any]) -> dict[str, Any]:
    """The self-contained check of the project that holds the folder (``docs/PDM.md`` 5),
    in the shape ``pdm check --json`` gives each project, with every finding listed and
    every path relative to the root; with ``plan``, the copies that would make the
    project self-contained, listed and not made."""
    from ..pdm.check import check_project, plan_copies
    from ..pdm.library import check_plan_data, check_report, library_folder, library_items

    vault, scope, host = _open(params)
    project = vault.project_of(host)
    if project is None:
        raise InvalidArgumentError(
            "the folder is not a project of the library, nor inside one",
            detail={"rule": "not_a_project", "parameter": "path"},
        )
    project_rel = scope.to_root(project.path)
    if project_rel is None:  # the root lies inside the project: checking it would read outside the root
        raise PathRefusedError(
            "the project holds the root, so it is not checked from it",
            detail={"rule": "project_outside_root"},
        )
    copy_toolbox = bool(params.get("copy_toolbox"))
    roots = [r for r in params.get("roots") or () if isinstance(r, dict)]
    result = check_project(
        Path(vault.absolute(project.path)),
        library=library_folder(vault),
        copy_toolbox=copy_toolbox,
        within=[(r["path"], bool(r.get("recursive", True))) for r in roots] or [(scope.within, True)],
    )

    def place(path) -> dict[str, str] | None:
        for r in roots:
            parts = _below(os.fspath(path), r["path"])
            if parts is None or (not r.get("recursive", True) and len(parts) > 1):
                continue
            return {"root": r["id"], "path": "/".join(parts)}
        return None

    def document(path) -> str:
        return scope.path_in_root(path) or ""

    planned = None
    if params.get("plan"):
        planned = check_plan_data(
            plan_copies(result), library_items(vault), vault, path=place, document=document
        )
    report = check_report(
        {**project.data(), "path": project_rel},
        result,
        every=True,
        path=place,
        document=document,
        plan=planned,
    )
    return {"library": scope.library, "copy_toolbox": copy_toolbox, **report}


def run(action: str, params: dict[str, Any]) -> dict[str, Any]:
    """Run one of :data:`ACTIONS` (the worker job ``pdm_<action>``)."""
    if action not in ACTIONS:
        raise InvalidArgumentError("not a PDM route", detail={"parameter": "action"})
    return globals()[action](params)


__all__ = ["ACTIONS", "MAX_CHECKIN_FILES", "not_a_library", "run"]
