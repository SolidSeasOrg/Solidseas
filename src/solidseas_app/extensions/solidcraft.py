"""SolidCraft in the chat (``docs/EXTENSIONS.md`` section 9): the SolidCraft extension's
tools, as SolidSeas' MCP server lists them while the extension is on.

SolidCraft is a free parametric CAD program (MIT or Apache-2.0); its package carries
``solidcraft-cli.exe``, whose ``mcp`` command is an MCP server that models, measures,
takes screenshots and exports without a window. :class:`SolidCraft` starts it as the
extension's helper (:func:`solidseas_app.extensions.start_helper` with
:class:`solidseas.helpers.McpHelper`: the package checked again, a Job Object, a memory
cap, a timeout on every call), lists its tools under :data:`PREFIX`, and passes each call
on. Its files stay in one folder of SolidSeas' own, :func:`workspace`: SolidCraft is
started with that folder alone (``--allow-path``) and refuses the rest, and every path a
call names is checked here first too (:func:`check_paths`), so SolidCraft never reads or
writes beside a SOLIDWORKS file. ``crash_reports``, which can show paths from anywhere on
the PC, is not listed, and no call may run a command of :data:`REFUSED_COMMANDS` through
``execute`` or ``batch`` (:func:`check_commands`): SolidCraft reads its crash reports and
the designs its own window autosaved outside the folders it is given, and names their
paths. The helper is started with its recovery and crash folders inside the folder too
(:func:`helper_environment`), never the PC's own, and with none of the SolidCraft
variables set on the PC (:data:`LEFT_OUT_VARIABLES`). While the machine policy
``DisableImages`` is set, ``screenshot`` is refused and no picture in an answer reaches
the chat.

That folder is under the person's profile, so its path holds their Windows user name, and
no path of this computer goes to the chat's model (``docs/MCP.md``). The chat names the
folder :data:`PLACEHOLDER`, which :func:`expand_paths` puts the folder in place of before a
call goes on; :func:`shown` puts the placeholder back in place of the folder, and
``%USERPROFILE%`` in place of the profile, in the tools SolidCraft lists and in every
answer it gives. A failure is told in SolidSeas' own fixed words (:func:`said`), never the
helper's standard error or its error messages.

:func:`open_copy` is the plumbing of Open in SolidCraft: the shown model written as STEP
to a new file in that folder, then started in SolidCraft's own program
(``solidcraft.exe``, :func:`desktop_program`, checked as a helper is), which opens a STEP
file as a design with an Import base feature to edit. The program runs on its own, as
the slicer of 3D Print does, and outlives SolidSeas; the viewer has no menu item for it
yet.
"""

from __future__ import annotations

import os
import re
import shutil
import threading
from collections.abc import Callable, Mapping
from typing import Any

from . import data_dir, read_state, start_helper

PREFIX = "solidcraft_"
LEFT_OUT = frozenset({"crash_reports"})
PATH_KEYS = ("path", "in", "out", "file", "directory", "folder")
# Commands outside the folders SolidCraft is given: the PC's crash reports (``diagnostics.``)
# and the designs SolidCraft's own window autosaved (``doc.recovery_list``, ``doc.recover``,
# ``doc.recovery_discard``), which name paths anywhere and can reopen a design at its own
# path. Matched as the id's start, in any case.
REFUSED_COMMANDS = ("diagnostics.", "doc.recover")
# The SolidCraft variables set on the PC, which the helper never gets: SolidCraft 0.11.1 reads
# SOLIDCRAFT_<name> and, when that is unset, the former SOLVECRAFT_<name> (a control port and
# its token, the recovery and crash folders, font folders).
LEFT_OUT_VARIABLES = ("SOLIDCRAFT_", "SOLVECRAFT_")
NO_PICTURES = "Set by your administrator: pictures are not sent, so SolidCraft takes no screenshot."
CALL_SECONDS = 600.0
PLACEHOLDER = "%SOLIDCRAFT%"
PROFILE = "%USERPROFILE%"
INSTRUCTIONS = f"""SolidCraft, a free parametric CAD program, is on as an extension: the solidcraft_* tools
model new parts in it without a window (sketches, features, parameters), measure them, take screenshots
and export STEP, 3MF or STL. Start with solidcraft_list_commands, build in solidcraft_batch calls and
check with solidcraft_measure and solidcraft_screenshot. Its files stay in one folder, named
{PLACEHOLDER}: give every path in it as {PLACEHOLDER}/name.step (or a subfolder of it), and answers name
it the same way. It never opens or changes a SOLIDWORKS file."""
_PLACEHOLDER = re.compile(re.escape(PLACEHOLDER) + r"(?=$|[\\/])", re.IGNORECASE)
_SEPARATORS = re.compile(r"[\\/]+")
# A value that names a place on a drive or a share, whatever its key: a drive letter, or a
# leading slash or backslash in any number.
_PATH_LIKE = re.compile(r"[A-Za-z]:|[\\/]")
_KEPT = frozenset({"data", "blob", "mimeType"})  # an image's or a file's bytes, and its type


