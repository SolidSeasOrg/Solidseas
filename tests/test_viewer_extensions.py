"""The Extensions page (``solidseas_app.viewer.extensionsdialog``), offscreen."""

import hashlib
import os

import pytest

from solidseas import policy
from solidseas_app import extensions as X
from test_extensions import _accept, _package
from test_viewer import needs_qt


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _dialog(tmp_path, **kw):
    from solidseas_app.viewer.extensionsdialog import ExtensionsDialog

    asked = []
    kw.setdefault("ask", lambda title, text: asked.append(text) or True)
    d = ExtensionsDialog(
        root=str(tmp_path / "extensions"), state_file=str(tmp_path / "Extensions.json"), **kw
    )
    d.asked, d.warned = asked, []
    d.warn = lambda title, text: d.warned.append(text)
    return d


@needs_qt
def test_the_page_lists_the_extensions_and_switches_are_saved(app, tmp_path):
    d = _dialog(tmp_path, pol=policy.Policy)
    assert [d.status_labels[i].text() for i in X.CATALOG] == ["Built in"] + ["Not added"] * 4
    assert d.switches["gridfinity"].isChecked(), "on until the person switches it off"
    assert not d.switches["video"].isEnabled() and d.switches["video"].toolTip()
    d.switches["gridfinity"].setChecked(False)
    assert X.read_state(str(tmp_path / "Extensions.json")).on == frozenset()
    d.deleteLater()


@needs_qt
def test_a_package_is_added_switched_on_and_removed(app, tmp_path):
    pkg = _package(tmp_path)
    opened = []
    d = _dialog(
        tmp_path, pol=policy.Policy, accepted=_accept(pkg), ask_file=lambda: str(pkg), open_url=opened.append
    )
    assert d.add_from_file() and "Switch it on now?" in d.asked[-1]
    assert d.status_labels["video"].text().startswith("Added, version") and d.switches["video"].isChecked()
    assert X.on_ids(X.read_state(str(tmp_path / "Extensions.json")), pol=policy.Policy(), root=d.root) >= {
        "video"
    }
    assert d.remove("video") and d.status_labels["video"].text() == "Not added"
    assert not d.switches["video"].isChecked() and not d.remove_buttons["video"].isEnabled()
    d.findChildren(type(d.remove_buttons["video"]))[0].click()  # Get extensions...
    assert opened == [X.RELEASES_URL]
    d.deleteLater()


@needs_qt
def test_a_package_this_core_does_not_accept_is_refused_with_the_reason(app, tmp_path):
    pkg = _package(tmp_path)
    d = _dialog(
        tmp_path,
        pol=policy.Policy,
        accepted={"video": [hashlib.sha256(b"other").hexdigest()]},
        ask_file=lambda: str(pkg),
    )
    assert not d.add_from_file() and "not one this version of SolidSeas accepts" in d.warned[-1]
    assert not os.path.exists(tmp_path / "extensions" / "video")
    d.deleteLater()


@needs_qt
def test_a_package_an_administrator_left_off_is_never_unpacked(app, tmp_path):
    pkg = _package(tmp_path)
    for pol in (
        policy.Policy(extensions_disabled=True, locked=True),
        policy.Policy(allowed_extensions=("gridfinity",), locked=True),
    ):
        d = _dialog(tmp_path, pol=lambda pol=pol: pol, accepted=_accept(pkg), ask_file=lambda: str(pkg))
        assert not d.add_from_file() and "Set by your administrator" in d.warned[-1]
        assert not os.path.exists(tmp_path / "extensions" / "video") and d.asked == []
        d.deleteLater()


@needs_qt
def test_an_administrator_s_lock_shows_on_every_switch(app, tmp_path):
    d = _dialog(tmp_path, pol=lambda: policy.Policy(extensions_disabled=True, locked=True))
    assert all(not s.isEnabled() and not s.isChecked() for s in d.switches.values())
    assert d.status_labels["gridfinity"].text() == "Built in. Set by your administrator"
    d.deleteLater()


