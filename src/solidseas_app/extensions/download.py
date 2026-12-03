"""Install and Update on the Extensions page: an extension's package downloaded from the
release of this exact SolidSeas (``docs/EXTENSIONS.md`` section 4).

:func:`fetch_package` downloads ``<id>-<version>.zip`` from release ``v<version>`` of
SolidSeas, where ``<version>`` is this core's own, into a folder the caller made for it,
through :mod:`solidseas_app.online` (HTTPS to GitHub only, a size limit, the machine
policy's ``DisableUpdates`` first). It keeps the file only when:

* its SHA-256 is one this core accepts for that extension (:data:`~solidseas_app.extensions.ACCEPTED`,
  written into the core by the release build): the main check, the same one Add from file
  makes; and
* when the release carries a signed ``SHA256SUMS.txt``, the list's signature is good, it is
  this release's, and it names the file with that same SHA-256 (:func:`solidseas_app.update.signed_sums`).
  A release without a signature is taken on the core's own list alone; a signature that is
  there but fails refuses the download.

The caller then adds the file exactly as Add from file does
(:func:`~solidseas_app.extensions.check_package`, the machine policy, then
:func:`~solidseas_app.extensions.add_package`). Nothing here imports Qt.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Mapping

from solidseas import __version__

from .. import online, update
from . import ACCEPTED, CATALOG, ExtensionError, current_id

MAX_PACKAGE_DOWNLOAD = 1024**3


def package_name(extension_id: str, version: str = __version__) -> str:
    """The file name a release gives the package of ``extension_id`` for ``version``."""
    return f"{current_id(extension_id)}-{version}.zip"


def offered(extension_id: str, accepted: Mapping[str, Iterable[str]] | None = None) -> bool:
    """Whether this core accepts any package of ``extension_id``, so one can be downloaded."""
    accepted = ACCEPTED if accepted is None else accepted
    return bool(set(accepted.get(current_id(extension_id), ())))


def fetch_package(
    extension_id: str,
    folder: str,
    *,
    accepted: Mapping[str, Iterable[str]] | None = None,
    version: str = __version__,
    endpoints: update.Endpoints = update.GITHUB,
    key: str = update.RELEASE_KEY,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int | None], None] | None = None,
) -> str:
    """Download the package of ``extension_id`` for ``version`` into ``folder`` and return its
    path (module notes). :class:`~solidseas_app.extensions.ExtensionError` with the reason
    when it is refused; :class:`solidseas_app.online.OnlineError` when it cannot be
    downloaded."""
    mid = current_id(extension_id)
    core = CATALOG.get(mid)
    if core is None or core.kind != "packaged":
        raise ExtensionError(f"{extension_id!r} has no package to download.")
    accepted = ACCEPTED if accepted is None else accepted
    hashes = set(accepted.get(mid, ()))
    if not hashes:
        raise ExtensionError(
            f"This copy of SolidSeas accepts no {core.name} package, so there is none to download. "
            "Add one from a file instead."
        )
    name = package_name(mid, version)
    signed: str | None = None
    try:
        sums = update.signed_sums(version, endpoints=endpoints, key=key, cancelled=cancelled)
    except update.NotSigned:
        pass  # a release made before releases were signed: the core's own list decides
    except update.UpdateError as exc:
        raise ExtensionError(f"The package was not downloaded. {exc}") from None
    else:
        signed = sums.get(name)
        if signed is None:
            raise ExtensionError(f"The release's signed list does not name {name}, so it was not downloaded.")
    path, digest = online.download(
        endpoints.asset(version, name),
        folder,
        name,
        limit=MAX_PACKAGE_DOWNLOAD,
        cancelled=cancelled,
        progress=progress,
    )
    problem = None
    if digest not in hashes:
        problem = (
            f"The downloaded {name} is not a package this version of SolidSeas accepts, so it was deleted."
        )
    elif signed is not None and digest != signed:
        problem = f"The downloaded {name} is not the file the release signed, so it was deleted."
    if problem:
        try:
            os.remove(path)
        except OSError:
            pass
        raise ExtensionError(problem)
    return path


__all__ = ["MAX_PACKAGE_DOWNLOAD", "fetch_package", "offered", "package_name"]
