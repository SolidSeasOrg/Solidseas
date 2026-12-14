"""The ``solidworks`` conversion backend: SolidSeas' own SOLIDWORKS, through the CAD Bridge
(``docs/ARCHITECTURE.md`` section 5, ``src/solidseas/swapi/README.md``, provisional).

No open program writes SOLIDWORKS files, so a STEP, Parasolid or IGES file becomes a
SOLIDWORKS part (``.sldprt``) here the way a person makes one: SOLIDWORKS imports it and
saves the part. It is SolidSeas' own hidden SOLIDWORKS, started by the bridge program
(``SolidSeas.SwBridge.exe``) in a Job Object for this one file and ended afterwards, as
batch conversion runs it (:class:`solidseas.swapi.batch._Session`, which also puts back the
registry values that SOLIDWORKS changed). Every other format SolidSeas writes STEP of (a
SOLIDWORKS assembly excepted, which is no part) reaches SLDPRT through that STEP: the
engine's two-hop routes (:data:`solidseas.convert.VIA`).

For each file:

1. The file is copied into a new private folder of its own in the temporary folder
   (never the person's file, never a network path), named after the product.
2. SolidSeas measures the file itself (volume and area of its solids, from its own
   tessellation), bounded by :data:`MEASURE_SECONDS`, so the report can compare.
3. The bridge imports the copy (``import_file``). ``insert`` is the method, into a new part
   made from a part template, because ``LoadFile4`` never returned for a single-body STEP
   in SolidSeas' instance alone (``docs/SOLIDWORKS_API_TRAPS.md``, Importing). The template
   is the one :data:`ENV_TEMPLATE` names, else the newest installed SOLIDWORKS's own
   (:func:`find_template`); with none, or while 3D Interconnect is off (which ``insert``
   needs), the method is ``load``, the account's default template. What the bridge
   refuses before importing (an assembly, several bodies the account's options would make
   an assembly of, a dialog its options would show) is refused here in words.
4. The bridge saves the part as a new file with ``native_check`` (which rebuilds it,
   reports What's Wrong and measures it, then saves a copy and never over a file), the
   document is closed unsaved, SOLIDWORKS is ended, and the part's bytes are read back.
5. The folder is removed, whatever happened. A process killed meanwhile leaves it; the
   next stage this process makes sweeps such folders after a day, as the OCCT backend's
   are (:func:`solidseas.convert.occt.sweep_stale_stages`).

The part holds the imported body, not editable features: SOLIDWORKS' own import. With 3D
Interconnect on and its links kept, the imported feature may keep a link to the file it
came from, the temporary copy, which no longer exists once the conversion is done; the
result's warnings say so. What SOLIDWORKS does with that link when the part is opened
later has not been measured.

Available only on Windows, with SOLIDWORKS installed and the CAD Bridge there: in the
desktop app, the CAD Bridge extension added and switched on
(:func:`solidseas_app.extensions.solidworks_bridge`), and always under the machine
policy's ``DisableExtensions`` and ``AllowedExtensions``. :meth:`SolidWorksBackend.unavailable`
says what is missing in words. A caller with a bridge of its own (a test's stand-in) gives
``factory``.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import policy
from ..errors import (
    FormatNotSupportedError,
    ReaderWarning,
    UnsupportedOperationError,
    WorkerCrashedError,
    WorkerTimeoutError,
)
from . import Backend, Converted

EXTENSION = "cad-bridge"  # the extension's id (solidseas_app.extensions.CATALOG)
TARGET = "solidworks"  # the registry id of what it writes: a SOLIDWORKS part
READS = frozenset({"step", "parasolid", "iges"})  # what the bridge's import_file takes
ENV_SOLIDWORKS = "SOLIDSEAS_SOLIDWORKS_EXE"  # SLDWORKS.exe, when not where it installs
ENV_TEMPLATE = "SOLIDSEAS_SOLIDWORKS_TEMPLATE"  # the part template (.prtdot) imports go into
AVAILABILITY_SECONDS = 2.0
MEASURE_SECONDS = 30.0
MAX_OUTPUT_BYTES = 1 << 30
MAX_LOG_LINES = 50
AGREE = 0.01  # the relative difference in volume or area past which the measures disagree
STAGE_PREFIX = "solidseas-swconv-"
# The template SOLIDWORKS installs for parts, and the one the bridge's tests were measured with.
INSTALLED_TEMPLATES = ("Part.prtdot", os.path.join("MBD", "part 0051mm to 0250mm.prtdot"))
_YEAR = re.compile(r"SOLIDWORKS (\d{4})", re.I)

NOT_ALLOWED = "Set by your administrator: the CAD Bridge is off."
NOT_WINDOWS = (
    "SOLIDWORKS makes the part, so this needs a Windows PC with SOLIDWORKS installed and the CAD Bridge "
    "extension added."
)
NO_BRIDGE = "{exe} was not found: build it with scripts/build-bridge.ps1."
NO_SOLIDWORKS = "SOLIDWORKS is not installed here: {exe} was not found."
NO_TEMPLATE = "{env} names no part template (.prtdot): {value}"
# What the bridge's refusals (details.reason) mean for the person converting a file.
REFUSALS = {
    "step_assembly": "The STEP file holds an assembly, which SOLIDWORKS would import as an assembly: "
    "SolidSeas converts one part to one SOLIDWORKS part.",
    "no_bodies": "The file holds no solid or surface body for SOLIDWORKS to import.",
    "several_bodies_insert": "The file may hold more than one body, and SOLIDWORKS' import options "
    "(System Options, Import) make the bodies of a file parts of an assembly: SolidSeas converts one "
    "part to one SOLIDWORKS part.",
    "several_bodies_as_assembly": "The file may hold more than one body, and SOLIDWORKS' import options "
    "(System Options, Import) make the bodies of a file parts of an assembly: SolidSeas converts one "
    "part to one SOLIDWORKS part.",
    "default_templates_off": "SOLIDWORKS would ask which template the part is made from. Set "
    f"{ENV_TEMPLATE} to a part template (.prtdot), or turn on Always use these default document "
    "templates in SOLIDWORKS' System Options (Default Templates).",
    "default_template_missing": "The default part template SOLIDWORKS' options name is not there. Set "
    f"{ENV_TEMPLATE} to a part template (.prtdot), or choose another in SOLIDWORKS' System Options "
    "(Default Templates).",
    "iges_levels_dialog": "SOLIDWORKS' import options show the IGES levels dialog, which would stop the "
    "import: turn off Show IGES levels in its System Options (Import).",
    "title_open": "A document of the same name is open in SolidSeas' SOLIDWORKS.",
}
SOURCE_LINK = (
    "SOLIDWORKS imported the body through 3D Interconnect, which may keep a link to the file it came "
    "from, a temporary copy SolidSeas has removed. If SOLIDWORKS shows the imported feature as linked, "
    "right-click it and choose Break Link before you change the part."
)

Factory = Callable[[], Any]


# --------------------------------------------------------------------------- where it is
def find_template() -> tuple[str | None, str | None]:
    """The part template imports go into, and where it came from: ``(path, "environment")``
    for :data:`ENV_TEMPLATE`, ``(path, "installed")`` for the newest installed SOLIDWORKS's
    own (:data:`INSTALLED_TEMPLATES` under ``%ProgramData%\\SolidWorks\\SOLIDWORKS <year>\\
    templates``), ``(None, None)`` for none. Raises ``FormatNotSupportedError`` when the
    variable names no ``.prtdot`` file."""
    named = os.environ.get(ENV_TEMPLATE, "").strip()
    if named:
        if not (named.lower().endswith(".prtdot") and os.path.isfile(named)):
            raise FormatNotSupportedError(
                NO_TEMPLATE.format(env=ENV_TEMPLATE, value=named), detail={"rule": "needs_extension"}
            )
        return named, "environment"
    data = os.environ.get("ProgramData") or os.environ.get("PROGRAMDATA")
    if not data:
        return None, None
    base = os.path.join(data, "SolidWorks")
    try:
        years = sorted(
            (int(m.group(1)), name) for name in os.listdir(base) if (m := _YEAR.fullmatch(name)) is not None
        )
    except OSError:
        return None, None
    for _year, name in reversed(years):
        for rel in INSTALLED_TEMPLATES:
            path = os.path.join(base, name, "templates", rel)
            if os.path.isfile(path):
                return path, "installed"
    return None, None


def _bridge() -> tuple[str | None, str | None]:
    """``(path, None)`` of the bridge program conversions may run, or ``(None, why not)``: the
    app's rule when the app is installed (:func:`solidseas_app.extensions.solidworks_bridge`:
    the package's bridge, switched on, its files as added), else the one a source checkout
    finds (:func:`solidseas.swapi.bridge.find_bridge`)."""
    try:
        from solidseas_app import extensions
    except ImportError:
        extensions = None
    if extensions is not None:
        return extensions.solidworks_bridge(pol=policy.current())
    from ..swapi.bridge import EXE_NAME, find_bridge

    found = find_bridge()
    if found is None or not found.is_file():
        return None, NO_BRIDGE.format(exe=EXE_NAME)
    return str(found), None


# --------------------------------------------------------------------------- the stage
_swept = False
_sweep_lock = threading.Lock()


def _new_stage() -> str:
    """A new private folder in the temporary folder, with ``in`` and ``out`` in it. The first
    one this process makes sweeps those a killed process left."""
    global _swept
    from .occt import sweep_stale_stages

    with _sweep_lock:
        sweep, _swept = not _swept, True
    if sweep:
        try:
            sweep_stale_stages(prefix=STAGE_PREFIX)
        except Exception:  # pragma: no cover - a sweep never stops a conversion
            pass
    stage = tempfile.mkdtemp(prefix=STAGE_PREFIX)
    os.mkdir(os.path.join(stage, "in"))
    os.mkdir(os.path.join(stage, "out"))
    return stage


def _stem(name: str | None) -> str:
    """The file name the copy gets, which SOLIDWORKS names the imported feature after: the
    product name in plain letters, digits, dashes and underscores, else ``model``."""
    clean = re.sub(r"[^A-Za-z0-9_-]+", "_", (name or "").strip()).strip("_")[:60]
    return clean or "model"


def _suffix(format_id: str, data: bytes) -> str:
    if format_id == "parasolid":
        from ..formats.registry import _sniff_parasolid

        return ".x_b" if _sniff_parasolid(bytes(data[:4096]), len(data), "") == "binary" else ".x_t"
    return {"step": ".step", "iges": ".igs"}[format_id]


def _read_part(path: str) -> bytes:
    with open(path, "rb") as fh:
        data = fh.read(MAX_OUTPUT_BYTES + 1)
    if len(data) > MAX_OUTPUT_BYTES:
        raise UnsupportedOperationError(
            f"the part SOLIDWORKS saved is larger than {MAX_OUTPUT_BYTES >> 20} MiB",
            detail={"rule": "save_failed"},
        )
    return data


# --------------------------------------------------------------------------- measuring
def source_measures(data: bytes, format_id: str, name: str = "model") -> dict[str, float] | None:
    """SolidSeas' own volume (mm^3) and area (mm^2) of the solids in the file ``data``, from
    its tessellation, or None when it cannot read them within :data:`MEASURE_SECONDS` (an
    IGES file without the OCCT backend, say). Never raises."""
    try:
        from ..export import mesh_measures
        from ..formats import open_any

        with open_any(bytes(data), name=name + _suffix(format_id, data), format=format_id) as doc:
            scene = doc.scene(prefer="bodies", body_types=("solid",), max_seconds=MEASURE_SECONDS)
            if not scene.items or scene.truncated or scene.skipped:
                return None
            volume = area = 0.0
            measured: dict[int, dict] = {}
            for item in scene.items:
                if not 0 <= item.object < len(scene.objects):
                    continue
                m = measured.get(item.object)
                if m is None:
                    obj = scene.objects[item.object]
                    m = measured[item.object] = mesh_measures(obj.positions, obj.triangles)
                volume += abs(m["volume_m3"])
                area += m["area_m2"]
    except Exception:
        return None
    return {"volume_mm3": volume * 1e9, "area_mm2": area * 1e6}


def _difference(a: Any, b: Any) -> float | None:
    if not isinstance(a, (int, float)) or not isinstance(b, (int, float)) or max(abs(a), abs(b)) <= 0:
        return None
    return abs(a - b) / max(abs(a), abs(b))


# --------------------------------------------------------------------------- the backend
class SolidWorksBackend(Backend):
    """See the module notes. ``factory`` starts the bridge (a test's stand-in, a caller's own;
    default: the bridge :func:`_bridge` finds), ``solidworks_exe`` is the ``SLDWORKS.exe``
    it starts (default: :data:`ENV_SOLIDWORKS`, else where SOLIDWORKS installs),
    ``template`` the part template imports go into (default: :func:`find_template`), and
    ``timeouts`` each step's (:class:`solidseas.swapi.batch.Timeouts`)."""

    name = "solidworks"
    title = "SOLIDWORKS, through the CAD Bridge"
    reads = READS
    writes = frozenset({TARGET})

    def __init__(
        self,
        *,
        factory: Factory | None = None,
        solidworks_exe: str | os.PathLike | None = None,
        template: str | os.PathLike | None = None,
        timeouts: Any = None,
    ) -> None:
        self.factory = factory
        self.solidworks_exe = solidworks_exe
        self.template = template
        self.timeouts = timeouts
        self._checked: tuple[float, str | None] | None = None

    # ----------------------------------------------------------------------- where it is
    def exe(self) -> Path:
        """The ``SLDWORKS.exe`` SolidSeas starts."""
        from ..swapi.bridge import DEFAULT_SOLIDWORKS_EXE

        named = self.solidworks_exe or os.environ.get(ENV_SOLIDWORKS, "").strip()
        return Path(named) if named else DEFAULT_SOLIDWORKS_EXE

    def unavailable(self) -> str | None:
        now = time.monotonic()
        hit = self._checked
        if hit is not None and now - hit[0] < AVAILABILITY_SECONDS:
            return hit[1]
        reason = self._why_not()
        self._checked = (now, reason)
        return reason

    def forget(self) -> None:
        """Forget the last answer to :meth:`unavailable` (for tests, and after a switch changes)."""
        self._checked = None

    def _why_not(self) -> str | None:
        if not policy.extension_allowed(policy.current(), EXTENSION):
            return NOT_ALLOWED  # before anything else: an administrator's policy holds everywhere
        if self.factory is not None:
            return None
        if sys.platform != "win32":
            return NOT_WINDOWS
        path, why = _bridge()
        if path is None:
            return why
        exe = self.exe()
        if not exe.is_file():
            return NO_SOLIDWORKS.format(exe=exe)
        return None

    def _start(self) -> Factory:
        if self.factory is not None:
            return self.factory
        path, why = _bridge()
        if path is None:
            raise FormatNotSupportedError(
                why or "the CAD Bridge was not found", detail={"rule": "needs_extension"}
            )
        exe = self.exe()

        def start():
            from ..swapi.bridge import Bridge

            return Bridge(path, solidworks_exe=exe)

        return start

    def _template(self) -> tuple[str | None, str | None]:
        if self.template is not None:
            return os.fspath(self.template), "given"
        return find_template()

    # ----------------------------------------------------------------------- converting
    def convert_bytes(
        self, data: bytes, format_id: str, target: str, *, name: str | None = None
    ) -> Converted:
        if (format_id, target) not in self.pairs():
            raise FormatNotSupportedError(
                f"SOLIDWORKS does not convert {format_id} to {target} here",
                detail={"rule": "no_reader", "value": format_id},
            )
        reason = self.unavailable()
        if reason is not None:
            raise FormatNotSupportedError(reason, detail={"rule": "needs_extension", "value": format_id})
        template, template_from = self._template()
        stem = _stem(name)
        t0 = time.monotonic()
        stage = _new_stage()
        try:
            source = os.path.join(stage, "in", stem + _suffix(format_id, data))
            with open(source, "xb") as fh:
                fh.write(data)
            part = os.path.join(stage, "out", stem + ".SLDPRT")
            measured = source_measures(data, format_id, stem)
            done = self._in_solidworks(source, part, template)
            made = _read_part(part)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
        report, warnings = _report(done, measured, template_from if done["method"] == "insert" else None)
        report["seconds"] = round(time.monotonic() - t0, 3)
        return Converted(TARGET, made, report, tuple(warnings))

    def _in_solidworks(self, source: str, part: str, template: str | None) -> dict[str, Any]:
        """Import ``source`` into SolidSeas' own SOLIDWORKS and save it as ``part``: what the
        bridge said, as :func:`_report` reads it. Raises in words for the person."""
        from ..swapi import batch
        from ..swapi.bridge import BridgeError

        t = self.timeouts or batch.Timeouts()
        log: list[str] = []
        doing = "starting"
        try:
            session = batch._Session(self._start(), self.exe(), t, log.append)
        except BridgeError as e:
            raise _start_error(e) from None
        done: dict[str, Any] = {"log": log, "revision": session.info.get("revision")}
        try:
            doing = "importing the file"
            imported, method = _import(session.bridge, source, template, t)
            done.update(imported=imported, method=method)
            try:
                if imported.get("result_kind") == "empty":
                    raise UnsupportedOperationError(
                        "SOLIDWORKS imported nothing from the file", detail={"rule": "import_failed"}
                    )
                doing = "saving the part"
                done["checked"] = session.bridge.request(
                    "native_check", {"doc": imported["doc"], "save_path": part}, timeout=t.export
                )
            finally:
                if session.bridge.alive:
                    try:
                        session.bridge.request("close_document", {"doc": imported["doc"]}, timeout=t.close)
                    except BridgeError as e:
                        log.append(f"close_document failed: {e}")
        except BridgeError as e:
            raise _bridge_error(e, doing) from None
        finally:
            try:
                session.end(t)
            except Exception as e:  # SOLIDWORKS is ended with the bridge's job all the same
                log.append(f"ending SOLIDWORKS: {e}")
        saved = (done.get("checked") or {}).get("saved") or {}
        if not saved.get("ok") or not saved.get("bytes") or not os.path.isfile(part):
            names = ", ".join(str(n) for n in saved.get("error_names") or ())
            raise UnsupportedOperationError(
                "SOLIDWORKS did not save the part" + (f" ({names})" if names else ""),
                detail={"rule": "save_failed"},
            )
        return done