@needs_qt
def test_gridfinity_s_settings_are_saved_and_an_environment_variable_still_comes_first(
    app, tmp_path, monkeypatch
):
    from solidseas_app.gridfinity import connector
    from solidseas_app.viewer.extensionsdialog import SettingsDialog

    state_file = tmp_path / "Extensions.json"
    monkeypatch.setenv("SOLIDSEAS_EXTENSIONS_FILE", str(state_file))
    monkeypatch.delenv("SOLIDSEAS_GRIDFINITY_PHOTOS", raising=False)
    monkeypatch.setenv("SOLIDSEAS_TRACEFINITY_SSH", "me@the-server")
    d = _dialog(tmp_path, pol=policy.Policy)
    s = SettingsDialog(d, "gridfinity", d.state())
    assert not s.fields["ssh"].isEnabled() and s.fields["ssh"].text() == "me@the-server"
    photos = str(tmp_path / "My tool photos")
    s.fields["photos"].setText(photos)
    s.fields["bins"].setText("   ")
    s.accept()
    assert d.edit_settings("gridfinity", s)
    saved = X.read_state(str(state_file))
    assert saved.settings == {"gridfinity": {"photos": photos}} and saved.on == X.DEFAULT_ON
    assert connector.default_photos() == photos
    assert X.setting("gridfinity", "ssh") == "me@the-server", "the variable comes first"
    monkeypatch.setenv("SOLIDSEAS_GRIDFINITY_PHOTOS", str(tmp_path / "from the variable"))
    assert connector.default_photos() == str(tmp_path / "from the variable")
    with pytest.raises(X.ExtensionError):
        X.with_setting(saved, "gridfinity", "colour", "red")
    s.deleteLater()
    d.deleteLater()


# --------------------------------------------------------------------------- Install and Update
@pytest.fixture
def releases(tmp_path, monkeypatch):
    """A local stand-in for GitHub's releases (release_server), and the temporary folder the
    download folders are made in."""
    import tempfile

    from release_server import FakeGitHub, loopback

    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    fake = FakeGitHub()
    fake.temp = temp
    with loopback():
        yield fake
    fake.close()


def _wait_for(app, condition, timeout=20.0):
    import time

    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timed out waiting for the download"
        app.processEvents()
        time.sleep(0.005)


def _publish_package(releases, pkg):
    from solidseas import __version__
    from solidseas_app.extensions import download

    releases.publish(__version__, {download.package_name("video"): pkg.read_bytes()}, latest=False)


def _store_page(tmp_path, releases, **kw):
    pol = kw.pop("pol", policy.Policy)
    return _dialog(tmp_path, pol=pol, endpoints=releases.endpoints, key=releases.key, **kw)


@needs_qt
def test_install_downloads_the_package_from_this_version_s_release_and_adds_it(app, tmp_path, releases):
    from solidseas import __version__

    pkg = _package(tmp_path)
    _publish_package(releases, pkg)
    d = _store_page(tmp_path, releases, accepted=_accept(pkg))
    assert d.no_downloads.isHidden() and "gridfinity" not in d.get_buttons
    button = d.get_buttons["video"]
    assert not button.isHidden() and button.text() == "Install" and button.isEnabled()
    assert __version__ in button.toolTip()
    occt = d.get_buttons["occt"]
    assert not occt.isEnabled() and "no OCCT backend package" in occt.toolTip()
    button.click()
    assert not button.isEnabled(), "one download at a time"
    _wait_for(app, lambda: d._job is None)
    assert d.warned == [] and "Switch it on now?" in d.asked[-1]
    assert d.status_labels["video"].text() == f"Added, version {__version__}"
    assert d.switches["video"].isChecked()
    assert button.isHidden(), "nothing to install for a package at this version"
    assert releases.asked(f"/download/v{__version__}/video-{__version__}.zip")
    assert list(releases.temp.iterdir()) == [], "the download's folder is removed"
    d.deleteLater()


