"""Registers: typed lists that the hub can check and link.

A register is a name plus a list of fields. Entries keep every version, like
handbook pages. Fields can point at participants, components, handbook pages
or other entries, so the hub can show what is broken or out of date: access
held by someone who left, a component nobody owns, a review date that passed.

New registers are defined at run time (no release needed). The default
registers below are created on first use.
"""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from hub import handbook, policy, privacy
from hub.model import Participant
from hub.service import Conflict, Hub, Invalid, NotFound, _now

TYPES = ("text", "longtext", "participant", "component", "page", "url", "date", "enum", "list")
_NAME = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
_KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,79}$")
MAX_VALUE = 4000

# What LED needs to run and be rebuilt from the handbook (see the bootstrap page).
DEFAULTS: dict[str, dict[str, Any]] = {
    "components": {
        "title": "Components",
        "about": "Every part of the estate: what it needs, how to install it and how to check it."
        " A Concierge builds the estate in dependency order from this list; every step also has"
        " a manual path that works without AI.",
        "class": "shared",
        "fields": [
            {"name": "purpose", "type": "text", "required": True},
            {"name": "depends_on", "type": "list", "of": "component"},
            {"name": "source", "type": "text"},
            {"name": "install", "type": "page"},
            {"name": "manual", "type": "page"},
            {"name": "check", "type": "text"},
            {
                "name": "status",
                "type": "enum",
                "options": ["wanted", "present", "missing", "broken"],
                "required": True,
            },
            {"name": "owner", "type": "participant"},
            {"name": "checked_at", "type": "date", "max_age_days": 30},
        ],
    },
    "access": {
        "title": "Access",
        "about": "Who has which access to which machine or service. Where the secret lives,"
        " never its value.",
        "class": "shared",
        "fields": [
            {"name": "holder", "type": "participant", "required": True},
            {"name": "to", "type": "component", "required": True},
            {
                "name": "kind",
                "type": "enum",
                "options": ["account", "ssh", "token", "key", "role", "other"],
                "required": True,
            },
            {"name": "scope", "type": "text"},
            {"name": "secret_ref", "type": "text"},
            {"name": "since", "type": "date"},
            {"name": "approved_by", "type": "participant"},
            {"name": "review_by", "type": "date", "due": True},
        ],
    },
    "roles": {
        "title": "Roles",
        "about": "Who leads what, who reports to whom and what each may decide.",
        "class": "rules",
        "fields": [
            {"name": "holder", "type": "participant", "required": True},
            {"name": "role", "type": "text", "required": True},
            {"name": "reports_to", "type": "participant"},
            {"name": "decides", "type": "longtext"},
            {"name": "domains", "type": "list", "of": "text"},
        ],
    },
    "repos": {
        "title": "Repositories",
        "about": "Code lives in repositories; everything else lives in the hub.",
        "class": "shared",
        "fields": [
            {"name": "url", "type": "url", "required": True},
            {"name": "purpose", "type": "text"},
            {
                "name": "visibility",
                "type": "enum",
                "options": ["public", "private"],
                "required": True,
            },
            {"name": "owner", "type": "participant"},
            {"name": "component", "type": "component"},
            {"name": "version", "type": "text"},
        ],
    },
    "waiting": {
        "title": "Waiting on the maintainer",
        "about": "Open points that need the decider, with who raised them and since when.",
        "class": "shared",
        "fields": [
            {"name": "what", "type": "longtext", "required": True},
            {"name": "raised_by", "type": "participant"},
            {"name": "since", "type": "date", "required": True},
            {"name": "page", "type": "page"},
            {"name": "status", "type": "enum", "options": ["open", "done"], "required": True},
        ],
    },
}


