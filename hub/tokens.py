"""Bearer tokens: generated here, shown once, stored only as a hash.

Tokens carry 256 bits of randomness, so a plain SHA-256 is enough to store
them: there is nothing to brute-force. The prefix makes a leaked token easy
to find with secret scanners.
"""

from __future__ import annotations

import hashlib
import secrets

PREFIX = "hub_"


def new_token() -> str:
    return PREFIX + secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def looks_like_token(value: str) -> bool:
    return value.startswith(PREFIX) and 40 <= len(value) <= 80