@needs_qt
def test_install_refuses_a_package_this_core_does_not_accept(app, tmp_path, releases):
    pkg = _package(tmp_path)
    _publish_package(releases, pkg)
    d = _store_page(tmp_path, releases, accepted={"video": [hashlib.sha256(b"other").hexdigest()]})
    assert d.install("video")
    _wait_for(app, lambda: d._job is None)
    assert "not a package this version of SolidSeas accepts" in d.warned[-1]
    assert d.status_labels["video"].text() == "Not added" and d.asked == []
    assert not os.path.exists(tmp_path / "extensions" / "video") and list(releases.temp.iterdir()) == []
    d.deleteLater()


@needs_qt
def test_a_package_from_another_version_offers_update_and_stays_on(app, tmp_path, releases):
    import json

    from solidseas import __version__

    pkg = _package(tmp_path)
    _publish_package(releases, pkg)
    d = _store_page(tmp_path, releases, accepted=_accept(pkg), ask_file=lambda: str(pkg))
    assert d.add_from_file() and d.switches["video"].isChecked()
    # the core moved on since this package was added: its manifest says an older version
    manifest = tmp_path / "extensions" / "video" / "extension.json"
    raw = json.loads(manifest.read_text(encoding="utf-8"))
    raw["version"] = "0.0.1"
    manifest.write_text(json.dumps(raw), encoding="utf-8")
    d.refresh()
    button = d.get_buttons["video"]
    assert d.status_labels["video"].text() == "Added, version 0.0.1"
    assert not button.isHidden() and button.text() == "Update" and "Replace version 0.0.1" in button.toolTip()
    asked = len(d.asked)
    button.click()
    _wait_for(app, lambda: d._job is None)
    assert d.warned == [] and len(d.asked) == asked, "an extension that was on stays on, unasked"
    assert d.status_labels["video"].text() == f"Added, version {__version__}"
    assert d.switches["video"].isChecked() and button.isHidden()
    d.deleteLater()


@needs_qt
def test_a_copy_that_accepts_no_package_says_so_instead_of_offering_downloads(app, tmp_path, releases):
    d = _store_page(tmp_path, releases, accepted={})
    assert not d.no_downloads.isHidden() and "source checkout" in d.no_downloads.text()
    assert all(b.isHidden() for b in d.get_buttons.values())
    d.deleteLater()


@needs_qt
def test_disable_updates_turns_install_off_and_add_from_file_still_works(app, tmp_path, releases):
    from solidseas_app import online

    pkg = _package(tmp_path)
    _publish_package(releases, pkg)
    off = policy.Policy(updates_disabled=True, locked=True)
    d = _store_page(tmp_path, releases, pol=lambda: off, accepted=_accept(pkg), ask_file=lambda: str(pkg))
    button = d.get_buttons["video"]
    assert not button.isHidden() and not button.isEnabled() and "administrator" in button.toolTip()
    assert not d.install("video") and d.warned == [online.POLICY_OFF]
    assert releases.requests == []
    assert d.add_from_file() and d.status_labels["video"].text().startswith("Added")
    d.deleteLater()


@needs_qt
def test_cancel_stops_the_download_and_adds_nothing(app, tmp_path, releases, monkeypatch):
    import time

    from PySide6.QtWidgets import QPushButton

    from solidseas_app import online
    from solidseas_app.extensions import download

    pkg = _package(tmp_path)
    started = []

    def slow(extension_id, folder, *, cancelled, **kw):
        started.append(folder)
        while not cancelled():
            time.sleep(0.01)
        raise online.Cancelled("Cancelled.")

    monkeypatch.setattr(download, "fetch_package", slow)
    d = _store_page(tmp_path, releases, accepted=_accept(pkg))
    assert d.install("video")
    _wait_for(app, lambda: started)
    d.progress.findChild(QPushButton).click()  # the progress window's Cancel
    _wait_for(app, lambda: d._job is None)
    assert d.warned == [] and d.asked == [] and d.status_labels["video"].text() == "Not added"
    assert list(releases.temp.iterdir()) == []
    d.deleteLater()
