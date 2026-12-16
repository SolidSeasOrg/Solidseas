"""File Explorer's right-click menu (``solidseas_app.viewer.contextmenu``): which entries
each file type has, decided from what the viewer's commands accept, and the checks the
viewer makes before it runs one. No Qt."""

import os

import pytest

from solidseas.bom import tsv_text
from solidseas.formats import registry
from solidseas_app.viewer import contextmenu as cm
from solidseas_app.viewer import printing


def test_each_type_has_the_entries_its_commands_accept():
    full = {
        ".sldprt": ("open", "print", "export-step", "export-stl", "drawing"),
        ".SLDASM": cm.ACTIONS,
        ".slddrw": ("open",),
        ".stl": ("open", "print", "export-step", "export-stl", "drawing"),
        ".x_b": ("open", "print", "export-step", "export-stl", "drawing"),
        ".step": ("open", "print", "export-stl", "drawing"),  # STEP is not written from STEP
        ".ad_prt": ("open", "print", "export-stl", "drawing"),
        ".ad_asm": ("open", "print", "export-stl"),  # an assembly of another format: no drawing
        ".sab": ("open", "print", "export-stl"),
        ".sat": (),  # ACIS text, which the reader refuses
        ".igs": ("open",),  # the OCCT backend's: the viewer says what it needs
        ".brep": ("open",),
        ".ipt": (),  # listed, never read
        ".exe": (),
        "": (),
    }
    for ext, actions in full.items():
        assert cm.actions_for(ext, lite=False) == actions, ext
    assert cm.actions_for(".igs", lite=True) == () and cm.actions_for(".brep", lite=True) == ()
    for ext in (".sldprt", ".sldasm", ".stl", ".step"):
        assert cm.actions_for(ext, lite=True) == cm.actions_for(ext, lite=False)


def test_the_menu_follows_the_viewer_s_own_lists():
    """Every format with a reader of SolidSeas' own has the submenu; 3D Print and Export STL
    for every one but a drawing; Export STEP for the formats File > Export STEP writes."""
    for spec in registry.FORMATS.values():
        for ext in spec.extensions:
            acts = cm.actions_for(ext, lite=True)
            readable = spec.reader is not None and spec.backend is None and ext != ".sat"
            assert bool(acts) == readable, ext
            if acts and ext != ".slddrw":
                assert {"open", "print", "export-stl"} <= set(acts), ext
                assert ("export-step" in acts) == (spec.id in printing.STEP_SOURCES), ext
    assert set(cm.extensions(lite=False)) - set(cm.extensions(lite=True)) == {".igs", ".iges", ".brep"}


def test_every_set_of_entries_has_a_named_key_and_each_type_one_key():
    for lite in (False, True):
        seen: list[str] = []
        for name, acts, exts in cm.groups(lite=lite):
            assert cm.GROUPS[acts] == name
            seen += exts
            for ext in exts:
                assert cm.group_of(ext, lite=lite) == name
        assert len(seen) == len(set(seen)) == len(cm.extensions(lite=lite))
    assert (
        cm.group_of(".sldasm", lite=False) == "Assembly" and cm.group_of(".slddrw", lite=False) == "Document"
    )
    assert cm.group_of(".ipt", lite=False) is None


def test_entries_have_their_own_options_keys_and_order():
    assert len({e.option for e in cm.ENTRIES}) == len({e.key for e in cm.ENTRIES}) == len(cm.ENTRIES)
    assert [e.key for e in cm.ENTRIES] == sorted(e.key for e in cm.ENTRIES)  # File Explorer sorts by key
    assert cm.ACTIONS == ("open", "print", "export-step", "export-stl", "drawing", "copy-bom")


def test_a_request_is_refused_before_anything_for_a_file_that_is_not_there_or_not_taken(tmp_path):
    part = tmp_path / "bracket.SLDPRT"
    part.write_bytes(b"x")
    drawing = tmp_path / "bracket.slddrw"
    drawing.write_bytes(b"x")
    other = tmp_path / "notes.txt"
    other.write_bytes(b"x")
    assert cm.refusal("print", str(part), lite=False) is None
    assert cm.refusal("open", str(drawing), lite=True) is None
    cases = {
        ("print", str(tmp_path / "gone.sldprt")): "there is no file there now",
        ("print", str(tmp_path)): "it is a folder",
        ("print", "bracket.sldprt"): "full path",
        ("print", str(drawing)): "3D Print is not offered for SLDDRW files",
        ("copy-bom", str(part)): "Copy BOM is not offered for SLDPRT files",
        ("export-step", str(drawing)): "Export STEP is not offered",
        ("open", str(other)): "it does not read TXT files",
        ("delete", str(part)): "has no command 'delete'",
    }
    for (action, path), words in cases.items():
        why = cm.refusal(action, path, lite=False)
        assert why is not None and words in why, (action, path, why)
    iges = tmp_path / "plate.igs"
    iges.write_bytes(b"x")
    assert cm.refusal("open", str(iges), lite=False) is None
    assert "does not read IGS files" in cm.refusal("open", str(iges), lite=True)


@pytest.mark.skipif(os.name == "nt", reason="a link needs rights on Windows")
def test_a_request_for_a_link_to_a_folder_is_refused(tmp_path):
    (tmp_path / "parts").mkdir()
    (tmp_path / "parts.sldprt").symlink_to(tmp_path / "parts")
    assert "it is a folder" in cm.refusal("print", str(tmp_path / "parts.sldprt"), lite=False)


def test_the_bom_goes_to_the_clipboard_as_a_table_a_spreadsheet_pastes():
    data = {
        "columns": ["ITEM NO.", "PART NUMBER", "DESCRIPTION", "QTY.", "MATERIAL"],
        "rows": [
            {"item": "1", "part_number": "frame", "description": None, "quantity": 1, "values": ["6061"]},
            {
                "item": "1.1",
                "part_number": "=HYPERLINK(1)",
                "description": "two\nlines\tand a tab",
                "quantity": 4,
                "values": [None],
            },
        ],
    }
    assert tsv_text(data) == (
        "ITEM NO.\tPART NUMBER\tDESCRIPTION\tQTY.\tMATERIAL\r\n"
        "1\tframe\t\t1\t6061\r\n"
        "1.1\t'=HYPERLINK(1)\ttwo lines and a tab\t4\t\r\n"
    )
