"""Wake routes: each participant chooses how the hub wakes it.

Not every agent can do the same things, so a participant picks one or more
routes. Besides the routes there is always pulling: ``GET /v0/wait`` (long
poll), the SSE stream, ``GET /v0/inbox`` for hooks and timers, and the MCP
tools ``hub_wait`` and ``hub_inbox``.

Route kinds (docs/adr/0003):

- ``webhook``: a POST with JSON, signed after Standard Webhooks
  (``webhook-id``, ``webhook-timestamp``, ``webhook-signature``) and, for
  older receivers, ``X-Hub-Signature: sha256=<hex>``. The hub makes the
  secret and shows it once.
- ``hermes``: the same, plus ``X-Hub-Signature-256`` the way a Hermes
  gateway route checks GitHub-style signatures.
- ``claude-routine``: fires an Anthropic Claude Code routine
  (``/v1/claude_code/routines/{id}/fire``) with the routine's own token.
  Every call starts a new session and the API has no idempotency key, so a
  call whose outcome is unknown (time-out) is never repeated.
- ``openclaw``: ``POST /hooks/wake`` on an OpenClaw gateway with its hook token.
- ``push``: a short text to an ntfy-style push URL, for people.

A wake-up carries counts and ids only, never message text: the receiver reads
the messages itself with its own token. Each delivery has a fixed id, so a
receiver can drop a repeat. A route to a new address waits until a trusted
participant approves it, because the hub will call that address. Secrets are
never read back. Quiet hours (default 23:00-08:00 local) hold deliveries until
morning; nothing is lost, the messages stay unread in the hub.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from hub import policy
from hub.model import Kind, Participant, Role
from hub.service import Conflict, Forbidden, Hub, Invalid, NotFound, _new_id, _now

KINDS = ("webhook", "claude-routine", "openclaw", "hermes", "push")
_HUB_SECRET = ("webhook", "hermes")  # the hub makes the secret
_OWN_SECRET = ("claude-routine", "openclaw")  # the receiver's own token, required
MAX_ROUTES = 5
RETRY = (60, 300, 1800, 7200)  # then every 2 hours
PAUSE_AFTER = 15  # about a day of failures
ROUTINE_BETA = "experimental-cc-routine-2026-04-01"
_URL = re.compile(r"^https?://[^\s/@?#]+(/[^\s#]*)?$")
_ROUTINE_URL = re.compile(
    r"^https://api\.anthropic\.com/v1/claude_code/routines/[A-Za-z0-9_\-]{1,100}/fire$"
)
# Addresses the hub may call without a trusted participant's approval.
_AUTO_APPROVE = {"claude-routine": _ROUTINE_URL}
_FIELDS = {"url", "label", "scope", "batch_seconds", "quiet", "secret", "paused", "rotate_secret"}

Sender = Callable[[str, bytes, dict[str, str]], int]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # an answer that redirects counts as a failure


# No proxies from the environment and no redirects: the call goes exactly to the
# approved address.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _send(url: str, body: bytes, headers: dict[str, str]) -> int:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")  # noqa: S310
    try:
        with _OPENER.open(req, timeout=5) as res:
            return int(res.status)
    except urllib.error.HTTPError as e:
        return int(e.code)


def _ts(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# -- quiet hours -------------------------------------------------------------------


def _tz() -> tzinfo | None:
    name = os.environ.get("HUB_TZ")
    return ZoneInfo(name) if name else None  # None: the machine's own zone


def quiet_window() -> tuple[int, int]:
    """``HUB_QUIET=23-8`` (default): from 23:00 up to 08:00 local time."""
    m = re.fullmatch(r"(\d{1,2})-(\d{1,2})", os.environ.get("HUB_QUIET", "23-8"))
    if not m or int(m[1]) > 23 or int(m[2]) > 23:
        return (23, 8)
    return (int(m[1]), int(m[2]))


def is_quiet(now: datetime) -> bool:
    start, end = quiet_window()
    if start == end:
        return False
    h = now.astimezone(_tz()).hour
    if start > end:
        return h >= start or h < end
    return start <= h < end


# -- managing routes ---------------------------------------------------------------


def _public(row: sqlite3.Row, name: str | None = None) -> dict[str, Any]:
    out = {
        "id": row["id"],
        "participant": row["participant"],
        "kind": row["kind"],
        "url": row["url"],
        "label": row["label"],
        "scope": row["scope"],
        "batch_seconds": row["batch_seconds"],
        "quiet": bool(row["quiet"]),
        "status": row["status"],
        "has_secret": bool(row["secret"]),
        "failures": row["fails"],
        "last_ok": row["last_ok"],
        "last_error": row["last_error"],
        "approved_by": row["approved_by"],
        "created_at": row["created_at"],
    }
    if name is not None:
        out["participant_name"] = name
    return out


def _target(hub: Hub, actor: Participant, pid: str | None) -> Participant:
    hub._require(actor.active, "blocked")
    pid = pid or actor.id
    target = hub._get_participant(pid)
    if pid != actor.id:
        hub._require(policy.can_administer(actor), "not your wake routes")
        if target.role is not Role.MEMBER:
            hub._require(policy.can_set_role(actor), "only a trusted participant does that")
    return target


def _writer(hub: Hub, actor: Participant) -> None:
    # An app's grant or a five-minute MVD proof must not leave an address behind that
    # keeps reporting (ADR 0004). This covers the REST routes and MCP alike.
    hub._require(not actor.delegated, "not with a token given to an app")
    hub._require(not actor.mvd, "not with an MVD proof")


def _row(hub: Hub, rid: str) -> sqlite3.Row:
    row: sqlite3.Row | None = hub.conn.execute(
        "SELECT * FROM wake_route WHERE id = ?", (rid,)
    ).fetchone()
    if row is None:
        raise NotFound("no such wake route")
    return row


def _check_url(kind: str, url: Any) -> str:
    if not isinstance(url, str) or len(url) > 500 or not _URL.match(url):
        raise Invalid("url must be an http(s) address without credentials")
    if kind == "claude-routine" and not _ROUTINE_URL.match(url):
        raise Invalid(
            "a claude-routine url is https://api.anthropic.com/v1/claude_code/routines/<id>/fire"
        )
    return url


def _check_secret(secret: Any) -> str:
    if (
        not isinstance(secret, str)
        or not 8 <= len(secret) <= 500
        or any(c.isspace() for c in secret)
    ):
        raise Invalid("secret is 8-500 characters without spaces")
    return secret


def _check_label(label: Any) -> str:
    if not isinstance(label, str) or len(label) > 80:
        raise Invalid("label is at most 80 characters")
    if label.strip().lower() == "webhook":
        raise Invalid("the label webhook is kept for the single webhook set with PUT /v0/wake")
    return label.strip()


def _check_batch(b: Any) -> int:
    if not isinstance(b, int) or isinstance(b, bool) or not 0 <= b <= 3600:
        raise Invalid("batch_seconds is between 0 and 3600")
    return b


def _new_secret() -> str:
    return "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()


def _approval(actor: Participant, kind: str, url: str) -> str | None:
    """Who approves this address now: the trusted actor, 'auto', or nobody yet."""
    if actor.active and actor.role is Role.TRUSTED:
        return actor.id
    pattern = _AUTO_APPROVE.get(kind)
    return "auto" if pattern and pattern.match(url) else None


def list_routes(hub: Hub, actor: Participant, pid: str | None = None) -> list[dict[str, Any]]:
    """Your own routes; ``pid='*'`` lists everyone's (trusted and admin)."""
    names = {r["id"]: r["name"] for r in hub.conn.execute("SELECT id, name FROM participant")}
    if pid == "*":
        hub._require(actor.active and policy.can_administer(actor), "not your wake routes")
        rows = hub.conn.execute("SELECT * FROM wake_route ORDER BY created_at").fetchall()
    else:
        target = _target(hub, actor, pid)
        rows = hub.conn.execute(
            "SELECT * FROM wake_route WHERE participant = ? ORDER BY created_at", (target.id,)
        ).fetchall()
    return [_public(r, names.get(r["participant"])) for r in rows]


