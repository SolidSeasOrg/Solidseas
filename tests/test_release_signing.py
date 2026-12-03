"""The release signature: Ed25519 (``solidseas_app.ed25519``) against RFC 8032's test
vectors, minisign's format (``solidseas_app.minisign``), and the release tool
``scripts/sign-release.py``. Every key here is a throwaway one the test makes; the real
release key's private half is never used. OpenSSL and minisign, when this machine has them,
check that what SolidSeas writes is what they write and read."""

import base64
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from solidseas_app import ed25519, minisign, update

ROOT = Path(__file__).resolve().parents[1]
SIGN = ROOT / "scripts" / "sign-release.py"

# RFC 8032 section 7.1: TEST 1, TEST 2, TEST 3 and TEST SHA(abc)
RFC8032 = [
    (
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555"
        "fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
    ),
    (
        "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "72",
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
        "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
    ),
    (
        "c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7",
        "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
        "af82",
        "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac"
        "18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a",
    ),
    (
        "833fe62409237b9d62ec77587520911e9a759cec1d19755b7da901b96dca3d42",
        "ec172b93ad5e563bf4932c70e1245034c35467ef2efd4d64ebf819683467e2bf",
        "ddaf35a193617abacc417349ae20413112e6fa4e89a97ea20a9eeee64b55d39a"
        "2192992a274fc1a836ba3c23a3feebbd454d4423643ce80e2a9ac94fa54ca49f",
        "dc2a4459e7369633a52b1bf277839a00201009a3efbf3ecb69bea2186c26b589"
        "09351fc9ac90b3ecfdfbc7c66431e0303dca179c138ac17ad9bef1177331a704",
    ),
]


# --------------------------------------------------------------------------- Ed25519
@pytest.mark.parametrize("secret, public, message, signature", RFC8032, ids=["1", "2", "3", "abc"])
def test_ed25519_gives_rfc_8032_s_keys_and_signatures(secret, public, message, signature):
    secret, public, message, signature = map(bytes.fromhex, (secret, public, message, signature))
    assert ed25519.public_key(secret) == public
    assert ed25519.sign(secret, message) == signature
    assert ed25519.verify(public, message, signature)


@pytest.mark.parametrize("secret, public, message, signature", RFC8032[1:2])
def test_ed25519_refuses_a_changed_message_key_or_signature(secret, public, message, signature):
    secret, public, message, signature = map(bytes.fromhex, (secret, public, message, signature))
    assert not ed25519.verify(public, message + b"\0", signature)
    assert not ed25519.verify(bytes.fromhex(RFC8032[0][1]), message, signature)  # another key
    flipped = bytearray(signature)
    flipped[10] ^= 1
    assert not ed25519.verify(public, message, bytes(flipped))
    # S at or above the group order is refused, as RFC 8032 5.1.7 asks, though S + L verifies
    s = int.from_bytes(signature[32:], "little") + ed25519.Q
    assert s < 2**256 and not ed25519.verify(public, message, signature[:32] + s.to_bytes(32, "little"))
    assert not ed25519.verify(b"\xff" * 32, message, signature)  # not a point
    assert not ed25519.verify(public[:31], message, signature) and not ed25519.verify(
        public, message, signature[:63]
    )
    with pytest.raises(ValueError):
        ed25519.sign(secret[:31], message)


# --------------------------------------------------------------------------- minisign
def _key():
    seed, key_id = os.urandom(32), os.urandom(8)
    return seed, key_id, minisign.public_key_of(seed, key_id)


def test_the_release_key_is_the_one_the_docs_give():
    key = minisign.PublicKey.parse(update.RELEASE_KEY)
    assert key.id_text == update.RELEASE_KEY_ID == "B819E63E8DBE5275"
    assert key.to_text() == update.RELEASE_KEY
    assert (
        minisign.PublicKey.parse(
            f"untrusted comment: minisign public key {key.id_text}\n{update.RELEASE_KEY}\n"
        )
        == key
    )
    for doc in ("docs/UPDATES.md", "docs/guide/building.md"):
        text = (ROOT / doc).read_text(encoding="utf-8")
        assert update.RELEASE_KEY in text and update.RELEASE_KEY_ID in text, doc


