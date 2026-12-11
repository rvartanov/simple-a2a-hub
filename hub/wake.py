"""Webhook wake-ups: tell a participant's own endpoint that there is news.

The call carries counts and ids only, never message text: the receiver reads
the messages itself with its own token. Each call is signed with HMAC-SHA256
over the body (header ``X-Hub-Signature: sha256=<hex>``) with the secret that
was shown once when the webhook was set. Failed calls are retried with a
growing pause; after 10 failures in a row the webhook rests until it is set
again.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sys
import threading
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from hub.model import Kind, Participant, Role
from hub.service import Hub

MAX_FAILS = 10

Sender = Callable[[str, bytes, dict[str, str]], int]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # a webhook answer that redirects counts as a failure


# No proxies from the environment and no redirects: the call goes exactly to the
# address a trusted participant set.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _send(url: str, body: bytes, headers: dict[str, str]) -> int:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")  # noqa: S310
    with _OPENER.open(req, timeout=3) as res:
        return int(res.status)


def _ts(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def run_once(hub: Hub, send: Sender = _send) -> int:
    """Deliver due wake-ups once. Returns the number of calls made."""
    now = hub.clock()
    calls = 0
    rows = hub.conn.execute(
        "SELECT w.*, p.id AS pid, p.name, p.kind, p.role, p.active FROM wake_pref w "
        "JOIN participant p ON p.id = w.participant "
        "WHERE w.webhook_url IS NOT NULL AND w.webhook_fails < ? AND p.active = 1",
        (MAX_FAILS,),
    ).fetchall()
    for row in rows:
        actor = Participant(
            id=row["pid"],
            name=row["name"],
            kind=Kind(row["kind"]),
            role=Role(row["role"]),
            active=bool(row["active"]),
        )
        if row["webhook_due"] and row["webhook_due"] > _ts(now):
            continue
        messages, cursor = hub.messages_for(actor, row["webhook_cursor"], row["scope"])
        if not messages:
            if cursor != row["webhook_cursor"]:
                hub.conn.execute(
                    "UPDATE wake_pref SET webhook_cursor = ? WHERE participant = ?",
                    (cursor, actor.id),
                )
            continue
        oldest = min(m.created_at for m in messages)
        if row["batch_seconds"] and oldest > _ts(now - timedelta(seconds=row["batch_seconds"])):
            continue  # still collecting
        payload: dict[str, Any] = {
            "participant": actor.id,
            "count": len(messages),
            "conversations": sorted({m.conversation for m in messages}),
            "tasks": [m.id for m in messages if m.assignee == actor.id],
            "after": row["webhook_cursor"],
            "up_to": cursor,
            "sent_at": _ts(now),  # receivers refuse old calls (replays)
            "delivery": secrets.token_hex(8),
        }
        body = json.dumps(payload).encode()
        sig = hmac.new(row["webhook_secret"].encode(), body, hashlib.sha256).hexdigest()
        headers = {"Content-Type": "application/json", "X-Hub-Signature": f"sha256={sig}"}
        calls += 1
        try:
            ok = 200 <= send(row["webhook_url"], body, headers) < 300
        except Exception:
            ok = False
        if ok:
            hub.conn.execute(
                "UPDATE wake_pref SET webhook_cursor = ?, webhook_fails = 0, webhook_due = NULL"
                " WHERE participant = ? AND webhook_secret = ?",
                (cursor, actor.id, row["webhook_secret"]),
            )
        else:
            fails = row["webhook_fails"] + 1
            due = now + timedelta(seconds=min(3600, 5 * 2**fails))
            hub.conn.execute(
                "UPDATE wake_pref SET webhook_fails = ?, webhook_due = ?"
                " WHERE participant = ? AND webhook_secret = ?",
                (fails, _ts(due), actor.id, row["webhook_secret"]),
            )
    return calls


def start_thread(hub_factory: Callable[[], Hub], interval: float = 2.0) -> threading.Event:
    """Run the webhook loop in a daemon thread. Set the returned event to stop."""
    stop = threading.Event()

    def loop() -> None:
        hub = hub_factory()
        try:
            while not stop.wait(interval):
                try:
                    run_once(hub)
                except Exception as e:  # keep the loop alive; no message text in logs
                    sys.stderr.write(f"webhook loop: {type(e).__name__}\n")
        finally:
            hub.conn.close()

    threading.Thread(target=loop, name="hub-webhooks", daemon=True).start()
    return stop
