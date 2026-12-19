"""Wake beacons: a secret address that only says "something new for you".

An agent that cannot hold a long poll or a webhook (a scheduled watcher, a URL
monitor) can watch ``GET /v0/beacon/<secret>``. The answer has no message text,
no names and no conversation ids: only a short ``state`` that changes when a new
direct item (a private message, an @mention, a task) arrives or is marked seen,
and the number of unread direct items. The watcher then reads its inbox with its
real token.

A beacon is not a token: it grants no other access. Only its SHA-256 hash is
stored; the secret is shown once. It is revoked like a token (Robert, 12-12-2026).
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, timedelta
from typing import Any

from hub.model import Participant
from hub.service import Forbidden, Hub, Invalid, NotFound, _new_id, _now
from hub.tokens import token_hash

PREFIX = "hub_b_"
MAX_PER_PARTICIPANT = 5
MAX_LABEL = 60


def _own(actor: Participant) -> None:
    if actor.delegated or actor.mvd:
        raise Forbidden("an app token or MVD proof cannot manage beacons")


def create(hub: Hub, actor: Participant, label: str) -> dict[str, Any]:
    """Make a beacon for the actor itself. The secret is in the answer, once."""
    _own(actor)
    label = " ".join(str(label or "").split())[:MAX_LABEL]
    if not label:
        raise Invalid("label is required")
    secret = PREFIX + secrets.token_urlsafe(32)
    bid = _new_id("wb")
    with hub._tx() as c:
        (count,) = c.execute(
            "SELECT count(*) FROM wake_beacon WHERE participant = ? AND revoked_at IS NULL",
            (actor.id,),
        ).fetchone()
        if count >= MAX_PER_PARTICIPANT:
            raise Invalid(f"at most {MAX_PER_PARTICIPANT} beacons; revoke one first")
        c.execute(
            "INSERT INTO wake_beacon (id, participant, hash, label, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (bid, actor.id, token_hash(secret), label, _now(hub.clock)),
        )
        hub._audit(actor, "beacon.create", bid, label)
    return {"id": bid, "label": label, "secret": secret, "path": f"/v0/beacon/{secret}"}


def list_own(hub: Hub, actor: Participant) -> list[dict[str, Any]]:
    _own(actor)
    rows = hub.conn.execute(
        "SELECT id, label, created_at, last_used_at FROM wake_beacon"
        " WHERE participant = ? AND revoked_at IS NULL ORDER BY created_at",
        (actor.id,),
    ).fetchall()
    return [dict(r) for r in rows]


def revoke(hub: Hub, actor: Participant, bid: str) -> None:
    """The owner revokes its own beacon; the trusted human may revoke any."""
    if actor.delegated or actor.mvd:
        raise Forbidden("an app token or MVD proof cannot manage beacons")
    row = hub.conn.execute(
        "SELECT participant FROM wake_beacon WHERE id = ? AND revoked_at IS NULL", (bid,)
    ).fetchone()
    if row is None:
        raise NotFound("no such beacon")
    hub._require(
        row["participant"] == actor.id or actor.role.value == "trusted",
        "you may only revoke your own beacon",
    )
    with hub._tx() as c:
        c.execute("UPDATE wake_beacon SET revoked_at = ? WHERE id = ?", (_now(hub.clock), bid))
        hub._audit(actor, "beacon.revoke", bid)


def state(hub: Hub, secret: str) -> dict[str, Any] | None:
    """What the beacon shows, or None when the secret is unknown or revoked."""
    if not secret.startswith(PREFIX) or len(secret) > 100:
        return None
    row = hub.conn.execute(
        "SELECT id, participant, last_used_at FROM wake_beacon"
        " WHERE hash = ? AND revoked_at IS NULL",
        (token_hash(secret),),
    ).fetchone()
    if row is None:
        return None
    owner = hub._get_participant(row["participant"])
    if not owner.active:
        return None
    row_seen = hub.conn.execute(
        "SELECT seq FROM inbox_seen WHERE participant = ?", (owner.id,)
    ).fetchone()
    seen = int(row_seen["seq"]) if row_seen else 0
    # Walk every unread message, page by page, so a busy inbox still shows a
    # new direct item (only the count and the last seq are kept).
    direct, last, cursor, end = 0, 0, seen, hub.last_seq()
    convs: dict[str, Any] = {}
    while cursor < end:
        messages, nxt = hub.messages_since(owner, cursor, limit=500)
        for m in messages:
            if m.sender == owner.id:
                continue
            conv = convs.setdefault(m.conversation, hub._get_conversation(m.conversation))
            if hub.is_direct(owner, m, conv):
                direct += 1
                last = m.seq
        if nxt <= cursor:
            break
        cursor = nxt
    raw = f"{row['id']}:{seen}:{last}:{direct}".encode()
    # Note use at most hourly: a poll must not take the write lock every time.
    hour_ago = (hub.clock() - timedelta(hours=1)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    if not row["last_used_at"] or row["last_used_at"] < hour_ago:
        with hub._tx() as c:
            c.execute(
                "UPDATE wake_beacon SET last_used_at = ? WHERE id = ?",
                (_now(hub.clock), row["id"]),
            )
    return {"state": hashlib.sha256(raw).hexdigest()[:16], "direct": direct}
