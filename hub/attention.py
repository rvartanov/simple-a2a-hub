"""What waits for a participant: one list for the overview and the bell.

The server builds the list, so the web page, the MCP tools and any agent see
the same thing. Kinds, most urgent first:

- ``decide``: proposals this participant may approve, wake routes waiting for
  a trusted participant;
- ``mention``: conversations with unread messages for this participant
  (private chats, @mentions);
- ``task``: open tasks assigned to this participant;
- ``waiting``: open points in the ``waiting`` register (trusted humans).

Unread messages that ask nothing of the participant are counted per
conversation, not listed as items. Each item names the actions that work on it;
``act`` carries them out with the participant's own rights, so nothing here
grants more than the underlying calls. "Later" hides an item until the next
morning (08:00 local).
"""

from __future__ import annotations

import difflib
import re
from datetime import UTC, datetime, time, timedelta
from typing import Any
from urllib.parse import urlsplit

from hub import handbook, registers, wake
from hub.model import Kind, MessageKind, Participant, Role, TaskStatus
from hub.service import Hub, Invalid, NotFound, _now

RECENT_DAYS = 14
PREVIEW_LINES = 12  # changed lines shown on a proposal card
_URL = re.compile(r"https?://[^\s<>()\[\]\"'`]+")  # older unread messages are history, not news
_KIND_ORDER = {"decide": 0, "mention": 1, "task": 2, "waiting": 3}
_SNIPPET = 200


def _trusted_human(actor: Participant) -> bool:
    return (
        actor.active
        and not actor.delegated
        and actor.role is Role.TRUSTED
        and actor.kind is Kind.HUMAN
    )


LATER_MAX_DAYS = 7  # after a week of "later" an item stays on top
LATER_WHEN = ("tomorrow", "week")


def _later(hub: Hub, actor: Participant) -> dict[str, dict[str, str]]:
    rows = hub.conn.execute(
        "SELECT item, until, first_at FROM attention_later WHERE participant = ?", (actor.id,)
    ).fetchall()
    return {r["item"]: {"until": r["until"], "first_at": r["first_at"] or r["until"]} for r in rows}


def _too_long(hub: Hub, first_at: str) -> bool:
    cutoff = (hub.clock() - timedelta(days=LATER_MAX_DAYS)).astimezone(UTC)
    return first_at < cutoff.strftime("%Y-%m-%dT%H:%M:%S")


def _read_marks(hub: Hub, actor: Participant) -> dict[str, int]:
    rows = hub.conn.execute(
        "SELECT conversation, seq FROM conv_read WHERE participant = ?", (actor.id,)
    ).fetchall()
    return {r["conversation"]: int(r["seq"]) for r in rows}