class Refused(ValueError):
    """A call SolidSeas does not pass on, in words."""


def expand(text: str, folder: str) -> str:
    """``text`` with a leading :data:`PLACEHOLDER` (any case, either separator after it)
    put back as ``folder``; any other text as it is."""
    if not _PLACEHOLDER.match(text):
        return text
    return os.path.join(folder, *(p for p in _SEPARATORS.split(text[len(PLACEHOLDER) :]) if p))


def expand_paths(args: Any, folder: str) -> Any:
    """``args`` with :func:`expand` applied to every string in it, at any depth."""
    if isinstance(args, Mapping):
        return {k: expand_paths(v, folder) for k, v in args.items()}
    if isinstance(args, list):
        return [expand_paths(v, folder) for v in args]
    return expand(args, folder) if isinstance(args, str) else args


def _spellings(path: str) -> list[str]:
    """How ``path`` may be written in SolidCraft's text: as it is and resolved, each with
    forward slashes and with every backslash doubled, as JSON writes it."""
    found = {os.path.normpath(path)}
    if os.path.isabs(path):
        found.add(os.path.realpath(path))
    out = set()
    for p in found:
        if len(p.rstrip("\\/")) > 3:  # never a drive or the root alone
            out |= {p, p.replace("\\", "/"), p.replace("\\", "\\\\")}
    return sorted(out, key=len, reverse=True)


def shown(value: Any, folder: str, home: str | None = None, *, ignore_case: bool | None = None) -> Any:
    """``value`` (text, or a tool or answer of SolidCraft's, at any depth) as the chat may see
    it: ``folder`` written as :data:`PLACEHOLDER` and the person's profile (``home``, by
    default this account's) as ``%USERPROFILE%``, however they are spelled. Image and file
    bytes are left as they are. Windows paths match in any case (``ignore_case``)."""
    home = os.path.expanduser("~") if home is None else home
    flags = re.IGNORECASE if (os.name == "nt" if ignore_case is None else ignore_case) else 0
    swaps = [(folder, PLACEHOLDER), (home, PROFILE)]
    patterns = [
        (re.compile("(?:" + "|".join(re.escape(s) for s in _spellings(p)) + r")(?![\w-])", flags), to)
        for p, to in swaps
        if p and _spellings(p)
    ]

    def walk(v: Any, key: str = "") -> Any:
        if isinstance(v, Mapping):
            return {k: walk(x, str(k)) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x, key) for x in v]
        if isinstance(v, str) and key not in _KEPT:
            for pattern, to in patterns:
                v = pattern.sub(lambda _m, to=to: to, v)
        return v

    return walk(value)


def said(exc: BaseException, *, starting: bool = False) -> str:
    """What the chat is told of a failure: SolidSeas' own refusals as they are, else fixed
    words with at most an error number. Never the helper's standard error, which the
    runner's messages carry, nor SolidCraft's own error text: either can name a path of
    this computer. ``starting``: the failure was in starting SolidCraft."""
    from solidseas.helpers import HelperError, HelperRequestError, HelperTimeoutError

    from . import HelperRefused

    if isinstance(exc, (HelperRefused, Refused)):
        why = str(exc)
        return f"SolidCraft did not start: {why}" if starting else why
    if isinstance(exc, HelperTimeoutError):
        why = "it did not answer in time and was ended"
    elif isinstance(exc, HelperRequestError):
        code = str(exc.code) if re.fullmatch(r"-?\d{1,9}", str(exc.code or "")) else "without a number"
        why = f"it refused the request (error {code})"
    elif isinstance(exc, HelperError):
        why = "it ended before it answered"
    elif isinstance(exc, OSError):
        why = "its program could not be run"
    else:
        why = f"it failed ({type(exc).__name__})"
    return f"SolidCraft did not start: {why}." if starting else f"SolidCraft failed: {why}."