def _check_fields(fields: Any) -> list[dict[str, Any]]:
    if not isinstance(fields, list) or not fields or len(fields) > 40:
        raise Invalid("fields is a list of 1 to 40 field definitions")
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for f in fields:
        if not isinstance(f, dict):
            raise Invalid("each field is an object")
        name, typ = f.get("name"), f.get("type")
        if not isinstance(name, str) or not _NAME.match(name.replace("_", "-")) or name in seen:
            raise Invalid(f"field name {name!r} must be unique lower-case words")
        if typ not in TYPES:
            raise Invalid(f"field type is one of {', '.join(TYPES)}")
        seen.add(name)
        clean: dict[str, Any] = {"name": name, "type": typ, "required": bool(f.get("required"))}
        if typ == "enum":
            opts = f.get("options")
            if not (isinstance(opts, list) and opts and all(isinstance(o, str) for o in opts)):
                raise Invalid(f"enum field {name} needs options")
            clean["options"] = opts
        if typ == "list":
            of = f.get("of", "text")
            if of not in ("text", "participant", "component", "page"):
                raise Invalid(f"list field {name} holds text, participant, component or page")
            clean["of"] = of
        if typ == "date":
            if f.get("due"):
                clean["due"] = True
            if isinstance(f.get("max_age_days"), int) and f["max_age_days"] > 0:
                clean["max_age_days"] = f["max_age_days"]
        out.append(clean)
    return out


def _ensure_defaults(hub: Hub) -> None:
    missing = [
        n
        for n in DEFAULTS
        if not hub.conn.execute("SELECT 1 FROM hb_register WHERE name = ?", (n,)).fetchone()
    ]
    if not missing:
        return
    with hub._tx() as c:
        for n in missing:
            d = DEFAULTS[n]
            c.execute(
                "INSERT OR IGNORE INTO hb_register (name, title, about, fields, class, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    n,
                    d["title"],
                    d["about"],
                    json.dumps(_check_fields(d["fields"])),
                    d["class"],
                    _now(hub.clock),
                ),
            )


def _register(hub: Hub, name: str) -> dict[str, Any]:
    _ensure_defaults(hub)
    row = hub.conn.execute("SELECT * FROM hb_register WHERE name = ?", (name,)).fetchone()
    if row is None:
        raise NotFound("no such register")
    out = dict(row)
    out["fields"] = json.loads(row["fields"])
    return out


def list_registers(hub: Hub, actor: Participant) -> list[dict[str, Any]]:
    hub._require(actor.active, "blocked")
    _ensure_defaults(hub)
    rows = hub.conn.execute(
        "SELECT r.name, r.title, r.about, r.class,"
        " (SELECT count(*) FROM hb_entry_now e WHERE e.register = r.name AND e.retired = 0) AS n"
        " FROM hb_register r ORDER BY r.name"
    ).fetchall()
    return [dict(r) for r in rows]


def define(
    hub: Hub,
    actor: Participant,
    name: str,
    title: str,
    fields: Any,
    about: str = "",
    cls: str = "shared",
) -> dict[str, Any]:
    """Create a register or change its fields (admin and trusted; a rules
    register only trusted). Old entries keep their data."""
    hub._require(
        actor.active and not actor.delegated and policy.can_administer(actor),
        "only admin or trusted define registers",
    )
    if not _NAME.match(name or ""):
        raise Invalid("a register name is lower-case words with '-'")
    if cls not in handbook.CLASSES or cls in ("own", "domain"):
        raise Invalid("a register is shared or rules")
    title = handbook._clean(title, 200, "title").strip()
    about = handbook._clean(about, MAX_VALUE, "about").strip()
    if not title:
        raise Invalid("a register needs a title")
    clean = _check_fields(fields)
    _ensure_defaults(hub)
    old = hub.conn.execute("SELECT class FROM hb_register WHERE name = ?", (name,)).fetchone()
    if "rules" in (cls, old["class"] if old else None):
        hub._require(
            handbook._is_human_trusted(actor), "only a trusted human changes a rules register"
        )
    with hub._tx() as c:
        c.execute(
            "INSERT INTO hb_register (name, title, about, fields, class, updated_by, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET title = excluded.title,"
            " about = excluded.about, fields = excluded.fields, class = excluded.class,"
            " updated_by = excluded.updated_by, updated_at = excluded.updated_at",
            (name, title, about, json.dumps(clean), cls, actor.id, _now(hub.clock)),
        )
        hub._audit(actor, "register.define", name, cls)
    return _register(hub, name)


def _meta(reg: dict[str, Any]) -> dict[str, Any]:
    return {"class": reg["class"], "owner": reg["owner"], "domain": reg["domain"]}


def _rights(hub: Hub, actor: Participant, reg: dict[str, Any]) -> bool:
    if reg["class"] == "rules":
        return handbook._is_human_trusted(actor) and not actor.delegated
    return handbook.rights(hub, actor, _meta(reg))[0]


