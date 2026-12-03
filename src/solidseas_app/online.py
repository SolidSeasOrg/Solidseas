"""The one way SolidSeas Desktop reaches the internet for its own software: the update check,
the updater (:mod:`.update`) and the extension packages the Extensions page downloads
(:mod:`.extensions.download`). Nothing else in the app uses it, and it imports no Qt.

What it guarantees:

* **The machine policy first.** Under ``DisableUpdates`` (:mod:`solidseas.policy`, read
  fail-closed) every request is refused before anything is reached.
* **HTTPS to GitHub only.** A request and every redirect it follows must be ``https`` to one
  of :data:`ALLOWED_HOSTS`: GitHub's site and API, where the releases are listed, and the two
  hosts GitHub serves a release's files from. A redirect anywhere else is refused before it
  is followed, and at most :data:`MAX_REDIRECTS` are followed. Plain HTTP is never allowed;
  the tests turn on plain HTTP to 127.0.0.1 alone with :func:`allow_loopback_for_tests`,
  which the app never calls.
* **Bounded.** Every request has a timeout (:data:`TIMEOUT` seconds to connect and for each
  read), and every reply a size limit the caller gives: a ``Content-Length`` above it is
  refused before reading, and a reply that grows past it is cut off and refused.
* **Nothing personal.** A request carries ``User-Agent: SolidSeas/<version>`` and an
  ``Accept`` header, nothing else: no cookie, no account, no machine or file name.
* **Written through a temporary name.** :func:`download` writes a new file in the folder it
  is given under a temporary name, hashing it as it goes, and renames it into place only
  once it is whole; a failure or Cancel removes it.
* **Cancel.** Each read checks the caller's ``cancelled`` and stops with :class:`Cancelled`.

TLS comes from ``truststore`` when it is installed (the Windows certificate store decides, so
a company's inspecting proxy is trusted where Windows trusts it), otherwise from the standard
library's defaults; TLS 1.2 at least. A proxy set for Windows or in the environment is used.
"""

from __future__ import annotations

import hashlib
import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from solidseas import __version__, policy