def test_a_signature_is_checked_with_its_trusted_comment():
    seed, key_id, public = _key()
    data = b"0" * 64 + b"  SolidSeas-Setup-1.2.3.exe\n"
    sig = minisign.sign(data, seed, key_id, "timestamp:1 file:SHA256SUMS.txt version:1.2.3")
    lines = sig.decode().split("\n")
    assert lines[0].startswith("untrusted comment: ") and lines[2] == (
        "trusted comment: timestamp:1 file:SHA256SUMS.txt version:1.2.3"
    )
    assert base64.b64decode(lines[1])[:2] == b"ED" and sig.endswith(b"\n") and len(lines) == 5
    comment = minisign.verify(data, sig, public)
    assert minisign.trusted_fields(comment) == {
        "timestamp": "1",
        "file": "SHA256SUMS.txt",
        "version": "1.2.3",
    }
    assert minisign.verify(data, sig.replace(b"\n", b"\r\n"), public.to_text()) == comment  # CRLF too
    # The untrusted comment is not signed: changing it changes nothing.
    other = sig.replace(b"signature from minisign secret key", b"anything at all")
    assert minisign.verify(data, other, public) == comment


def test_a_changed_file_comment_key_or_kind_is_refused():
    seed, key_id, public = _key()
    data = b"the list\n"
    sig = minisign.sign(data, seed, key_id, "timestamp:1 file:SHA256SUMS.txt version:1.2.3")
    with pytest.raises(minisign.SignatureError, match="does not match the file"):
        minisign.verify(data + b"x", sig, public)
    replayed = sig.replace(b"version:1.2.3", b"version:1.2.4")
    with pytest.raises(minisign.SignatureError, match="trusted comment was changed"):
        minisign.verify(data, replayed, public)
    other_seed, other_id, other = _key()
    with pytest.raises(minisign.SignatureError, match="not the release key"):
        minisign.verify(data, sig, other)
    same_id = minisign.PublicKey(key_id, other.key)  # the right id on another key
    with pytest.raises(minisign.SignatureError, match="does not match"):
        minisign.verify(data, sig, same_id)
    # minisign's legacy kind (Ed), a signature of the file itself, is refused
    parsed = minisign.Signature.parse(sig)
    legacy_sig = ed25519.sign(seed, data)
    legacy = minisign.Signature(
        minisign.LEGACY,
        key_id,
        legacy_sig,
        parsed.trusted_comment,
        ed25519.sign(seed, legacy_sig + parsed.trusted_comment.encode()),
    )
    with pytest.raises(minisign.SignatureError, match="legacy"):
        minisign.verify(data, legacy.to_bytes(), public)


@pytest.mark.parametrize(
    "mangle, why",
    [
        (lambda s: s.split(b"\n", 1)[1], "four lines"),
        (lambda s: s.replace(b"untrusted comment: ", b"comment: "), "first line"),
        (lambda s: s.replace(b"\ntrusted comment: ", b"\ntrusted: "), "third line"),
        (lambda s: s.replace(b"version:1", b"version:\x071"), "one line of text"),
        (lambda s: s.replace(b"RU", b"R!", 1), "not base64"),
        (lambda s: b"x" * 20000, "larger than"),
        (lambda s: b"\xff\xfe", "not text"),
    ],
)
def test_a_signature_file_that_is_not_one_is_refused(mangle, why):
    seed, key_id, public = _key()
    sig = minisign.sign(b"data", seed, key_id, "timestamp:1 file:SHA256SUMS.txt version:1.2.3")
    with pytest.raises(minisign.SignatureError, match=why):
        minisign.verify(b"data", mangle(sig), public)


@pytest.mark.parametrize(
    "comment, why",
    [("version:1.2.3 version:1.2.4", "twice"), ("version:1.2.3 hello", "not a key:value field")],
)
def test_a_trusted_comment_open_to_two_readings_is_refused(comment, why):
    with pytest.raises(minisign.SignatureError, match=why):
        minisign.trusted_fields(comment)


