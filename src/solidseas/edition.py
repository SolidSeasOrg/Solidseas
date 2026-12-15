"""Which edition of SolidSeas this program is: SolidSeas Viewer, or SolidSeas Viewer Lite.

SolidSeas Viewer Lite is the edition for PCs an IT department manages (``docs/LITE.md``). It
is built from the same source with parts left out at build time
(``packaging/SolidSeasViewer.spec``, ``SOLIDSEAS_EDITION=lite``): the modeling assistant and
the AI connector, the Connector's local API and MCP server, the chat server and the
Gridfinity tunnel, the extension packages and their downloads, the update check and the
updater, and the command line inside the executable. The code of those parts is not in the
program, so nothing can turn them on.

What is left is held to the same line in three more ways:

* **The build says which edition it is**, in a file ``EDITION`` beside this module that the
  Lite build carries with the one word ``lite``. A source checkout has no such file and is
  the full edition, unless ``SOLIDSEAS_EDITION=lite`` is set for it (to run the Lite viewer
  from source and in tests). A frozen build ignores the variable: whatever any program of
  the person's sets, a Lite executable stays Lite and the full one stays full.
* **The machine policy reads as closed** (:func:`solidseas.policy.current`): every
  restriction on, whatever the registry holds, so the code paths the full edition already
  guards with the policy refuse in Lite too.
* **No internet socket** (:func:`forbid_network`): an audit hook, installed first thing in
  every process of the Lite executable, refuses to create an IPv4 or IPv6 socket and to
  resolve a name. The viewer's own processes talk over pipes, which it leaves alone.

The menus, the Settings window and the About box ask :data:`LITE` what to show.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

FULL = "full"
LITE_NAME = "lite"
ENV = "SOLIDSEAS_EDITION"
MARKER = "EDITION"

PRODUCT_FULL = "SolidSeas Viewer"
PRODUCT_LITE = "SolidSeas Viewer Lite"


def _read() -> str:
    """The edition, from the build's marker file, else (from source only) the variable."""
    try:
        text = Path(__file__).with_name(MARKER).read_text(encoding="ascii").strip().lower()
    except (OSError, UnicodeDecodeError):
        text = ""
    if text:
        return LITE_NAME if text == LITE_NAME else FULL
    if getattr(sys, "frozen", False):
        return FULL
    return LITE_NAME if os.environ.get(ENV, "").strip().lower() == LITE_NAME else FULL


EDITION = _read()
LITE = EDITION == LITE_NAME


def product_name() -> str:
    """The program's name as the window, the About box and the installer say it."""
    return PRODUCT_LITE if LITE else PRODUCT_FULL


def set_for_tests(lite: bool) -> None:
    """Make this process one edition or the other, for a test (``tests/test_lite.py``)."""
    global EDITION, LITE
    EDITION = LITE_NAME if lite else FULL
    LITE = lite


class NetworkRefused(PermissionError):
    """SolidSeas Viewer Lite opens no network connection."""


_REFUSED_EVENTS = frozenset(
    {
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "socket.gethostbyaddr",
        "socket.getnameinfo",
    }
)
_INTERNET = None  # (AF_INET, AF_INET6), set when the hook is installed


def _audit(event: str, args: tuple) -> None:
    if event == "socket.__new__":
        # args: (the socket, family, type, protocol)
        if len(args) > 1 and args[1] in _INTERNET:
            raise NetworkRefused(f"{PRODUCT_LITE} opens no network connection")
    elif event in _REFUSED_EVENTS:
        raise NetworkRefused(f"{PRODUCT_LITE} opens no network connection")


_installed = False


def forbid_network() -> None:
    """Refuse every IPv4 and IPv6 socket and every name lookup in this process from now on.

    An audit hook cannot be taken away once added, which is the point: nothing that runs
    later in the process can turn it off. Called once per process; a second call does
    nothing."""
    global _installed, _INTERNET
    if _installed:
        return
    import socket

    _INTERNET = tuple(f for f in (getattr(socket, "AF_INET", None), getattr(socket, "AF_INET6", None)) if f)
    sys.addaudithook(_audit)
    _installed = True


__all__ = [
    "EDITION",
    "LITE",
    "NetworkRefused",
    "PRODUCT_FULL",
    "PRODUCT_LITE",
    "forbid_network",
    "product_name",
    "set_for_tests",
]
