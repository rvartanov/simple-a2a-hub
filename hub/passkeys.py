"""Passkeys for people (WebAuthn), with the py_webauthn library.

A person adds a passkey while signed in, and from then on signs in with it
instead of pasting a token. Agents and MCP clients keep bearer tokens.

- The site name (RP ID) and the expected origin come from the hub's public
  URL, so a passkey works on that address only.
- Each passkey gets its own token row (a random secret that is never shown).
  A browser session started with the passkey is bound to that token, so
  removing the passkey revokes the token and ends its sessions.
- A challenge is single use: stored as SHA-256, valid for five minutes, and
  deleted as soon as an answer names it, also when the check then fails. A
  sign-in challenge is bound to a random value in a cookie of the browser
  that asked for it.
- Recovery when every passkey is lost: the operator makes a secret sign-in
  link on the machine (``hub link NAME``), then the person adds a new passkey.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import UTC, timedelta
from typing import Any
from urllib.parse import urlsplit

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import (
    base64url_to_bytes,
    bytes_to_base64url,
    parse_authentication_credential_json,
    parse_client_data_json,
    parse_registration_credential_json,
)
from webauthn.helpers.cose import COSEAlgorithmIdentifier
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from hub.model import Kind, Participant
from hub.service import Forbidden, Hub, Invalid, NotFound, _new_id, _now
from hub.tokens import token_hash

CHALLENGE_MINUTES = 5
NAME_MAX = 60
MAX_PER_PERSON = 10
CREDENTIAL_MAX = 20_000  # a real answer is a few kB
OPEN_CHALLENGES_MAX = 1000  # unanswered challenges at once, for everyone together
ALGORITHMS = [
    COSEAlgorithmIdentifier.ECDSA_SHA_256,
    COSEAlgorithmIdentifier.EDDSA,
    COSEAlgorithmIdentifier.RSASSA_PKCS1_v1_5_SHA_256,
]
LOGIN, REGISTER = "login", "register"


class PasskeyFailed(Forbidden):
    """The device's answer does not check out. No details go out."""

    def __init__(self) -> None:
        super().__init__("the passkey could not be checked")


def _site(public_url: str | None) -> tuple[str, str]:
    """(RP ID, origin) from the hub's public https address."""
    if not public_url or not public_url.startswith("https://"):
        raise NotFound("passkeys need the hub's public https address")
    parts = urlsplit(public_url)
    return (parts.hostname or "").lower(), f"{parts.scheme}://{parts.netloc}".lower()


def _hash(value: bytes | str) -> str:
    data = value.encode() if isinstance(value, str) else value
    return hashlib.sha256(data).hexdigest()


def _expires(hub: Hub) -> str:
    return (
        (hub.clock() + timedelta(minutes=CHALLENGE_MINUTES))
        .astimezone(UTC)
        .strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )


def _new_challenge(hub: Hub, purpose: str, pid: str | None, binding: str | None) -> bytes:
    challenge = secrets.token_bytes(32)
    with hub._tx() as c:
        c.execute("DELETE FROM passkey_challenge WHERE expires_at < ?", (_now(hub.clock),))
        (open_now,) = c.execute("SELECT COUNT(*) FROM passkey_challenge").fetchone()
        if open_now >= OPEN_CHALLENGES_MAX:
            raise Invalid("too many passkey requests at once; try again in a few minutes")
        c.execute(
            "INSERT INTO passkey_challenge (hash, purpose, participant, binding, expires_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (_hash(challenge), purpose, pid, _hash(binding) if binding else None, _expires(hub)),
        )
    return challenge