def _import(bridge, source: str, template: str | None, t) -> tuple[dict[str, Any], str]:
    """``import_file`` of ``source``: ``insert`` into ``template`` when there is one, else, or
    while 3D Interconnect is off, ``load``. Returns the reply and the method that made it."""
    from ..swapi.bridge import BridgeRequestError

    if template is not None:
        try:
            got = bridge.request(
                "import_file", {"path": source, "method": "insert", "template": template}, timeout=t.export
            )
            return got, "insert"
        except BridgeRequestError as e:
            if _reason(e) != "interconnect_off":
                raise
    return bridge.request("import_file", {"path": source, "method": "load"}, timeout=t.export), "load"


def _reason(e) -> str | None:
    details = e.details if isinstance(e.details, dict) else {}
    return details.get("reason") if e.code == "refused" else None


def _start_error(e) -> Exception:
    if getattr(e, "code", None) == "solidworks_not_activated":
        return FormatNotSupportedError(
            "SOLIDWORKS needs product activation on this PC: start it, activate it, and convert again.",
            detail={"rule": "solidworks_not_started", "value": e.code},
        )
    return FormatNotSupportedError(
        f"SolidSeas' SOLIDWORKS did not start: {e}",
        detail={"rule": "solidworks_not_started", "value": getattr(e, "code", None)},
    )


