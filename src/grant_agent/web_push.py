"""Send one message to a phone's own browser notifications, with what Neyvia already ships.

The message is encrypted for that one browser (RFC 8291, aes128gcm) and signed with this PC's sending key (RFC 8292);
the push service in between can read neither. Only ``cryptography`` is needed, so a plain install can send.
"""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

MAX_MESSAGE_BYTES = 3900  # push services take 4096 bytes in all


def _bytes(value: str) -> bytes:
    text = str(value or "").strip()
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _text(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _point(key) -> bytes:
    from cryptography.hazmat.primitives import serialization
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _hkdf(salt: bytes, secret: bytes, info: bytes, length: int) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(secret)


def encrypt(message: bytes, p256dh: str, auth: str, *, salt: bytes | None = None, sender=None) -> bytes:
    """The request body for one browser. ``salt`` and ``sender`` are fresh for every message; only a test fixes them."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if len(message) > MAX_MESSAGE_BYTES:
        raise ValueError("This message is too long for a phone notification.")
    receiver, salt = _bytes(p256dh), salt or os.urandom(16)
    sender = sender or ec.generate_private_key(ec.SECP256R1())
    own = _point(sender)
    shared = sender.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), receiver))
    secret = _hkdf(_bytes(auth), shared, b"WebPush: info\0" + receiver + own, 32)
    key = _hkdf(salt, secret, b"Content-Encoding: aes128gcm\0", 16)
    nonce = _hkdf(salt, secret, b"Content-Encoding: nonce\0", 12)
    return salt + (4096).to_bytes(4, "big") + bytes([len(own)]) + own + AESGCM(key).encrypt(nonce, message + b"\x02", None)


def _signing_key(private_key: str):
    """The sending key as Neyvia saves it (PEM), or as other tools write it (32 bytes, base64url)."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    if private_key.startswith("-----BEGIN"):
        return load_pem_private_key(private_key.encode("utf-8"), password=None)
    return ec.derive_private_key(int.from_bytes(_bytes(private_key), "big"), ec.SECP256R1())


def authorization(endpoint: str, private_key: str, subject: str) -> str:
    """The signed line that tells the push service this PC may send to this browser, for twelve hours."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    key, address = _signing_key(private_key), urlsplit(endpoint)
    claims = {"aud": f"{address.scheme}://{address.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": subject}
    body = ".".join(_text(json.dumps(part, separators=(",", ":")).encode()) for part in ({"typ": "JWT", "alg": "ES256"}, claims))
    r, s = decode_dss_signature(key.sign(body.encode("ascii"), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={body}.{_text(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={_text(_point(key))}"


class PushRefused(RuntimeError):
    """The push service said no; ``response.status_code`` says how (404 and 410: this browser is gone)."""

    def __init__(self, response):
        super().__init__(f"The phone's push service refused the message ({response.code}).")
        self.response = response
        response.status_code = response.code


class _StayHere(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None  # a message goes to the address the browser gave, nowhere else


def webpush(*, subscription_info: dict, data: str, vapid_private_key: str, vapid_claims: dict, ttl: int, timeout: float) -> None:
    """Same call as ``pywebpush.webpush``. Returns when the push service took the message; raises otherwise."""
    endpoint, keys = str(subscription_info.get("endpoint") or ""), subscription_info.get("keys") or {}
    if urlsplit(endpoint).scheme != "https":
        raise ValueError("A phone's push address must start with https.")
    request = urllib.request.Request(endpoint, method="POST", data=encrypt(data.encode("utf-8"), keys.get("p256dh"), keys.get("auth")), headers={
        "Authorization": authorization(endpoint, vapid_private_key, vapid_claims["sub"]),
        "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": str(ttl)})
    try:
        with urllib.request.build_opener(_StayHere()).open(request, timeout=timeout):
            return
    except urllib.error.HTTPError as refused:
        raise PushRefused(refused) from None