def _value(hub: Hub, actor: Participant, field: dict[str, Any], raw: Any, typ: str) -> Any:
    name = field["name"]
    if typ == "list":
        if not isinstance(raw, list) or len(raw) > 50:
            raise Invalid(f"{name} is a list of at most 50 items")
        return [_value(hub, actor, field, v, field["of"]) for v in raw]
    if not isinstance(raw, str):
        raise Invalid(f"{name} must be text")
    text = handbook._clean(raw, MAX_VALUE, name).strip()
    if typ == "participant":
        return hub.resolve_participant(actor, text)
    if typ in ("component", "page"):
        if typ == "page":
            handbook.check_path(text)
        elif not _KEY.match(text):
            raise Invalid(f"{name} is a component key")
        return text
    if typ == "url" and not text.startswith("https://"):
        raise Invalid(f"{name} must start with https://")
    if typ == "date":
        try:
            date.fromisoformat(text)
        except ValueError:
            raise Invalid(f"{name} is a date like 2026-12-31") from None
    if typ == "enum" and text not in field["options"]:
        raise Invalid(f"{name} is one of {', '.join(field['options'])}")
    if typ in ("text",) and "\n" in text:
        raise Invalid(f"{name} is one line")
    return text


def _clean_data(hub: Hub, actor: Participant, reg: dict[str, Any], data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise Invalid("data is an object of field values")
    known = {f["name"]: f for f in reg["fields"]}
    unknown = set(data) - set(known)
    if unknown:
        raise Invalid("unknown fields: " + ", ".join(sorted(unknown)))
    out: dict[str, Any] = {}
    for name, f in known.items():
        raw = data.get(name)
        if raw in (None, "", []):
            if f["required"]:
                raise Invalid(f"{name} is required")
            continue
        out[name] = _value(hub, actor, f, raw, f["type"])
    found = privacy.findings(json.dumps(out, ensure_ascii=False))
    if found:
        raise Invalid(
            "the entry seems to hold "
            + ", ".join(sorted(set(found)))
            + "; point to where it is kept instead"
        )
    return out


def put_entry(
    hub: Hub,
    actor: Participant,
    name: str,
    key: str,
    data: Any,
    base_version: int,
    reason: str = "",
    retired: bool = False,
) -> dict[str, Any]:
    reg = _register(hub, name)
    hub._require(_rights(hub, actor, reg), "you may not change this register")
    if not _KEY.match(key or ""):
        raise Invalid("an entry key is lower-case words with '-'")
    reason = handbook._clean(reason, handbook.MAX_REASON, "reason").strip()
    clean = _clean_data(hub, actor, reg, data)
    with hub._tx() as c:
        row = c.execute(
            "SELECT version, data, retired FROM hb_entry_now WHERE register = ? AND key = ?",
            (name, key),
        ).fetchone()
        current = row["version"] if row else 0
        if base_version != current:
            raise Conflict(f"the entry is at version {current}, not {base_version}; read it again")
        body = json.dumps(clean, sort_keys=True, ensure_ascii=False)
        if row and row["data"] == body and bool(row["retired"]) == retired:
            raise Invalid("nothing changed")
        c.execute(
            "INSERT INTO hb_entry (register, key, version, data, retired, reason, author, token,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                name,
                key,
                current + 1,
                body,
                int(retired),
                reason,
                actor.id,
                actor.token,
                _now(hub.clock),
            ),
        )
        hub._audit(
            actor,
            "register.retire" if retired else "register.put",
            f"{name}/{key}",
            f"v{current + 1}",
        )
    return {"register": name, "key": key, "version": current + 1, "retired": retired}


def _entry(row: Any) -> dict[str, Any]:
    return {
        "key": row["key"],
        "version": row["version"],
        "data": json.loads(row["data"]),
        "retired": bool(row["retired"]),
        "author": row["author"],
        "reason": row["reason"],
        "updated_at": row["created_at"],
    }