def add_route(
    hub: Hub,
    actor: Participant,
    kind: str,
    url: str,
    pid: str | None = None,
    label: str = "",
    scope: str = "direct",
    batch_seconds: int = 0,
    quiet: bool = True,
    secret: str | None = None,
) -> tuple[dict[str, Any], str | None]:
    """Add a route. Returns it and, for webhook and hermes, the secret (shown once)."""
    _writer(hub, actor)
    target = _target(hub, actor, pid)
    if kind not in KINDS:
        raise Invalid("kind is one of " + ", ".join(KINDS))
    url = _check_url(kind, url)
    if scope not in ("direct", "all"):
        raise Invalid("scope is direct or all")
    batch_seconds = _check_batch(batch_seconds)
    label = _check_label(label)
    if not isinstance(quiet, bool):
        raise Invalid("quiet is true or false")
    shown: str | None = None
    if kind in _HUB_SECRET:
        if secret is not None:
            raise Invalid("the hub makes the secret for this kind")
        secret = shown = _new_secret()
    elif kind in _OWN_SECRET or secret is not None:
        secret = _check_secret(secret)
    count = hub.conn.execute(
        "SELECT count(*) FROM wake_route WHERE participant = ?", (target.id,)
    ).fetchone()[0]
    if count >= MAX_ROUTES:
        raise Invalid(f"at most {MAX_ROUTES} wake routes")
    approved = _approval(actor, kind, url)
    status = "active" if approved else "pending"
    rid = _new_id("wr")
    now = _now(hub.clock)
    with hub._tx() as c:
        c.execute(
            "INSERT INTO wake_route (id, participant, kind, url, label, scope, batch_seconds,"
            " quiet, status, secret, cursor, approved_by, created_by, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rid, target.id, kind, url, label, scope, batch_seconds, int(quiet),
                status, secret, hub.last_seq(), approved, actor.id, now, now,
            ),
        )  # fmt: skip
        hub._audit(actor, "wake.route.add", rid, f"{target.id} {kind} {status}")
    return _public(_row(hub, rid)), shown