def workspace() -> str:
    """The one folder SolidCraft's files go in, made when first wanted."""
    folder = os.path.join(data_dir(), "SolidCraft")
    os.makedirs(folder, exist_ok=True)
    return folder


def _within(path: str, folder: str) -> bool:
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:  # another drive, or a share
        return False


def _inside(path: str, folder: str) -> bool:
    """Whether ``path`` lies in ``folder``: first by its text alone, so that a path elsewhere
    is refused before anything looks at it (on Windows ``realpath`` opens the path it is
    given, and a share in any spelling, ``/\\server``, ``\\/server`` or ``\\??\\UNC\\server``,
    would be sent this account's credentials), then once more with its links resolved."""
    if not os.path.isabs(path) or "\x00" in path:
        return False
    text, base = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(folder))
    if not _within(text, base):
        return False
    real, base = os.path.realpath(path), os.path.realpath(folder)
    return _within(os.path.normcase(real), os.path.normcase(base))


def check_paths(args: Mapping[str, Any], folder: str) -> None:
    """Refuse a call that names a file outside ``folder`` (a network path, a relative one,
    or one that leads out through ``..`` or a link): every value of a path's key, any
    other value that starts with the folder, as :func:`expand` writes one, and any value
    under any key that starts as a path on a drive or a share does (a font file, a
    recovery folder). The refusal names the key and :data:`PLACEHOLDER`, never the
    folder's path."""
    base = os.path.normcase(folder)

    def walk(value: Any, key: str = "") -> None:
        if isinstance(value, Mapping):
            for k, v in value.items():
                walk(v, str(k))
        elif isinstance(value, list):
            for v in value:
                walk(v, key)
        elif isinstance(value, str) and (
            key.lower() in PATH_KEYS
            or os.path.normcase(value).startswith(base)
            or _PATH_LIKE.match(value.lstrip())
        ):
            if value.startswith(("\\\\", "//")) or not _inside(value, folder):
                raise Refused(
                    f"{key[:64] or 'a path'} is outside SolidCraft's folder; give a path in it, "
                    f"starting with {PLACEHOLDER}"
                )

    walk(args)


def check_commands(args: Mapping[str, Any]) -> None:
    """Refuse a call that would run one of :data:`REFUSED_COMMANDS`, named as a
    ``command`` at any depth (``execute``, and each step of ``batch``)."""

    def walk(value: Any) -> None:
        if isinstance(value, Mapping):
            for k, v in value.items():
                if str(k).lower() == "command" and isinstance(v, str):
                    command = v.strip().lower()
                    if command.startswith(REFUSED_COMMANDS):
                        raise Refused(
                            f"SolidSeas does not run SolidCraft's {command[:64]!r}: its crash reports "
                            "and autosaved designs are outside SolidCraft's folder"
                        )
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)

    walk(args)


def _without_pictures(content: list) -> list:
    """``content`` with each picture (an image, or a resource of an image type) put as
    :data:`NO_PICTURES` instead."""

    def picture(item: Any) -> bool:
        if not isinstance(item, Mapping):
            return False
        resource = item.get("resource")
        kind = str(resource.get("mimeType") or "") if isinstance(resource, Mapping) else ""
        return item.get("type") == "image" or kind.lower().startswith("image/")

    return [{"type": "text", "text": NO_PICTURES} if picture(c) else c for c in content]


