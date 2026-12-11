"""Checks that keep secrets and personal identifiers out of shared text.

The hub stores handbook pages forever, so a slip cannot be cleaned up later.
Values that must stay private are written as placeholders such as ``{{lan}}``.
"""

from __future__ import annotations

import re

_EXAMPLE_DOMAINS = ("example.com", "example.org", "example.net", "users.noreply.github.com")

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("a private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("a hub token", re.compile(r"\bhub_[A-Za-z0-9_-]{20,}")),
    (
        "an API key",
        re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})"),
    ),
    ("a tailnet name", re.compile(r"\b[a-z0-9-]+\.ts\.net\b", re.I)),
    ("an IP address", re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")),
]
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
# Loopback, any-address and well-known public resolvers are not private.
_SAFE_IPS = ("127.0.0.1", "0.0.0.0", "1.1.1.1", "1.0.0.1", "8.8.8.8", "8.8.4.4", "9.9.9.9")  # noqa: S104 - text, not a bind address


def findings(text: str) -> list[str]:
    """What in ``text`` looks like a secret or a private identifier."""
    found: list[str] = []
    for label, pattern in _PATTERNS:
        for m in pattern.finditer(text):
            if label == "an IP address" and (m.group(0) in _SAFE_IPS or _version_like(text, m)):
                continue
            found.append(label)
            break
    for m in _EMAIL.finditer(text):
        if not m.group(1).lower().endswith(_EXAMPLE_DOMAINS):
            found.append("an e-mail address")
            break
    return found


def _version_like(text: str, m: re.Match[str]) -> bool:
    # "v1.2.3.4" or "version 1.2.3.4" is a version, not an address.
    before = text[max(0, m.start() - 8) : m.start()].lower()
    return before.endswith(("v", "version ", "versie "))
