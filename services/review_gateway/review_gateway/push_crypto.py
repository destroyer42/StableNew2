"""Web Push cryptography: the gateway's VAPID key (RFC 8292) and the message encryption (RFC 8291, ``aes128gcm``).

Every primitive comes from the ``cryptography`` package; it is imported when a push is first needed, so a gateway
without it still serves everything else and reports push as unavailable. The private key is made here, on the gateway,
and is in no answer, log line or error text.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import json
import os
import secrets
import stat
import struct
import threading
from pathlib import Path

KEY_FILE = "vapid_private_key"
#: Push services ask for a contact. It names nobody: the owner's address is never sent (PHONE_NOTIFICATIONS.md).
CONTACT = "mailto:push@example.com"
TOKEN_LIFE_S = 6 * 3600
_RECORD = 4096
# NIST P-256: y^2 = x^3 - 3x + b (mod p).
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B


class PushUnavailable(Exception):
    """This gateway cannot send pushes: the package is missing, or the key file is not usable."""


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64(text: str) -> bytes:
    """Base64url without padding, strictly. Raises ``ValueError``."""

    try:
        data = base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, UnicodeError) as error:
        raise ValueError("not base64url") from error
    if b64(data) != text:
        raise ValueError("not base64url")
    return data


def is_public_point(data: bytes) -> bool:
    """An uncompressed P-256 point that lies on the curve."""

    if len(data) != 65 or data[0] != 4:
        return False
    x, y = int.from_bytes(data[1:33], "big"), int.from_bytes(data[33:], "big")
    return x < _P and y < _P and (y * y - (x * x * x - 3 * x + _B)) % _P == 0


class VapidKey:
    """The one signing key, made on first use and kept 0600 in the gateway's data directory."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._private = None

    def __repr__(self) -> str:
        return "VapidKey(...)"

    def _load(self):
        with self._lock:
            if self._private is None:
                ec = _ec()
                if not self.path.exists():
                    number = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
                    _write_new(self.path, b64(number.to_bytes(32, "big")))
                self._private = ec.derive_private_key(_read(self.path), ec.SECP256R1())
            return self._private

    def public(self) -> str:
        """The ``applicationServerKey`` a phone subscribes with."""

        return b64(_point(self._load().public_key()))

    def authorization(self, audience: str, now: float) -> str:
        """The ``Authorization`` header for one push service (``https://<host>``)."""

        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

        claims = {"aud": audience, "exp": int(now) + TOKEN_LIFE_S, "sub": CONTACT}
        signed = ".".join(
            b64(json.dumps(part, separators=(",", ":")).encode())
            for part in ({"typ": "JWT", "alg": "ES256"}, claims)
        )
        r, s = decode_dss_signature(
            self._load().sign(signed.encode(), _ec().ECDSA(hashes.SHA256()))
        )
        signature = b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
        return f"vapid t={signed}.{signature}, k={self.public()}"


def encrypt(message: bytes, p256dh: bytes, auth: bytes, *, _salt=None, _sender=None) -> bytes:
    """One ``aes128gcm`` body only that phone can read. ``_salt`` and ``_sender`` are for the RFC's test vector."""

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    ec = _ec()
    salt = _salt or secrets.token_bytes(16)
    sender = _sender or ec.generate_private_key(ec.SECP256R1())
    own = _point(sender.public_key())
    phone = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), p256dh)
    shared = sender.exchange(ec.ECDH(), phone)
    secret = _hkdf(auth, shared, b"WebPush: info\0" + p256dh + own, 32)
    key = _hkdf(salt, secret, b"Content-Encoding: aes128gcm\0", 16)
    nonce = _hkdf(salt, secret, b"Content-Encoding: nonce\0", 12)
    head = salt + struct.pack("!IB", _RECORD, len(own)) + own
    return head + AESGCM(key).encrypt(nonce, message + b"\x02", None)


def _ec():
    try:
        from cryptography.hazmat.primitives.asymmetric import ec
    except ImportError as error:
        raise PushUnavailable("the cryptography package is not installed") from error
    return ec


def _hkdf(salt: bytes, secret: bytes, info: bytes, length: int) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(secret)


def _point(public) -> bytes:
    numbers = public.public_numbers()
    return b"\x04" + numbers.x.to_bytes(32, "big") + numbers.y.to_bytes(32, "big")


def _write_new(path: Path, text: str) -> None:
    """Complete or not there: written beside it, then linked, which never replaces a key that exists."""

    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(f"{path.name}.{secrets.token_hex(8)}")
    try:
        with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        with contextlib.suppress(FileExistsError):
            os.link(draft, path)
    finally:
        draft.unlink(missing_ok=True)


def _read(path: Path) -> int:
    # Windows has no group/other permission bits; the deployment target is Linux.
    if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise PushUnavailable("the VAPID key file must be readable only by its owner")
    try:
        data = unb64(path.read_text(encoding="ascii").strip())
    except ValueError:
        data = b""
    if len(data) != 32:
        raise PushUnavailable("the VAPID key file is not a key") from None
    return int.from_bytes(data, "big")
