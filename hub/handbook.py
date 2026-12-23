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
from hub.model import Kind, Layer, Participant, Role
from hub.service import Conflict, Hub, Invalid, NotFound, _new_id, _now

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


CLASSES = ("own", "domain", "shared", "rules")
# New pages under these folders are house rules: changed only through a
# proposal that a trusted human approves.
_RULE_ROOTS = ("rules", "standards", "roles")


def _default_class(path: str) -> str:
    return "rules" if path.split("/", 1)[0] in _RULE_ROOTS else "shared"


def _is_human_trusted(actor: Participant) -> bool:
    return actor.active and actor.role is Role.TRUSTED and actor.kind is Kind.HUMAN


def rights(hub: Hub, actor: Participant, meta: dict[str, Any]) -> tuple[bool, bool]:
    """(may change directly, may propose) for a page's class, owner and domain.

    A token given to an app through OAuth only reads.
    """
    if not actor.active or actor.delegated:
        return False, False
    ops = policy.can_administer(actor)
    cls = meta["class"]
    if cls == "rules":
        return False, ops or _is_human_trusted(actor)
    if cls == "own":
        return ops or actor.id == meta["owner"], True
    if cls == "domain":
        layer = hub.layer(actor.id, meta["domain"]) if meta["domain"] else Layer.NONE
        return ops or layer >= Layer.MANAGE, layer >= Layer.ADVISE
    return ops, True


def may_approve(hub: Hub, actor: Participant, meta: dict[str, Any]) -> bool:
    if meta["class"] == "rules":
        return not actor.delegated and _is_human_trusted(actor)
    return rights(hub, actor, meta)[0]


MIN_SOURCE = 10  # a source names the maintainer's message: date, place and the words or a link


def _on_request(actor: Participant, meta: dict[str, Any], source: str) -> bool:
    """A house rule the decider already asked for or approved elsewhere.

    The platform admin may then write it, or decide a proposal for it, without a
    second approval, but only with a source that names the maintainer's own
    message (date, where, the words or a link). The source goes into the version's reason
    and into the log as a decision, so it stays checkable.
    """
    return (
        meta["class"] == "rules"
        and actor.active
        and not actor.delegated
        and actor.role is Role.ADMIN
        and len(source.strip()) >= MIN_SOURCE
    )


def _log_request(
    hub: Hub, c: Any, actor: Participant, path: str, version: int | None, what: str, source: str
) -> None:
    text = (
        f"{what} {path}"
        + (f" v{version}" if version else "")
        + f" at the maintainer's request: {source}"
    )
    c.execute(
        "INSERT INTO hb_log (author, token, kind, text, page, created_at)"
        " VALUES (?, ?, 'decision', ?, ?, ?)",
        (actor.id, actor.token, text[:MAX_LOG], path, _now(hub.clock)),
    )


def _meta(hub: Hub, path: str) -> dict[str, Any] | None:
    row = hub.conn.execute(
        "SELECT version, class, owner, domain FROM hb_page WHERE path = ?", (path,)
    ).fetchone()
    return dict(row) if row else None


def _meta_or_default(hub: Hub, actor: Participant, path: str) -> dict[str, Any]:
    return _meta(hub, path) or {
        "version": 0,
        "class": _default_class(path),
        "owner": actor.id,
        "domain": None,
    }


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
    page = _meta(hub, path)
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
        "class": page["class"],
        "owner": page["owner"],
        "domain": page["domain"],
        "may_edit": rights(hub, actor, page)[0],
        "may_propose": rights(hub, actor, page)[1],
        "open_proposals": hub.conn.execute(
            "SELECT count(*) FROM hb_proposal WHERE path = ? AND status = 'open'", (path,)
        ).fetchone()[0],
    }


def _check_text(path: str, body: str, reason: str) -> tuple[str, str]:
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
    return body, reason


