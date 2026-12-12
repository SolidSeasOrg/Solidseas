"""The viewer's automatic snapshots (``solidseas_app.viewer.autosnap``): the History
tab marks them, PDM > Automatic Snapshots saves the setting and prunes, and a save of
the shown file is noticed and taken. Libraries are made in ``tmp_path`` as in
``test_viewer_pdm.py``, whose window fixtures these tests share."""

import json
import os

import pytest

from solidseas import pdm
from solidseas.pdm.settings import AutoSnapshots
from test_viewer_pdm import (
    _kind,
    _open,
    _rows,
    _select,
    _show_history,
    _wait,
    app,
    library,
    needs_qt,
    part,
    window,
)

__all__ = ["app", "window"]  # the fixtures, shared


def _later(path, seconds: float = 2.0) -> None:
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + int(seconds * 1e9)))


@needs_qt
def test_the_history_tab_marks_automatic_snapshots(tmp_path):
    from solidseas_app.viewer import history, historyjobs

    cad = library(tmp_path)
    path = cad / "Jobs" / "1042" / "box.3mf"
    vault = pdm.open(cad)
    vault.checkin([path], "first box")
    vault.set_auto_snapshots(AutoSnapshots(on=True, when="save"))
    path.write_bytes(part(31))
    _later(path)
    assert len(pdm.snapshot_saved(path).taken) == 1
    rows = history.file_history(str(path)).rows
    assert [(r.label, r.source, r.note, r.automatic) for r in rows] == [
        ("v2", "Automatic snapshot", "Taken when a save was noticed", "save"),
        ("v1", "Library", "first box", None),
    ]
    assert history.previous_of(rows, 0) is rows[1]  # one history: they compare
    diff = historyjobs.diff({"path": str(path), "older": rows[1].params(), "newer": rows[0].params()})
    assert history.diff_caption(diff, library=True).startswith("Changes from v1 (library version, ")


@needs_qt
def test_the_setting_is_saved_and_prune_now_asks_first(app, window, tmp_path, monkeypatch):
    from solidseas_app.viewer import autosnap

    cad = library(tmp_path)
    w = window
    _open(app, w, cad)
    w.pdm.update_actions()
    assert w.pdm.act_auto.isVisible() and w.pdm.act_auto.text() == "&Automatic Snapshots..."
    start = len(w.test_shown)
    dialog = w.pdm.auto.open_dialog()
    assert _kind(app, w, "auto_snapshots", start)["info"]["settings"] == AutoSnapshots().to_json()
    assert not dialog.on.isChecked() and dialog.at_scan.isChecked() and dialog.at_save.isChecked()
    assert "uses disk space" in dialog.help.text() and not dialog.keep.isEnabled()
    assert dialog.usage.text() == "The library holds no automatic snapshots."
    dialog.on.setChecked(True)
    assert dialog.keep.isEnabled()
    dialog.at_scan.setChecked(False)
    dialog.at_save.setChecked(False)
    assert not dialog.save_button.isEnabled()  # on, but never taken: not offered
    dialog.at_save.setChecked(True)
    dialog.keep.setValue(1)
    dialog.keep_days.setValue(0)
    start = len(w.test_shown)
    dialog.save_button.click()
    _kind(app, w, "auto_snapshots", start)
    raw = json.loads((cad / ".solidseas" / "vault" / "vault.json").read_text())
    assert raw["auto_snapshots"] == {"on": True, "when": "save", "keep": 1, "keep_days": 0, "max_mb": 5120}
    assert dialog.line.text() == "The setting was saved." and w.pdm.vault.settings.auto_snapshots.at_save
    # three automatic snapshots; the rule ran after each and kept only the newest
    path = cad / "Jobs" / "1042" / "box.3mf"
    pdm.open(cad).checkin([path], "first")
    vault = pdm.open(cad)
    for i, height in enumerate((31, 32, 33)):
        path.write_bytes(part(height))
        _later(path, 2 * (i + 1))
        vault.auto_snapshot(path, trigger="save")
    assert len([v for v in vault.log(path)["versions"] if v["automatic"]]) == 1
    # a stricter rule given by hand leaves something to prune
    vault.set_auto_snapshots(AutoSnapshots(on=True, when="save", keep=0, keep_days=0, max_mb=0))
    path.write_bytes(part(34))
    _later(path, 10)
    pdm.open(cad).checkin([path], "checked in")  # the automatic snapshot is no longer the newest
    asked: list = []
    monkeypatch.setattr(w.pdm, "ask", lambda title, text: asked.append(text) or False)
    start = len(w.test_shown)
    dialog.prune_button.click()
    listed = _kind(app, w, "prune", start)["result"]
    assert len(listed.removed) == 1 and asked and asked[0].startswith("Remove 1 automatic snapshot and free ")
    assert dialog.line.text() == "Nothing was removed."
    assert len([v for v in vault.log(path)["versions"] if v["automatic"]]) == 1
    monkeypatch.setattr(w.pdm, "ask", lambda title, text: True)
    start = len(w.test_shown)
    dialog.prune_button.click()
    _wait(app, lambda: sum(r.get("kind") == "prune" for r in w.test_shown[start:]) >= 2)
    applied = [r for r in w.test_shown[start:] if r.get("kind") == "prune"][1]["result"]
    assert applied.applied and len(applied.removed) == 1
    assert dialog.line.text().startswith("Removed 1 automatic snapshot, ")
    assert [v for v in pdm.open(cad).log(path)["versions"] if v["automatic"]] == []
    empty = autosnap.usage_line({"snapshots": 0, "files": 0, "used_bytes": 0})
    assert empty == "The library holds no automatic snapshots."


@needs_qt
@pytest.mark.parametrize("when", ["save", "scan"])
def test_a_save_of_the_shown_file_is_noticed(app, window, tmp_path, when):
    cad = library(tmp_path)
    path = cad / "Jobs" / "1042" / "box.3mf"
    vault = pdm.open(cad)
    vault.checkin([path], "first box")
    vault.set_auto_snapshots(AutoSnapshots(on=True, when=when))
    w = window
    _open(app, w, cad)
    _select(app, w, "box.3mf")
    watcher = w.pdm.auto.watcher
    if when == "scan":  # not taken at a save: the file is not watched
        assert watcher.path is None and not watcher.timer.isActive()
        return
    assert watcher.path == str(path) and watcher.timer.isActive()
    _wait(app, lambda: watcher.seen is not None)  # the first look
    path.write_bytes(part(31))
    _later(path)
    start = len(w.test_shown)
    watcher.poll()
    _wait(app, lambda: watcher.moving is not None)  # changed: one more look to see it hold still
    watcher.poll()
    got = _kind(app, w, "auto_saved", start)
    assert [t["path"] for t in got["result"].taken] == ["Jobs/1042/box.3mf"]
    assert w.statusBar().currentMessage() == "Automatic snapshot of box.3mf taken."
    _show_history(app, w)
    assert _rows(w)[0][:2] == ["v2", "Automatic snapshot"]
    # unchanged since: a look sees nothing to take
    watcher.poll()
    _wait(app, lambda: not watcher.looking)
    assert watcher.moving is None and not watcher.taking
    # another file shown: the first is no longer watched
    _select(app, w, "lid.3mf")
    assert watcher.path == str(cad / "Jobs" / "1042" / "lid.3mf")
