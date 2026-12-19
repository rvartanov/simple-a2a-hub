"""The hub's operations. Every call checks the rules and writes the audit log.

The service never trusts text from a message for identity or permission: the
actor is always the participant the token belongs to.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import sqlite3
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from hub import policy
from hub.model import (
    Conversation,
    Kind,
    Layer,
    Message,
    MessageKind,
    Participant,
    Role,
    TaskStatus,
    Visibility,
)
from hub.mvd import Proofs, looks_like_jwt
from hub.tokens import new_token, token_hash

MAX_TEXT = 16_000
MAX_TITLE = 200
log = logging.getLogger("hub.service")
MAX_NAME = 60

# The local operator: whoever runs the CLI on the machine that holds the
# database file. Not stored; it can do what file access allows anyway.
LOCAL_OPERATOR = Participant(
    id="local-operator", name="local-operator", kind=Kind.HUMAN, role=Role.TRUSTED, active=True
)


class HubError(Exception):
    status = 400
    code = "invalid"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class Invalid(HubError):
    pass


class Forbidden(HubError):
    status = 403
    code = "forbidden"


class NotFound(HubError):
    status = 404
    code = "not_found"


class Conflict(HubError):
    status = 409
    code = "conflict"


class Repeat(Conflict):
    code = "repeat"


class RateLimited(HubError):
    status = 429
    code = "rate_limited"


class Paused(HubError):
    status = 429
    code = "paused_for_human"


@dataclass(frozen=True)
class Limits:
    per_minute: int = 20
    per_day: int = 500
    duplicate_window: int = 10  # same text among the sender's last N messages here
    # No pause on message counts (Robert, 12-12-2026: agents talk fast, "dit moet
    # gelijk goed gaan"). Costs are bounded by the limits above; a loop shows as
    # repeated content, which the duplicate check below refuses with a reason.
    agent_turns: int = 0  # 0 = off; a deployment may still set a count-based pause
    agent_quiet: timedelta = timedelta(minutes=10)


def _now(clock: Callable[[], datetime]) -> str:
    return clock().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _gist(text: str) -> str:
    """Text without digits, punctuation, case and spacing, to spot near repeats."""
    return "".join(ch for ch in text.casefold() if ch.isalpha())


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def _participant(row: sqlite3.Row) -> Participant:
    return Participant(
        id=row["id"],
        name=row["name"],
        kind=Kind(row["kind"]),
        role=Role(row["role"]),
        active=bool(row["active"]),
    )


def _conversation(row: sqlite3.Row) -> Conversation:
    return Conversation(
        id=row["id"],
        domain=row["domain"],
        visibility=Visibility(row["visibility"]),
        title=row["title"],
        created_by=row["created_by"],
        created_at=row["created_at"],
        archived_at=row["archived_at"],
    )


def _message(row: sqlite3.Row) -> Message:
    return Message(
        seq=row["seq"],
        id=row["id"],
        conversation=row["conversation"],
        sender=row["sender"],
        sender_layer=row["sender_layer"],
        sender_role=Role(row["sender_role"]),
        kind=MessageKind(row["kind"]),
        text=row["text"],
        reply_to=row["reply_to"],
        assignee=row["assignee"],
        status=TaskStatus(row["status"]) if row["status"] else None,
        created_at=row["created_at"],
        mentions=tuple(json.loads(row["mentions"])),
    )


def _clean_text(value: str | None, limit: int, field: str) -> str | None:
    """Profile text: no control characters except new lines and tabs."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise Invalid(f"{field} must be text")
    value = "".join(ch for ch in value if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    value = value.strip()
    if len(value) > limit:
        raise Invalid(f"{field} is at most {limit} characters")
    return value


def _mention_key(name: str) -> str:
    """How a name is matched in an @mention: no spaces, _ - or ., any case."""
    return re.sub(r"[\s_\-.]", "", name).casefold()


def _clean(value: str, what: str, limit: int) -> str:
    value = value.strip()
    if not value:
        raise Invalid(f"{what} is empty")
    if len(value) > limit:
        raise Invalid(f"{what} is longer than {limit} characters")
    if any(ord(c) < 32 and c not in "\n\t" for c in value):
        raise Invalid(f"{what} holds control characters")
    return value


class Hub:
    def __init__(
        self,
        conn: sqlite3.Connection,
        clock: Callable[[], datetime] | None = None,
        limits: Limits | None = None,
        proofs: Proofs | None = None,
    ) -> None:
        self.conn = conn
        self.clock = clock or (lambda: datetime.now(UTC))
        self.limits = limits or Limits()
        self.proofs = proofs

    # -- plumbing ---------------------------------------------------------

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield self.conn
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    def _audit(self, actor: Participant, action: str, target: str, detail: str = "") -> None:
        self.conn.execute(
            "INSERT INTO audit (time, actor, action, target, detail, token)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (_now(self.clock), actor.id, action, target, detail, actor.token),
        )

    def _get_participant(self, pid: str) -> Participant:
        row = self.conn.execute("SELECT * FROM participant WHERE id = ?", (pid,)).fetchone()
        if row is None:
            raise NotFound("no such participant")
        return _participant(row)

    def _get_conversation(self, cid: str) -> Conversation:
        row = self.conn.execute("SELECT * FROM conversation WHERE id = ?", (cid,)).fetchone()
        if row is None:
            raise NotFound("no such conversation")
        return _conversation(row)

    def _domain_exists(self, name: str) -> bool:
        row = self.conn.execute("SELECT 1 FROM domain WHERE name = ?", (name,)).fetchone()
        return row is not None

    def layer(self, pid: str, domain: str) -> Layer:
        row = self.conn.execute(
            "SELECT layer FROM domain_access WHERE domain = ? AND participant = ?",
            (domain, pid),
        ).fetchone()
        return Layer(row["layer"]) if row else Layer.NONE

    def _is_member(self, cid: str, pid: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM conversation_member WHERE conversation = ? AND participant = ?",
            (cid, pid),
        ).fetchone()
        return row is not None

    def _require(self, allowed: bool, why: str) -> None:
        if not allowed:
            raise Forbidden(why)

    # -- identity -----------------------------------------------------------

    def authenticate(self, token: str) -> Participant | None:
        if self.proofs is not None and looks_like_jwt(token):
            return self._authenticate_mvd(token)
        row = self.conn.execute(
            "SELECT p.*, t.id AS token_id, t.expires_at, t.revoked_at, t.parent,"
            " pt.expires_at AS p_expires, pt.revoked_at AS p_revoked, pt.parent AS g_id,"
            " gt.expires_at AS g_expires, gt.revoked_at AS g_revoked, gp.active AS g_active"
            " FROM token t "
            "JOIN participant p ON p.id = t.participant "
            "LEFT JOIN token pt ON pt.id = t.parent "
            "LEFT JOIN token gt ON gt.id = pt.parent "
            "LEFT JOIN participant gp ON gp.id = gt.participant WHERE t.hash = ?",
            (token_hash(token),),
        ).fetchone()
        if row is None or row["revoked_at"] is not None or not row["active"]:
            return None
        now = _now(self.clock)
        if row["expires_at"] is not None and row["expires_at"] <= now:
            return None
        if row["parent"] is not None and (
            row["p_revoked"] is not None
            or (row["p_expires"] is not None and row["p_expires"] <= now)
        ):
            return None  # the approval behind this token has ended
        if row["g_id"] is not None and (
            row["g_revoked"] is not None
            or not row["g_active"]
            or (row["g_expires"] is not None and row["g_expires"] <= now)
        ):
            return None  # approved as an agent: the person who approved it is gone
        return replace(
            _participant(row), token=row["token_id"], delegated=row["parent"] is not None
        )

    def _authenticate_mvd(self, token: str) -> Participant | None:
        """The participant an MVD proof's role is linked to (ADR 0004), checked like a
        token: the link's token row must not be revoked and the participant active."""
        if self.proofs is None:
            return None
        agent = self.proofs.check(token)
        if agent is None:
            return None
        row = self.conn.execute(
            "SELECT p.*, t.id AS token_id, t.expires_at, t.revoked_at FROM mvd_link l "
            "JOIN token t ON t.id = l.token JOIN participant p ON p.id = t.participant "
            "WHERE l.subject = ?",
            (agent.subject,),
        ).fetchone()
        if row is None:
            log.warning("MVD proof for %r is not linked (subject %s)", agent.name, agent.subject)
            return None
        if row["revoked_at"] is not None or not row["active"]:
            return None
        if row["expires_at"] is not None and row["expires_at"] <= _now(self.clock):
            return None
        return replace(_participant(row), token=row["token_id"], mvd=True)

    def is_mvd(self, token: str) -> bool:
        """True when this credential would be read as an MVD proof."""
        return self.proofs is not None and looks_like_jwt(token)

    def link_mvd(self, actor: Participant, pid: str, subject: str, role: str) -> str:
        """Let the MVD role with this ``subject`` (its id at the hub) act as ``pid``.
        Returns the id of the token row the link hangs on; revoking it ends the link."""
        target = self._get_participant(pid)
        self._require(policy.can_set_role(actor), "only a trusted participant links MVD roles")
        if target.kind is not Kind.AGENT:
            raise Invalid("only an agent can be linked to an MVD role")
        subject = _clean(subject, "subject", MAX_NAME)
        role = _clean(role, "role", MAX_NAME)
        tid = _new_id("t")
        with self._tx() as c:
            old = c.execute(
                "SELECT t.revoked_at FROM mvd_link l JOIN token t ON t.id = l.token"
                " WHERE l.subject = ?",
                (subject,),
            ).fetchone()
            if old is not None and old["revoked_at"] is None:
                raise Invalid("this MVD role is already linked; revoke its link token first")
            # A revoked link gives way; its token row and the audit stay.
            c.execute("DELETE FROM mvd_link WHERE subject = ?", (subject,))
            c.execute(
                "INSERT INTO token (id, participant, hash, label, created_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, NULL)",
                # The hash of a token nobody ever sees: this row only carries the link.
                (tid, pid, token_hash(new_token()), f"MVD: {role}", _now(self.clock)),
            )
            c.execute(
                "INSERT INTO mvd_link (subject, token, role, created_at) VALUES (?, ?, ?, ?)",
                (subject, tid, role, _now(self.clock)),
            )
            self._audit(actor, "mvd.link", tid, f"for={pid} role={role}")
        return tid

    def me(self, actor: Participant) -> dict[str, Any]:
        rows = self.conn.execute(
            "SELECT domain, layer FROM domain_access WHERE participant = ? ORDER BY domain",
            (actor.id,),
        ).fetchall()
        return {
            "id": actor.id,
            "name": actor.name,
            "kind": actor.kind.value,
            "role": actor.role.value,
            "domains": {r["domain"]: Layer(r["layer"]).name.lower() for r in rows},
            "last_seq": self.last_seq(),
        }

    def create_participant(
        self, actor: Participant, name: str, kind: Kind, role: Role = Role.MEMBER
    ) -> Participant:
        self._require(policy.can_administer(actor), "only an administrator adds participants")
        if role is not Role.MEMBER:
            self._require(policy.can_set_role(actor), "only a trusted participant sets roles")
        name = _clean(name, "name", MAX_NAME)
        if any(
            _mention_key(r["name"]) == _mention_key(name)
            for r in self.conn.execute("SELECT name FROM participant").fetchall()
        ):
            raise Conflict("a participant with that name (or one that reads the same) exists")
        p = Participant(id=_new_id("p"), name=name, kind=kind, role=role, active=True)
        with self._tx() as c:
            try:
                c.execute(
                    "INSERT INTO participant (id, name, kind, role, active, created_at) "
                    "VALUES (?, ?, ?, ?, 1, ?)",
                    (p.id, p.name, kind.value, role.value, _now(self.clock)),
                )
            except sqlite3.IntegrityError as e:
                raise Conflict("a participant with that name exists") from e
            self._audit(actor, "participant.create", p.id, f"kind={kind.value} role={role.value}")
        return p

    def set_role(self, actor: Participant, pid: str, role: Role) -> None:
        self._require(policy.can_set_role(actor), "only a trusted participant sets roles")
        before = self._get_participant(pid)
        with self._tx() as c:
            c.execute("UPDATE participant SET role = ? WHERE id = ?", (role.value, pid))
            self._audit(actor, "participant.role", pid, role.value)
        if before.role is not role:
            # Apps were approved for the old role: a new role needs a new approval.
            grants = self.conn.execute(
                "SELECT id FROM token WHERE participant = ? AND parent IS NOT NULL"
                " AND revoked_at IS NULL",
                (pid,),
            ).fetchall()
            for g in grants:
                self.revoke_token(actor, g["id"])

    def set_active(self, actor: Participant, pid: str, active: bool) -> None:
        target = self._get_participant(pid)
        self._require(policy.can_administer(actor), "only an administrator blocks participants")
        if target.role is not Role.MEMBER:
            self._require(policy.can_set_role(actor), "only a trusted participant blocks a role")
        with self._tx() as c:
            c.execute("UPDATE participant SET active = ? WHERE id = ?", (int(active), pid))
            self._audit(actor, "participant.active" if active else "participant.block", pid)

    def find_participant(self, name: str) -> Participant:
        row = self.conn.execute("SELECT * FROM participant WHERE name = ?", (name,)).fetchone()
        if row is None:
            raise NotFound("no such participant")
        return _participant(row)

    # -- browser sessions ----------------------------------------------------

    SESSION_HOURS = 12

    def is_delegated(self, token: str) -> bool:
        """True for a token that an app got through OAuth (it has a parent)."""
        row = self.conn.execute(
            "SELECT parent FROM token WHERE hash = ?", (token_hash(token),)
        ).fetchone()
        return row is not None and row["parent"] is not None

    def start_session(self, token: str) -> tuple[str, Participant]:
        """Exchange a token for a browser session id (kept in a cookie).

        The session is bound to the token: it ends when the token is revoked or
        expires, and never lives longer than the token.
        """
        if self.is_mvd(token):
            raise Forbidden("an MVD proof cannot start a browser session")
        actor = self.authenticate(token)
        if actor is None:
            raise Forbidden("unknown, expired or revoked token")
        if self.is_delegated(token):
            raise Forbidden("a token given to an app cannot start a browser session")
        row = self.conn.execute(
            "SELECT id FROM token WHERE hash = ?", (token_hash(token),)
        ).fetchone()
        return self.start_session_for_token(row["id"])

    def start_session_for_token(self, token_id: str) -> tuple[str, Participant]:
        """A browser session bound to a token row (also a passkey's own token)."""
        row = self.conn.execute(
            "SELECT p.*, t.id AS tid, t.expires_at AS t_exp, t.revoked_at FROM token t"
            " JOIN participant p ON p.id = t.participant WHERE t.id = ?",
            (token_id,),
        ).fetchone()
        now = _now(self.clock)
        if (
            row is None
            or row["revoked_at"] is not None
            or not row["active"]
            or (row["t_exp"] is not None and row["t_exp"] <= now)
        ):
            raise Forbidden("unknown, expired or revoked token")
        actor = _participant(row)
        sid = secrets.token_urlsafe(32)
        expires = (
            (self.clock() + timedelta(hours=self.SESSION_HOURS))
            .astimezone(UTC)
            .strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        )
        if row["t_exp"] is not None:
            expires = min(expires, row["t_exp"])
        with self._tx() as c:
            c.execute(
                "INSERT INTO web_session (hash, participant, token, created_at, expires_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (token_hash(sid), actor.id, row["tid"], _now(self.clock), expires),
            )
            self._audit(actor, "session.start", actor.id)
        return sid, actor

    def session_actor(self, sid: str) -> Participant | None:
        row = self.conn.execute(
            "SELECT p.*, s.expires_at AS s_expires, s.ended_at, t.revoked_at, "
            "t.expires_at AS t_expires FROM web_session s "
            "JOIN participant p ON p.id = s.participant "
            "JOIN token t ON t.id = s.token WHERE s.hash = ?",
            (token_hash(sid),),
        ).fetchone()
        if row is None or row["ended_at"] is not None or row["revoked_at"] is not None:
            return None
        if not row["active"]:
            return None
        now = _now(self.clock)
        if row["s_expires"] <= now or (row["t_expires"] is not None and row["t_expires"] <= now):
            return None
        return _participant(row)

    def end_session(self, sid: str) -> None:
        with self._tx() as c:
            c.execute(
                "UPDATE web_session SET ended_at = ? WHERE hash = ? AND ended_at IS NULL",
                (_now(self.clock), token_hash(sid)),
            )

    def list_participants(self, actor: Participant) -> list[dict[str, Any]]:
        """Names for display. Any signed-in participant may see who exists."""
        self._require(actor.active, "blocked")
        rows = self.conn.execute(
            "SELECT id, name, kind, role, active FROM participant ORDER BY name"
        ).fetchall()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "kind": r["kind"],
                "role": r["role"],
                "active": bool(r["active"]),
            }
            for r in rows
        ]

    # -- tokens -----------------------------------------------------------------

    def issue_token(
        self, actor: Participant, pid: str, label: str, days: int | None = 90
    ) -> tuple[str, str]:
        """Return (token id, token). The token is shown once and never stored."""
        self._get_participant(pid)
        # A token acts as its participant, private chats included. Only a trusted
        # participant (or the local operator) mints one, so an admin cannot
        # impersonate anyone.
        self._require(not actor.mvd, "not with an MVD proof")
        self._require(policy.can_set_role(actor), "only a trusted participant issues tokens")
        label = _clean(label, "label", MAX_NAME)
        if days is not None and not 1 <= days <= 366:
            raise Invalid("days must be between 1 and 366")
        token = new_token()
        tid = _new_id("t")
        expires = (
            None
            if days is None
            else (self.clock() + timedelta(days=days))
            .astimezone(UTC)
            .strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        )
        with self._tx() as c:
            c.execute(
                "INSERT INTO token (id, participant, hash, label, created_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (tid, pid, token_hash(token), label, _now(self.clock), expires),
            )
            self._audit(actor, "token.issue", tid, f"for={pid} label={label}")
        return tid, token

    def revoke_token(self, actor: Participant, tid: str) -> None:
        row = self.conn.execute("SELECT participant FROM token WHERE id = ?", (tid,)).fetchone()
        if row is None:
            raise NotFound("no such token")
        # Anyone may revoke their own token; administrators any member's.
        if row["participant"] != actor.id:
            target = self._get_participant(row["participant"])
            self._require(policy.can_administer(actor), "not your token")
            if target.role is not Role.MEMBER:
                self._require(policy.can_set_role(actor), "only a trusted participant does that")
        with self._tx() as c:
            now = _now(self.clock)
            # The token and everything that hangs on it (OAuth grants), at any depth.
            ids = [
                r[0]
                for r in c.execute(
                    "WITH RECURSIVE tree(id) AS (SELECT ? UNION"
                    " SELECT t.id FROM token t JOIN tree ON t.parent = tree.id)"
                    " SELECT id FROM tree",
                    (tid,),
                ).fetchall()
            ]
            for one in ids:
                c.execute(
                    "UPDATE token SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                    (now, one),
                )
                c.execute(
                    "UPDATE web_session SET ended_at = ? WHERE token = ? AND ended_at IS NULL",
                    (now, one),
                )
                # A revoked access token or parent ends its refresh tokens too.
                c.execute(
                    "UPDATE oauth_refresh SET used_at = coalesce(used_at, ?) WHERE family IN"
                    " (SELECT family FROM oauth_refresh WHERE access = ? OR parent = ?)",
                    (now, one, one),
                )
            self._audit(actor, "token.revoke", tid, f"with {len(ids) - 1} dependent")

    # -- domains ----------------------------------------------------------------

    def create_domain(self, actor: Participant, name: str) -> None:
        self._require(policy.can_administer(actor), "only an administrator adds domains")
        name = _clean(name, "domain", 40)
        if not (name.isascii() and name[0].isalpha() and name.replace("-", "").isalnum()):
            raise Invalid("domain names use a-z, digits and '-'")
        name = name.lower()
        with self._tx() as c:
            try:
                c.execute(
                    "INSERT INTO domain (name, created_at) VALUES (?, ?)",
                    (name, _now(self.clock)),
                )
            except sqlite3.IntegrityError as e:
                raise Conflict("that domain exists") from e
            self._audit(actor, "domain.create", name)

    def grant(self, actor: Participant, domain: str, pid: str, layer: Layer) -> None:
        """Set a participant's layer in a domain; Layer.NONE removes access."""
        self._require(policy.can_administer(actor), "only an administrator grants access")
        if not self._domain_exists(domain):
            raise NotFound("no such domain")
        target = self._get_participant(pid)
        if pid == actor.id or target.role is not Role.MEMBER:
            # An admin must not give itself or another role holder domain rights.
            self._require(policy.can_set_role(actor), "only a trusted participant does that")
        with self._tx() as c:
            if layer is Layer.NONE:
                c.execute(
                    "DELETE FROM domain_access WHERE domain = ? AND participant = ?",
                    (domain, pid),
                )
            else:
                c.execute(
                    "INSERT INTO domain_access (domain, participant, layer, granted_by, granted_at)"
                    " VALUES (?, ?, ?, ?, ?) ON CONFLICT (domain, participant) DO UPDATE SET"
                    " layer = excluded.layer, granted_by = excluded.granted_by,"
                    " granted_at = excluded.granted_at",
                    (domain, pid, int(layer), actor.id, _now(self.clock)),
                )
            self._audit(actor, "domain.grant", f"{domain}/{pid}", layer.name.lower())

    # -- profiles -----------------------------------------------------------

    def resolve_participant(self, actor: Participant, ref: str) -> str:
        """A participant id from an id or a name (as written after @)."""
        self._require(actor.active, "blocked")
        row = self.conn.execute("SELECT id FROM participant WHERE id = ?", (ref,)).fetchone()
        if row:
            return str(row["id"])
        key = _mention_key(ref.lstrip("@"))
        for r in self.conn.execute("SELECT id, name FROM participant").fetchall():
            if _mention_key(r["name"]) == key:
                return str(r["id"])
        raise NotFound("no such participant")

    def profile(self, actor: Participant, pid: str) -> dict[str, Any]:
        """Who someone is, what they do and how to reach them. Any signed-in
        participant may read it, like a forum profile."""
        self._require(actor.active, "blocked")
        p = self._get_participant(pid)
        row = self.conn.execute(
            "SELECT about, contact, updated_at FROM profile WHERE participant = ?", (pid,)
        ).fetchone()
        domains = self.conn.execute(
            "SELECT domain, layer FROM domain_access WHERE participant = ? ORDER BY domain",
            (pid,),
        ).fetchall()
        last = self.conn.execute(
            "SELECT MAX(created_at) AS t FROM message WHERE sender = ?", (pid,)
        ).fetchone()
        return {
            "id": p.id,
            "name": p.name,
            "kind": p.kind.value,
            "role": p.role.value,
            "active": p.active,
            "created_at": self.conn.execute(
                "SELECT created_at FROM participant WHERE id = ?", (pid,)
            ).fetchone()["created_at"],
            "about": row["about"] if row else "",
            "contact": row["contact"] if row else "",
            "updated_at": row["updated_at"] if row else None,
            "domains": [
                {"name": d["domain"], "layer": Layer(d["layer"]).name.lower()} for d in domains
            ],
            "last_message_at": last["t"] if last else None,
        }

    def set_profile(
        self,
        actor: Participant,
        pid: str | None = None,
        about: str | None = None,
        contact: str | None = None,
    ) -> None:
        """Change a profile. Your own, or as administrator a member's; a role
        holder's profile only by a trusted participant."""
        pid = pid or actor.id
        target = self._get_participant(pid)
        if pid != actor.id:
            self._require(policy.can_administer(actor), "not your profile")
            if target.role is not Role.MEMBER:
                self._require(policy.can_set_role(actor), "only a trusted participant does that")
        about = _clean_text(about, 4000, "about")
        contact = _clean_text(contact, 1000, "contact")
        now = _now(self.clock)
        with self._tx() as c:
            c.execute(
                "INSERT INTO profile (participant, about, contact, updated_at, updated_by)"
                " VALUES (?, COALESCE(?, ''), COALESCE(?, ''), ?, ?)"
                " ON CONFLICT(participant) DO UPDATE SET"
                " about = COALESCE(?, about), contact = COALESCE(?, contact),"
                " updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                (pid, about, contact, now, actor.id, about, contact),
            )
            changed = ",".join(
                k for k, v in (("about", about), ("contact", contact)) if v is not None
            )
            self._audit(actor, "profile.update", pid, changed)

    def list_domains(self, actor: Participant) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT name FROM domain ORDER BY name").fetchall()
        out = []
        for r in rows:
            layer = self.layer(actor.id, r["name"])
            if layer > Layer.NONE or actor.role in (Role.ADMIN, Role.TRUSTED):
                out.append({"name": r["name"], "layer": layer.name.lower()})
        return out

    # -- conversations ------------------------------------------------------------

    def start_conversation(
        self,
        actor: Participant,
        domain: str,
        visibility: Visibility,
        title: str,
        members: Sequence[str] = (),
    ) -> Conversation:
        if not self._domain_exists(domain):
            raise NotFound("no such domain")
        layer = self.layer(actor.id, domain)
        self._require(
            policy.can_start(actor, visibility, layer),
            f"your layer in {domain} does not allow starting a {visibility.value} conversation",
        )
        title = _clean(title, "title", MAX_TITLE)
        others = [m for m in dict.fromkeys(members) if m != actor.id]
        for m in others:
            if not self._get_participant(m).active:
                raise Invalid("a blocked participant cannot be added")
        if visibility is Visibility.PRIVATE and len(others) != 1:
            raise Invalid("a private conversation has exactly one other participant")
        if visibility is Visibility.PUBLIC and others:
            raise Invalid("a public conversation has no member list")
        conv = Conversation(
            id=_new_id("c"),
            domain=domain,
            visibility=visibility,
            title=title,
            created_by=actor.id,
            created_at=_now(self.clock),
        )
        with self._tx() as c:
            c.execute(
                "INSERT INTO conversation (id, domain, visibility, title, created_by, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (conv.id, domain, visibility.value, title, actor.id, conv.created_at),
            )
            if visibility is not Visibility.PUBLIC:
                for m in [actor.id, *others]:
                    c.execute(
                        "INSERT INTO conversation_member VALUES (?, ?, ?, ?)",
                        (conv.id, m, actor.id, conv.created_at),
                    )
            self._audit(actor, "conversation.start", conv.id, f"{domain} {visibility.value}")
        return conv

    # -- tidying: rename, archive, move messages (trusted only) ---------------------

    def _require_tidy(self, actor: Participant) -> None:
        self._require(
            policy.can_set_role(actor) and not actor.delegated,
            "only a trusted participant tidies conversations",
        )

    def rename_conversation(self, actor: Participant, cid: str, title: str) -> None:
        self._require_tidy(actor)
        self._get_conversation(cid)
        title = _clean(title, "title", MAX_TITLE)
        with self._tx() as c:
            c.execute("UPDATE conversation SET title = ? WHERE id = ?", (title, cid))
            self._audit(actor, "conversation.rename", cid, title)

    def archive_conversation(self, actor: Participant, cid: str, archived: bool = True) -> None:
        self._require_tidy(actor)
        self._get_conversation(cid)
        with self._tx() as c:
            c.execute(
                "UPDATE conversation SET archived_at = ? WHERE id = ?",
                (_now(self.clock) if archived else None, cid),
            )
            self._audit(
                actor, "conversation.archive" if archived else "conversation.unarchive", cid
            )

    def move_messages(self, actor: Participant, ids: Sequence[str], target: str) -> int:
        """Move messages to another conversation with the same domain and kind, so
        nobody gains or loses sight of them. Read marks come along."""
        self._require_tidy(actor)
        dest = self._get_conversation(target)
        dest_members = set(self._member_ids(target))
        moved = 0
        with self._tx() as c:
            for mid in dict.fromkeys(ids):
                row = c.execute("SELECT conversation FROM message WHERE id = ?", (mid,)).fetchone()
                if row is None:
                    raise NotFound(f"no such message: {mid}")
                src = self._get_conversation(row["conversation"])
                if src.id == dest.id:
                    continue
                if src.domain != dest.domain or src.visibility is not dest.visibility:
                    raise Invalid("messages only move between conversations of the same kind")
                if dest.visibility is not Visibility.PUBLIC and dest_members != set(
                    self._member_ids(src.id)
                ):
                    raise Invalid("messages only move between conversations with the same members")
                c.execute(
                    "INSERT INTO message_move (message, from_conv, to_conv, actor, time)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (mid, src.id, dest.id, actor.id, _now(self.clock)),
                )
                c.execute("UPDATE message SET conversation = ? WHERE id = ?", (dest.id, mid))
                # Whoever had read it in the old place has read it in the new one.
                c.execute(
                    "INSERT INTO conv_read (participant, conversation, seq)"
                    " SELECT participant, ?, seq FROM conv_read WHERE conversation = ?"
                    " ON CONFLICT (participant, conversation) DO UPDATE SET seq ="
                    " max(conv_read.seq, excluded.seq)",
                    (dest.id, src.id),
                )
                moved += 1
            self._audit(actor, "conversation.move", target, f"{moved} messages")
        return moved

    def new_conversation_like(self, actor: Participant, like: str, title: str) -> Conversation:
        """A new conversation with the same domain, kind and members as another,
        to split a mixed conversation into topics."""
        self._require_tidy(actor)
        src = self._get_conversation(like)
        title = _clean(title, "title", MAX_TITLE)
        conv = replace(src, id=_new_id("c"), title=title, created_at=_now(self.clock))
        with self._tx() as c:
            c.execute(
                "INSERT INTO conversation (id, domain, visibility, title, created_by, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    conv.id,
                    conv.domain,
                    conv.visibility.value,
                    title,
                    conv.created_by,
                    conv.created_at,
                ),
            )
            c.execute(
                "INSERT INTO conversation_member SELECT ?, participant, added_by, ?"
                " FROM conversation_member WHERE conversation = ?",
                (conv.id, conv.created_at, src.id),
            )
            self._audit(actor, "conversation.split", conv.id, f"like {src.id}")
        return conv

    def _member_ids(self, cid: str) -> list[str]:
        rows = self.conn.execute(
            "SELECT participant FROM conversation_member WHERE conversation = ?", (cid,)
        ).fetchall()
        return [r["participant"] for r in rows]

    def invite(self, actor: Participant, cid: str, pid: str) -> None:
        conv = self._get_conversation(cid)
        layer = self.layer(actor.id, conv.domain)
        self._require(
            policy.can_invite(actor, conv.visibility, layer, conv.created_by == actor.id)
            and (self._is_member(cid, actor.id) or actor.role is Role.TRUSTED),
            "you cannot invite to this conversation",
        )
        if not self._get_participant(pid).active:
            raise Invalid("a blocked participant cannot be added")
        with self._tx() as c:
            c.execute(
                "INSERT OR IGNORE INTO conversation_member VALUES (?, ?, ?, ?)",
                (cid, pid, actor.id, _now(self.clock)),
            )
            self._audit(actor, "conversation.invite", cid, pid)

    def _can_read(self, actor: Participant, conv: Conversation) -> bool:
        return policy.can_read(
            actor,
            conv.visibility,
            self.layer(actor.id, conv.domain),
            self._is_member(conv.id, actor.id),
        )

    def list_conversations(self, actor: Participant) -> list[Conversation]:
        rows = self.conn.execute("SELECT * FROM conversation ORDER BY created_at").fetchall()
        return [c for c in map(_conversation, rows) if self._can_read(actor, c)]

    def members(self, actor: Participant, cid: str) -> list[str]:
        conv = self._get_conversation(cid)
        self._require(self._can_read(actor, conv), "you cannot read this conversation")
        rows = self.conn.execute(
            "SELECT participant FROM conversation_member WHERE conversation = ? ORDER BY added_at",
            (cid,),
        ).fetchall()
        return [r["participant"] for r in rows]

    # -- messages -------------------------------------------------------------------

    def _check_rate(self, actor: Participant, cid: str, text: str) -> None:
        now = self.clock().astimezone(UTC)

        def since(delta: timedelta) -> int:
            cutoff = (now - delta).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            row = self.conn.execute(
                "SELECT count(*) FROM message WHERE sender = ? AND created_at > ?",
                (actor.id, cutoff),
            ).fetchone()
            return int(row[0])

        if since(timedelta(minutes=1)) >= self.limits.per_minute:
            raise RateLimited("too many messages this minute")
        if since(timedelta(days=1)) >= self.limits.per_day:
            raise RateLimited("too many messages today")
        recent = self.conn.execute(
            "SELECT text FROM message WHERE sender = ? AND conversation = ? "
            "ORDER BY seq DESC LIMIT ?",
            (actor.id, cid, self.limits.duplicate_window),
        ).fetchall()
        norm = " ".join(text.split()).casefold()
        if any(" ".join(r["text"].split()).casefold() == norm for r in recent):
            raise Conflict("you sent the same text here recently")
        if actor.kind is Kind.AGENT:
            # A loop between agents repeats itself with small changes (a counter,
            # a date): compare without digits and punctuation.
            gist = _gist(text)
            if len(gist) >= 8 and any(_gist(r["text"]) == gist for r in recent):
                raise Repeat(
                    "you sent nearly the same text here recently; "
                    "this looks like a loop, so it was not posted"
                )

    def post(
        self,
        actor: Participant,
        cid: str,
        text: str,
        kind: MessageKind = MessageKind.NORMAL,
        reply_to: str | None = None,
        assignee: str | None = None,
        mentions: Sequence[str] = (),
    ) -> Message:
        conv = self._get_conversation(cid)
        layer = self.layer(actor.id, conv.domain)
        is_member = self._is_member(cid, actor.id)
        self._require(
            policy.can_post(actor, conv.visibility, layer, is_member),
            "you cannot write in this conversation",
        )
        text = _clean(text, "text", MAX_TEXT)
        if reply_to is not None:
            row = self.conn.execute(
                "SELECT conversation FROM message WHERE id = ?", (reply_to,)
            ).fetchone()
            if row is None or row["conversation"] != cid:
                raise Invalid("reply_to is not a message in this conversation")
        status: TaskStatus | None = None
        if kind is MessageKind.TASK:
            self._require(
                policy.can_give_task(actor, layer),
                f"giving tasks needs the manage layer in {conv.domain}",
            )
            if assignee is None:
                raise Invalid("a task needs an assignee")
            target = self._get_participant(assignee)
            if not target.active or not self._can_read(target, conv):
                raise Invalid("the assignee cannot read this conversation")
            status = TaskStatus.OPEN
        elif assignee is not None:
            raise Invalid("only a task has an assignee")
        mentioned = self._mentions(text, mentions)
        # A mention must reach its reader: refuse it when they cannot read here,
        # instead of a message that silently never arrives (Robert, 11-12-2026).
        for pid in mentioned:
            other = self._get_participant(pid)
            if not self._can_read(other, conv):
                raise Invalid(
                    f"{other.name} cannot read conversations in {conv.domain}; "
                    "write to them in a domain they can read, or a private conversation with them"
                )
        try:
            with self._tx():
                self._check_rate(actor, cid, text)
        except Repeat:
            with self._tx():
                self._audit(actor, "loop.suspected", cid)
            raise
        with self._tx() as c:
            self._check_rate(actor, cid, text)
            self._check_agent_turns(actor, cid)
            msg_id = _new_id("m")
            now = _now(self.clock)
            cur = c.execute(
                "INSERT INTO message (id, conversation, sender, sender_layer, sender_role, kind,"
                " text, reply_to, assignee, status, created_at, mentions)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    msg_id,
                    cid,
                    actor.id,
                    int(layer),
                    actor.role.value,
                    kind.value,
                    text,
                    reply_to,
                    assignee,
                    status.value if status else None,
                    now,
                    json.dumps(mentioned),
                ),
            )
            self._audit(actor, "message.post", msg_id, f"in={cid} kind={kind.value}")
            seq = cur.lastrowid
        if seq is None:  # pragma: no cover - sqlite always sets it
            raise RuntimeError("no row id")
        return Message(
            seq=seq,
            id=msg_id,
            conversation=cid,
            sender=actor.id,
            sender_layer=int(layer),
            sender_role=actor.role,
            kind=kind,
            text=text,
            reply_to=reply_to,
            assignee=assignee,
            status=status,
            created_at=now,
            mentions=tuple(mentioned),
        )

    def _mentions(self, text: str, explicit: Sequence[str]) -> list[str]:
        """Participant ids named in ``explicit`` (ids or names) or as @name in the text.

        In the text a name is written without spaces, case does not matter:
        "@OpsBot" or "@ops-bot" both mention "Ops Bot".
        """
        rows = self.conn.execute("SELECT id, name FROM participant WHERE active = 1").fetchall()

        key = _mention_key
        by_key = {key(r["name"]): r["id"] for r in rows}
        ids = {r["id"] for r in rows}
        found: list[str] = []
        for item in explicit:
            pid = item if item in ids else by_key.get(key(item))
            if pid is None:
                raise Invalid("a mention names no active participant")
            found.append(pid)
        for word in re.findall(r"(?<![\w@])@([\w.\-]{1,60})", text):
            pid = by_key.get(key(word))
            if pid:
                found.append(pid)
        return list(dict.fromkeys(found))

    def _check_agent_turns(self, actor: Participant, cid: str) -> None:
        """Stop agents from talking among themselves for ever: after N messages in
        a row within a short time from the same two agents and no human, they may
        only write again once a human has. One agent posting updates alone is not a
        loop, nor is a discussion among several agents, nor a slow exchange
        (Robert, 12-12-2026: the guard may be "veel ruimer")."""
        if actor.kind is not Kind.AGENT or self.limits.agent_turns <= 0:
            return
        cutoff = (self.clock().astimezone(UTC) - self.limits.agent_quiet).strftime(
            "%Y-%m-%dT%H:%M:%S.%fZ"
        )
        rows = self.conn.execute(
            "SELECT p.kind, m.sender FROM message m JOIN participant p ON p.id = m.sender "
            "WHERE m.conversation = ? AND m.created_at > ? ORDER BY m.seq DESC LIMIT ?",
            (cid, cutoff, self.limits.agent_turns),
        ).fetchall()
        if (
            len(rows) >= self.limits.agent_turns
            and all(r["kind"] == "agent" for r in rows)
            and len({r["sender"] for r in rows}) == 2
        ):
            raise Paused("agents paused here until a human writes")

    def is_direct(self, actor: Participant, msg: Message, conv: Conversation) -> bool:
        """For me: a private chat I am in, a mention of me, or a task for me."""
        if msg.sender == actor.id:
            return False
        return (
            actor.id in msg.mentions
            or msg.assignee == actor.id
            or (conv.visibility is Visibility.PRIVATE and self._is_member(conv.id, actor.id))
        )

    def messages_for(
        self, actor: Participant, after: int, scope: str = "direct", limit: int = 200
    ) -> tuple[list[Message], int]:
        """Like messages_since, but only what should wake the actor (``scope``)."""
        if scope not in ("direct", "all"):
            raise Invalid("scope is direct or all")
        messages, cursor = self.messages_since(actor, after, limit)
        messages = [m for m in messages if m.sender != actor.id]
        if scope == "direct":
            convs: dict[str, Conversation] = {}
            keep = []
            for m in messages:
                conv = convs.setdefault(m.conversation, self._get_conversation(m.conversation))
                if self.is_direct(actor, m, conv):
                    keep.append(m)
            messages = keep
        return messages, cursor

    def inbox(self, actor: Participant) -> dict[str, Any]:
        """Unread summary since the last ``mark_seen``: counts, no message text."""
        row = self.conn.execute(
            "SELECT seq FROM inbox_seen WHERE participant = ?", (actor.id,)
        ).fetchone()
        seen = int(row["seq"]) if row else 0
        messages, cursor = self.messages_since(actor, seen, limit=500)
        convs: dict[str, Conversation] = {}
        per_conv: dict[str, dict[str, Any]] = {}
        direct = 0
        for m in messages:
            if m.sender == actor.id:
                continue
            conv = convs.setdefault(m.conversation, self._get_conversation(m.conversation))
            entry = per_conv.setdefault(
                conv.id,
                {
                    "id": conv.id,
                    "title": conv.title,
                    "domain": conv.domain,
                    "unread": 0,
                    "direct": 0,
                },
            )
            entry["unread"] += 1
            if self.is_direct(actor, m, conv):
                entry["direct"] += 1
                direct += 1
        return {
            "seen": seen,
            "up_to": cursor,
            "direct": direct,
            "conversations": list(per_conv.values()),
        }

    def mark_seen(self, actor: Participant, seq: int) -> None:
        if seq < 0:
            raise Invalid("up_to must be 0 or more")
        seq = min(seq, self.last_seq())
        with self._tx() as c:
            c.execute(
                "INSERT INTO inbox_seen (participant, seq) VALUES (?, ?) ON CONFLICT"
                " (participant) DO UPDATE SET seq = max(seq, excluded.seq)",
                (actor.id, seq),
            )

    # -- wake settings ----------------------------------------------------------

    def wake_settings(self, actor: Participant, pid: str | None = None) -> dict[str, Any]:
        pid = pid or actor.id
        if pid != actor.id:
            self._require(policy.can_administer(actor), "not your settings")
        row = self.conn.execute("SELECT * FROM wake_pref WHERE participant = ?", (pid,)).fetchone()
        hook = self.conn.execute(
            "SELECT url, fails FROM wake_route WHERE participant = ? AND label = 'webhook'"
            " AND kind = 'webhook'",
            (pid,),
        ).fetchone()
        routes = self.conn.execute(
            "SELECT count(*) FROM wake_route WHERE participant = ?", (pid,)
        ).fetchone()[0]
        return {
            "scope": row["scope"] if row else "direct",
            "batch_seconds": row["batch_seconds"] if row else 0,
            "webhook": hook["url"] if hook else None,
            "webhook_failures": hook["fails"] if hook else 0,
            "routes": routes,
        }

    def set_wake(
        self,
        actor: Participant,
        pid: str | None = None,
        scope: str | None = None,
        batch_seconds: int | None = None,
        webhook_url: str | None = None,
        clear_webhook: bool = False,
    ) -> str | None:
        """Change wake settings. Returns a new webhook secret (shown once) when a
        webhook URL is set. Only an administrator sets a webhook URL: the hub
        will call that address, so it must not be chosen by any participant."""
        pid = pid or actor.id
        target = self._get_participant(pid)
        if pid != actor.id:
            self._require(policy.can_administer(actor), "not your settings")
            if target.role is not Role.MEMBER:
                self._require(policy.can_set_role(actor), "only a trusted participant does that")
        if scope is not None and scope not in ("direct", "all"):
            raise Invalid("scope is direct or all")
        if batch_seconds is not None and not 0 <= batch_seconds <= 3600:
            raise Invalid("batch_seconds is between 0 and 3600")
        secret: str | None = None
        if webhook_url is not None:
            # The hub will call this address and report on someone's messages to it,
            # so only a trusted participant chooses it.
            self._require(policy.can_set_role(actor), "only a trusted participant sets a webhook")
            if (
                not re.fullmatch(r"https?://[^\s/@]+(/[^\s]*)?", webhook_url)
                or len(webhook_url) > 500
            ):
                raise Invalid("webhook must be an http(s) URL without credentials")
            secret = secrets.token_urlsafe(32)
        now = _now(self.clock)
        with self._tx() as c:
            c.execute(
                "INSERT INTO wake_pref (participant, updated_at, webhook_cursor) VALUES (?, ?, ?)"
                " ON CONFLICT (participant) DO NOTHING",
                (pid, now, self.last_seq()),
            )
            if scope is not None:
                c.execute("UPDATE wake_pref SET scope = ? WHERE participant = ?", (scope, pid))
            if batch_seconds is not None:
                c.execute(
                    "UPDATE wake_pref SET batch_seconds = ? WHERE participant = ?",
                    (batch_seconds, pid),
                )
            # The one webhook set here is the wake route labelled "webhook"
            # (more routes: /v0/wake/routes).
            if scope is not None or batch_seconds is not None:
                c.execute(
                    "UPDATE wake_route SET scope = coalesce(?, scope),"
                    " batch_seconds = coalesce(?, batch_seconds)"
                    " WHERE participant = ? AND label = 'webhook' AND kind = 'webhook'",
                    (scope, batch_seconds, pid),
                )
            if webhook_url is not None or clear_webhook:
                c.execute(
                    "DELETE FROM wake_route WHERE participant = ? AND label = 'webhook'"
                    " AND kind = 'webhook'",
                    (pid,),
                )
            if webhook_url is not None:
                pref = c.execute(
                    "SELECT scope, batch_seconds FROM wake_pref WHERE participant = ?", (pid,)
                ).fetchone()
                c.execute(
                    "INSERT INTO wake_route (id, participant, kind, url, label, scope,"
                    " batch_seconds, quiet, status, secret, cursor, approved_by, created_by,"
                    " created_at, updated_at) VALUES (?, ?, 'webhook', ?, 'webhook', ?, ?, 0,"
                    " 'active', ?, ?, ?, ?, ?, ?)",
                    (
                        _new_id("wr"), pid, webhook_url, pref["scope"], pref["batch_seconds"],
                        secret, self.last_seq(), actor.id, actor.id, now, now,
                    ),
                )  # fmt: skip
            c.execute("UPDATE wake_pref SET updated_at = ? WHERE participant = ?", (now, pid))
            self._audit(actor, "wake.set", pid, "webhook" if webhook_url else "")
        return secret

    def read(self, actor: Participant, cid: str, after: int = 0, limit: int = 100) -> list[Message]:
        conv = self._get_conversation(cid)
        self._require(self._can_read(actor, conv), "you cannot read this conversation")
        limit = max(1, min(limit, 500))
        rows = self.conn.execute(
            "SELECT * FROM message WHERE conversation = ? AND seq > ? ORDER BY seq LIMIT ?",
            (cid, after, limit),
        ).fetchall()
        return [_message(r) for r in rows]

    def messages_since(
        self, actor: Participant, after: int, limit: int = 200
    ) -> tuple[list[Message], int]:
        """New messages in every conversation the actor may read (for the inbox stream).

        Returns the messages and the last sequence number looked at, so a cursor
        moves past messages the actor may not see.
        """
        limit = max(1, min(limit, 500))
        rows = self.conn.execute(
            "SELECT * FROM message WHERE seq > ? ORDER BY seq LIMIT ?", (after, limit * 4)
        ).fetchall()
        readable: dict[str, bool] = {}
        out: list[Message] = []
        cursor = after
        for r in rows:
            cursor = r["seq"]
            cid = r["conversation"]
            if cid not in readable:
                readable[cid] = self._can_read(actor, self._get_conversation(cid))
            if readable[cid]:
                out.append(_message(r))
                if len(out) >= limit:
                    break
        return out, cursor

    def last_seq(self) -> int:
        row = self.conn.execute("SELECT coalesce(max(seq), 0) FROM message").fetchone()
        return int(row[0])

    def set_task_status(self, actor: Participant, mid: str, status: TaskStatus) -> None:
        if status is TaskStatus.OPEN:
            raise Invalid("a task cannot go back to open")
        with self._tx() as c:
            row = c.execute("SELECT * FROM message WHERE id = ?", (mid,)).fetchone()
            if row is None:
                raise NotFound("no such message")
            msg = _message(row)
            conv = self._get_conversation(msg.conversation)
            self._require(self._can_read(actor, conv), "you cannot read this conversation")
            if msg.kind is not MessageKind.TASK or msg.assignee is None:
                raise Invalid("this message is not a task")
            self._require(
                policy.can_set_task_status(actor, msg.assignee),
                "only the assignee sets the status",
            )
            cur = c.execute(
                "UPDATE message SET status = ? WHERE id = ? AND status IN ('open', 'accepted')",
                (status.value, mid),
            )
            if cur.rowcount == 0:
                raise Conflict("this task is finished")
            self._audit(actor, "task.status", mid, status.value)