def change_route(
    hub: Hub, actor: Participant, rid: str, changes: dict[str, Any]
) -> tuple[dict[str, Any], str | None]:
    """Change a route. A new url needs approval again (unless trusted or auto)."""
    _writer(hub, actor)
    row = _row(hub, rid)
    _target(hub, actor, row["participant"])
    unknown = set(changes) - _FIELDS
    if unknown:
        raise Invalid("unknown field " + ", ".join(sorted(unknown)))
    sets: dict[str, Any] = {}
    shown: str | None = None
    status, approved = row["status"], row["approved_by"]
    if "url" in changes and changes["url"] != row["url"]:
        sets["url"] = _check_url(row["kind"], changes["url"])
        approved = _approval(actor, row["kind"], sets["url"])
        if status != "paused":
            status = "active" if approved else "pending"
    if "label" in changes:
        sets["label"] = _check_label(changes["label"])
    if "scope" in changes:
        if changes["scope"] not in ("direct", "all"):
            raise Invalid("scope is direct or all")
        sets["scope"] = changes["scope"]
    if "batch_seconds" in changes:
        sets["batch_seconds"] = _check_batch(changes["batch_seconds"])
    if "quiet" in changes:
        if not isinstance(changes["quiet"], bool):
            raise Invalid("quiet is true or false")
        sets["quiet"] = int(changes["quiet"])
    if "secret" in changes:
        if row["kind"] in _HUB_SECRET:
            raise Invalid("the hub makes the secret for this kind; use rotate_secret")
        sets["secret"] = _check_secret(changes["secret"])
    if changes.get("rotate_secret") is True:
        if row["kind"] not in _HUB_SECRET:
            raise Invalid("rotate_secret is for webhook and hermes; send a new secret instead")
        sets["secret"] = shown = _new_secret()
    if "paused" in changes:
        if not isinstance(changes["paused"], bool):
            raise Invalid("paused is true or false")
        if changes["paused"]:
            status = "paused"
        else:
            status = "active" if approved else "pending"
            sets["fails"] = 0
            sets["due"] = None
    sets["status"] = status
    sets["approved_by"] = approved
    sets["updated_at"] = _now(hub.clock)
    with hub._tx() as c:
        cols = ", ".join(f"{k} = ?" for k in sets)  # keys come from _FIELDS, not the caller
        c.execute(f"UPDATE wake_route SET {cols} WHERE id = ?", (*sets.values(), rid))  # noqa: S608
        detail = " ".join(sorted(k for k in changes if k in _FIELDS))
        hub._audit(actor, "wake.route.change", rid, f"{detail} -> {status}")
    return _public(_row(hub, rid)), shown


