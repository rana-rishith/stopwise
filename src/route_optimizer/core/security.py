"""Password hashing and API tokens.

SEC-2: passwords are stored only as salted hashes from a memory-hard
algorithm. scrypt (RFC 7914) from Python's standard library is used, so no
native extension has to be compiled on Windows.

Keywords and short forms used in this file
------------------------------------------
scrypt       : memory-hard password hashing algorithm (SEC-2)
salt         : random bytes mixed into a hash so equal passwords hash differently
bearer token : signed token sent as 'Authorization: Bearer <token>' by API clients
POD          : proof of delivery - recipient name, signature, photos, GPS position
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

ALGO = "scrypt"
N, R, P = 2**14, 8, 1  # ~16 MB of memory per hash


def hash_password(password: str, n: int = N) -> str:
    """Salted scrypt hash, stored as 'scrypt$N$r$p$salt$digest' (SEC-2)."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=R, p=P, maxmem=128 * 1024 * 1024, dklen=32)
    return "$".join([ALGO, str(n), str(R), str(P), base64.b64encode(salt).decode(), base64.b64encode(digest).decode()])


def verify_password(password: str, stored: str) -> bool:
    """Constant-time check of a password against a stored hash."""
    try:
        algo, n, r, p, salt_b64, digest_b64 = stored.split("$")
        if algo != ALGO:
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=base64.b64decode(salt_b64),
            n=int(n),
            r=int(r),
            p=int(p),
            maxmem=128 * 1024 * 1024,
            dklen=32,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, base64.b64decode(digest_b64))


def fingerprint(password_hash: str) -> str:
    """Short value that changes when the password changes (SEC-4)."""
    return hashlib.sha256(password_hash.encode()).hexdigest()[:16]


class TokenSigner:
    """Signed, expiring tokens for API bearer auth (SRS 3.4) and for
    time-limited proof-of-delivery file URLs (SEC-7)."""

    def __init__(self, secret: str):
        """Use the app secret for signing."""
        self.secret = secret

    def _s(self, salt: str) -> URLSafeTimedSerializer:
        """Serializer for one purpose (the salt keeps token types apart)."""
        return URLSafeTimedSerializer(self.secret, salt=salt)

    def dumps(self, payload: dict, salt: str) -> str:
        """Sign a payload into a URL-safe token."""
        return self._s(salt).dumps(payload)

    def loads(self, token: str, salt: str, max_age_s: int) -> dict | None:
        """Verify a token and its age; None when invalid or expired."""
        try:
            return self._s(salt).loads(token, max_age=max_age_s)
        except (BadSignature, SignatureExpired):
            return None
