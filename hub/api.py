"""HTTP API (WSGI, JSON). Every request needs ``Authorization: Bearer <token>``.

Routes (all under /v0):

    GET  /me
    GET  /domains
    POST /domains                                  {"name"}
    PUT  /domains/{domain}/access/{participant}    {"layer": "view|advise|manage|none"}
    POST /participants                             {"name", "kind", "role"?}
    POST /participants/{id}/tokens                 {"label", "days"?}
    POST /participants/{id}/block | /unblock
    GET  /participants/{id or name}                profile: about, contact, role, domains
    PUT  /profile | /participants/{id}/profile     {"about"?, "contact"?}
    GET  /handbook?prefix=                         pages
    GET  /handbook/page?path=&version=             one page (a version)
    PUT  /handbook/page                            {"path", "body", "base_version", "reason"?}
    GET  /handbook/history?path= | /handbook/diff?path=&from=&to=
    POST /handbook/restore                         {"path", "version", "base_version", "reason"?}
    GET  /handbook/search?q=
    POST /handbook/proposals                       {"path", "body", "base_version", "reason"?}
    GET  /handbook/proposals?status=&path= | /handbook/proposals/{id}
    POST /handbook/proposals/{id}/decision         {"decision": accept|reject|withdraw, "note"?}
    PUT  /handbook/meta                            {"path", "class", "owner"?, "domain"?}
    POST /handbook/log                             {"kind"?, "text", "page"?}
    GET  /handbook/values | PUT /handbook/values    {"key", "value" | null}  (admin, trusted)
    GET  /registers | /registers/checks | /registers/components/order
    GET  /registers/{name}?retired=1 | PUT /registers/{name} {"title", "fields", "about"?, "class"?}
    GET  /registers/{name}/entries/{key}           versions
    PUT  /registers/{name}/entries/{key}           {"data", "base_version", "reason"?, "retired"?}
    GET  /handbook/log?author=&kind=&before=&limit=
    DELETE /tokens/{id}
    GET  /conversations
    POST /conversations                            {"domain", "visibility", "title", "members"?}
    GET  /conversations/{id}/members
    POST /conversations/{id}/members               {"participant"}
    GET  /conversations/{id}/messages?after=&limit=
    POST /conversations/{id}/messages              {"text", "kind"?, "reply_to"?, "assignee"?}
    POST /messages/{id}/status                     {"status"}
    GET  /health                                   (no token)
    GET  /wake/beacons | POST /wake/beacons {"label"} | DELETE /wake/beacons/{id}
    GET  /beacon/{secret}                          (no token) {"state", "direct"}
"""

from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict
from enum import Enum
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote_plus, urlsplit

from hub import attention, beacon, export, handbook, mcp, oauth, passkeys, registers, wake
from hub.model import Kind, Layer, MessageKind, Participant, Role, TaskStatus, Visibility
from hub.service import Forbidden, Hub, HubError, Invalid, NotFound

MAX_BODY = 64 * 1024

StartResponse = Callable[[str, list[tuple[str, str]]], Any]
Environ = dict[str, Any]


class TooManyStreams(HubError):
    status = 429
    code = "too_many_streams"


class Unauthorized(HubError):
    status = 401
    code = "unauthorized"


