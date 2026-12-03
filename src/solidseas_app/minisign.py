"""minisign signatures (https://jedisct1.github.io/minisign/), read and written in pure Python.

SolidSeas signs each release's ``SHA256SUMS.txt`` in minisign's format, so that the
updater can check it with the key it carries (:mod:`.update`) and anyone can check it with
the minisign tool itself::

    minisign -Vm SHA256SUMS.txt -P RWR1Ur6NPuYZuINMPMkC7yvJ4inX2oRGKVUF+neRziUXtMt6eQyDYpYG

The formats, as minisign writes them:

* A **public key** is the base64 of ``Ed`` (the signature algorithm), its 8-byte key id and
  the 32-byte Ed25519 public key. minisign shows the key id as the hexadecimal of those 8
  bytes read as a little-endian number.
* A **signature file** (``<file>.minisig``) has four lines: ``untrusted comment: ...``; the
  base64 of the algorithm, the key id and the 64-byte signature; ``trusted comment: ...``;
  and the base64 of the global signature. With the algorithm ``ED`` (prehashed, what
  minisign writes by default and the only one :func:`verify` takes) the signature is of the
  BLAKE2b-512 hash of the file; with ``Ed`` (legacy) it is of the file itself. The global
  signature is of the signature followed by the trusted comment's text, so the trusted
  comment cannot be changed without the key. The untrusted comment is not signed and is
  never read for anything.

SolidSeas' trusted comments are ``key:value`` fields separated by spaces, such as
``timestamp:1764720000 file:SHA256SUMS.txt version:0.2.620`` (:func:`trusted_fields`).

Ed25519 itself is :mod:`.ed25519`. Signing (:func:`sign`) is for the release tool,
``scripts/sign-release.py``; the viewer only verifies. :func:`seed_from_pem` reads the
private key from a PKCS#8 PEM file as ``openssl genpkey -algorithm ed25519`` writes it.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
from dataclasses import dataclass

from . import ed25519

LEGACY = b"Ed"  # the signature is of the file itself
PREHASHED = b"ED"  # the signature is of the file's BLAKE2b-512 hash
KEY_ALGORITHM = b"Ed"
UNTRUSTED_PREFIX = "untrusted comment: "
TRUSTED_PREFIX = "trusted comment: "
MAX_UNTRUSTED = 1024
MAX_TRUSTED = 8192
MAX_SIGNATURE_FILE = 16 * 1024
_FIELD = re.compile(r"([a-z][a-z0-9_-]{0,31}):(\S{1,256})")
# PKCS#8 for an Ed25519 key (RFC 8410), before its 32-byte private key: SEQUENCE, version 0,
# the algorithm 1.3.101.112, then the key as an OCTET STRING inside an OCTET STRING.
_PKCS8_PREFIX = bytes.fromhex("302e020100300506032b657004220420")


class SignatureError(ValueError):
    """A key, a signature file or a signature that is refused, with the reason in words."""


def _b64(text: str, what: str) -> bytes:
    try:
        return base64.b64decode(text.strip(), validate=True)
    except (binascii.Error, ValueError):
        raise SignatureError(f"the {what} is not base64") from None


def key_id_text(key_id: bytes) -> str:
    """A key id as minisign shows it: its 8 bytes as a little-endian number, in hexadecimal."""
    return key_id[::-1].hex().upper()


def key_id_bytes(text: str) -> bytes:
    """The 8 bytes of a key id written as minisign shows it (``B819E63E8DBE5275``)."""
    cleaned = text.strip()
    if not re.fullmatch(r"[0-9A-Fa-f]{16}", cleaned):
        raise SignatureError(f"{cleaned[:20]!r} is not a key id (16 hexadecimal digits)")
    return bytes.fromhex(cleaned)[::-1]


@dataclass(frozen=True)
class PublicKey:
    """A minisign public key: its 8-byte key id, as stored, and its 32-byte Ed25519 key."""

    key_id: bytes
    key: bytes

    @property
    def id_text(self) -> str:
        return key_id_text(self.key_id)

    def to_text(self) -> str:
        """The key as minisign writes it, the text ``-P`` takes."""
        return base64.b64encode(KEY_ALGORITHM + self.key_id + self.key).decode("ascii")

    @classmethod
    def parse(cls, text: str) -> PublicKey:
        """The key in ``text``: the base64 alone, or a ``.pub`` file's two lines."""
        lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
        if len(lines) == 2 and lines[0].startswith(UNTRUSTED_PREFIX):
            lines = lines[1:]
        if len(lines) != 1:
            raise SignatureError("a public key is one line of base64")
        raw = _b64(lines[0], "public key")
        if len(raw) != 42 or raw[:2] != KEY_ALGORITHM:
            raise SignatureError("this is not a minisign public key")
        return cls(raw[2:10], raw[10:])