ALLOWED_HOSTS = frozenset(
    {"github.com", "api.github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
)
TIMEOUT = 30.0
MAX_REDIRECTS = 5
CHUNK = 64 * 1024
USER_AGENT = f"SolidSeas/{__version__}"
POLICY_OFF = (
    "Set by your administrator: SolidSeas does not check for updates or download updates or "
    "extension packages on this PC."
)

_loopback_for_tests = False


def allow_loopback_for_tests(on: bool) -> None:
    """Let requests go over plain HTTP to 127.0.0.1, for the tests' local stand-in for GitHub.
    The app never calls this."""
    global _loopback_for_tests
    _loopback_for_tests = bool(on)


class OnlineError(Exception):
    """A request refused or failed, with what to tell the person."""


class NotFound(OnlineError):
    """The server answered 404: the file is not there."""


class Cancelled(OnlineError):
    """The person pressed Cancel."""


class TooLarge(OnlineError):
    """The reply is larger than the caller allows."""


class PolicyOff(OnlineError):
    """``DisableUpdates`` is set: nothing is reached."""


def check_url(url: str) -> str:
    """``url`` when SolidSeas may reach it (module notes); :class:`OnlineError` otherwise."""
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        raise OnlineError("SolidSeas was sent to an address that is not one.") from None
    if parts.username or parts.password:
        raise OnlineError("SolidSeas was sent to an address with a user name in it, and refused it.")
    if parts.scheme == "https" and host in ALLOWED_HOSTS and port in (None, 443):
        return url
    if _loopback_for_tests and parts.scheme == "http" and host == "127.0.0.1":
        return url
    shown = host or url[:60]
    raise OnlineError(
        f"SolidSeas was sent to {shown}, which is not where its releases are, and did not go there."
    )


def _ssl_context() -> ssl.SSLContext:
    try:
        import truststore  # the build and ai extras: the Windows certificate store decides

        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to an address :func:`check_url` takes, at most
    :data:`MAX_REDIRECTS` of them."""

    max_redirections = MAX_REDIRECTS
    max_repeats = 2

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102 (urllib's)
        check_url(newurl)  # raises before the new address is reached
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener() -> urllib.request.OpenerDirector:
    handlers: list[Any] = [_Redirects(), urllib.request.HTTPSHandler(context=_ssl_context())]
    if _loopback_for_tests:
        handlers.append(urllib.request.ProxyHandler({}))  # the stand-in is on this machine
    return urllib.request.build_opener(*handlers)


def _reason(exc: BaseException) -> str:
    reason = getattr(exc, "reason", None)
    if isinstance(reason, BaseException):
        exc = reason
    if isinstance(exc, TimeoutError) or "timed out" in str(exc):
        return "the connection timed out"
    if isinstance(exc, ssl.SSLError):
        return "the secure connection could not be made"
    return f"{type(exc).__name__}"


def _open(url: str, accept: str, timeout: float):
    if policy.current().updates_disabled:
        raise PolicyOff(POLICY_OFF)
    check_url(url)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    host = urllib.parse.urlsplit(url).hostname
    try:
        response = _opener().open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code == 404:
            raise NotFound(f"{host} has no such file (404).") from None
        raise OnlineError(f"{host} answered with error {exc.code}.") from None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise OnlineError(f"SolidSeas could not reach {host}: {_reason(exc)}.") from None
    try:
        check_url(response.geturl())  # where it ended, after any redirect
    except OnlineError:
        response.close()
        raise
    return response


def _length(response) -> int | None:
    value = response.headers.get("Content-Length")
    try:
        return int(value) if value is not None and int(value) >= 0 else None
    except ValueError:
        return None


def _chunks(
    response,
    limit: int,
    what: str,
    cancelled: Callable[[], bool] | None,
    progress: Callable[[int, int | None], None] | None,
):
    """The reply's bytes in chunks, at most ``limit`` in all (module notes)."""
    total = _length(response)
    if total is not None and total > limit:
        raise TooLarge(f"{what} is larger than SolidSeas downloads ({total:,} bytes).")
    done = 0
    while True:
        if cancelled is not None and cancelled():
            raise Cancelled("Cancelled.")
        try:
            chunk = response.read(CHUNK)
        except (OSError, ValueError) as exc:
            raise OnlineError(f"The download of {what} stopped: {_reason(exc)}.") from None
        if not chunk:
            break
        done += len(chunk)
        if done > limit:
            raise TooLarge(f"{what} is larger than SolidSeas downloads.")
        if progress is not None:
            progress(done, total)
        yield chunk
    if total is not None and done != total:
        raise OnlineError(f"The download of {what} ended early.")


def get_bytes(
    url: str,
    *,
    limit: int,
    what: str = "the file",
    accept: str = "application/octet-stream",
    timeout: float = TIMEOUT,
    cancelled: Callable[[], bool] | None = None,
) -> bytes:
    """The body at ``url``, at most ``limit`` bytes (module notes)."""
    response = _open(url, accept, timeout)
    with response:
        return b"".join(_chunks(response, limit, what, cancelled, None))


def get_json(
    url: str, *, limit: int, what: str = "the answer", timeout: float = TIMEOUT, cancelled=None
) -> Any:
    data = get_bytes(
        url,
        limit=limit,
        what=what,
        accept="application/vnd.github+json",
        timeout=timeout,
        cancelled=cancelled,
    )
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise OnlineError(f"{what} is not the JSON GitHub sends.") from None


def download(
    url: str,
    folder: str,
    name: str,
    *,
    limit: int,
    timeout: float = TIMEOUT,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int | None], None] | None = None,
) -> tuple[str, str]:
    """Download ``url`` into ``folder`` as ``name`` (a plain file name) through a temporary
    name, and return its path and SHA-256. Nothing is left behind when it fails."""
    if not name or name != os.path.basename(name) or name in (".", ".."):
        raise OnlineError(f"{name[:60]!r} is not a file name")
    target = os.path.join(folder, name)
    part = os.path.join(folder, f".{name}.{os.urandom(4).hex()}.part")
    response = _open(url, "application/octet-stream", timeout)
    digest = hashlib.sha256()
    try:
        with response, open(part, "xb") as out:
            for chunk in _chunks(response, limit, name, cancelled, progress):
                digest.update(chunk)
                out.write(chunk)
        os.replace(part, target)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    return target, digest.hexdigest()


__all__ = [
    "ALLOWED_HOSTS",
    "MAX_REDIRECTS",
    "POLICY_OFF",
    "TIMEOUT",
    "USER_AGENT",
    "Cancelled",
    "NotFound",
    "OnlineError",
    "PolicyOff",
    "TooLarge",
    "allow_loopback_for_tests",
    "check_url",
    "download",
    "get_bytes",
    "get_json",
]