def _save(
    hub: Hub,
    c: Any,
    author: str,
    token: str | None,
    meta: dict[str, Any],
    path: str,
    body: str,
    base_version: int | None,
    reason: str,
    restored_from: int | None,
) -> tuple[int, str]:
    page = c.execute("SELECT version FROM hb_page WHERE path = ?", (path,)).fetchone()
    current = page["version"] if page else 0
    if (base_version or 0) != current:
        raise Conflict(f"the page is at version {current}, not {base_version or 0}; read it again")
    if page is not None:
        last = c.execute(
            "SELECT body FROM hb_version WHERE path = ? AND version = ?", (path, current)
        ).fetchone()
        if last["body"] == body:
            raise Invalid("nothing changed")
    version = current + 1
    title = _title(path, body)
    now = _now(hub.clock)
    if page is None:
        c.execute(
            "INSERT INTO hb_page (path, version, created_at, class, owner, domain)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (path, version, now, meta["class"], meta["owner"], meta["domain"]),
        )
    else:
        c.execute("UPDATE hb_page SET version = ? WHERE path = ?", (version, path))
    c.execute(
        "INSERT INTO hb_version (path, version, title, body, reason, author, token,"
        " restored_from, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (path, version, title, body, reason, author, token, restored_from, now),
    )
    c.execute("DELETE FROM hb_search WHERE path = ?", (path,))
    c.execute("INSERT INTO hb_search (path, title, body) VALUES (?, ?, ?)", (path, title, body))
    return version, title


def write(
    hub: Hub,
    actor: Participant,
    path: str,
    body: str,
    base_version: int | None,
    reason: str = "",
    restored_from: int | None = None,
    source: str = "",
) -> dict[str, Any]:
    """Save a new version. ``base_version`` is the version the text builds on
    (None or 0 for a new page). Without the right to change the page directly,
    use :func:`propose`; for a house rule the maintainer asked for, give ``source``."""
    body, reason = _check_text(path, body, reason)
    source = _clean(source, MAX_REASON, "source").strip()
    meta = _meta_or_default(hub, actor, path)
    requested = not rights(hub, actor, meta)[0] and _on_request(actor, meta, source)
    if not rights(hub, actor, meta)[0] and not requested:
        hint = " directly; propose the change" if rights(hub, actor, meta)[1] else ""
        if meta["class"] == "rules" and policy.can_administer(actor):
            hint = (
                " without a source: name the maintainer's request in source, or propose the change"
            )
        hub._require(False, f"you may not change this page{hint}")
    if requested:
        reason = f"{reason} (at the maintainer's request: {source})".strip()[:MAX_REASON]
    with hub._tx() as c:
        version, title = _save(
            hub, c, actor.id, actor.token, meta, path, body, base_version, reason, restored_from
        )
        hub._audit(actor, "handbook.write", path, f"v{version}")
        if requested:
            _log_request(hub, c, actor, path, version, "Huisregel vastgelegd:", source)
    return {"path": path, "version": version, "title": title}


def set_meta(
    hub: Hub,
    actor: Participant,
    path: str,
    cls: str,
    owner: str | None = None,
    domain: str | None = None,
) -> dict[str, Any]:
    """Set a page's class, owner and domain (trusted only)."""
    hub._require(
        actor.active and not actor.delegated and actor.role is Role.TRUSTED,
        "only trusted sets who may change a page",
    )
    if cls not in CLASSES:
        raise Invalid("class is one of " + ", ".join(CLASSES))
    if _meta(hub, path) is None:
        raise NotFound("no such page")
    owner_id = hub.resolve_participant(actor, owner) if owner else None
    if cls == "own" and not owner_id:
        raise Invalid("an own page needs an owner")
    if cls == "domain" and not (domain and hub._domain_exists(domain)):
        raise Invalid("a domain page needs an existing domain")
    with hub._tx() as c:
        c.execute(
            "UPDATE hb_page SET class = ?, owner = ?, domain = ? WHERE path = ?",
            (cls, owner_id, domain if cls == "domain" else None, path),
        )
        hub._audit(actor, "handbook.meta", path, cls)
    return {"path": path, "class": cls, "owner": owner_id, "domain": domain}


def propose(
    hub: Hub, actor: Participant, path: str, body: str, base_version: int, reason: str = ""
) -> dict[str, Any]:
    body, reason = _check_text(path, body, reason)
    meta = _meta_or_default(hub, actor, path)
    hub._require(rights(hub, actor, meta)[1], "you may not propose changes to this page")
    if base_version != meta["version"]:
        raise Conflict(f"the page is at version {meta['version']}; read it again")
    pid = _new_id("hp")
    with hub._tx() as c:
        c.execute(
            "INSERT INTO hb_proposal (id, path, base_version, body, reason, author, token,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (pid, path, base_version, body, reason, actor.id, actor.token, _now(hub.clock)),
        )
        hub._audit(actor, "handbook.propose", path, pid)
    return {"id": pid, "path": path, "status": "open"}