@dataclass(frozen=True)
class Signature:
    """A signature file's parts: ``algorithm`` (:data:`PREHASHED` or :data:`LEGACY`),
    ``key_id``, the 64-byte ``signature``, the ``trusted_comment`` and the 64-byte
    ``global_signature``. The untrusted comment is kept only to write the file again."""

    algorithm: bytes
    key_id: bytes
    signature: bytes
    trusted_comment: str
    global_signature: bytes
    untrusted_comment: str = "signature from minisign secret key"

    def to_bytes(self) -> bytes:
        """The signature file, four lines each ending in LF, as minisign writes it."""
        body = base64.b64encode(self.algorithm + self.key_id + self.signature).decode("ascii")
        glob = base64.b64encode(self.global_signature).decode("ascii")
        text = (
            f"{UNTRUSTED_PREFIX}{self.untrusted_comment}\n{body}\n"
            f"{TRUSTED_PREFIX}{self.trusted_comment}\n{glob}\n"
        )
        return text.encode("utf-8")

    @classmethod
    def parse(cls, data: bytes) -> Signature:
        """The signature file ``data``, checked for its form (not yet for its signature)."""
        if len(data) > MAX_SIGNATURE_FILE:
            raise SignatureError("the signature file is larger than a signature file is")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise SignatureError("the signature file is not text") from None
        lines = text.split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        lines = [line.removesuffix("\r") for line in lines]
        if len(lines) != 4:
            raise SignatureError("a signature file has four lines")
        untrusted, body, trusted, glob = lines
        if not untrusted.startswith(UNTRUSTED_PREFIX):
            raise SignatureError(f"the signature file's first line does not start {UNTRUSTED_PREFIX!r}")
        if not trusted.startswith(TRUSTED_PREFIX):
            raise SignatureError(f"the signature file's third line does not start {TRUSTED_PREFIX!r}")
        comment = trusted[len(TRUSTED_PREFIX) :]
        if len(comment.encode("utf-8")) > MAX_TRUSTED or any(ord(c) < 32 for c in comment):
            raise SignatureError("the trusted comment is not one line of text")
        raw = _b64(body, "signature")
        if len(raw) != 74:
            raise SignatureError("the signature is not a minisign signature")
        if raw[:2] not in (PREHASHED, LEGACY):
            raise SignatureError("the signature's algorithm is not one minisign uses")
        global_signature = _b64(glob, "global signature")
        if len(global_signature) != ed25519.SIGNATURE_BYTES:
            raise SignatureError("the global signature is not an Ed25519 signature")
        return cls(
            raw[:2], raw[2:10], raw[10:], comment, global_signature, untrusted[len(UNTRUSTED_PREFIX) :]
        )


def _message(data: bytes, algorithm: bytes) -> bytes:
    return hashlib.blake2b(data, digest_size=64).digest() if algorithm == PREHASHED else data


def verify(data: bytes, signature: bytes | Signature, key: PublicKey | str) -> str:
    """Check ``signature`` (a ``.minisig`` file's bytes) of ``data`` against ``key``, as
    minisign does, and return its trusted comment. :class:`SignatureError` says why it is
    refused: not prehashed (``ED``), signed with another key, not a signature of ``data``,
    or a trusted comment changed after signing."""
    sig = signature if isinstance(signature, Signature) else Signature.parse(signature)
    key = key if isinstance(key, PublicKey) else PublicKey.parse(key)
    if sig.algorithm != PREHASHED:
        raise SignatureError("the signature is minisign's legacy kind; SolidSeas takes only prehashed ones")
    if sig.key_id != key.key_id:
        raise SignatureError(
            f"the file is signed with the key {key_id_text(sig.key_id)}, not the release key {key.id_text}"
        )
    if not ed25519.verify(key.key, _message(data, sig.algorithm), sig.signature):
        raise SignatureError(
            "the signature does not match the file: it was changed or signed by someone else"
        )
    if not ed25519.verify(key.key, sig.signature + sig.trusted_comment.encode("utf-8"), sig.global_signature):
        raise SignatureError("the signature's trusted comment was changed after it was signed")
    return sig.trusted_comment