def _snippet(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _SNIPPET else text[: _SNIPPET - 1] + "…"


def _links(*texts: str) -> list[str]:
    """Web addresses named in the texts, in order, at most five."""
    out: list[str] = []
    for text in texts:
        for url in _URL.findall(text or ""):
            url = url.rstrip(".,;:!?")
            if url not in out:
                out.append(url)
    return out[:5]


def _proposal_preview(hub: Hub, actor: Participant, p: dict[str, Any]) -> dict[str, Any]:
    """What a proposal changes, for a person: page title, added and removed lines."""
    full = handbook.proposal(hub, actor, p["id"])
    old = ""
    if full["base_version"]:
        old = handbook.read(hub, actor, full["path"], full["base_version"])["body"]
    added: list[str] = []
    removed: list[str] = []
    for line in difflib.unified_diff(old.splitlines(), full["body"].splitlines(), lineterm="", n=0):
        if line.startswith(("+++", "---", "@@")):
            continue
        if line.startswith("+"):
            added.append(line[1:])
        elif line.startswith("-"):
            removed.append(line[1:])
    meta = handbook._meta_or_default(hub, actor, full["path"])
    return {
        "page_title": handbook._title(full["path"], old or full["body"]),
        "page_class": meta["class"],
        "new_page": not full["base_version"],
        "added": added[:PREVIEW_LINES],
        "removed": removed[:PREVIEW_LINES],
        "more": max(0, len(added) - PREVIEW_LINES) + max(0, len(removed) - PREVIEW_LINES),
        "links": _links(p["reason"], "\n".join(added)),
    }


def overview(hub: Hub, actor: Participant) -> dict[str, Any]:
    """Everything that waits for ``actor``, most urgent first, plus unread counts."""
    hub._require(actor.active, "blocked")
    items: list[dict[str, Any]] = []

    # Proposals this participant may decide.
    for p in handbook.proposals(hub, actor, "open"):
        if p["author"] == actor.id:
            continue
        meta = handbook._meta_or_default(hub, actor, p["path"])
        if not handbook.may_approve(hub, actor, meta):
            continue
        items.append(
            {
                "id": f"proposal:{p['id']}",
                "kind": "decide",
                "type": "proposal",
                "ref": p["id"],
                "title": p["path"],
                "detail": p["reason"],
                "from": p["author"],
                "at": p["created_at"],
                "actions": ["accept", "reject"],
                **_proposal_preview(hub, actor, p),
            }
        )

    trusted = _trusted_human(actor)
    if trusted:
        for r in wake.list_routes(hub, actor, "*"):
            if r["status"] != "pending":
                continue
            items.append(
                {
                    "id": f"route:{r['id']}",
                    "kind": "decide",
                    "type": "route",
                    "ref": r["id"],
                    "title": f"{r['kind']} {r['url']}",
                    "detail": r["label"],
                    "from": r["participant"],
                    "at": r["created_at"],
                    "url": r["url"],
                    "route_kind": r["kind"],
                    "host": urlsplit(r["url"]).hostname or r["url"],
                    "actions": ["approve", "refuse"],
                }
            )

    # Conversations: direct messages become items, the rest are counts.
    marks = _read_marks(hub, actor)
    cutoff = (hub.clock() - timedelta(days=RECENT_DAYS)).strftime("%Y-%m-%dT%H:%M:%S")
    unread: list[dict[str, Any]] = []
    for conv in hub.list_conversations(actor):
        after = marks.get(conv.id, 0)
        msgs = [
            m
            for m in hub.read(actor, conv.id, after, 500)
            if m.sender != actor.id and m.assignee != actor.id and m.created_at >= cutoff
        ]
        if not msgs:
            continue
        direct = [m for m in msgs if hub.is_direct(actor, m, conv)]
        if direct:
            last = direct[-1]
            items.append(
                {
                    "id": f"conv:{conv.id}",
                    "kind": "mention",
                    "type": "conversation",
                    "ref": conv.id,
                    "title": conv.title,
                    "detail": _snippet(last.text),
                    "from": last.sender,
                    "at": last.created_at,
                    "count": len(direct),
                    "links": _links(last.text),
                    "conversation": conv.id,
                    "up_to": msgs[-1].seq,
                    "actions": ["open", "read"],
                }
            )
        else:
            unread.append(
                {
                    "conversation": conv.id,
                    "title": conv.title,
                    "count": len(msgs),
                    "up_to": msgs[-1].seq,
                }
            )

    # Tasks that still wait for this participant's answer. Once accepted, a task
    # is decided and leaves the list; it is finished from its conversation
    # (Robert, 11-12-2026: no second click).
    rows = hub.conn.execute(
        "SELECT id, conversation FROM message WHERE kind = ? AND assignee = ?"
        " AND status = 'open' ORDER BY seq",
        (MessageKind.TASK.value, actor.id),
    ).fetchall()
    readable = {c.id: c for c in hub.list_conversations(actor)}
    for row in rows:
        tconv = readable.get(row["conversation"])
        if tconv is None:
            continue
        found = hub.conn.execute("SELECT * FROM message WHERE id = ?", (row["id"],)).fetchone()
        if found is None:
            continue
        status = found["status"]
        items.append(
            {
                "id": f"task:{found['id']}",
                "kind": "task",
                "type": "task",
                "ref": found["id"],
                "title": _snippet(found["text"]),
                "detail": tconv.title,
                "from": found["sender"],
                "at": found["created_at"],
                "conversation": tconv.id,
                "status": status,
                "links": _links(found["text"]),
                "actions": ["accept", "refuse"],
            }
        )

    if trusted:
        for e in registers.read_register(hub, actor, "waiting")["entries"]:
            if e["data"].get("status") != "open":
                continue
            items.append(
                {
                    "id": f"waiting:{e['key']}",
                    "kind": "waiting",
                    "type": "waiting",
                    "ref": e["key"],
                    "title": _snippet(str(e["data"].get("what", e["key"]))),
                    "detail": "",
                    "since": e["data"].get("since", ""),
                    "page": e["data"].get("page") or "",
                    "links": _links(str(e["data"].get("what", ""))),
                    "from": e["data"].get("raised_by") or e["author"],
                    "at": e["updated_at"],
                    "actions": ["close"],
                }
            )

    # "Later" sets an item aside until a moment, never for good: it is listed
    # under later, comes back on its own, and after a week it stays on top.
    marks_later = _later(hub, actor)
    now = _now(hub.clock)
    current = {i["id"] for i in items}
    gone = [k for k in marks_later if k not in current]
    if gone:
        with hub._tx() as c:
            c.executemany(
                "DELETE FROM attention_later WHERE participant = ? AND item = ?",
                [(actor.id, k) for k in gone],
            )
    later: list[dict[str, Any]] = []
    shown: list[dict[str, Any]] = []
    for i in items:
        mark = marks_later.get(i["id"])
        if mark and _too_long(hub, mark["first_at"]):
            i["later_since"] = mark["first_at"]
            i["later_overdue"] = True
            shown.append(i)
        elif mark and mark["until"] > now:
            later.append({**i, "until": mark["until"], "later_since": mark["first_at"]})
        else:
            if mark:
                i["later_since"] = mark["first_at"]
            shown.append(i)
    items = shown
    items.sort(key=lambda i: i["at"], reverse=True)
    items.sort(key=lambda i: _KIND_ORDER[i["kind"]])
    items.sort(key=lambda i: not i.get("later_overdue"))
    later.sort(key=lambda i: i["until"])
    counts = {k: sum(1 for i in items if i["kind"] == k) for k in _KIND_ORDER}
    return {
        "total": len(items),
        "counts": counts,
        "items": items,
        "later": later,
        "unread": unread,
        "unread_total": sum(u["count"] for u in unread),
    }


def mark_read(hub: Hub, actor: Participant, cid: str, up_to: int | None = None) -> None:
    """Mark a conversation read up to ``up_to`` (default: its newest message)."""
    hub.read(actor, cid, 0, 1)  # refuses a conversation the actor may not read
    if up_to is None:
        row = hub.conn.execute(
            "SELECT coalesce(max(seq), 0) FROM message WHERE conversation = ?", (cid,)
        ).fetchone()
        up_to = int(row[0])
    if not isinstance(up_to, int) or up_to < 0:
        raise Invalid("up_to must be a whole number")
    with hub._tx() as c:
        c.execute(
            "INSERT INTO conv_read (participant, conversation, seq) VALUES (?, ?, ?)"
            " ON CONFLICT (participant, conversation) DO UPDATE SET seq = max(seq, excluded.seq)",
            (actor.id, cid, up_to),
        )


def _next_morning(hub: Hub, days: int = 1) -> str:
    """08:00 local on the next morning, or ``days`` mornings from now."""
    local = hub.clock().astimezone(wake._tz())
    morning = datetime.combine(local.date(), time(8, 0), tzinfo=local.tzinfo)
    if morning <= local:
        morning += timedelta(days=1)
    morning += timedelta(days=days - 1)
    return _now(lambda: morning)


def act(
    hub: Hub,
    actor: Participant,
    item: str,
    action: str,
    seen: str | None = None,
    when: str | None = None,
) -> dict[str, Any]:
    """Carry out one action on an overview item, with the actor's own rights."""
    kind, _, ref = item.partition(":")
    if kind not in ("proposal", "route", "conv", "task", "waiting") or not ref or len(item) > 200:
        raise Invalid("item is like proposal:<id>")
    if action == "later":
        when = when or "tomorrow"
        if when not in LATER_WHEN:
            raise Invalid("when is tomorrow or week")
        mark = _later(hub, actor).get(item)
        if mark and _too_long(hub, mark["first_at"]):
            raise Invalid("this has waited a week already; decide on it, it cannot go later again")
        until = _next_morning(hub, 7 if when == "week" else 1)
        with hub._tx() as c:
            c.execute(
                "INSERT INTO attention_later (participant, item, until, first_at)"
                " VALUES (?, ?, ?, ?)"
                " ON CONFLICT (participant, item) DO UPDATE SET until = excluded.until",
                (actor.id, item, until, _now(hub.clock)),
            )
        return {"ok": True, "until": until}
    if action == "back":
        with hub._tx() as c:
            c.execute(
                "DELETE FROM attention_later WHERE participant = ? AND item = ?", (actor.id, item)
            )
        return {"ok": True}
    if kind == "proposal" and action in ("accept", "reject"):
        return handbook.review(hub, actor, ref, action)
    if kind == "route" and action == "approve":
        return wake.approve_route(hub, actor, ref, seen)
    if kind == "route" and action == "refuse":
        wake.remove_route(hub, actor, ref)
        return {"ok": True}
    if kind == "conv" and action == "read":
        mark_read(hub, actor, ref)
        return {"ok": True}
    if kind == "task" and action in ("accept", "done", "refuse"):
        status = {"accept": "accepted", "done": "done", "refuse": "refused"}[action]
        hub.set_task_status(actor, ref, TaskStatus(status))
        return {"ok": True}
    if kind == "waiting" and action == "close":
        reg = registers.read_register(hub, actor, "waiting")
        entry = next((e for e in reg["entries"] if e["key"] == ref), None)
        if entry is None:
            raise NotFound("no such entry")
        data = {**entry["data"], "status": "done"}
        return registers.put_entry(
            hub, actor, "waiting", ref, data, entry["version"], reason="closed from the overview"
        )
    raise Invalid(f"no action {action} for {kind}")
