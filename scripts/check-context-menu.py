"""Check the SolidSeas submenu of File Explorer's right-click menu in the registry, after
the installer ran or its uninstaller did: the release workflow's check, on Windows.

    PYTHONPATH=src python scripts/check-context-menu.py --root HKCU --exe "C:\\...\\SolidSeasViewer.exe"
    PYTHONPATH=src python scripts/check-context-menu.py --root HKLM --lite --exe "..." --absent

With the menu installed, every key :mod:`solidseas_app.viewer.contextmenu` says the
installer writes must be under ``<root>\\Software\\Classes``, each command naming the
installed program, and none under the other root. With ``--absent`` (after the uninstaller)
none may be under either. Exits 1 and lists what is wrong, 0 when nothing is.
"""

import argparse
import sys

from solidseas_app.viewer import contextmenu

ROOTS = ("HKCU", "HKLM")


def reader(root: str):
    """``read(subkey, value)`` for ``<root>\\Software\\Classes``, in the 64-bit view."""
    import winreg

    hive = winreg.HKEY_CURRENT_USER if root == "HKCU" else winreg.HKEY_LOCAL_MACHINE

    def read(subkey: str, value: str) -> str | None:
        try:
            with winreg.OpenKey(
                hive, f"Software\\Classes\\{subkey}", 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY
            ) as key:
                data, kind = winreg.QueryValueEx(key, value)
        except FileNotFoundError:
            return None
        return data if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) else repr(data)

    return read


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Check the right-click menu the installer wrote.")
    p.add_argument("--root", choices=ROOTS, required=True, help="where the installer wrote it")
    p.add_argument("--exe", required=True, help="the installed program the commands must name")
    p.add_argument("--lite", action="store_true", help="SolidSeas Viewer Lite's menu")
    p.add_argument("--absent", action="store_true", help="after uninstalling: no key may be left")
    args = p.parse_args(argv)
    problems = []
    for root in ROOTS:
        installed = root == args.root and not args.absent
        for problem in contextmenu.registry_problems(
            reader(root), exe=args.exe, lite=args.lite, installed=installed
        ):
            problems.append(f"{root}\\Software\\Classes\\{problem}")
    for problem in problems[:50]:
        print(problem)
    if problems:
        print(f"{len(problems)} problems with the right-click menu", file=sys.stderr)
        return 1
    edition = "Lite's" if args.lite else "the full edition's"
    state = "gone from both roots" if args.absent else f"in {args.root} only"
    print(f"The right-click menu of {edition} viewer is {state}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