def sign(
    data: bytes,
    seed: bytes,
    key_id: bytes,
    trusted_comment: str,
    *,
    untrusted_comment: str = "signature from minisign secret key",
) -> bytes:
    """A prehashed (``ED``) signature file of ``data`` with the private key ``seed`` (32
    bytes) and the 8-byte ``key_id``, carrying ``trusted_comment``."""
    if len(key_id) != 8:
        raise SignatureError("a key id is 8 bytes")
    for what, text, most in (
        ("trusted", trusted_comment, MAX_TRUSTED),
        ("untrusted", untrusted_comment, MAX_UNTRUSTED),
    ):
        if len(text.encode("utf-8")) > most or any(ord(c) < 32 for c in text):
            raise SignatureError(f"the {what} comment is not one line of at most {most} bytes")
    signature = ed25519.sign(seed, _message(data, PREHASHED))
    glob = ed25519.sign(seed, signature + trusted_comment.encode("utf-8"))
    return Signature(PREHASHED, key_id, signature, trusted_comment, glob, untrusted_comment).to_bytes()


def public_key_of(seed: bytes, key_id: bytes) -> PublicKey:
    return PublicKey(key_id, ed25519.public_key(seed))


def trusted_fields(comment: str) -> dict[str, str]:
    """The ``key:value`` fields of a trusted comment, separated by spaces or tabs. A word that
    is not a field, or a key given twice, refuses the whole comment: what it says must not be
    open to two readings."""
    fields: dict[str, str] = {}
    for word in comment.split():
        m = _FIELD.fullmatch(word)
        if m is None:
            raise SignatureError(f"the trusted comment holds {word[:40]!r}, which is not a key:value field")
        if m.group(1) in fields:
            raise SignatureError(f"the trusted comment gives {m.group(1)} twice")
        fields[m.group(1)] = m.group(2)
    return fields


def seed_from_pem(text: str) -> bytes:
    """The 32-byte private key in a PKCS#8 PEM file, as ``openssl genpkey -algorithm
    ed25519`` writes it (``-----BEGIN PRIVATE KEY-----``). An encrypted key is refused."""
    m = re.search(r"-----BEGIN PRIVATE KEY-----(.*?)-----END PRIVATE KEY-----", text, re.S)
    if m is None:
        if "ENCRYPTED PRIVATE KEY" in text:
            raise SignatureError("the key file is encrypted; write it unencrypted for signing")
        raise SignatureError("the key file is not a PEM private key")
    der = _b64("".join(m.group(1).split()), "PEM key")
    if len(der) != len(_PKCS8_PREFIX) + 32 or not der.startswith(_PKCS8_PREFIX):
        raise SignatureError("the key file does not hold an Ed25519 private key")
    return der[len(_PKCS8_PREFIX) :]


def seed_to_pem(seed: bytes) -> str:
    """``seed`` as a PKCS#8 PEM file, the form :func:`seed_from_pem` reads (for tests)."""
    if len(seed) != ed25519.KEY_BYTES:
        raise SignatureError("an Ed25519 private key is 32 bytes")
    body = base64.b64encode(_PKCS8_PREFIX + seed).decode("ascii")
    return f"-----BEGIN PRIVATE KEY-----\n{body}\n-----END PRIVATE KEY-----\n"


__all__ = [
    "LEGACY",
    "PREHASHED",
    "PublicKey",
    "Signature",
    "SignatureError",
    "key_id_bytes",
    "key_id_text",
    "public_key_of",
    "seed_from_pem",
    "seed_to_pem",
    "sign",
    "trusted_fields",
    "verify",
]