class SolidCraft:
    """The SolidCraft tools of one chat server (module notes). ``start`` gives the running
    MCP helper (default: the extension's, through :func:`start_helper`)."""

    def __init__(self, start: Callable[[str], Any] | None = None, folder: str | None = None) -> None:
        self.folder = folder or workspace()
        self._start = start or _start_helper
        self._helper: Any = None
        self._tools: list[dict] | None = None
        self._lock = threading.Lock()

    def _running(self) -> Any:
        with self._lock:
            if self._helper is None or not getattr(self._helper, "alive", True):
                self._helper = self._start(self.folder)
            return self._helper

    def tools(self) -> list[dict]:
        """SolidCraft's tools, each named with :data:`PREFIX` and its description saying it is
        SolidCraft's, its folder and the profile written as placeholders (:func:`shown`);
        listed once, from the running server."""
        if self._tools is None:
            listed = self._running().tools()
            self._tools = [
                {
                    **t,
                    "name": PREFIX + t["name"],
                    "description": "SolidCraft: " + str(t.get("description") or "")[:4000],
                }
                for t in shown([t for t in listed if t["name"] not in LEFT_OUT], self.folder)
            ]
        return self._tools

    def names(self) -> frozenset[str]:
        return frozenset(t["name"] for t in self.tools())

    def call(self, name: str, args: Mapping[str, Any]) -> dict:
        """Pass the call on, its paths given the folder in place of :data:`PLACEHOLDER` and
        checked; SolidCraft's result (text and images) as it gave it, but for the folder and
        the profile, which it names by their placeholders (:func:`shown`)."""
        from solidseas import policy

        if not name.startswith(PREFIX) or name[len(PREFIX) :] in LEFT_OUT:
            raise Refused(f"no SolidCraft tool {name[:64]!r}")
        no_pictures = policy.current().images_disabled
        if no_pictures and name[len(PREFIX) :] == "screenshot":
            raise Refused(NO_PICTURES)
        check_commands(args)
        args = expand_paths(args, self.folder)
        check_paths(args, self.folder)
        result = self._running().call(name[len(PREFIX) :], args, timeout=CALL_SECONDS)
        content = result.get("content")
        if not isinstance(content, list):
            raise Refused("SolidCraft gave no answer to show")
        if no_pictures:
            content = _without_pictures(content)
        return {"content": shown(content, self.folder), "isError": bool(result.get("isError"))}

    def close(self) -> None:
        with self._lock:
            helper, self._helper = self._helper, None
        if helper is not None:
            helper.close(timeout=10)


# --------------------------------------------------------------------------- Open in SolidCraft
DESKTOP = "solidcraft.exe"  # SolidCraft's own program, beside solidcraft-cli.exe in the package
_UNSAFE = re.compile(r'[\x00-\x1f<>:"/\\|?*]+')


def desktop_program(state=None, *, pol=None, root: str | None = None, manifests=None) -> str:
    """SolidCraft's own program in the extension's package, checked as a helper is
    before it starts (:func:`solidseas_app.extensions.start_helper`): only while the
    extension is on, its package added, its ``extension.json`` one the release recorded
    (``manifests``) and every file of it the one that manifest names.
    Raises :class:`~solidseas_app.extensions.HelperRefused` in words otherwise, and for a
    package that carries no desktop program."""
    from . import (
        HelperRefused,
        _added,
        _installed_manifest,
        _other_manifest_message,
        _recorded_manifests,
        _sha256,
        is_on,
    )

    state = state if state is not None else read_state()
    if not is_on("solidcraft", state, pol=pol, root=root):
        raise HelperRefused("SolidCraft is off; switch it on in Tools > Extensions")
    found = _added("solidcraft", root)
    if found is None or found[1].helper is None:
        raise HelperRefused("SolidCraft's package is not added")
    folder, found_manifest = found
    added = _installed_manifest(folder, _recorded_manifests("solidcraft", manifests))
    if added is None or added.id != found_manifest.id or added.helper is None:
        raise HelperRefused(_other_manifest_message("SolidCraft"))
    files = added.helper["files"]
    if DESKTOP not in files:
        raise HelperRefused(
            "SolidCraft's package has no solidcraft.exe; add the SolidCraft package of this SolidSeas release"
        )
    for name, want in files.items():
        path = os.path.join(folder, *name.split("/"))
        if os.path.islink(path) or not os.path.isfile(path) or _sha256(path) != want:
            raise HelperRefused(
                f"{name} in SolidCraft's package is not the file it was added with; remove the "
                "extension and add its package again"
            )
    return os.path.join(folder, DESKTOP)


