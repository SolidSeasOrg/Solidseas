"""Each folder's index kept and shown again, its age and re-indexing, and the recent folders
(``solidseas_app.viewer.savedindex`` and the window)."""

import shutil
import time

import pytest

from support import FIXTURES
from test_viewer import _wait, app, needs_qt  # noqa: F401  (the Qt application, as a fixture)

pytestmark = [needs_qt, pytest.mark.usefixtures("app")]
PARTS = ("o02_boxA.SLDPRT", "o11_curved.SLDPRT", "o07_boxB_h31.SLDPRT")


def _qt():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance()


def _folder(tmp_path, name="Jobs", parts=PARTS):
    folder = tmp_path / name
    folder.mkdir()
    for p in parts:
        shutil.copyfile(FIXTURES / p, folder / p)
    return str(folder)


def _window(tmp_path, **settings):
    from solidseas_app.viewer.settings import Settings, SettingsStore
    from solidseas_app.viewer.window import MainWindow

    store = SettingsStore(str(tmp_path / "Viewer.ini"))
    if settings:
        store.save(Settings().but(**settings))
    w = MainWindow(store)
    w.where_used.enabled = False
    return w


def _listed(qt, w, folder):
    w.open_folder(folder)
    _wait(qt, lambda: w.listing_info is not None)


def _saved(w, folder):
    from solidseas_app.viewer import savedindex

    return savedindex.load(folder, w._formats(), w.settings.thumbnail_pixels)


def test_a_folder_opened_again_shows_its_saved_index_with_its_age(tmp_path):
    qt = _qt()
    folder = _folder(tmp_path)
    first = _window(tmp_path)
    try:
        _listed(qt, first, folder)
        assert not first.listing_info.get("saved") and first.index_bar.isHidden()
        rows = len(first.model.rows)
        _wait(qt, lambda: _saved(first, folder) is not None)
    finally:
        first.shutdown()
        first.close()
    second = _window(tmp_path)
    try:
        second.open_folder(folder)
        _wait(qt, lambda: second.listing_info is not None)
        assert second.listing_info["saved"], "shown from the index"
        assert len(second.model.rows) == rows and second._listing is None, "no file read again"
        assert not second.index_bar.isHidden()
        assert "index is less than a minute old" in second.index_label.text()
    finally:
        second.shutdown()
        second.close()


def _many(w, total):
    """``total`` rows made from a listed document's, each under a name of its own."""
    entry, thumb = next((r.entry, r.thumb) for r in w.model.rows if r.entry["type"] == "file")
    return [({**entry, "path": f"copy {i:05d} {entry['path']}"}, thumb) for i in range(total)]


def test_a_large_saved_index_is_shown_a_batch_at_a_time_while_the_window_answers(tmp_path, monkeypatch):
    qt = _qt()
    from PySide6.QtCore import QTimer

    from solidseas_app.viewer import savedindex
    from solidseas_app.viewer import window as window_module

    monkeypatch.setattr(window_module, "FEED_TURN_S", 0.0)  # one batch a turn, however fast
    folder = _folder(tmp_path)
    w = _window(tmp_path)
    try:
        _listed(qt, w, folder)
        _wait(qt, lambda: _saved(w, folder) is not None)
        total = 8 * window_module.FEED_BATCH
        many = _many(w, total)
        savedindex.save(folder, w._formats(), w.settings.thumbnail_pixels, many, read_at=time.time())
        seen: list[int] = []  # the rows in the list each time the window's event loop turns
        beat = QTimer()
        beat.setInterval(0)
        beat.timeout.connect(lambda: seen.append(len(w.model.rows)))
        beat.start()
        w.open_folder(folder)
        assert w.listing_info is None and len(w.model.rows) < total, "not all at once"
        assert w.busy_listing and not w.progress.isHidden() and w.progress.maximum() == total
        text = w.status_label.text()
        assert text.startswith(f"Loading the saved index of {folder}...") and f"of {total:,} entries" in text
        w.reindex()  # waits for the rows: nothing is read meanwhile
        assert w._listing is None
        _wait(qt, lambda: w.listing_info is not None)
        beat.stop()
        assert len({n for n in seen if 0 < n < total}) >= 3, "the window answered between the batches"
        assert len(w.model.rows) == total and w.listing_info["saved"] and not w.busy_listing
        assert w.progress.isHidden() and w._listing is None
        assert f"{total:,} documents read" in w.status_label.text()
    finally:
        w.shutdown()
        w.close()


def test_the_progress_bar_waits_for_a_status_message_to_go(tmp_path, monkeypatch):
    """A message the status bar shows for a while (the one after an update) is never
    drawn over: the progress bar and Cancel of a listing, and the bar of a saved index
    loading, wait for it to go, and the bar shows no percentage (SolidSeas-us6y)."""
    qt = _qt()
    from solidseas_app.viewer import savedindex
    from solidseas_app.viewer import window as window_module

    monkeypatch.setattr(window_module, "FEED_TURN_S", 0.0)
    folder = _folder(tmp_path)
    w = _window(tmp_path)
    try:
        assert not w.progress.isTextVisible()
        w.statusBar().showMessage("SolidSeas Viewer was updated to 9.9.9.", 15000)
        w.open_folder(folder)  # a listing
        assert w.busy_listing and w.progress.isHidden() and w.cancel_button.isHidden()
        w.statusBar().clearMessage()
        assert not w.progress.isHidden() and not w.cancel_button.isHidden()
        _wait(qt, lambda: w.listing_info is not None)
        _wait(qt, lambda: _saved(w, folder) is not None)
        total = 4 * window_module.FEED_BATCH
        savedindex.save(
            folder, w._formats(), w.settings.thumbnail_pixels, _many(w, total), read_at=time.time()
        )
        w.statusBar().showMessage("SolidSeas Viewer was updated to 9.9.9.", 15000)
        w.open_folder(folder)  # a saved index, loading
        assert w.busy_listing and w.progress.isHidden()
        w.statusBar().clearMessage()
        assert not w.progress.isHidden() and w.cancel_button.isHidden()
        _wait(qt, lambda: w.listing_info is not None)
        assert w.progress.isHidden()
    finally:
        w.shutdown()
        w.close()