def _jsonable(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if hasattr(value, "__dataclass_fields__"):
        return _jsonable(asdict(value))
    return value


def _enum(cls: type[Enum], value: Any, what: str) -> Any:
    try:
        return cls(value)
    except ValueError:
        raise Invalid(f"unknown {what}") from None


def _layer(value: Any) -> Layer:
    names = {"none": Layer.NONE, "view": Layer.VIEW, "advise": Layer.ADVISE, "manage": Layer.MANAGE}
    if not isinstance(value, str) or value not in names:
        raise Invalid("layer is one of none, view, advise, manage")
    return names[value]


def _str(body: dict[str, Any], key: str, required: bool = True) -> Any:
    value = body.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise Invalid(f"{key} must be a string")
    return value


def _strlist(body: dict[str, Any], key: str) -> list[str]:
    value = body.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise Invalid(f"{key} must be a list of strings")
    return value


Handler = Callable[[Hub, Participant, dict[str, Any], dict[str, list[str]], tuple[str, ...]], Any]
_ROUTES: list[tuple[str, re.Pattern[str], Handler]] = []
_ID = r"([A-Za-z0-9_\-]{1,64})"


def route(method: str, pattern: str) -> Callable[[Handler], Handler]:
    def register(fn: Handler) -> Handler:
        _ROUTES.append((method, re.compile("^/v0" + pattern.replace("{}", _ID) + "$"), fn))
        return fn

    return register


@route("GET", "/me")
def _me(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return hub.me(actor)


@route("GET", "/participants")
def _participants(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return hub.list_participants(actor)


@route("GET", "/domains")
def _domains(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return hub.list_domains(actor)


@route("POST", "/domains")
def _create_domain(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    hub.create_domain(actor, _str(body, "name"))
    return {"ok": True}


@route("PUT", "/domains/{}/access/{}")
def _grant(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    hub.grant(actor, a[0], a[1], _layer(body.get("layer")))
    return {"ok": True}


def _q(q: dict[str, list[str]], key: str, required: bool = True) -> str:
    raw = q.get(key, [""])[0]
    if required and not raw:
        raise Invalid(f"{key} is required")
    return raw


def _version(q: dict[str, list[str]], key: str) -> int | None:
    return (_int(q, key, 0) or None) if key in q else None


@route("GET", "/handbook")
def _hb_list(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return handbook.list_pages(hub, actor, _q(q, "prefix", required=False))


@route("GET", "/handbook/page")
def _hb_read(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return handbook.read(hub, actor, _q(q, "path"), _version(q, "version"))


@route("PUT", "/handbook/page")
def _hb_write(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    base = body.get("base_version", 0)
    if not isinstance(base, int) or isinstance(base, bool):
        raise Invalid("base_version must be a whole number")
    return handbook.write(
        hub,
        actor,
        _str(body, "path"),
        _str(body, "body"),
        base,
        _str(body, "reason", required=False) or "",
        source=_str(body, "source", required=False) or "",
    )


@route("GET", "/handbook/history")
def _hb_history(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return handbook.history(hub, actor, _q(q, "path"))


@route("GET", "/handbook/diff")
def _hb_diff(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return handbook.diff(hub, actor, _q(q, "path"), _int(q, "from", 1), _int(q, "to", 1))


@route("POST", "/handbook/restore")
def _hb_restore(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    nums = [body.get("version"), body.get("base_version")]
    if not all(isinstance(n, int) and not isinstance(n, bool) for n in nums):
        raise Invalid("version and base_version must be whole numbers")
    return handbook.restore(
        hub,
        actor,
        _str(body, "path"),
        int(body["version"]),
        int(body["base_version"]),
        _str(body, "reason", required=False) or "",
    )


@route("GET", "/handbook/search")
def _hb_search(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return handbook.search(hub, actor, _q(q, "q"))


def _whole(body: Any, key: str) -> int:
    n = body.get(key, 0)
    if not isinstance(n, int) or isinstance(n, bool):
        raise Invalid(f"{key} must be a whole number")
    return n


@route("POST", "/handbook/proposals")
def _hb_propose(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return handbook.propose(
        hub,
        actor,
        _str(body, "path"),
        _str(body, "body"),
        _whole(body, "base_version"),
        _str(body, "reason", required=False) or "",
    )


@route("GET", "/handbook/proposals")
def _hb_proposals(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    status = _q(q, "status", required=False) or "open"
    return handbook.proposals(
        hub, actor, None if status == "all" else status, _q(q, "path", required=False) or None
    )


@route("GET", "/handbook/proposals/{}")
def _hb_proposal(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return handbook.proposal(hub, actor, a[0])


@route("POST", "/handbook/proposals/{}/decision")
def _hb_review(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return handbook.review(
        hub, actor, a[0], _str(body, "decision"), _str(body, "note", required=False) or ""
    )


@route("PUT", "/handbook/meta")
def _hb_meta(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return handbook.set_meta(
        hub,
        actor,
        _str(body, "path"),
        _str(body, "class"),
        _str(body, "owner", required=False) or None,
        _str(body, "domain", required=False) or None,
    )


@route("GET", "/registers")
def _reg_list(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return registers.list_registers(hub, actor)


@route("GET", "/registers/checks")
def _reg_checks(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return registers.checks(hub, actor)


@route("GET", "/registers/components/order")
def _reg_order(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return registers.order(hub, actor)


@route("GET", "/registers/{}")
def _reg_read(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return registers.read_register(hub, actor, a[0], _q(q, "retired", required=False) == "1")


@route("PUT", "/registers/{}")
def _reg_define(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return registers.define(
        hub,
        actor,
        a[0],
        _str(body, "title"),
        body.get("fields"),
        _str(body, "about", required=False) or "",
        _str(body, "class", required=False) or "shared",
    )


@route("GET", "/registers/{}/entries/{}")
def _reg_history(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return registers.entry_history(hub, actor, a[0], a[1])


@route("PUT", "/registers/{}/entries/{}")
def _reg_put(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return registers.put_entry(
        hub,
        actor,
        a[0],
        a[1],
        body.get("data"),
        _whole(body, "base_version"),
        _str(body, "reason", required=False) or "",
        body.get("retired") is True,
    )


@route("GET", "/handbook/values")
def _hb_values(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return export.list_values(hub, actor)


@route("PUT", "/handbook/values")
def _hb_value(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    value = body.get("value")
    if value is not None and not isinstance(value, str):
        raise Invalid("value must be text or null")
    return export.set_value(hub, actor, _str(body, "key"), value)


@route("POST", "/handbook/log")
def _hb_log(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return handbook.log(
        hub,
        actor,
        _str(body, "kind", required=False) or "note",
        _str(body, "text"),
        _str(body, "page", required=False) or None,
    )


@route("GET", "/handbook/log")
def _hb_log_read(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return handbook.read_log(
        hub,
        actor,
        _q(q, "author", required=False) or None,
        _q(q, "kind", required=False) or None,
        _int(q, "before", 0),
        _int(q, "limit", 50),
    )


@route("GET", "/participants/{}")
def _profile(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return hub.profile(actor, hub.resolve_participant(actor, a[0]))


def _set_profile(hub: Hub, actor: Participant, pid: str | None, body: dict[str, Any]) -> Any:
    hub.set_profile(
        actor,
        pid,
        about=_str(body, "about", required=False),
        contact=_str(body, "contact", required=False),
    )
    return hub.profile(actor, pid or actor.id)


@route("PUT", "/profile")
def _profile_put(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return _set_profile(hub, actor, None, body)


@route("PUT", "/participants/{}/profile")
def _profile_put_other(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return _set_profile(hub, actor, a[0], body)


@route("POST", "/participants")
def _create_participant(hub: Hub, actor: Participant, body: Any, q: Any, a: Any) -> Any:
    role = _enum(Role, body.get("role", "member"), "role")
    p = hub.create_participant(
        actor, _str(body, "name"), _enum(Kind, body.get("kind"), "kind"), role
    )
    return p


@route("POST", "/participants/{}/tokens")
def _issue(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    days = body.get("days", 90)
    if days is not None and (not isinstance(days, int) or isinstance(days, bool)):
        raise Invalid("days must be a whole number or null")
    tid, token = hub.issue_token(actor, a[0], _str(body, "label"), days)
    return {
        "id": tid,
        "token": token,
        "link": f"/#join={token}",
        "note": "shown once; store it in the secrets service, or send the link privately",
    }


@route("POST", "/participants/{}/block")
def _block(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    hub.set_active(actor, a[0], False)
    return {"ok": True}


@route("POST", "/participants/{}/unblock")
def _unblock(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    hub.set_active(actor, a[0], True)
    return {"ok": True}


@route("DELETE", "/tokens/{}")
def _revoke(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    hub.revoke_token(actor, a[0])
    return {"ok": True}


@route("GET", "/conversations")
def _conversations(hub: Hub, actor: Participant, body: Any, q: Any, a: Any) -> Any:
    return hub.list_conversations(actor)


@route("POST", "/conversations")
def _start(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    members = body.get("members", [])
    if not isinstance(members, list) or not all(isinstance(m, str) for m in members):
        raise Invalid("members must be a list of participant ids")
    return hub.start_conversation(
        actor,
        _str(body, "domain"),
        _enum(Visibility, body.get("visibility"), "visibility"),
        _str(body, "title"),
        members,
    )


@route("GET", "/conversations/{}/members")
def _members(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return hub.members(actor, a[0])


@route("POST", "/conversations/{}/members")
def _invite(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    hub.invite(actor, a[0], _str(body, "participant"))
    return {"ok": True}


def _int(q: dict[str, list[str]], key: str, default: int) -> int:
    raw = q.get(key, [str(default)])[0]
    if not (raw.isascii() and raw.isdigit()) or len(raw) > 15:
        raise Invalid(f"{key} must be a whole number")
    return int(raw)


@route("GET", "/conversations/{}/messages")
def _read(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return hub.read(actor, a[0], after=_int(q, "after", 0), limit=_int(q, "limit", 100))


@route("POST", "/conversations/{}/messages")
def _post(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return hub.post(
        actor,
        a[0],
        _str(body, "text"),
        _enum(MessageKind, body.get("kind", "normal"), "kind"),
        reply_to=_str(body, "reply_to", required=False),
        assignee=_str(body, "assignee", required=False),
        mentions=_strlist(body, "mentions"),
    )


@route("GET", "/wake/beacons")
def _beacons(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return {"beacons": beacon.list_own(hub, actor)}


@route("POST", "/wake/beacons")
def _beacon_new(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return beacon.create(hub, actor, _str(body, "label"))


@route("DELETE", "/wake/beacons/{}")
def _beacon_revoke(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    beacon.revoke(hub, actor, a[0])
    return {"ok": True}


@route("GET", "/aria/check")
def _aria_check(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    """Gate for Aria, the shell tunnel: the proxy asks this before it lets a
    tunnel open. Only participants named in HUB_ARIA_ALLOW pass."""
    allowed = {p for p in os.environ.get("HUB_ARIA_ALLOW", "").split(",") if p.strip()}
    if actor.id not in allowed:
        raise Forbidden("no tunnel access")
    with hub._tx():
        hub._audit(actor, "aria.open", actor.id)
    return {"ok": True}


@route("GET", "/inbox")
def _inbox(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return hub.inbox(actor)


@route("POST", "/inbox/seen")
def _seen(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    up_to = body.get("up_to")
    if not isinstance(up_to, int) or isinstance(up_to, bool) or up_to < 0:
        raise Invalid("up_to must be a whole number")
    hub.mark_seen(actor, up_to)
    return {"ok": True}


@route("GET", "/wake")
def _wake_get(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return hub.wake_settings(actor)


def _set_wake(hub: Hub, actor: Participant, pid: str | None, body: dict[str, Any]) -> Any:
    batch = body.get("batch_seconds")
    if batch is not None and (not isinstance(batch, int) or isinstance(batch, bool)):
        raise Invalid("batch_seconds must be a whole number")
    secret = hub.set_wake(
        actor,
        pid,
        scope=_str(body, "scope", required=False),
        batch_seconds=batch,
        webhook_url=_str(body, "webhook_url", required=False),
        clear_webhook=body.get("clear_webhook") is True,
    )
    out = hub.wake_settings(actor, pid)
    if secret:
        out["webhook_secret"] = secret
        out["note"] = "secret shown once; the receiver checks X-Hub-Signature with it"
    return out


@route("PUT", "/wake")
def _wake_put(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return _set_wake(hub, actor, None, body)


@route("PUT", "/participants/{}/wake")
def _wake_other(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return _set_wake(hub, actor, a[0], body)


# -- overview: what waits for you ---------------------------------------------------


@route("GET", "/attention")
def _attention(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return attention.overview(hub, actor)


@route("POST", "/attention/act")
def _attention_act(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return attention.act(
        hub,
        actor,
        _str(body, "item"),
        _str(body, "action"),
        _str(body, "seen", required=False),
        _str(body, "when", required=False),
    )


@route("POST", "/conversations/{}/read")
def _conv_read(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    up_to = body.get("up_to")
    if up_to is not None and (not isinstance(up_to, int) or isinstance(up_to, bool)):
        raise Invalid("up_to must be a whole number")
    attention.mark_read(hub, actor, a[0], up_to)
    return {"ok": True}


# -- wake routes (docs/adr/0003) ---------------------------------------------------


def _routes_out(route: dict[str, Any], secret: str | None) -> dict[str, Any]:
    if secret:
        route = {**route, "secret": secret, "note": "secret shown once; keep it with the receiver"}
    return route


@route("GET", "/wake/routes")
def _wr_list(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return wake.list_routes(hub, actor, _q(q, "participant", required=False) or None)


@route("POST", "/wake/routes")
def _wr_add(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    batch = body.get("batch_seconds", 0)
    quiet = body.get("quiet", True)
    route, secret = wake.add_route(
        hub,
        actor,
        _str(body, "kind"),
        _str(body, "url"),
        pid=_str(body, "participant", required=False),
        label=_str(body, "label", required=False) or "",
        scope=_str(body, "scope", required=False) or "direct",
        batch_seconds=batch,
        quiet=quiet,
        secret=_str(body, "secret", required=False),
    )
    return _routes_out(route, secret)


@route("PUT", "/wake/routes/{}")
def _wr_change(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    route, secret = wake.change_route(hub, actor, a[0], body)
    return _routes_out(route, secret)


@route("DELETE", "/wake/routes/{}")
def _wr_remove(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    wake.remove_route(hub, actor, a[0])
    return {"ok": True}


@route("POST", "/wake/routes/{}/approve")
def _wr_approve(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return wake.approve_route(hub, actor, a[0], _str(body, "url"))


@route("POST", "/wake/routes/{}/test")
def _wr_test(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    return wake.test_route(hub, actor, a[0])


@route("POST", "/messages/{}/status")
def _status(hub: Hub, actor: Participant, body: Any, q: Any, a: tuple[str, ...]) -> Any:
    hub.set_task_status(actor, a[0], _enum(TaskStatus, body.get("status"), "status"))
    return {"ok": True}


_TOO_MANY = {
    "error": "too_many_attempts",
    "message": "too many failed attempts from this address; wait 10 minutes",
}
_TOO_MANY_CLIENTS = {
    "error": "too_many_registrations",
    "message": "too many new clients from this address; wait an hour",
}


def _reply(
    start: StartResponse,
    status: int,
    payload: Any,
    extra: list[tuple[str, str]] | None = None,
) -> Iterable[bytes]:
    reasons = {
        200: "OK",
        201: "Created",
        400: "Bad Request",
        401: "Unauthorized",
        202: "Accepted",
        403: "Forbidden",
        404: "Not Found",
        405: "Method Not Allowed",
        409: "Conflict",
        413: "Payload Too Large",
        429: "Too Many Requests",
        500: "Internal Server Error",
    }
    data = json.dumps(_jsonable(payload), ensure_ascii=False).encode("utf-8")
    start(
        f"{status} {reasons.get(status, '')}",
        [
            ("Content-Type", "application/json; charset=utf-8"),
            ("Content-Length", str(len(data))),
            ("Cache-Control", "no-store"),
            *_SECURITY_HEADERS,
            *(extra or []),
        ],
    )
    return [data]


WEB_DIR = Path(__file__).parent / "web"
_STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/oauth/authorize": ("oauth.html", "text/html; charset=utf-8"),
    "/static/oauth.js": ("oauth.js", "text/javascript; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/static/app.css": ("app.css", "text/css; charset=utf-8"),
    "/favicon.ico": ("icons/favicon.ico", "image/x-icon"),
    "/static/md.js": ("md.js", "text/javascript; charset=utf-8"),
    "/static/handbook.js": ("handbook.js", "text/javascript; charset=utf-8"),
    "/static/registers.js": ("registers.js", "text/javascript; charset=utf-8"),
    "/static/overview.js": ("overview.js", "text/javascript; charset=utf-8"),
    "/static/passkey.js": ("passkey.js", "text/javascript; charset=utf-8"),
    "/static/icons/bell.svg": ("icons/bell.svg", "image/svg+xml"),
    # The hub's own artwork (interface rule 46), made with the design system's app_icons.py.
    "/static/icons/favicon.ico": ("icons/favicon.ico", "image/x-icon"),
    "/static/icons/favicon-16.png": ("icons/favicon-16.png", "image/png"),
    "/static/icons/favicon-32.png": ("icons/favicon-32.png", "image/png"),
    "/static/icons/apple-touch-icon.png": ("icons/apple-touch-icon.png", "image/png"),
    "/static/icons/icon-192.png": ("icons/icon-192.png", "image/png"),
    "/static/icons/icon-512.png": ("icons/icon-512.png", "image/png"),
    "/static/icons/icon-maskable-512.png": ("icons/icon-maskable-512.png", "image/png"),
    "/static/icons/figure.png": ("icons/figure.png", "image/png"),
    "/static/icons/megavibe.svg": ("icons/megavibe.svg", "image/svg+xml"),
    "/static/icons/manifest.webmanifest": (
        "icons/manifest.webmanifest",
        "application/manifest+json",
    ),
    # The vendored design system (see web/ds/DESIGN-SYSTEM-VERSION).
    "/static/ds/tokens.css": ("ds/tokens.css", "text/css; charset=utf-8"),
    "/static/ds/base.css": ("ds/base.css", "text/css; charset=utf-8"),
    "/static/ds/i18n.js": ("ds/i18n.js", "text/javascript; charset=utf-8"),
    "/static/ds/icons/bot.svg": ("ds/icons/bot.svg", "image/svg+xml"),
    "/static/ds/icons/user-round.svg": ("ds/icons/user-round.svg", "image/svg+xml"),
}
_SECURITY_HEADERS = [
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("Strict-Transport-Security", "max-age=31536000"),
    (
        "Content-Security-Policy",
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'none'; "
        "frame-ancestors 'none'",
    ),
]
COOKIE = "hub_session"
PK_COOKIE = "hub_pk"  # binds a passkey sign-in challenge to this browser


def _passkey_routes(
    hub: Hub,
    actor: Participant,
    environ: Environ,
    start: StartResponse,
    method: str,
    path: str,
    public_url: str | None,
) -> Iterable[bytes]:
    """Your own passkeys: list, add (options, then the answer), remove."""
    if environ.get("hub.delegated") or environ.get("hub.short"):
        raise Forbidden("not with a token given to an app or an MVD proof")
    if path == "/v0/passkeys" and method == "GET":
        return _reply(start, 200, {"passkeys": passkeys.list_own(hub, actor)})
    if path == "/v0/passkeys/options" and method == "POST":
        return _reply(start, 200, passkeys.register_options(hub, actor, public_url))
    if path == "/v0/passkeys" and method == "POST":
        body = _read_body(environ)
        name = _str(body, "name", required=False) or ""
        out = passkeys.register(hub, actor, public_url, body.get("credential"), name)
        return _reply(start, 200, out)
    one = re.fullmatch(r"/v0/passkeys/(pk_[A-Za-z0-9_-]{1,64})", path)
    if one and method == "DELETE":
        return _reply(start, 200, passkeys.remove(hub, actor, one.group(1)))
    raise NotFound("no such route")


def _cookie(environ: Environ, name: str = COOKIE) -> str | None:
    jar = SimpleCookie()
    try:
        jar.load(environ.get("HTTP_COOKIE", ""))
    except Exception:
        return None
    morsel = jar.get(name)
    return morsel.value if morsel else None


Recheck = Callable[[Hub], "Participant | None"]


def _actor(hub: Hub, environ: Environ, method: str) -> tuple[Participant, Recheck]:
    """Who is calling, and how to check again later that the credential still holds."""
    auth = environ.get("HTTP_AUTHORIZATION", "")
    if auth.startswith("Bearer "):
        token = auth[len("Bearer ") :].strip()
        actor = hub.authenticate(token)
        if actor is None:
            raise Unauthorized("unknown, expired or revoked token")
        if hub.is_delegated(token):
            environ["hub.delegated"] = True
        if actor.mvd:
            # A five-minute MVD proof must not mint what outlives it (ADR 0004).
            environ["hub.short"] = True
        return actor, lambda h: h.authenticate(token)
    sid = _cookie(environ)
    if sid:
        # A browser cannot send a custom header cross-site without CORS, which
        # we never allow: that is the CSRF guard next to SameSite=Strict.
        if method != "GET" and environ.get("HTTP_X_HUB") != "1":
            raise Forbidden("missing X-Hub header")
        actor = hub.session_actor(sid)
        if actor is not None:
            return actor, lambda h: h.session_actor(sid)
    raise Unauthorized("sign in or send a bearer token")


class _Throttle:
    """Slows down guessing: per client address, at most ``limit`` events in
    ``window`` seconds (failed sign-ins, client registrations)."""

    def __init__(self, limit: int, window: float) -> None:
        self.limit = limit
        self.window = window
        self.events: dict[str, list[float]] = {}
        self.lock = threading.Lock()

    def _recent(self, key: str, now: float) -> list[float]:
        times = [t for t in self.events.get(key, []) if now - t < self.window]
        if times:
            self.events[key] = times
        else:
            self.events.pop(key, None)
        return times

    def blocked(self, key: str) -> bool:
        with self.lock:
            return len(self._recent(key, time.monotonic())) >= self.limit

    def add(self, key: str) -> None:
        with self.lock:
            now = time.monotonic()
            times = self._recent(key, now)
            times.append(now)
            self.events[key] = times
            if len(self.events) > 10_000:  # bound memory under a flood
                self.events.clear()


def client_address(environ: Environ) -> str:
    """The caller's address. Behind our own proxy on this machine, the last
    X-Forwarded-For entry is the one the proxy added, so it cannot be faked."""
    remote = str(environ.get("REMOTE_ADDR", ""))
    forwarded = str(environ.get("HTTP_X_FORWARDED_FOR", ""))
    if remote in ("127.0.0.1", "::1") and forwarded:
        return forwarded.split(",")[-1].strip()[:64] or remote
    return remote


class _StreamSlots:
    """Caps open streams per participant and in total (each holds a thread)."""

    def __init__(self, per_participant: int, total: int) -> None:
        self.per_participant = per_participant
        self.total = total
        self.open: dict[str, int] = {}
        self.lock = threading.Lock()

    def take(self, pid: str) -> bool:
        with self.lock:
            if sum(self.open.values()) >= self.total:
                return False
            if self.open.get(pid, 0) >= self.per_participant:
                return False
            self.open[pid] = self.open.get(pid, 0) + 1
            return True

    def give_back(self, pid: str) -> None:
        with self.lock:
            self.open[pid] -= 1
            if not self.open[pid]:
                del self.open[pid]


def _stream(
    hub_factory: Callable[[], Hub],
    recheck: Recheck,
    cid: str | None,
    after: int,
    poll: float,
    max_seconds: float,
    release: Callable[[], None],
) -> Iterator[bytes]:
    """Server-sent events: one ``message`` event per new message, id = seq.

    The credential is checked again on every poll, so logout, a revoked token
    or a blocked participant ends the stream at once.
    """
    hub = hub_factory()
    try:
        yield b"retry: 3000\n\n"
        started = last_beat = time.monotonic()
        while time.monotonic() - started < max_seconds:
            current = recheck(hub)
            if current is None:
                yield b"event: end\ndata: {}\n\n"
                return
            if cid is None:
                messages, cursor = hub.messages_since(current, after)
            else:
                messages = hub.read(current, cid, after=after, limit=200)
                cursor = messages[-1].seq if messages else after
            for m in messages:
                data = json.dumps(_jsonable(m), ensure_ascii=False)
                yield f"id: {m.seq}\nevent: message\ndata: {data}\n\n".encode()
            after = cursor
            if time.monotonic() - last_beat >= 15:
                last_beat = time.monotonic()
                yield b": keep-alive\n\n"
            if not messages:
                time.sleep(poll)
    except HubError:
        yield b"event: end\ndata: {}\n\n"
    finally:
        hub.conn.close()
        release()


def make_app(
    hub_factory: Callable[[], Hub],
    poll: float = 1.0,
    stream_seconds: float = 900.0,
    streams_per_participant: int = 4,
    streams_total: int = 64,
    public_url: str | None = None,
    failed_auth_limit: int = 30,
    registrations_per_hour: int = 20,
) -> Callable[[Environ, StartResponse], Iterable[bytes]]:
    """Build the WSGI app. ``hub_factory`` gives a Hub per request (own connection)."""
    slots = _StreamSlots(streams_per_participant, streams_total)
    failures = _Throttle(failed_auth_limit, 600.0)
    registrations = _Throttle(registrations_per_hour, 3600.0)
    challenges = _Throttle(30, 600.0)  # passkey sign-in challenges per address
    beacon_reads = _Throttle(120, 600.0)  # beacon polls per address: one per 5 s
    guarded = (
        "/v0/session",
        "/v0/session/passkey",
        "/v0/session/passkey/options",
        "/oauth/token",
        "/oauth/register",
        "/mcp",
    )

    def app(environ: Environ, start: StartResponse) -> Iterable[bytes]:
        path = environ.get("PATH_INFO", "")
        who = client_address(environ)
        if (
            failures.blocked(who)
            and ("HTTP_AUTHORIZATION" in environ or path in guarded or path.startswith("/v0/"))
            and path != "/v0/health"
        ):
            return _reply(
                start,
                429,
                _TOO_MANY,
                [("Retry-After", "600")],
            )
        if path == "/oauth/register" and environ.get("REQUEST_METHOD") == "POST":
            if registrations.blocked(who):
                return _reply(start, 429, _TOO_MANY_CLIENTS, [("Retry-After", "3600")])
            registrations.add(who)
        if path == "/v0/session/passkey/options" and environ.get("REQUEST_METHOD") == "POST":
            if challenges.blocked(who):
                return _reply(
                    start,
                    429,
                    _TOO_MANY,
                    [("Retry-After", "600")],
                )
            challenges.add(who)
        if path.startswith("/v0/beacon/"):
            if beacon_reads.blocked(who):
                return _reply(
                    start,
                    429,
                    {"error": "rate_limited", "message": "poll a beacon at most every 5 seconds"},
                    [("Retry-After", "60")],
                )
            beacon_reads.add(who)

        def watch(status: str, headers: list[tuple[str, str]], *rest: Any) -> Any:
            code = status[:3]
            if code == "401" or (path in guarded and code in ("400", "403")):
                failures.add(who)
            return start(status, headers, *rest)

        return inner(environ, watch)

    def inner(environ: Environ, start: StartResponse) -> Iterable[bytes]:
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "")
        if method == "GET" and path in _STATIC:
            name, ctype = _STATIC[path]
            data = (WEB_DIR / name).read_bytes()
            start(
                "200 OK",
                [
                    ("Content-Type", ctype),
                    ("Content-Length", str(len(data))),
                    ("Cache-Control", "no-cache"),
                    *_SECURITY_HEADERS,
                ],
            )
            return [data]
        if path == "/v0/health" and method == "GET":
            return _reply(start, 200, {"ok": True})
        if path.startswith("/v0/beacon/"):
            if method != "GET":
                return _reply(start, 405, {"error": "method_not_allowed"})
            try:
                hub = hub_factory()
                try:
                    shown = beacon.state(hub, path[len("/v0/beacon/") :])
                finally:
                    hub.conn.close()
            except sqlite3.Error:
                return _reply(start, 500, {"error": "storage"})
            if shown is None:  # counts as a failed sign-in: guessing gets throttled
                return _reply(start, 401, {"error": "unauthorized", "message": "unknown beacon"})
            return _reply(start, 200, shown)
        try:
            hub = hub_factory()
            try:
                if path == "/v0/session" and method == "POST":
                    if environ.get("HTTP_X_HUB") != "1":
                        raise Forbidden("missing X-Hub header")
                    body = _read_body(environ)
                    sid, actor = hub.start_session(_str(body, "token"))
                    old_cookie = _cookie(environ)
                    if old_cookie:
                        hub.end_session(old_cookie)  # one live session per browser
                    cookie = (
                        f"{COOKIE}={sid}; Path=/; HttpOnly; Secure; SameSite=Strict; "
                        f"Max-Age={hub.SESSION_HOURS * 3600}"
                    )
                    return _reply(start, 200, hub.me(actor), [("Set-Cookie", cookie)])
                if path in ("/v0/session/passkey/options", "/v0/session/passkey") and (
                    method == "POST"
                ):
                    if environ.get("HTTP_X_HUB") != "1":
                        raise Forbidden("missing X-Hub header")
                    if path.endswith("/options"):
                        options, binding = passkeys.login_options(hub, public_url)
                        bind = (
                            f"{PK_COOKIE}={binding}; Path=/v0/session/passkey; HttpOnly; Secure;"
                            f" SameSite=Strict; Max-Age={passkeys.CHALLENGE_MINUTES * 60}"
                        )
                        return _reply(start, 200, options, [("Set-Cookie", bind)])
                    body = _read_body(environ)
                    sid, actor = passkeys.login(
                        hub, public_url, body.get("credential"), _cookie(environ, PK_COOKIE)
                    )
                    old_cookie = _cookie(environ)
                    if old_cookie:
                        hub.end_session(old_cookie)
                    cookie = (
                        f"{COOKIE}={sid}; Path=/; HttpOnly; Secure; SameSite=Strict; "
                        f"Max-Age={hub.SESSION_HOURS * 3600}"
                    )
                    clear = f"{PK_COOKIE}=; Path=/v0/session/passkey; HttpOnly; Secure; Max-Age=0"
                    return _reply(
                        start, 200, hub.me(actor), [("Set-Cookie", cookie), ("Set-Cookie", clear)]
                    )
                if path == "/v0/session" and method == "DELETE":
                    old_sid = _cookie(environ)
                    if old_sid:
                        if environ.get("HTTP_X_HUB") != "1":
                            raise Forbidden("missing X-Hub header")
                        hub.end_session(old_sid)
                    expired = f"{COOKIE}=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0"
                    return _reply(start, 200, {"ok": True}, [("Set-Cookie", expired)])
                if path == "/.well-known/openid-configuration":
                    raise NotFound("no OpenID Connect here; see oauth-authorization-server")
                if path.startswith(("/.well-known/oauth-", "/oauth/", "/v0/oauth/")):
                    return _oauth(hub, environ, start, method, path, public_url)
                if path == "/mcp":
                    return _mcp(
                        hub,
                        environ,
                        start,
                        method,
                        wait_poll=poll,
                        slots=slots,
                        public_url=public_url,
                    )
                actor, recheck = _actor(hub, environ, method)
                query = parse_qs(environ.get("QUERY_STRING", ""))
                if path == "/v0/wait" and method == "GET":
                    return _wait(hub, actor, recheck, query, start, poll, slots)
                stream = _STREAM.match(path)
                if stream and method == "GET":
                    cid = stream.group(1)
                    if cid is not None:
                        hub.read(actor, cid, limit=1)  # refuse early if not readable
                    last = environ.get("HTTP_LAST_EVENT_ID", "")
                    after = (
                        int(last)
                        if last.isascii() and last.isdigit() and len(last) < 16
                        else (_int(query, "after", 0))
                    )
                    if not slots.take(actor.id):
                        raise TooManyStreams("too many open streams")
                    pid = actor.id
                    start(
                        "200 OK",
                        [
                            ("Content-Type", "text/event-stream; charset=utf-8"),
                            ("Cache-Control", "no-store"),
                            ("X-Accel-Buffering", "no"),
                            *_SECURITY_HEADERS,
                        ],
                    )
                    return _stream(
                        hub_factory,
                        recheck,
                        cid,
                        after,
                        poll,
                        stream_seconds,
                        lambda: slots.give_back(pid),
                    )
                if path.startswith("/v0/passkeys"):
                    return _passkey_routes(hub, actor, environ, start, method, path, public_url)
                for m, pattern, handler in _ROUTES:
                    match = pattern.match(path)
                    if match and m == method:
                        body = _read_body(environ) if method in ("POST", "PUT") else {}
                        if (environ.get("hub.delegated") or environ.get("hub.short")) and (
                            path.endswith("/tokens")
                            or path == "/v0/aria/check"
                            or "webhook_url" in body
                            or (path.startswith("/v0/wake/routes") and method != "GET")
                        ):
                            # An app's grant must not outlive itself: no new tokens,
                            # no webhooks that keep reporting after the grant ends.
                            raise Forbidden("not with a token given to an app")
                        return _reply(start, 200, handler(hub, actor, body, query, match.groups()))
                if any(p.match(path) for _, p, _ in _ROUTES) or stream:
                    return _reply(start, 405, {"error": "method_not_allowed"})
                raise NotFound("no such route")
            finally:
                # A stream opens its own connection; this one is always done.
                hub.conn.close()
        except HubError as e:
            return _reply(start, e.status, {"error": e.code, "message": e.message})
        except sqlite3.Error:
            return _reply(start, 500, {"error": "storage"})
        except Exception:
            # Never send a traceback; the details stay out of the response.
            return _reply(start, 500, {"error": "internal"})

    return app


def _wait(
    hub: Hub,
    actor: Participant,
    recheck: Recheck,
    query: dict[str, list[str]],
    start: StartResponse,
    poll: float,
    slots: _StreamSlots,
) -> Iterable[bytes]:
    """Long poll: answer as soon as there is something for the caller, or after
    ``timeout`` seconds (max 55) with an empty list."""
    after = _int(query, "after", hub.last_seq()) if "after" in query else hub.last_seq()
    scope = query.get("scope", ["direct"])[0]
    timeout = min(max(_int(query, "timeout", 50), 1), 55)
    if not slots.take(actor.id):
        raise TooManyStreams("too many open waits")
    try:
        deadline = time.monotonic() + timeout
        while True:
            current = recheck(hub)
            if current is None:
                raise Unauthorized("credential no longer valid")
            messages, cursor = hub.messages_for(current, after, scope)
            if messages or time.monotonic() >= deadline:
                return _reply(start, 200, {"messages": messages, "up_to": cursor})
            after = cursor
            time.sleep(poll)
    finally:
        slots.give_back(actor.id)


def _oauth(
    hub: Hub,
    environ: Environ,
    start: StartResponse,
    method: str,
    path: str,
    public_url: str | None,
) -> Iterable[bytes]:
    """OAuth discovery, registration, the consent page's API and the token endpoint."""
    if not public_url:
        raise NotFound("OAuth needs HUB_PUBLIC_URL")
    o = oauth.OAuth(hub, public_url)
    no_store = [("Cache-Control", "no-store")]
    try:
        if method == "GET" and path in (
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/mcp",
        ):
            return _reply(start, 200, o.resource_metadata())
        if method == "GET" and path == "/.well-known/oauth-authorization-server":
            return _reply(start, 200, o.server_metadata())
        if method == "POST" and path == "/oauth/register":
            return _reply(start, 201, o.register(_read_json(environ)), no_store)
        if method == "POST" and path == "/oauth/token":
            form = _read_form(environ)
            return _reply(start, 200, o.token(form, _basic_auth(environ)), no_store)
        if method == "GET" and path == "/v0/oauth/agents":
            sid = _cookie(environ)
            actor = hub.session_actor(sid) if sid else None
            if actor is None:
                raise Unauthorized("sign in first")
            return _reply(start, 200, {"agents": o.agents_for(actor)}, no_store)
        if method == "GET" and path == "/v0/oauth/request":
            q = _flat(parse_qs(environ.get("QUERY_STRING", "")))
            info = o.check_request(q)
            return _reply(start, 200, {k: info[k] for k in ("client_name", "redirect_host")})
        if method == "POST" and path == "/v0/oauth/decision":
            if environ.get("HTTP_X_HUB") != "1":
                raise Forbidden("missing X-Hub header")
            sid = _cookie(environ)
            actor = hub.session_actor(sid) if sid else None
            parent = oauth.session_token(hub, sid) if sid else None
            if actor is None or parent is None:
                raise Unauthorized("sign in first")
            body = _read_body(environ)
            raw_q = body.get("query")
            if not isinstance(raw_q, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in raw_q.items()
            ):
                raise Invalid("query must be an object of strings")
            as_agent = body.get("as")
            if as_agent is not None and not isinstance(as_agent, str):
                raise Invalid("as must be a participant id")
            url = o.decide(actor, parent, dict(raw_q), body.get("approve") is True, as_agent)
            return _reply(start, 200, {"redirect": url}, no_store)
    except oauth.OAuthError as e:
        extra = list(no_store)
        if e.status == 401 and str(environ.get("HTTP_AUTHORIZATION", "")).lower().startswith(
            "basic "
        ):
            extra.append(("WWW-Authenticate", 'Basic realm="hub"'))
        return _reply(
            start, e.status, {"error": e.error, "error_description": e.description}, extra
        )
    raise NotFound("no such route")


def _basic_auth(environ: Environ) -> tuple[str, str] | None:
    """Client id and secret from an HTTP Basic header (RFC 6749 2.3.1), if any."""
    header = str(environ.get("HTTP_AUTHORIZATION", ""))
    if not header.lower().startswith("basic "):
        return None
    try:
        raw = base64.b64decode(header[6:].strip(), validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        raise oauth.OAuthError("invalid_client", "bad Basic header", 401) from None
    cid, sep, secret = raw.partition(":")
    if not sep:
        raise oauth.OAuthError("invalid_client", "bad Basic header", 401)
    return unquote_plus(cid), unquote_plus(secret)


def _flat(q: dict[str, list[str]]) -> dict[str, str]:
    return {k: v[0] for k, v in q.items() if v}


def _read_form(environ: Environ) -> dict[str, str]:
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        raise Invalid("bad content length") from None
    if not 0 <= length <= MAX_BODY:
        raise _TooLarge("request body is too large")
    raw = environ["wsgi.input"].read(length) if length else b""
    try:
        return _flat(parse_qs(raw.decode("utf-8"), max_num_fields=20))
    except (UnicodeDecodeError, ValueError):
        raise Invalid("bad form body") from None


def _origin_ok(origin: str, public_url: str | None) -> bool:
    parts = urlsplit(origin)
    if parts.hostname in ("localhost", "127.0.0.1", "::1"):
        return True
    if public_url:
        own = urlsplit(public_url)
        return (parts.scheme, parts.netloc) == (own.scheme, own.netloc)
    return False


def _mcp(
    hub: Hub,
    environ: Environ,
    start: StartResponse,
    method: str,
    wait_poll: float,
    slots: _StreamSlots,
    public_url: str | None,
) -> Iterable[bytes]:
    origin = environ.get("HTTP_ORIGIN")
    if origin is not None and not _origin_ok(origin, public_url):
        # Browsers send Origin; only our own page or a local address may call us.
        # (A bearer token is needed anyway, which a foreign page does not have.)
        return _reply(
            start, 403, {"jsonrpc": "2.0", "error": {"code": -32600, "message": "bad origin"}}
        )
    if method != "POST":
        return _reply(start, 405, {"error": "method_not_allowed"}, [("Allow", "POST")])
    auth = environ.get("HTTP_AUTHORIZATION", "")
    actor = hub.authenticate(auth[len("Bearer ") :].strip()) if auth.startswith("Bearer ") else None
    if actor is None:
        challenge = 'Bearer scope="hub"'
        if public_url:
            meta = f"{public_url.rstrip('/')}/.well-known/oauth-protected-resource/mcp"
            challenge = f'Bearer resource_metadata="{meta}", scope="hub"'
        return _reply(
            start,
            401,
            {"jsonrpc": "2.0", "error": {"code": -32001, "message": "unauthorized"}},
            [("WWW-Authenticate", challenge)],
        )
    actor, recheck = _actor(hub, environ, method)
    headers = {
        k[5:].lower().replace("_", "-"): v for k, v in environ.items() if k.startswith("HTTP_")
    }
    body: Any
    try:
        body = _read_json(environ)
    except HubError as e:
        return _reply(
            start, e.status, {"jsonrpc": "2.0", "error": {"code": -32700, "message": e.message}}
        )
    held = mcp.needs_slot(body)
    if held and not slots.take(actor.id):
        rid = body.get("id") if isinstance(body.get("id"), str | int) else None
        return _reply(
            start,
            429,
            {
                "jsonrpc": "2.0",
                "id": rid,
                "error": {"code": -32000, "message": "too many open waits"},
            },
        )
    try:
        status, payload = mcp.handle(hub, actor, recheck, headers, body, wait_poll)
    finally:
        if held:
            slots.give_back(actor.id)
    if payload is None:
        start("202 Accepted", [("Content-Length", "0"), *_SECURITY_HEADERS])
        return [b""]
    return _reply(start, status, payload)


_STREAM = re.compile(r"^/v0(?:/conversations/" + _ID + r")?/stream$")


class _TooLarge(Invalid):
    status = 413
    code = "too_large"


def _read_json(environ: Environ) -> Any:
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        raise Invalid("bad content length") from None
    if length < 0:
        raise Invalid("bad content length")
    if length > MAX_BODY:
        raise _TooLarge("request body is too large")
    raw = environ["wsgi.input"].read(length) if length else b""
    try:
        return json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise Invalid("body is not valid JSON") from None


def _read_body(environ: Environ) -> dict[str, Any]:
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        raise Invalid("bad content length") from None
    if length < 0:
        raise Invalid("bad content length")
    if length > MAX_BODY:
        raise _TooLarge("request body is too large")
    raw = environ["wsgi.input"].read(length) if length else b""
    if not raw:
        return {}
    try:
        body = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise Invalid("body is not valid JSON") from None
    if not isinstance(body, dict):
        raise Invalid("body must be a JSON object")
    return body


__all__ = ["Forbidden", "make_app"]
