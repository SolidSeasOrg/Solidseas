"""A local stand-in for GitHub's releases, for the updater's and the Extensions page's tests.

:class:`FakeGitHub` serves, on 127.0.0.1 over plain HTTP, what SolidSeas asks GitHub for:
the latest release as the API describes it (``/api/latest``) and each release's files
(``/download/v<version>/<name>``). :meth:`FakeGitHub.publish` lays out a release, with a
``SHA256SUMS.txt`` over its files signed by a throwaway key the test made, as
``scripts/sign-release.py`` signs the real one. The real release key's private half is never
used, nor needed: :attr:`FakeGitHub.key` is the public key the code under test is given.

:func:`loopback` turns on :mod:`solidseas_app.online`'s test hook, which allows plain HTTP
to 127.0.0.1 alone, for the test that uses it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from solidseas_app import minisign, online, update


@contextlib.contextmanager
def loopback():
    online.allow_loopback_for_tests(True)
    try:
        yield
    finally:
        online.allow_loopback_for_tests(False)


def sums_text(files: dict[str, bytes]) -> bytes:
    return "".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in files.items()).encode()


class FakeGitHub:
    """Releases served from memory (module notes). ``files`` maps a path to its body,
    ``redirects`` a path to the Location it answers 302 with, ``statuses`` a path to an
    error status, and ``no_length`` holds paths answered without a Content-Length.
    ``requests`` records each request's path and headers."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.redirects: dict[str, str] = {}
        self.statuses: dict[str, int] = {}
        self.no_length: set[str] = set()
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.seed = os.urandom(32)  # a throwaway key, made for this test only
        self.key_id = os.urandom(8)
        self.public = minisign.public_key_of(self.seed, self.key_id)
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # quiet
                pass

            def do_GET(self):  # noqa: N802 (http.server's name)
                fake.requests.append((self.path, dict(self.headers.items())))
                if self.path in fake.redirects:
                    self.send_response(302)
                    self.send_header("Location", fake.redirects[self.path])
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = fake.statuses.get(self.path)
                body = fake.files.get(self.path)
                if status is None and body is None:
                    status = 404
                if status is not None:
                    self.send_response(status)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(200)
                if self.path in fake.no_length:
                    self.send_header("Connection", "close")
                else:
                    self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass  # the client stopped reading, as it does past its size limit

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def endpoints(self) -> update.Endpoints:
        return update.Endpoints(
            latest=f"{self.base}/api/latest", downloads=f"{self.base}/download", pages=f"{self.base}/tag"
        )

    @property
    def key(self) -> str:
        return self.public.to_text()

    def path(self, version: str, name: str) -> str:
        return f"/download/v{version}/{name}"

    def sign(
        self, data: bytes, version: str, *, seed: bytes | None = None, key_id: bytes | None = None
    ) -> bytes:
        comment = f"timestamp:1764720000 file:SHA256SUMS.txt version:{version}"
        return minisign.sign(data, seed or self.seed, key_id or self.key_id, comment)

    def publish(
        self,
        version: str,
        files: dict[str, bytes],
        *,
        notes: str = "Fixes and improvements.",
        signed: bool = True,
        latest: bool = True,
        sums: dict[str, bytes] | None = None,
    ) -> bytes:
        """Lay out release ``version`` with ``files`` and, unless told otherwise, a signed
        SHA256SUMS.txt over them (or over ``sums``); with ``latest``, the API names it."""
        listed = sums_text(files if sums is None else sums)
        attached = dict(files)
        attached[update.SUMS] = listed
        if signed:
            attached[update.SUMS_SIGNATURE] = self.sign(listed, version)
        else:
            self.files.pop(self.path(version, update.SUMS_SIGNATURE), None)
        for name, data in attached.items():
            self.files[self.path(version, name)] = data
        if latest:
            self.files["/api/latest"] = json.dumps(
                {
                    "tag_name": f"v{version}",
                    "name": f"SolidSeas {version}",
                    "draft": False,
                    "prerelease": False,
                    "body": notes,
                    "assets": [{"name": n, "size": len(d)} for n, d in attached.items()],
                }
            ).encode()
        return listed

    def asked(self, path: str) -> bool:
        return any(p == path for p, _ in self.requests)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
