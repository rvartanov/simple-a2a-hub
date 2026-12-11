"""The handbook: wiki pages with versions that are kept forever.

Every save adds a version (who, which token, when, why). Restoring an old
version adds a new version with the old text, so nothing is ever lost.
A save names the version it builds on; if the page moved on meanwhile, the
save is refused, so nobody overwrites another's work unseen.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from typing import Any

from hub import policy, privacy
from hub.model import Participant
from hub.service import Conflict, Hub, Invalid, NotFound, _now

MAX_BODY = 200_000
MAX_REASON = 500
_PATH = re.compile(r"^[a-z0-9][a-z0-9-]*(?:/[a-z0-9][a-z0-9-]*){0,5}$")
_TITLE = re.compile(r"^#\s+(.+?)\s*#*\s*$", re.M)


def check_path(path: str) -> str:
    """Lower-case words joined by '-', folders joined by '/', at most 6 deep."""
    if not isinstance(path, str) or len(path) > 200 or not _PATH.match(path):
        raise Invalid("a page path is lower-case words with '-' and '/', like services/hub")
    return path


def _clean(text: str, limit: int, field: str) -> str:
    if not isinstance(text, str):
        raise Invalid(f"{field} must be text")
    text = text.replace("\r\n", "\n")
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    if len(text) > limit:
        raise Invalid(f"{field} is at most {limit} characters")
    return text


def _title(path: str, body: str) -> str:
    m = _TITLE.search(body)
    return (m.group(1) if m else path.rsplit("/", 1)[-1])[:200]


def can_write(actor: Participant) -> bool:
    # Step 1: only the hub's administrators and trusted participants write.
    # Page classes and proposals refine this later (ADR 0002).
    # A token given to an app through OAuth only reads.
    return actor.active and not actor.delegated and policy.can_administer(actor)


def _require_reader(hub: Hub, actor: Participant) -> None:
    hub._require(actor.active, "blocked")


def list_pages(hub: Hub, actor: Participant, prefix: str = "") -> list[dict[str, Any]]:
    _require_reader(hub, actor)
    rows = hub.conn.execute(
        "SELECT p.path, p.version, v.title, v.author, v.created_at FROM hb_page p"
        " JOIN hb_version v ON v.path = p.path AND v.version = p.version"
        " WHERE p.path >= ? AND p.path < ? ORDER BY p.path",
        (prefix, prefix + "￿"),
    ).fetchall()
    return [
        {
            "path": r["path"],
            "title": r["title"],
            "version": r["version"],
            "updated_by": r["author"],
            "updated_at": r["created_at"],
        }
        for r in rows
    ]


def read(hub: Hub, actor: Participant, path: str, version: int | None = None) -> dict[str, Any]:
    _require_reader(hub, actor)
    check_path(path)
    page = hub.conn.execute("SELECT version FROM hb_page WHERE path = ?", (path,)).fetchone()
    if page is None:
        raise NotFound("no such page")
    row = hub.conn.execute(
        "SELECT * FROM hb_version WHERE path = ? AND version = ?",
        (path, version or page["version"]),
    ).fetchone()
    if row is None:
        raise NotFound("no such version")
    return {
        "path": path,
        "title": row["title"],
        "body": row["body"],
        "version": row["version"],
        "current_version": page["version"],
        "author": row["author"],
        "reason": row["reason"],
        "restored_from": row["restored_from"],
        "created_at": row["created_at"],
    }


def write(
    hub: Hub,
    actor: Participant,
    path: str,
    body: str,
    base_version: int | None,
    reason: str = "",
    restored_from: int | None = None,
) -> dict[str, Any]:
    """Save a new version. ``base_version`` is the version the text builds on
    (None or 0 for a new page)."""
    hub._require(can_write(actor), "you may not change handbook pages")
    check_path(path)
    body = _clean(body, MAX_BODY, "body")
    reason = _clean(reason, MAX_REASON, "reason").strip()
    if not body.strip():
        raise Invalid("a page needs text")
    found = privacy.findings(body) + privacy.findings(reason)
    if found:
        raise Invalid(
            "the text seems to hold "
            + ", ".join(sorted(set(found)))
            + "; write a placeholder like {{name}} instead"
        )
    now = _now(hub.clock)
    with hub._tx() as c:
        page = c.execute("SELECT version FROM hb_page WHERE path = ?", (path,)).fetchone()
        current = page["version"] if page else 0
        if (base_version or 0) != current:
            raise Conflict(
                f"the page is at version {current}, not {base_version or 0}; read it again"
            )
        if page is not None:
            last = c.execute(
                "SELECT body FROM hb_version WHERE path = ? AND version = ?", (path, current)
            ).fetchone()
            if last["body"] == body:
                raise Invalid("nothing changed")
        version = current + 1
        title = _title(path, body)
        if page is None:
            c.execute(
                "INSERT INTO hb_page (path, version, created_at) VALUES (?, ?, ?)",
                (path, version, now),
            )
        else:
            c.execute("UPDATE hb_page SET version = ? WHERE path = ?", (version, path))
        c.execute(
            "INSERT INTO hb_version (path, version, title, body, reason, author, token,"
            " restored_from, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (path, version, title, body, reason, actor.id, actor.token, restored_from, now),
        )
        c.execute("DELETE FROM hb_search WHERE path = ?", (path,))
        c.execute("INSERT INTO hb_search (path, title, body) VALUES (?, ?, ?)", (path, title, body))
        hub._audit(actor, "handbook.write", path, f"v{version}")
    return {"path": path, "version": version, "title": title}


def restore(
    hub: Hub, actor: Participant, path: str, version: int, base_version: int, reason: str = ""
) -> dict[str, Any]:
    old = read(hub, actor, path, version)
    why = reason or f"restore version {version}"
    return write(hub, actor, path, old["body"], base_version, why, restored_from=version)


def history(hub: Hub, actor: Participant, path: str) -> list[dict[str, Any]]:
    _require_reader(hub, actor)
    check_path(path)
    rows = hub.conn.execute(
        "SELECT version, title, reason, author, restored_from, created_at, length(body) AS size"
        " FROM hb_version WHERE path = ? ORDER BY version DESC",
        (path,),
    ).fetchall()
    if not rows:
        raise NotFound("no such page")
    return [dict(r) for r in rows]


def diff(hub: Hub, actor: Participant, path: str, old: int, new: int) -> dict[str, Any]:
    a = read(hub, actor, path, old)
    b = read(hub, actor, path, new)
    lines = list(
        difflib.unified_diff(
            a["body"].splitlines(),
            b["body"].splitlines(),
            fromfile=f"{path} v{old}",
            tofile=f"{path} v{new}",
            lineterm="",
        )
    )
    return {"path": path, "from": old, "to": new, "diff": "\n".join(lines)}


def search(hub: Hub, actor: Participant, text: str, limit: int = 20) -> list[dict[str, Any]]:
    _require_reader(hub, actor)
    words = re.findall(r"\w+", text or "")[:8]
    if not words:
        raise Invalid("give one or more words")
    query = " ".join(f'"{w}"*' for w in words)
    rows = hub.conn.execute(
        "SELECT path, title, snippet(hb_search, 2, '[', ']', ' … ', 12) AS snippet"
        " FROM hb_search WHERE hb_search MATCH ? ORDER BY rank LIMIT ?",
        (query, max(1, min(limit, 50))),
    ).fetchall()
    return [dict(r) for r in rows]


LOG_KINDS = ("note", "change", "decision", "incident")
MAX_LOG = 4000


def log(
    hub: Hub, actor: Participant, kind: str, text: str, page: str | None = None
) -> dict[str, Any]:
    """Add a line to the log. Every active participant logs its own work;
    a decision is recorded only by admin or trusted."""
    hub._require(actor.active and not actor.delegated, "you may not write to the log")
    if kind not in LOG_KINDS:
        raise Invalid("kind is one of " + ", ".join(LOG_KINDS))
    if kind == "decision":
        hub._require(policy.can_administer(actor), "only admin or trusted record decisions")
    text = _clean(text, MAX_LOG, "text").strip()
    if not text:
        raise Invalid("a log line needs text")
    if page is not None:
        check_path(page)
    found = privacy.findings(text)
    if found:
        raise Invalid(
            "the text seems to hold "
            + ", ".join(sorted(set(found)))
            + "; write a placeholder like {{name}} instead"
        )
    now = _now(hub.clock)
    with hub._tx() as c:
        cur = c.execute(
            "INSERT INTO hb_log (author, token, kind, text, page, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (actor.id, actor.token, kind, text, page, now),
        )
        seq = cur.lastrowid
        hub._audit(actor, "handbook.log", str(seq), kind)
    return {"seq": seq, "kind": kind, "created_at": now}


def read_log(
    hub: Hub,
    actor: Participant,
    author: str | None = None,
    kind: str | None = None,
    before: int = 0,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Newest first; ``before`` pages back through older lines."""
    _require_reader(hub, actor)
    if kind is not None and kind not in LOG_KINDS:
        raise Invalid("kind is one of " + ", ".join(LOG_KINDS))
    who = hub.resolve_participant(actor, author) if author else None
    rows = hub.conn.execute(
        "SELECT seq, author, kind, text, page, created_at FROM hb_log"
        " WHERE (?1 IS NULL OR author = ?1) AND (?2 IS NULL OR kind = ?2)"
        " AND (?3 = 0 OR seq < ?3) ORDER BY seq DESC LIMIT ?4",
        (who, kind, before, max(1, min(limit, 200))),
    ).fetchall()
    return [dict(r) for r in rows]