def proposals(
    hub: Hub, actor: Participant, status: str | None = "open", path: str | None = None
) -> list[dict[str, Any]]:
    _require_reader(hub, actor)
    rows = hub.conn.execute(
        "SELECT id, path, base_version, reason, author, status, decided_by, decided_at, note,"
        " version, created_at FROM hb_proposal"
        " WHERE (?1 IS NULL OR status = ?1) AND (?2 IS NULL OR path = ?2)"
        " ORDER BY created_at DESC LIMIT 200",
        (status, path),
    ).fetchall()
    return [dict(r) for r in rows]


def proposal(hub: Hub, actor: Participant, pid: str) -> dict[str, Any]:
    """One proposal with its text and the line changes against its base."""
    _require_reader(hub, actor)
    row = hub.conn.execute("SELECT * FROM hb_proposal WHERE id = ?", (pid,)).fetchone()
    if row is None:
        raise NotFound("no such proposal")
    out = {k: row[k] for k in row.keys() if k != "token"}  # noqa: SIM118 - sqlite3.Row
    old = ""
    if row["base_version"]:
        old = read(hub, actor, row["path"], row["base_version"])["body"]
    out["diff"] = "\n".join(
        difflib.unified_diff(
            old.splitlines(),
            row["body"].splitlines(),
            fromfile=f"{row['path']} v{row['base_version']}",
            tofile=f"{row['path']} proposal",
            lineterm="",
        )
    )
    meta = _meta_or_default(hub, actor, row["path"])
    out["may_decide"] = row["status"] == "open" and may_approve(hub, actor, meta)
    return out


def review(hub: Hub, actor: Participant, pid: str, decision: str, note: str = "") -> dict[str, Any]:
    """Accept or reject a proposal; its author may withdraw it."""
    note = _clean(note, MAX_REASON, "note").strip()
    if decision not in ("accept", "reject", "withdraw"):
        raise Invalid("decision is accept, reject or withdraw")
    row = hub.conn.execute("SELECT * FROM hb_proposal WHERE id = ?", (pid,)).fetchone()
    if row is None:
        raise NotFound("no such proposal")
    if row["status"] != "open":
        raise Conflict(f"the proposal is already {row['status']}")
    if decision == "withdraw":
        hub._require(actor.id == row["author"] and not actor.delegated, "only its author withdraws")
    requested = False
    if decision != "withdraw":
        meta = _meta_or_default(hub, actor, row["path"])
        requested = not may_approve(hub, actor, meta) and _on_request(actor, meta, note)
        hub._require(
            may_approve(hub, actor, meta) or requested,
            "you may not decide on this proposal"
            + (
                " without a source: name the maintainer's request in note"
                if meta["class"] == "rules" and policy.can_administer(actor)
                else ""
            ),
        )
    status = {"accept": "accepted", "reject": "rejected", "withdraw": "withdrawn"}[decision]
    version = None
    with hub._tx() as c:
        if decision == "accept":
            meta = _meta(hub, row["path"]) or {
                "version": 0,
                "class": _default_class(row["path"]),
                "owner": row["author"],
                "domain": None,
            }
            why = row["reason"] or "proposal"
            version, _ = _save(
                hub,
                c,
                row["author"],
                row["token"],
                meta,
                row["path"],
                row["body"],
                row["base_version"],
                f"{why} (approved by {actor.name}"
                + (f", at the maintainer's request: {note}" if requested else "")
                + ")",
                None,
            )
        c.execute(
            "UPDATE hb_proposal SET status = ?, decided_by = ?, decided_at = ?, note = ?,"
            " version = ? WHERE id = ?",
            (status, actor.id, _now(hub.clock), note or None, version, pid),
        )
        hub._audit(actor, f"handbook.{decision}", row["path"], pid)
        if requested:
            what = "Voorstel goedgekeurd:" if decision == "accept" else "Voorstel afgewezen:"
            _log_request(hub, c, actor, row["path"], version, what, note)
    return {"id": pid, "status": status, "version": version}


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