def read_register(hub: Hub, actor: Participant, name: str, retired: bool = False) -> dict[str, Any]:
    hub._require(actor.active, "blocked")
    reg = _register(hub, name)
    rows = hub.conn.execute(
        "SELECT * FROM hb_entry_now WHERE register = ? AND (? OR retired = 0) ORDER BY key",
        (name, int(retired)),
    ).fetchall()
    return {
        "name": name,
        "title": reg["title"],
        "about": reg["about"],
        "class": reg["class"],
        "fields": reg["fields"],
        "may_edit": _rights(hub, actor, reg),
        "entries": [_entry(r) for r in rows],
    }


def entry_history(hub: Hub, actor: Participant, name: str, key: str) -> list[dict[str, Any]]:
    hub._require(actor.active, "blocked")
    _register(hub, name)
    rows = hub.conn.execute(
        "SELECT * FROM hb_entry WHERE register = ? AND key = ? ORDER BY version DESC", (name, key)
    ).fetchall()
    if not rows:
        raise NotFound("no such entry")
    return [_entry(r) for r in rows]


def order(hub: Hub, actor: Participant) -> list[str]:
    """Component keys in the order to build them: each after what it depends on."""
    comps = {
        e["key"]: e["data"].get("depends_on", [])
        for e in read_register(hub, actor, "components")["entries"]
    }
    done: list[str] = []
    state: dict[str, int] = {}

    def visit(k: str, trail: list[str]) -> None:
        if state.get(k) == 2 or k not in comps:
            return
        if state.get(k) == 1:
            raise Conflict(
                "components depend on each other in a circle: " + " > ".join([*trail, k])
            )
        state[k] = 1
        for d in comps[k]:
            visit(d, [*trail, k])
        state[k] = 2
        done.append(k)

    for k in sorted(comps):
        visit(k, [])
    return done


def checks(hub: Hub, actor: Participant) -> list[dict[str, str]]:
    """What in the registers needs attention."""
    hub._require(actor.active, "blocked")
    _ensure_defaults(hub)
    today = date.fromisoformat(_now(hub.clock)[:10])
    people = {
        r["id"]: bool(r["active"])
        for r in hub.conn.execute("SELECT id, active FROM participant").fetchall()
    }
    pages = {r["path"] for r in hub.conn.execute("SELECT path FROM hb_page").fetchall()}
    comps = {
        r["key"]
        for r in hub.conn.execute(
            "SELECT key FROM hb_entry_now WHERE register = 'components' AND retired = 0"
        ).fetchall()
    }
    out: list[dict[str, str]] = []

    def flag(reg: str, key: str, problem: str) -> None:
        out.append({"register": reg, "key": key, "problem": problem})

    for reg in hub.conn.execute("SELECT name, fields FROM hb_register ORDER BY name").fetchall():
        fields = json.loads(reg["fields"])
        for row in hub.conn.execute(
            "SELECT key, data FROM hb_entry_now WHERE register = ? AND retired = 0 ORDER BY key",
            (reg["name"],),
        ).fetchall():
            data = json.loads(row["data"])
            for f in fields:
                v = data.get(f["name"])
                if f["required"] and v in (None, "", []):
                    flag(reg["name"], row["key"], f"{f['name']} is empty")
                if v in (None, "", []):
                    continue
                typ = f.get("of") if f["type"] == "list" else f["type"]
                for item in v if isinstance(v, list) else [v]:
                    if typ == "participant" and not people.get(item):
                        flag(
                            reg["name"],
                            row["key"],
                            f"{f['name']}: {item} is not an active participant",
                        )
                    if typ == "component" and item not in comps:
                        flag(reg["name"], row["key"], f"{f['name']}: no component {item}")
                    if typ == "page" and item not in pages:
                        flag(reg["name"], row["key"], f"{f['name']}: no page {item}")
                if f["type"] == "date":
                    d = date.fromisoformat(v)
                    if f.get("due") and d < today:
                        flag(reg["name"], row["key"], f"{f['name']} passed ({v})")
                    age = f.get("max_age_days")
                    if age and (today - d).days > age:
                        flag(reg["name"], row["key"], f"{f['name']} older than {age} days ({v})")
            if reg["name"] == "components":
                if data.get("status") in ("missing", "broken"):
                    flag("components", row["key"], f"status {data['status']}")
                if not data.get("owner"):
                    flag("components", row["key"], "no owner")
                if not data.get("manual"):
                    flag("components", row["key"], "no manual path (works without AI)")
    return out
