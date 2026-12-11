from __future__ import annotations

import io
import json
from typing import Any

from hub.api import make_app
from hub.model import Visibility
from hub.service import Hub
from hub.store import connect
from tests.conftest import World


def call(
    world: World,
    method: str,
    path: str,
    token: str | None,
    body: Any = None,
    length: str | None = None,
    raw: bytes | None = None,
) -> tuple[int, Any]:
    app = make_app(lambda: Hub(connect(world.db), clock=world.clock))
    if raw is None:
        raw = b"" if body is None else json.dumps(body).encode()
    path, _, query = path.partition("?")
    environ: dict[str, Any] = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "CONTENT_LENGTH": length if length is not None else str(len(raw)),
        "wsgi.input": io.BytesIO(raw),
    }
    if token:
        environ["HTTP_AUTHORIZATION"] = f"Bearer {token}"
    status: list[str] = []
    out = b"".join(app(environ, lambda s, h: status.append(s)))
    return int(status[0].split()[0]), json.loads(out)


def test_health_needs_no_token(world: World) -> None:
    assert call(world, "GET", "/v0/health", None) == (200, {"ok": True})


def test_auth_required(world: World) -> None:
    assert call(world, "GET", "/v0/me", None)[0] == 401
    assert call(world, "GET", "/v0/me", "hub_nope")[0] == 401


def test_conversation_flow(world: World) -> None:
    _, ops = world.hub.issue_token(world.trusted, world.ops.id, "t")
    _, adv = world.hub.issue_token(world.trusted, world.advisor.id, "t")
    _, viewer = world.hub.issue_token(world.trusted, world.viewer.id, "t")

    status, me = call(world, "GET", "/v0/me", ops)
    assert status == 200 and me["domains"] == {"tech": "manage"}

    status, conv = call(
        world,
        "POST",
        "/v0/conversations",
        ops,
        {"domain": "tech", "visibility": "public", "title": "Today"},
    )
    assert status == 200
    status, msg = call(
        world, "POST", f"/v0/conversations/{conv['id']}/messages", adv, {"text": "hi"}
    )
    assert status == 200 and msg["sender_layer"] == 2
    status, err = call(
        world, "POST", f"/v0/conversations/{conv['id']}/messages", viewer, {"text": "x"}
    )
    assert status == 403 and err["error"] == "forbidden"
    status, msgs = call(world, "GET", f"/v0/conversations/{conv['id']}/messages?after=0", viewer)
    assert status == 200 and [m["text"] for m in msgs] == ["hi"]
    status, msgs = call(
        world, "GET", f"/v0/conversations/{conv['id']}/messages?after={msg['seq']}", viewer
    )
    assert msgs == []


def test_bad_input(world: World) -> None:
    _, ops = world.hub.issue_token(world.trusted, world.ops.id, "t")
    assert call(world, "POST", "/v0/conversations", ops, {"domain": "tech"})[0] == 400
    assert call(world, "GET", "/v0/nowhere", ops)[0] == 404
    assert call(world, "DELETE", "/v0/me", ops)[0] == 405
    assert call(world, "GET", "/v0/conversations/x/messages?after=-1", ops)[0] == 400


def test_token_issue_over_api(world: World) -> None:
    _, admin = world.hub.issue_token(world.trusted, world.admin.id, "t")
    _, alex = world.hub.issue_token(world.trusted, world.trusted.id, "t")
    path = f"/v0/participants/{world.viewer.id}/tokens"
    assert call(world, "POST", path, admin, {"label": "x"})[0] == 403  # admin cannot impersonate
    status, out = call(world, "POST", path, alex, {"label": "x"})
    assert status == 200 and out["token"].startswith("hub_")
    assert call(world, "POST", path, alex, {"label": "x", "days": True})[0] == 400


def test_admin_cannot_grant_itself(world: World) -> None:
    _, admin = world.hub.issue_token(world.trusted, world.admin.id, "t")
    own = f"/v0/domains/tech/access/{world.admin.id}"
    assert call(world, "PUT", own, admin, {"layer": "manage"})[0] == 403
    other = f"/v0/domains/tech/access/{world.outsider.id}"
    assert call(world, "PUT", other, admin, {"layer": "view"})[0] == 200
    assert call(world, "PUT", other, admin, {"layer": [1]})[0] == 400


def test_hostile_requests(world: World) -> None:
    _, ops = world.hub.issue_token(world.trusted, world.ops.id, "t")
    conv = world.hub.start_conversation(world.ops, "tech", Visibility.PUBLIC, "x")
    base = f"/v0/conversations/{conv.id}/messages"
    assert call(world, "GET", base + "?after=\u00b2", ops)[0] == 400
    assert call(world, "GET", base + "?after=" + "9" * 40, ops)[0] == 400
    assert call(world, "POST", base, ops, {"text": "x"}, length="-1")[0] == 400
    assert call(world, "POST", base, ops, {"text": "x"}, length=str(70_000))[0] == 413
    assert call(world, "POST", base, ops, raw=b"{not json")[0] == 400


def test_expired_and_blocked_tokens_over_http(world: World) -> None:
    _, ops = world.hub.issue_token(world.trusted, world.ops.id, "t", days=1)
    assert call(world, "GET", "/v0/me", ops)[0] == 200
    world.clock.advance(days=2)
    assert call(world, "GET", "/v0/me", ops)[0] == 401
    _, adv = world.hub.issue_token(world.trusted, world.advisor.id, "t")
    world.hub.set_active(world.admin, world.advisor.id, False)
    assert call(world, "GET", "/v0/me", adv)[0] == 401
