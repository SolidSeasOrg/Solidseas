"""Compile the listings of docs/sldprt-spec into src/solidseas/nativewrite/generate/_listings.py.

The generator ships the listings as data and never reads docs/ while it runs
(docs/CLEANROOM.md section 2). This script reads the member table of section
15.0.1 (docs/sldprt-spec/README.md) and every listing it names, the members of
an imported body's own listings (listings/imported, section 15.7), and the
amendments the sections give as `srl` blocks headed `# amend FILE LINE: TEXT`
(15.7.9). It parses each member's listing with the amendments in place, using
the generator's own reader (generate/listing.py), and writes one Python module
holding the operations, every line citing its section, file and line.

    python scripts/compile-sldprt-spec.py           # write the module
    python scripts/compile-sldprt-spec.py --check   # exit 1 when it is out of date

The output depends only on the specification, so running it twice gives the
same bytes.
"""

import argparse
import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "docs" / "sldprt-spec"
GENERATE = ROOT / "src" / "solidseas" / "nativewrite" / "generate"
OUTPUT = GENERATE / "_listings.py"
_ROW = re.compile(r"^\|\s*(\d+)\s*\|\s*`([^`]+)`\s*\|\s*([\d.]+)\s*\|\s*`([^`]+\.srl)`\s*\|\s*$")
# A listing an @include may name: one of the folder, or of its imported/ folder (15.7).
_LISTING_NAME = re.compile(r"(?:imported/)?[A-Za-z0-9][A-Za-z0-9._-]*\.srl")
IMPORTED = "imported"  # spec 15.7: the folder of an imported body's own listings
_AMEND = re.compile(r"^# amend (\S+\.srl) (\d+): (.*)$")  # spec 15.7.9: an amendment's first line
_HEADING = re.compile(r"^#+ (15(?:\.\d+)+)\b")
_MEMBER = re.compile(r"^@member (\S+)\s*$", re.MULTILINE)
_SECTION = re.compile(r"^@section (\S+)\s*$", re.MULTILINE)


def _listing_module():
    """generate/listing.py, loaded by path so the package (and its compiled data) is not needed."""
    name = "_sldprt_listing_compiler"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, GENERATE / "listing.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def member_table(root: Path = ROOT) -> list[tuple[str, str, str]]:
    """The rows of the member table of section 15.0.1: (member, section, listing), in order."""
    rows = []
    for line in (root / "docs" / "sldprt-spec" / "README.md").read_text(encoding="utf-8").splitlines():
        m = _ROW.match(line)
        if m:
            if int(m.group(1)) != len(rows) + 1:
                raise SystemExit(f"member table: row {m.group(1)} out of order")
            rows.append((m.group(2), m.group(3), m.group(4)))
    if not rows:
        raise SystemExit("member table not found in docs/sldprt-spec/README.md")
    return rows


def import_members(root: Path = ROOT) -> list[tuple[str, str, str]]:
    """The members an imported body adds (15.7): each listing of listings/imported that names
    a member, as (member, section, listing), by member name."""
    rows = []
    for path in sorted((root / "docs" / "sldprt-spec" / "listings" / IMPORTED).glob("*.srl")):
        text = path.read_text(encoding="utf-8")
        member = _MEMBER.search(text)
        if member is None:
            continue
        section = _SECTION.search(text)
        rows.append((member.group(1), section.group(1) if section else "15.7", f"{IMPORTED}/{path.name}"))
    return sorted(rows, key=lambda r: r[0].encode("utf-8"))


def amendments(root: Path = ROOT) -> list:
    """Every amendment the sections give (15.7.9), in the order of the files and their lines.

    An amendment is an `srl` block whose first line is ``# amend FILE LINE: TEXT``; the
    lines after it replace line LINE of FILE, whose text without its comment is TEXT. They
    cite the section whose heading the block is under.
    """
    listing = _listing_module()
    out = []
    for path in sorted((root / "docs" / "sldprt-spec").glob("*.md")):
        lines = path.read_text(encoding="utf-8").splitlines()
        section = None
        i = 0
        while i < len(lines):
            heading = _HEADING.match(lines[i])
            if heading:
                section = heading.group(1)
            if lines[i].strip() == "```srl":
                end = i + 1
                while end < len(lines) and lines[end].strip() != "```":
                    end += 1
                if end == len(lines):
                    raise SystemExit(f"{path.name}:{i + 1}: an srl block with no end")
                block = lines[i + 1 : end]
                head = _AMEND.match(block[0]) if block else None
                if head:
                    if section is None:
                        raise SystemExit(f"{path.name}:{i + 2}: an amendment under no section heading")
                    out.append(
                        listing.Amendment(
                            head.group(1), int(head.group(2)), head.group(3), tuple(block[1:]), section
                        )
                    )
                i = end
            i += 1
    return out


