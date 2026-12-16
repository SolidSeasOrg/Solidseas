"""Write packaging/ContextMenu.iss, the installer's registry entries for the SolidSeas
submenu of File Explorer's right-click menu, from the viewer's code
(:func:`solidseas_app.viewer.contextmenu.iss_text`).

    PYTHONPATH=src python scripts/write-context-menu.py

Run it after a change to which file types the viewer reads or which entries each type
has; tests/test_installer.py fails until the file matches the code.
"""

import os
import sys

from solidseas_app.viewer import contextmenu

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    path = os.path.join(ROOT, contextmenu.ISS_PATH)
    with open(path, "w", encoding="ascii", newline="\n") as fh:
        fh.write(contextmenu.iss_text())
    print(f"wrote {os.path.relpath(path, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