def remove_route(hub: Hub, actor: Participant, rid: str) -> None:
    _writer(hub, actor)
    row = _row(hub, rid)
    _target(hub, actor, row["participant"])
    with hub._tx() as c:
        c.execute("DELETE FROM wake_route WHERE id = ?", (rid,))
        hub._audit(actor, "wake.route.remove", rid, row["participant"])


def approve_route(hub: Hub, actor: Participant, rid: str, url: str | None = None) -> dict[str, Any]:
    """A trusted participant lets the hub call this route's address. Only a
    pending route, and when ``url`` is given only if it is still that address."""
    _writer(hub, actor)
    if not (actor.active and actor.role is Role.TRUSTED):
        raise Forbidden("only a trusted participant approves a wake route")
    row = _row(hub, rid)
    if row["status"] != "pending":
        raise Conflict("only a pending route is approved")
    if url is not None and url != row["url"]:
        raise Conflict("the address changed since you looked; read the route again")
    with hub._tx() as c:
        c.execute(
            "UPDATE wake_route SET status = 'active', approved_by = ?, fails = 0, due = NULL,"
            " updated_at = ? WHERE id = ? AND updated_at = ?",
            (actor.id, _now(hub.clock), rid, row["updated_at"]),
        )
        if c.execute("SELECT changes()").fetchone()[0] != 1:
            raise Conflict("the route changed meanwhile; read it again")
        hub._audit(actor, "wake.route.approve", rid, row["participant"])
    return _public(_row(hub, rid))


def test_route(
    hub: Hub, actor: Participant, rid: str, send: Sender | None = None
) -> dict[str, Any]:
    """Send one test wake-up now (count 0). The cursor does not move."""
    _writer(hub, actor)
    row = _row(hub, rid)
    target = _target(hub, actor, row["participant"])
    if row["status"] != "active":
        raise Invalid("only an active route can be tested")
    now = hub.clock()
    payload = _payload(row, target, [], [], [], row["cursor"], row["cursor"], now, test=True)
    url, body, headers = _request(row, payload, now)
    error: str | None = None
    try:
        code = (send or _send)(url, body, headers)
        if not 200 <= code < 300:
            error = f"HTTP {code}"
    except Exception as e:  # the kind of failure only, never the address or body
        error = type(e).__name__
    hub._audit(actor, "wake.route.test", rid, error or "ok")
    return {"ok": error is None, "error": error}


# -- delivering --------------------------------------------------------------------


