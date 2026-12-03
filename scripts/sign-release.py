"""Sign a release's SHA256SUMS.txt with the release signing key, as SHA256SUMS.txt.minisig.

    python scripts/sign-release.py SHA256SUMS.txt --key KEY.pem --version 0.2.620

The signature is minisign's prehashed kind (docs/UPDATES.md), with the trusted comment
"timestamp:<unix time> file:SHA256SUMS.txt version:<version>", so the updater installs this
list only for that release, and anyone can check it with the minisign tool:

    minisign -Vm SHA256SUMS.txt -P RWR1Ur6NPuYZuINMPMkC7yvJ4inX2oRGKVUF+neRziUXtMt6eQyDYpYG

The key is an Ed25519 private key in a PKCS#8 PEM file, as "openssl genpkey -algorithm
ed25519" writes it, or a file of its 32 raw bytes. Signed with the release key, the
signature carries the release key's id; with any other key, give its id with --key-id
(as for a throwaway key in a test). Before writing, it checks that the list is one the
updater reads and that it names SolidSeas-Setup-<version>.exe, so the list attached with
the packages alone is not signed by mistake; after writing, it checks the signature the
way the updater does. Nothing is printed of the key.

--public-key prints the minisign public key of KEY (with --key-id) and writes nothing.
"""

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from solidseas_app import minisign, update  # noqa: E402


def read_seed(path: str) -> bytes:
    data = Path(path).read_bytes()
    if len(data) == 32:
        return data
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise minisign.SignatureError("the key file is neither a PEM file nor 32 raw bytes") from None
    return minisign.seed_from_pem(text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("sums", nargs="?", help="the release's SHA256SUMS.txt")
    ap.add_argument("--key", required=True, help="the private key: a PKCS#8 PEM file or 32 raw bytes")
    ap.add_argument("--version", help="the release's version, X.Y.Z (its tag without the v)")
    ap.add_argument("--key-id", help="the key's id, 16 hexadecimal digits (not needed for the release key)")
    ap.add_argument("--out", help="where to write the signature (default: SUMS.minisig beside it)")
    ap.add_argument("--public-key", action="store_true", help="print the key's minisign public key and stop")
    args = ap.parse_args(argv)
    try:
        seed = read_seed(args.key)
        release = minisign.PublicKey.parse(update.RELEASE_KEY)
        public = minisign.public_key_of(seed, release.key_id)
        if args.key_id:
            key_id = minisign.key_id_bytes(args.key_id)
        elif public.key == release.key:
            key_id = release.key_id
        else:
            raise minisign.SignatureError(
                "this is not the release signing key; give its id with --key-id to sign with it anyway"
            )
        public = minisign.public_key_of(seed, key_id)
        if args.public_key:
            print(public.to_text())
            return 0
        if not args.sums or not args.version:
            ap.error("give SHA256SUMS.txt and --version")
        if update.parse_version(args.version) is None or args.version.startswith("v"):
            raise minisign.SignatureError(f"{args.version!r} is not a version X.Y.Z")
        data = Path(args.sums).read_bytes()
        sums = update.parse_sums(data)
        installer = f"SolidSeas-Setup-{args.version}.exe"
        if installer not in sums:
            raise minisign.SignatureError(
                f"{args.sums} does not name {installer}: sign the release's own list, the one the "
                "release workflow attached, not the list of the packages alone"
            )
        comment = f"timestamp:{int(time.time())} file:{os.path.basename(args.sums)} version:{args.version}"
        signature = minisign.sign(data, seed, key_id, comment)
        update.check_signed(data, signature, args.version, public.to_text())  # as the updater will
        out = Path(args.out or f"{args.sums}.minisig")
        tmp = out.with_name(out.name + f".{os.urandom(4).hex()}.tmp")
        tmp.write_bytes(signature)
        os.replace(tmp, out)
    except (OSError, minisign.SignatureError, update.UpdateError) as exc:
        print(f"Not signed: {exc}", file=sys.stderr)
        return 1
    print(f"Signed {args.sums} for {args.version} with key {public.id_text}: {out}")
    print(f"Trusted comment: {comment}")
    if public.key != release.key:
        print("This is not the release signing key: the updater will refuse this signature.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