def _take_challenge(
    hub: Hub, client_data: bytes, purpose: str, pid: str | None, binding: str | None
) -> bytes:
    """The challenge in the answer, if it is ours, still valid and for this
    purpose (and person, or browser). Always deleted once found."""
    try:
        challenge = parse_client_data_json(client_data).challenge
    except (WebAuthnException, ValueError, KeyError, TypeError):
        raise PasskeyFailed from None
    with hub._tx() as c:
        row = c.execute(
            "SELECT * FROM passkey_challenge WHERE hash = ?", (_hash(challenge),)
        ).fetchone()
        if row is None:
            raise PasskeyFailed
        gone = c.execute("DELETE FROM passkey_challenge WHERE hash = ?", (row["hash"],)).rowcount
    if (
        gone != 1
        or row["purpose"] != purpose
        or row["expires_at"] < _now(hub.clock)
        or (purpose == REGISTER and (pid is None or row["participant"] != pid))
        or (purpose == LOGIN and (not binding or row["binding"] != _hash(binding)))
    ):
        raise PasskeyFailed
    return challenge


def _check_size(credential: Any) -> str:
    text = credential if isinstance(credential, str) else json.dumps(credential)
    if len(text) > CREDENTIAL_MAX:
        raise Invalid("credential too large")
    return text


def _person(actor: Participant) -> None:
    if actor.kind is not Kind.HUMAN:
        raise Forbidden("passkeys are for people; agents use tokens")
    if actor.delegated:
        raise Forbidden("not with a token given to an app")


def register_options(hub: Hub, actor: Participant, public_url: str | None) -> dict[str, Any]:
    """Options for navigator.credentials.create(): a discoverable passkey."""
    _person(actor)
    rp_id, _ = _site(public_url)
    existing = hub.conn.execute(
        "SELECT credential_id FROM passkey WHERE participant = ?", (actor.id,)
    ).fetchall()
    if len(existing) >= MAX_PER_PERSON:
        raise Invalid(f"at most {MAX_PER_PERSON} passkeys per person")
    challenge = _new_challenge(hub, REGISTER, actor.id, None)
    options = generate_registration_options(
        rp_id=rp_id,
        rp_name="Hub",
        user_id=actor.id.encode(),
        user_name=actor.name,
        user_display_name=actor.name,
        challenge=challenge,
        timeout=CHALLENGE_MINUTES * 60 * 1000,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        supported_pub_key_algs=ALGORITHMS,
        exclude_credentials=[
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(r["credential_id"]))
            for r in existing
        ],
    )
    out: dict[str, Any] = json.loads(options_to_json(options))
    return out


def register(
    hub: Hub, actor: Participant, public_url: str | None, credential: Any, name: str
) -> dict[str, Any]:
    """Check the device's answer and keep the passkey."""
    _person(actor)
    rp_id, origin = _site(public_url)
    name = (name or "").strip()[:NAME_MAX] or "Passkey"
    text = _check_size(credential)
    try:
        parsed = parse_registration_credential_json(text)
    except (WebAuthnException, ValueError, KeyError, TypeError):
        raise PasskeyFailed from None
    challenge = _take_challenge(hub, parsed.response.client_data_json, REGISTER, actor.id, None)
    try:
        checked = verify_registration_response(
            credential=parsed,
            expected_challenge=challenge,
            expected_rp_id=rp_id,
            expected_origin=origin,
            require_user_verification=True,
            supported_pub_key_algs=ALGORITHMS,
        )
    except WebAuthnException:
        raise PasskeyFailed from None
    cred_id = bytes_to_base64url(checked.credential_id)
    pk_id = _new_id("pk")
    tok_id = _new_id("t")
    now = _now(hub.clock)
    with hub._tx() as c:
        if c.execute("SELECT 1 FROM passkey WHERE credential_id = ?", (cred_id,)).fetchone():
            raise Invalid("this passkey is already added")
        (count,) = c.execute(
            "SELECT COUNT(*) FROM passkey WHERE participant = ?", (actor.id,)
        ).fetchone()
        if count >= MAX_PER_PERSON:
            raise Invalid(f"at most {MAX_PER_PERSON} passkeys per person")
        # The passkey's own token: a secret nobody ever sees, only its hash.
        c.execute(
            "INSERT INTO token (id, participant, hash, label, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, NULL)",
            (tok_id, actor.id, token_hash(secrets.token_urlsafe(32)), f"passkey: {name}", now),
        )
        c.execute(
            "INSERT INTO passkey (id, participant, credential_id, public_key, sign_count,"
            " name, token, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (pk_id, actor.id, cred_id, checked.credential_public_key, checked.sign_count,
             name, tok_id, now),
        )  # fmt: skip
        hub._audit(actor, "passkey.add", pk_id, name)
    return {"id": pk_id, "name": name, "created_at": now}