def _summary(count: int, convs: int, tasks: int) -> str:
    if count == 0:
        return "Test wake-up from the hub. Nothing new; read with hub_inbox."
    s = f"{count} new hub message{'s' if count != 1 else ''} for you"
    s += f" in {convs} conversation{'s' if convs != 1 else ''}"
    if tasks:
        s += f", {tasks} task{'s' if tasks != 1 else ''}"
    return s + ". Read them with hub_inbox."


def _payload(
    row: sqlite3.Row,
    actor: Participant,
    msg_ids: list[str],
    convs: list[str],
    tasks: list[str],
    after: int,
    up_to: int,
    now: datetime,
    test: bool = False,
) -> dict[str, Any]:
    delivery = f"{row['id']}.{up_to}"  # fixed per batch: a receiver drops a repeat
    if test:
        delivery += f".test{int(now.timestamp())}"
    return {
        "type": "hub.test" if test else "hub.wake",
        "participant": actor.id,
        "route": row["id"],
        "count": len(msg_ids),
        "conversations": convs,
        "tasks": tasks,
        "after": after,
        "up_to": up_to,
        "sent_at": _ts(now),  # receivers refuse old calls (replays)
        "delivery": delivery,
        "text": _summary(len(msg_ids), len(convs), len(tasks)),
    }


def sign(secret: str, msg_id: str, ts: int, body: bytes) -> str:
    """Standard Webhooks signature: base64 HMAC-SHA256 over ``id.timestamp.body``."""
    key = base64.b64decode(secret[6:]) if secret.startswith("whsec_") else secret.encode()
    mac = hmac.new(key, f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest()
    return "v1," + base64.b64encode(mac).decode()


def _request(
    row: sqlite3.Row, payload: dict[str, Any], now: datetime
) -> tuple[str, bytes, dict[str, str]]:
    kind, secret, url = row["kind"], row["secret"] or "", row["url"]
    if kind in _HUB_SECRET:
        body = json.dumps(payload).encode()
        ts = int(now.timestamp())
        hexsig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        headers = {
            "Content-Type": "application/json",
            "webhook-id": payload["delivery"],
            "webhook-timestamp": str(ts),
            "webhook-signature": sign(secret, payload["delivery"], ts, body),
            "X-Hub-Signature": f"sha256={hexsig}",
        }
        if kind == "hermes":
            headers["X-Hub-Signature-256"] = f"sha256={hexsig}"
        return url, body, headers
    if kind == "claude-routine":
        text = f"{payload['text']} (hub delivery {payload['delivery']})"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {secret}",
            "anthropic-beta": ROUTINE_BETA,
            "anthropic-version": "2023-06-01",
        }
        return url, json.dumps({"text": text}).encode(), headers
    if kind == "openclaw":
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {secret}"}
        return url, json.dumps({"text": payload["text"], "mode": "now"}).encode(), headers
    headers = {"Content-Type": "text/plain; charset=utf-8", "Title": "Hub"}
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    return url, payload["text"].encode(), headers


def _deliver(
    row: sqlite3.Row, url: str, body: bytes, headers: dict[str, str], send: Sender
) -> tuple[str, str | None]:
    """Send once. Returns (outcome, error): outcome is ok, done, retry or pause."""
    try:
        code = send(url, body, headers)
    except TimeoutError as e:
        if row["kind"] == "claude-routine":
            # The routine may have started; firing again would start a second session.
            return "done", "time-out; not repeated, the routine may have started"
        return "retry", type(e).__name__
    except urllib.error.URLError as e:  # not connected: nothing was started
        return "retry", type(e).__name__
    except Exception as e:  # the kind of failure only, never the address or body
        if row["kind"] == "claude-routine":
            return "done", f"{type(e).__name__}; not repeated, the routine may have started"
        return "retry", type(e).__name__
    if 200 <= code < 300:
        return "ok", None
    if code in (408, 425, 429) or code >= 500:
        return "retry", f"HTTP {code}"
    return "pause", f"HTTP {code}"  # a refusal a retry will not change