def _bridge_error(e, doing: str) -> Exception:
    """A bridge failure, said for the person: a refusal by its reason, a failed import, the
    time running out (naming the dialog that held it, when one did), or the bridge gone."""
    from ..swapi.bridge import BridgeRequestError, BridgeTimeoutError

    if isinstance(e, BridgeTimeoutError):
        return WorkerTimeoutError(
            f"SOLIDWORKS took too long {doing} and was ended: {e}", detail={"rule": "solidworks_timeout"}
        )
    if isinstance(e, BridgeRequestError):
        reason = _reason(e)
        if reason is not None:
            return UnsupportedOperationError(
                REFUSALS.get(reason, str(e)), detail={"rule": "solidworks_import", "value": reason}
            )
        if e.code == "import_failed":
            details = e.details if isinstance(e.details, dict) else {}
            names = ", ".join(str(n) for n in details.get("error_names") or ())
            return UnsupportedOperationError(
                "SOLIDWORKS could not import the file" + (f" ({names})" if names else ""),
                detail={"rule": "import_failed"},
            )
        return UnsupportedOperationError(
            f"SOLIDWORKS failed while {doing}: {e}", detail={"rule": "solidworks_failed", "value": e.code}
        )
    return WorkerCrashedError(f"SolidSeas' SOLIDWORKS stopped while {doing}: {e}")