def login_options(hub: Hub, public_url: str | None) -> tuple[dict[str, Any], str]:
    """Options for navigator.credentials.get() and the browser binding value."""
    rp_id, _ = _site(public_url)
    binding = secrets.token_urlsafe(32)
    challenge = _new_challenge(hub, LOGIN, None, binding)
    options = generate_authentication_options(
        rp_id=rp_id,
        challenge=challenge,
        timeout=CHALLENGE_MINUTES * 60 * 1000,
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    out: dict[str, Any] = json.loads(options_to_json(options))
    return out, binding


def login(
    hub: Hub, public_url: str | None, credential: Any, binding: str | None
) -> tuple[str, Participant]:
    """Check a sign-in answer; returns (session id, participant)."""
    rp_id, origin = _site(public_url)
    text = _check_size(credential)
    try:
        parsed = parse_authentication_credential_json(text)
    except (WebAuthnException, ValueError, KeyError, TypeError):
        raise PasskeyFailed from None
    challenge = _take_challenge(hub, parsed.response.client_data_json, LOGIN, None, binding)
    row = hub.conn.execute(
        "SELECT * FROM passkey WHERE credential_id = ?", (bytes_to_base64url(parsed.raw_id),)
    ).fetchone()
    if row is None:
        raise PasskeyFailed
    try:
        checked = verify_authentication_response(
            credential=parsed,
            expected_challenge=challenge,
            expected_rp_id=rp_id,
            expected_origin=origin,
            credential_public_key=row["public_key"],
            credential_current_sign_count=row["sign_count"],
            require_user_verification=True,
        )
    except WebAuthnException:
        raise PasskeyFailed from None
    handle = parsed.response.user_handle
    if handle is not None and handle != row["participant"].encode():
        raise PasskeyFailed
    with hub._tx() as c:
        # Only if nobody signed in with this passkey meanwhile: the counter we
        # checked against must still be the stored one (clone detection).
        moved = c.execute(
            "UPDATE passkey SET sign_count = ?, last_used_at = ? WHERE id = ? AND sign_count = ?",
            (checked.new_sign_count, _now(hub.clock), row["id"], row["sign_count"]),
        ).rowcount
    if moved != 1:
        raise PasskeyFailed
    sid, actor = hub.start_session_for_token(row["token"])
    return sid, actor


def list_own(hub: Hub, actor: Participant) -> list[dict[str, Any]]:
    _person(actor)
    rows = hub.conn.execute(
        "SELECT id, name, created_at, last_used_at FROM passkey WHERE participant = ?"
        " ORDER BY created_at",
        (actor.id,),
    ).fetchall()
    return [dict(r) for r in rows]


def remove(hub: Hub, actor: Participant, pk_id: str) -> dict[str, Any]:
    """Remove one of your own passkeys: its token is revoked, its sessions end."""
    _person(actor)
    row = hub.conn.execute(
        "SELECT * FROM passkey WHERE id = ? AND participant = ?", (pk_id, actor.id)
    ).fetchone()
    if row is None:
        raise NotFound("no such passkey")
    now = _now(hub.clock)
    with hub._tx() as c:
        c.execute("UPDATE token SET revoked_at = ? WHERE id = ?", (now, row["token"]))
        c.execute(
            "UPDATE web_session SET ended_at = ? WHERE token = ? AND ended_at IS NULL",
            (now, row["token"]),
        )
        c.execute("DELETE FROM passkey WHERE id = ?", (pk_id,))
        hub._audit(actor, "passkey.remove", pk_id, row["name"])
    return {"ok": True}