def _render_ops(ops: tuple, indent: int, out: list[str]) -> None:
    pad = "    " * indent
    for op in ops:
        kind, loc = op[0], op[-1]
        cite = f"  # spec {loc}"
        if kind == "if":
            out.append(f"{pad}({kind!r}, {op[1]!r}, ({cite}")
            _render_ops(op[2], indent + 1, out)
            out.append(f"{pad}), ({cite}")
            _render_ops(op[3], indent + 1, out)
            out.append(f"{pad}), {loc!r}),{cite}")
        elif kind in ("for", "sized", "zlb"):
            head = ", ".join(repr(x) for x in op[1:-2])
            out.append(f"{pad}({kind!r}, {head}, ({cite}")
            _render_ops(op[-2], indent + 1, out)
            out.append(f"{pad}), {loc!r}),{cite}")
        elif kind == "text":
            head = ", ".join(repr(x) for x in op[1:5])
            out.append(f"{pad}({kind!r}, {head}, ({cite}")
            for line in op[5]:
                out.append(f"{pad}    {line!r},{cite}")
            out.append(f"{pad}), {loc!r}),{cite}")
        else:
            out.append(f"{pad}{op!r},{cite}")


def render(root: Path = ROOT) -> str:
    """The text of _listings.py for the specification under ``root``."""
    listing = _listing_module()
    folder = root / "docs" / "sldprt-spec" / "listings"

    def loader(name: str) -> str:
        if not _LISTING_NAME.fullmatch(name):
            raise listing.ListingError(f"@include {name}: not a listing of the folder")
        return (folder / name).read_text(encoding="utf-8")

    rows = member_table(root)
    extra = import_members(root)
    amends = amendments(root)
    # Every amendment names a line that is there, whether or not a member reads its file.
    checker = listing._Expander(loader, amends)
    for file in dict.fromkeys(a.file for a in amends):
        checker.file_lines(file)
    out = [
        '"""The listings of section 15 (docs/sldprt-spec/listings), compiled into operations.',
        "",
        "Written by scripts/compile-sldprt-spec.py; do not edit, run the script again.",
        "Each operation is one line of a listing (generate/listing.py says how to read",
        "them) and cites its section, file and line; a line an amendment of section 15.7.9",
        "brought cites that section, the file it amends and the line it replaces. MEMBERS is",
        "the member table of section 15.0.1, in order, and IMPORT_MEMBERS the members a part",
        "with an imported body adds (15.7.2): (member, section, listing).",
        '"""',
        "",
        "# ruff: noqa: E501",
        "",
        "MEMBERS = (",
    ]
    for member, section, file in rows:
        out.append(f"    ({member!r}, {section!r}, {file!r}),  # spec 15.0.1 {file}")
    out += [")", "", "IMPORT_MEMBERS = ("]
    for member, section, file in extra:
        out.append(f"    ({member!r}, {section!r}, {file!r}),  # spec {section} {file}")
    out += [")", "", "LISTINGS = {"]
    for member, section, file in rows + extra:
        parsed = listing.parse(file, loader, section=section, amendments=amends)
        if parsed.member != member:
            raise SystemExit(f"{file}: @member {parsed.member!r}, the table says {member!r}")
        out.append(f"    {member!r}: (  # spec {section} {file}")
        _render_ops(parsed.ops, 2, out)
        out.append(f"    ),  # spec {section} {file}")
    out += ["}", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="only check that the module is up to date")
    args = ap.parse_args(argv)
    text = render()
    current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else None
    if args.check:
        if current != text:
            print(f"{OUTPUT.relative_to(ROOT)} is out of date: run scripts/compile-sldprt-spec.py")
            return 1
        print(f"{OUTPUT.relative_to(ROOT)} is up to date")
        return 0
    if current != text:
        OUTPUT.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {OUTPUT.relative_to(ROOT)}")
    else:
        print(f"{OUTPUT.relative_to(ROOT)} unchanged")
    return 0


if __name__ == "__main__":
    sys.exit(main())