def _report(
    done: dict[str, Any], measured: dict[str, float] | None, template_from: str | None
) -> tuple[dict[str, Any], list[ReaderWarning]]:
    """What the backend reports of a part it made, and its warnings."""
    imported = done.get("imported") or {}
    checked = done.get("checked") or {}
    snapshot = checked.get("rebuilt") or checked.get("opened") or {}
    measure = snapshot.get("measure") or {}
    mass = measure.get("mass") or {}
    topology = measure.get("solid_topology") or {}
    feature = imported.get("feature") or {}
    prefs = imported.get("preferences") or {}
    volume = mass.get("volume_m3")
    area = mass.get("surface_area_m2")
    report: dict[str, Any] = {
        "solids": measure.get("solid_bodies", imported.get("solid_bodies")),
        "sheets": measure.get("sheet_bodies", imported.get("sheet_bodies")),
        "faces": topology.get("faces"),
        "method": done.get("method"),
        "template": template_from,
        "result_kind": imported.get("result_kind"),
        "imported_feature": feature.get("type"),
        "interconnect": feature.get("interconnect"),
        "links_kept": prefs.get("swMultiCAD_3DInterconnectMaintainLinks"),
        "rebuilt": checked.get("force_rebuild"),
        "whats_wrong": len(snapshot.get("whats_wrong") or ()),
        "solidworks_revision": done.get("revision"),
        "volume_mm3": volume * 1e9 if isinstance(volume, (int, float)) else None,
        "area_mm2": area * 1e6 if isinstance(area, (int, float)) else None,
        "source_volume_mm3": measured["volume_mm3"] if measured else None,
        "source_area_mm2": measured["area_mm2"] if measured else None,
    }
    dv = _difference(report["volume_mm3"], report["source_volume_mm3"])
    da = _difference(report["area_mm2"], report["source_area_mm2"])
    report["volume_difference"] = dv
    report["area_difference"] = da
    report["measures_agree"] = None if dv is None or da is None else dv <= AGREE and da <= AGREE
    report["log"] = list(done.get("log") or ())[:MAX_LOG_LINES]
    warnings: list[ReaderWarning] = []
    if report["interconnect"] and report["links_kept"] is not False:
        warnings.append(ReaderWarning("source_link", SOURCE_LINK))
    if report["result_kind"] == "surfaces_only":
        warnings.append(ReaderWarning("surfaces_only", "SOLIDWORKS made surfaces of the file, not a solid."))
    if report["whats_wrong"]:
        warnings.append(
            ReaderWarning(
                "whats_wrong",
                f"SOLIDWORKS lists {report['whats_wrong']} item(s) under What's Wrong "
                "after rebuilding the part.",
            )
        )
    if report["measures_agree"] is False:
        warnings.append(
            ReaderWarning(
                "measures_differ",
                "SOLIDWORKS measures the part at {:,.1f} mm^3 and {:,.1f} mm^2; SolidSeas "
                "measured the file at {:,.1f} mm^3 and {:,.1f} mm^2. Check the part before "
                "you rely on it.".format(
                    report["volume_mm3"],
                    report["area_mm2"],
                    report["source_volume_mm3"],
                    report["source_area_mm2"],
                ),
            )
        )
    return report, warnings


BACKEND = SolidWorksBackend()

__all__ = [
    "BACKEND",
    "ENV_SOLIDWORKS",
    "ENV_TEMPLATE",
    "READS",
    "REFUSALS",
    "SolidWorksBackend",
    "find_template",
    "source_measures",
]