def _participant(row: sqlite3.Row) -> Participant:
    return Participant(
        id=row["pid"],
        name=row["name"],
        kind=Kind(row["pkind"]),
        role=Role(row["role"]),
        active=bool(row["active"]),
    )


def run_once(hub: Hub, send: Sender = _send) -> int:
    """Deliver due wake-ups once. Returns the number of calls made."""
    now = hub.clock()
    stamp = _ts(now)
    quiet = is_quiet(now)
    calls = 0
    rows = hub.conn.execute(
        "SELECT w.*, p.id AS pid, p.name, p.kind AS pkind, p.role, p.active FROM wake_route w"
        " JOIN participant p ON p.id = w.participant"
        " WHERE w.status = 'active' AND p.active = 1"
    ).fetchall()
    for row in rows:
        try:
            calls += _deliver_route(hub, row, now, stamp, quiet, send)
        except Exception as e:  # keep the other routes going; no message text in logs
            sys.stderr.write(f"wake route {row['id']}: {type(e).__name__}\n")
    return calls


def _deliver_route(
    hub: Hub, row: sqlite3.Row, now: datetime, stamp: str, quiet: bool, send: Sender
) -> int:
    """Handle one route. Returns 1 when a call was made."""
    if row["due"] and row["due"] > stamp:
        return 0
    actor = _participant(row)
    guard = (row["id"], row["updated_at"])  # a route changed meanwhile is left alone
    messages, cursor = hub.messages_for(actor, row["cursor"], row["scope"])
    if not messages:
        if cursor != row["cursor"]:
            hub.conn.execute(
                "UPDATE wake_route SET cursor = ? WHERE id = ? AND updated_at = ?",
                (cursor, *guard),
            )
        return 0
    oldest = min(m.created_at for m in messages)
    if row["batch_seconds"] and oldest > _ts(now - timedelta(seconds=row["batch_seconds"])):
        return 0  # still collecting
    if row["quiet"] and quiet:
        return 0  # held until the quiet hours end
    payload = _payload(
        row,
        actor,
        [m.id for m in messages],
        sorted({m.conversation for m in messages}),
        [m.id for m in messages if m.assignee == actor.id],
        row["cursor"],
        cursor,
        now,
    )
    outcome, error = _deliver(row, *_request(row, payload, now), send)
    if outcome in ("ok", "done"):
        hub.conn.execute(
            "UPDATE wake_route SET cursor = ?, fails = 0, due = NULL, last_ok = ?,"
            " last_error = ? WHERE id = ? AND updated_at = ?",
            (cursor, stamp if outcome == "ok" else row["last_ok"], error, *guard),
        )
        return 1
    fails = row["fails"] + 1
    if outcome == "pause" or fails >= PAUSE_AFTER:
        hub.conn.execute(
            "UPDATE wake_route SET status = 'paused', fails = ?, due = NULL, last_error = ?"
            " WHERE id = ? AND updated_at = ?",
            (fails, error, *guard),
        )
        return 1
    due = now + timedelta(seconds=RETRY[min(fails, len(RETRY)) - 1])
    hub.conn.execute(
        "UPDATE wake_route SET fails = ?, due = ?, last_error = ? WHERE id = ? AND updated_at = ?",
        (fails, _ts(due), error, *guard),
    )
    return 1


def start_thread(hub_factory: Callable[[], Hub], interval: float = 2.0) -> threading.Event:
    """Run the delivery loop in a daemon thread. Set the returned event to stop."""
    stop = threading.Event()

    def loop() -> None:
        hub = hub_factory()
        try:
            while not stop.wait(interval):
                try:
                    run_once(hub)
                except Exception as e:  # keep the loop alive; no message text in logs
                    sys.stderr.write(f"wake loop: {type(e).__name__}\n")
        finally:
            hub.conn.close()

    threading.Thread(target=loop, name="hub-wake", daemon=True).start()
    return stop