def copy_path(stem: str, folder: str | None = None) -> str:
    """A name for a new STEP file of ``stem`` in SolidCraft's folder (:func:`workspace`):
    ``stem.step``, else ``stem (2).step`` and so on, never a file that is there."""
    folder = folder or workspace()
    clean = _UNSAFE.sub("_", stem).strip(" .")[:120] or "model"
    for n in range(1, 10000):
        name = f"{clean}.step" if n == 1 else f"{clean} ({n}).step"
        path = os.path.join(folder, name)
        if not os.path.lexists(path):
            return path
    raise Refused(f"SolidCraft's folder already holds too many copies of {clean}")


def open_copy(
    path: str,
    opened: str,
    *,
    within: str | None = None,
    nested: tuple[str, ...] = (),
    configuration: str | None = None,
    allow_partial: bool = False,
    program: str | None = None,
    export: Callable[[dict], dict] | None = None,
    launch: Callable[[str, str], None] | None = None,
    folder: str | None = None,
) -> dict:
    """Open in SolidCraft (``docs/EXTENSIONS.md`` section 9): the part or assembly at
    ``path`` (in the opened folder ``opened``, ``nested`` and ``configuration`` as the
    viewer shows it) written as STEP to a new file in SolidCraft's folder, then that file
    started in SolidCraft's own program (``program``: :func:`desktop_program`), where it
    becomes a design whose Import base feature can be edited. A STEP file is copied
    instead. Nothing is written beside the document. ``export`` runs the export's
    request (:func:`solidseas_app.viewer.printing.export_in_process`) and ``launch``
    starts the program (:func:`solidseas_app.viewer.printing.launch`); tests stand in
    for both. Returns the export's result, with ``data["opened"]`` once the program was
    started."""
    from solidseas_app.viewer import printing, reading

    program = program or desktop_program()
    target = copy_path(reading.export_stem(path, tuple(nested)), folder)
    if not nested and os.path.splitext(path)[1].lower() in (".step", ".stp"):
        with open(path, "rb") as src, open(target, "xb") as out:
            shutil.copyfileobj(src, out, 1 << 20)
        result: dict = {"ok": True, "data": {"file": target, "bytes": os.path.getsize(target)}}
    else:
        request = {
            "job": "step",
            "path": path,
            "folder": opened,
            "within": within,
            "nested": tuple(nested),
            "configuration": configuration,
            "target": target,
            "overwrite": False,
            "allow_partial": allow_partial,
        }
        result = (export or printing.export_in_process)(request)
    if result.get("ok"):
        (launch or printing.launch)(program, result["data"]["file"])
        result["data"]["opened"] = True
    return result


def helper_environment(folder: str) -> dict[str, str]:
    """The variables SolidCraft's helper is started with: its recovery folder (autosaves,
    which ``solidcraft-cli mcp`` always adds to the folders it may use) and its crash
    folder (which its ``diagnostics.*`` commands read), as ``recovery`` and ``crashes`` in
    ``folder``. Without them both are the PC's own, in ``%LOCALAPPDATA%\\SolidCraft``,
    where the person's SolidCraft window keeps its autosaves and crash reports."""
    return {
        "SOLIDCRAFT_RECOVERY_DIR": os.path.join(folder, "recovery"),
        "SOLIDCRAFT_CRASH_DIR": os.path.join(folder, "crashes"),
    }


def _start_helper(folder: str) -> Any:
    from solidseas.helpers import McpHelper

    return start_helper(
        "solidcraft",
        read_state(),
        helper_class=McpHelper,
        args=["mcp", "--allow-path", folder],
        env=helper_environment(folder),
        drop=LEFT_OUT_VARIABLES,
    )


__all__ = [
    "INSTRUCTIONS",
    "LEFT_OUT",
    "LEFT_OUT_VARIABLES",
    "NO_PICTURES",
    "PLACEHOLDER",
    "PREFIX",
    "REFUSED_COMMANDS",
    "Refused",
    "SolidCraft",
    "check_commands",
    "check_paths",
    "expand",
    "expand_paths",
    "helper_environment",
    "said",
    "shown",
    "workspace",
]