def test_a_public_key_that_is_not_one_is_refused():
    for text in ("", "not base64!", base64.b64encode(b"Ed" + b"\0" * 30).decode(), "a\nb\nc"):
        with pytest.raises(minisign.SignatureError):
            minisign.PublicKey.parse(text)
    assert minisign.key_id_bytes("B819E63E8DBE5275") == bytes.fromhex("7552BE8D3EE619B8")
    with pytest.raises(minisign.SignatureError):
        minisign.key_id_bytes("B819")


def test_a_pem_key_is_read_as_openssl_writes_it():
    seed = os.urandom(32)
    pem = minisign.seed_to_pem(seed)
    assert pem.startswith("-----BEGIN PRIVATE KEY-----\n") and minisign.seed_from_pem(pem) == seed
    with pytest.raises(minisign.SignatureError, match="encrypted"):
        minisign.seed_from_pem(
            "-----BEGIN ENCRYPTED PRIVATE KEY-----\nAAAA\n-----END ENCRYPTED PRIVATE KEY-----"
        )
    rsa = (
        "-----BEGIN PRIVATE KEY-----\n"
        + base64.b64encode(b"\x30\x82" + b"\0" * 60).decode()
        + "\n-----END PRIVATE KEY-----"
    )
    with pytest.raises(minisign.SignatureError, match="Ed25519"):
        minisign.seed_from_pem(rsa)


def _openssl_ed25519() -> str | None:
    found = shutil.which("openssl")
    if found is None:
        return None
    probe = subprocess.run([found, "list", "-public-key-algorithms"], capture_output=True, text=True)
    return found if "ED25519" in probe.stdout.upper() else None


@pytest.mark.skipif(_openssl_ed25519() is None, reason="no OpenSSL with Ed25519 here")
def test_openssl_s_keys_and_signatures_are_the_same_as_solidseas(tmp_path):
    openssl = _openssl_ed25519()
    key = tmp_path / "key.pem"
    subprocess.run(
        [openssl, "genpkey", "-algorithm", "ed25519", "-out", str(key)], check=True, capture_output=True
    )
    seed = minisign.seed_from_pem(key.read_text())
    der = subprocess.run(
        [openssl, "pkey", "-in", str(key), "-pubout", "-outform", "DER"], check=True, capture_output=True
    ).stdout
    assert der[-32:] == ed25519.public_key(seed)
    message = tmp_path / "message"
    message.write_bytes(hashlib.blake2b(b"SHA256SUMS.txt", digest_size=64).digest())
    signed = subprocess.run(
        [openssl, "pkeyutl", "-sign", "-rawin", "-inkey", str(key), "-in", str(message)],
        check=True,
        capture_output=True,
    ).stdout
    assert signed == ed25519.sign(seed, message.read_bytes())  # Ed25519 signatures are deterministic


def _minisign() -> str | None:
    return os.environ.get("SOLIDSEAS_MINISIGN") or shutil.which("minisign")


@pytest.mark.skipif(_minisign() is None, reason="no minisign here (set SOLIDSEAS_MINISIGN to one)")
def test_minisign_reads_what_solidseas_signs_and_the_other_way_round(tmp_path):
    tool = _minisign()
    data = tmp_path / "SHA256SUMS.txt"
    data.write_bytes(b"0" * 64 + b"  SolidSeas-Setup-1.2.3.exe\n")
    seed, key_id, public = _key()
    (tmp_path / "ours.minisig").write_bytes(
        minisign.sign(data.read_bytes(), seed, key_id, "timestamp:1 file:SHA256SUMS.txt version:1.2.3")
    )
    checked = subprocess.run(
        [tool, "-Vm", str(data), "-x", str(tmp_path / "ours.minisig"), "-P", public.to_text()],
        capture_output=True,
        text=True,
    )
    assert checked.returncode == 0, checked.stderr
    assert "version:1.2.3" in checked.stdout
    subprocess.run(
        [tool, "-G", "-W", "-f", "-p", str(tmp_path / "k.pub"), "-s", str(tmp_path / "k.key")],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            tool,
            "-S",
            "-s",
            str(tmp_path / "k.key"),
            "-m",
            str(data),
            "-t",
            "file:SHA256SUMS.txt version:1.2.3",
        ],
        check=True,
        capture_output=True,
    )
    theirs = (tmp_path / "SHA256SUMS.txt.minisig").read_bytes()
    assert minisign.verify(data.read_bytes(), theirs, (tmp_path / "k.pub").read_text()).endswith(
        "version:1.2.3"
    )