def test_a_saved_index_that_breaks_while_it_is_shown_gives_way_to_reading_the_folder(tmp_path):
    import sqlite3

    qt = _qt()
    from solidseas_app.viewer import savedindex
    from solidseas_app.viewer.window import FEED_BATCH

    folder = _folder(tmp_path)
    w = _window(tmp_path)
    try:
        _listed(qt, w, folder)
        _wait(qt, lambda: _saved(w, folder) is not None)
        rows = len(w.model.rows)
        path = savedindex.save(
            folder, w._formats(), w.settings.thumbnail_pixels, _many(w, 3 * FEED_BATCH), read_at=time.time()
        )
        con = sqlite3.connect(path)
        with con:  # the last row is no longer an entry: found only once the rows before it are shown
            con.execute("UPDATE rows SET entry = '{' WHERE seq = (SELECT max(seq) FROM rows)")
        con.close()
        w.open_folder(folder)
        _wait(qt, lambda: w.listing_info is not None and not w.busy_listing)
        assert not w.listing_info.get("saved"), "the folder was read instead"
        assert len(w.model.rows) == rows
    finally:
        w.shutdown()
        w.close()


def test_re_index_keeps_the_list_until_the_new_one_is_read(tmp_path):
    qt = _qt()
    folder = _folder(tmp_path)
    w = _window(tmp_path)
    try:
        _listed(qt, w, folder)
        _wait(qt, lambda: _saved(w, folder) is not None)
        w.open_folder(folder)  # the saved index
        _wait(qt, lambda: w.listing_info is not None and not w.busy_listing)
        before = len(w.model.rows)
        shutil.copyfile(FIXTURES / "o12_multibody.SLDPRT", f"{folder}/o12_multibody.SLDPRT")
        w.index_button.click()
        assert w._listing is not None and len(w.model.rows) == before, "the list stays while it is read"
        assert "while it is read again" in w.index_label.text() and not w.index_button.isEnabled()
        _wait(qt, lambda: not w.busy_listing)
        assert len(w.model.rows) == before + 1 and w.index_bar.isHidden()
        assert not w.listing_info.get("saved")
        _wait(qt, lambda: (_saved(w, folder) or None) is not None and _saved(w, folder).rows == before + 1)
    finally:
        w.shutdown()
        w.close()


def test_an_index_older_than_the_setting_is_read_again_by_itself(tmp_path):
    qt = _qt()
    from solidseas_app.viewer import savedindex

    folder = _folder(tmp_path)
    w = _window(tmp_path, reindex_after_hours=1)
    try:
        _listed(qt, w, folder)
        rows = [(r.entry, r.thumb) for r in w.model.rows]
        # the window saves its own index on a thread: let it land first, or it replaces this one
        _wait(qt, lambda: _saved(w, folder) is not None)
        savedindex.save(
            folder, w._formats(), w.settings.thumbnail_pixels, rows, read_at=time.time() - 2 * 3600
        )
        w.open_folder(folder)
        _wait(qt, lambda: w.listing_info is not None)
        assert w.listing_info["saved"] and w._listing is not None, "shown, then read again by itself"
        assert "2 h" in w.index_label.text()
        _wait(qt, lambda: not w.busy_listing)
        assert w.index_bar.isHidden()
    finally:
        w.shutdown()
        w.close()


def test_without_keeping_indexes_every_opening_reads_the_folder(tmp_path):
    qt = _qt()
    folder = _folder(tmp_path)
    w = _window(tmp_path, keep_index=False)
    try:
        _listed(qt, w, folder)
        time.sleep(0.2)
        assert _saved(w, folder) is None
        w.open_folder(folder)
        assert w._listing is not None and w.index_bar.isHidden()
        _wait(qt, lambda: w._listing is None)
    finally:
        w.shutdown()
        w.close()


def test_recent_folders_newest_first_kept_to_the_setting_and_cleared(tmp_path):
    qt = _qt()
    folders = [_folder(tmp_path, f"Job{n}", PARTS[:1]) for n in range(3)]
    w = _window(tmp_path, recent_count=2, keep_index=False)
    try:
        for f in folders:
            _listed(qt, w, f)
        texts = [a.text() for a in w.recent_menu.actions() if not a.isSeparator()]
        assert len(texts) == 3 and texts[0].startswith("&1") and "Job2" in texts[0] and "Job1" in texts[1]
        assert texts[2] == "Clear Recent Folders"
        assert w.store.load_session().recent == (folders[2], folders[1])
        w.recent_menu.actions()[1].trigger()
        _wait(qt, lambda: w.folder == folders[1] and w.listing_info is not None)
        assert w.store.load_session().recent[0] == folders[1]
        w.clear_recent()
        assert [a.text() for a in w.recent_menu.actions()] == ["No recent folders"]
    finally:
        w.shutdown()
        w.close()