# --------------------------------------------------------------------------- the release tool
def _sign(*args, cwd=None):
    return subprocess.run(
        [sys.executable, str(SIGN), *map(str, args)], capture_output=True, text=True, cwd=cwd
    )


def test_sign_release_signs_the_release_s_own_list_for_its_version(tmp_path):
    seed, key_id, public = _key()
    pem = tmp_path / "throwaway.pem"
    pem.write_text(minisign.seed_to_pem(seed))
    sums = tmp_path / "SHA256SUMS.txt"
    listed = {"SolidSeas-Setup-1.2.3.exe": "a", "SolidSeas-Setup.exe": "b", "video-1.2.3.zip": "c"}
    sums.write_bytes("".join(f"{c * 64}  {name}\n" for name, c in listed.items()).encode())
    done = _sign(sums, "--key", pem, "--version", "1.2.3", "--key-id", minisign.key_id_text(key_id))
    assert done.returncode == 0, done.stderr
    assert "not the release signing key" in done.stdout and str(seed.hex()) not in done.stdout + done.stderr
    signature = (tmp_path / "SHA256SUMS.txt.minisig").read_bytes()
    assert (
        update.check_signed(sums.read_bytes(), signature, "1.2.3", public.to_text())["video-1.2.3.zip"]
        == "c" * 64
    )
    with pytest.raises(update.UpdateError, match="not for 1.2.4"):
        update.check_signed(sums.read_bytes(), signature, "1.2.4", public.to_text())
    assert not list(tmp_path.glob("*.tmp")), "written through a temporary name"
    # its public key, as -P takes it
    shown = _sign("--key", pem, "--key-id", minisign.key_id_text(key_id), "--public-key")
    assert shown.returncode == 0 and shown.stdout.strip() == public.to_text()
    # a raw 32-byte key file works too
    raw = tmp_path / "raw.key"
    raw.write_bytes(seed)
    assert (
        _sign(sums, "--key", raw, "--version", "1.2.3", "--key-id", minisign.key_id_text(key_id)).returncode
        == 0
    )


def test_sign_release_refuses_a_list_without_the_installer_or_another_key_without_its_id(tmp_path):
    seed, key_id, _public = _key()
    pem = tmp_path / "throwaway.pem"
    pem.write_text(minisign.seed_to_pem(seed))
    packages_only = tmp_path / "SHA256SUMS.txt"
    packages_only.write_bytes(f"{'c' * 64}  video-1.2.3.zip\n".encode())
    refused = _sign(
        packages_only, "--key", pem, "--version", "1.2.3", "--key-id", minisign.key_id_text(key_id)
    )
    assert refused.returncode == 1 and "does not name SolidSeas-Setup-1.2.3.exe" in refused.stderr
    packages_only.write_bytes(f"{'a' * 64}  SolidSeas-Setup-1.2.3.exe\n".encode())
    refused = _sign(packages_only, "--key", pem, "--version", "1.2.3")
    assert refused.returncode == 1 and "not the release signing key" in refused.stderr
    refused = _sign(
        packages_only, "--key", pem, "--version", "v1.2.3", "--key-id", minisign.key_id_text(key_id)
    )
    assert refused.returncode == 1 and "not a version" in refused.stderr
    packages_only.write_bytes(b"not a list\n")
    refused = _sign(
        packages_only, "--key", pem, "--version", "1.2.3", "--key-id", minisign.key_id_text(key_id)
    )
    assert refused.returncode == 1
    assert not (tmp_path / "SHA256SUMS.txt.minisig").exists()
