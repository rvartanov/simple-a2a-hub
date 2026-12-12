from __future__ import annotations

import hashlib
import hmac
import io
import json
from typing import Any

import pytest

from hub import wake
from hub.api import make_app
from hub.model import MessageKind, Visibility
from hub.service import Forbidden, Hub, Invalid, Paused
from hub.store import connect
from tests.conftest import World


def http(
    world: World,
    method: str,
    path: str,
    token: str | None,
    body: Any = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    app = make_app(lambda: Hub(connect(world.db), clock=world.clock), poll=0.01)
    raw = b"" if body is None else json.dumps(body).encode()
    path, _, query = path.partition("?")
    env: dict[str, Any] = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "CONTENT_LENGTH": str(len(raw)),
        "wsgi.input": io.BytesIO(raw),
        "HTTP_HOST": "hub.example",
    }
    if token:
        env["HTTP_AUTHORIZATION"] = f"Bearer {token}"
    for k, v in (headers or {}).items():
        env["HTTP_" + k.upper().replace("-", "_")] = v
    status: list[str] = []
    out = b"".join(app(env, lambda s, h: status.append(s)))
    return int(status[0].split()[0]), json.loads(out) if out else None


# -- mentions, direct messages and the agent pause -------------------------------


def test_mentions_by_name_and_explicit(world: World) -> None:
    h = world.hub
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "x")
    m = h.post(world.ops, conv.id, "@MoneyBot can you look? and @nobody")
    assert m.mentions == (world.advisor.id,)
    m2 = h.post(world.ops, conv.id, "see this", mentions=["Reader Bot"])
    assert m2.mentions == (world.viewer.id,)
    with pytest.raises(Invalid):
        h.post(world.ops, conv.id, "who?", mentions=["Nobody"])


def test_messages_for_direct_scope(world: World) -> None:
    h = world.hub
    public = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "p")
    dm = h.start_conversation(world.ops, "tech", Visibility.PRIVATE, "dm", [world.advisor.id])
    h.post(world.ops, public.id, "general news")
    h.post(world.ops, public.id, "@money-bot please read")
    h.post(world.ops, dm.id, "just for you")
    h.post(world.ops, public.id, "do it", MessageKind.TASK, assignee=world.advisor.id)
    direct, cursor = h.messages_for(world.advisor, 0, "direct")
    assert [m.text for m in direct] == ["@money-bot please read", "just for you", "do it"]
    everything, _ = h.messages_for(world.advisor, 0, "all")
    assert len(everything) == 4
    assert cursor == h.last_seq()
    mine, _ = h.messages_for(world.ops, 0, "all")
    assert mine == []  # own messages never wake you


def test_agents_may_talk_fast_without_a_pause(world: World) -> None:
    h = world.hub
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "chat")
    for i in range(60):  # a quick exchange between two agents goes through
        sender = world.ops if i % 2 == 0 else world.advisor
        h.post(sender, conv.id, f"point {i}: " + ("idea " * (i % 7 + 1)) + chr(97 + i % 26) * 3)
        world.clock.advance(seconds=4)


def test_a_near_repeat_from_an_agent_is_refused_and_audited(world: World) -> None:
    from hub.service import Repeat

    h = world.hub
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "loop")
    h.post(world.ops, conv.id, "Status check 1: all good, waiting for you.")
    h.post(world.advisor, conv.id, "Noted.")
    with pytest.raises(Repeat):
        h.post(world.ops, conv.id, "Status check 2: all good, waiting for you!")
    row = h.conn.execute("SELECT action FROM audit WHERE action = 'loop.suspected'").fetchone()
    assert row is not None
    h.post(world.trusted, conv.id, "Status check 2: all good, waiting for you!")  # people may


def test_a_deployment_can_still_set_a_count_pause(world: World) -> None:
    from hub.service import Limits

    h = Hub(world.hub.conn, clock=world.clock, limits=Limits(agent_turns=6))
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "chat")
    for i in range(6):
        h.post(world.ops if i % 2 == 0 else world.advisor, conv.id, f"turn {chr(97 + i)}")
    with pytest.raises(Paused):
        h.post(world.ops, conv.id, "one more")
    h.post(world.trusted, conv.id, "carry on")
    h.post(world.ops, conv.id, "thanks")


def test_a_slow_or_wide_agent_discussion_is_no_loop(world: World) -> None:
    from hub.model import Kind, Layer
    from hub.service import LOCAL_OPERATOR

    h = world.hub
    third = h.create_participant(LOCAL_OPERATOR, "Third Bot", Kind.AGENT)
    h.grant(LOCAL_OPERATOR, "tech", third.id, Layer.ADVISE)
    wide = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "wide")
    agents = [world.ops, world.advisor, third]
    for i in range(40):
        h.post(agents[i % 3], wide.id, f"wide {i} " + chr(97 + i % 26) * (i // 26 + 1))
        world.clock.advance(seconds=3)


def test_inbox_and_seen(world: World) -> None:
    h = world.hub
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "x")
    h.post(world.ops, conv.id, "hello @money-bot")
    h.post(world.ops, conv.id, "and more")
    box = h.inbox(world.advisor)
    assert box["direct"] == 1 and box["conversations"][0]["unread"] == 2
    assert "hello" not in json.dumps(box)  # counts only, no text
    h.mark_seen(world.advisor, box["up_to"])
    assert h.inbox(world.advisor)["conversations"] == []


def test_wake_settings_rules(world: World) -> None:
    h = world.hub
    h.set_wake(world.ops, scope="all", batch_seconds=60)
    assert h.wake_settings(world.ops)["scope"] == "all"
    with pytest.raises(Forbidden):
        h.set_wake(world.ops, webhook_url="http://example.invalid/hook")
    with pytest.raises(Forbidden):
        h.set_wake(world.ops, world.advisor.id, scope="all")
    with pytest.raises(Forbidden):  # an admin is not enough: it could watch a member
        h.set_wake(world.admin, world.ops.id, webhook_url="https://example.invalid/hook")
    with pytest.raises(Invalid):
        h.set_wake(world.trusted, world.ops.id, webhook_url="file:///etc/passwd")
    with pytest.raises(Invalid):
        h.set_wake(world.trusted, world.ops.id, webhook_url="http://user:pw@example.invalid/")
    secret = h.set_wake(world.trusted, world.ops.id, webhook_url="https://example.invalid/hook")
    assert secret and len(secret) > 30


# -- webhooks --------------------------------------------------------------------


def test_webhook_signed_without_text_and_retried(world: World) -> None:
    h = world.hub
    secret = h.set_wake(world.trusted, world.advisor.id, webhook_url="https://example.invalid/h")
    assert secret
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "x")
    calls: list[tuple[str, bytes, dict[str, str]]] = []
    status = [500]

    def send(url: str, body: bytes, headers: dict[str, str]) -> int:
        calls.append((url, body, headers))
        return status[0]

    assert wake.run_once(h, send) == 0  # nothing yet
    h.post(world.ops, conv.id, "secret plans for @money-bot")
    assert wake.run_once(h, send) == 1
    assert wake.run_once(h, send) == 0  # backing off after a failure
    world.clock.advance(seconds=61)
    status[0] = 204
    assert wake.run_once(h, send) == 1
    assert wake.run_once(h, send) == 0  # delivered, cursor moved
    _, body, headers = calls[-1]
    assert b"secret plans" not in body
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert headers["X-Hub-Signature"] == f"sha256={expected}"
    assert json.loads(body)["count"] == 1


def test_webhook_batches(world: World) -> None:
    h = world.hub
    h.set_wake(world.trusted, world.advisor.id, webhook_url="https://example.invalid/h")
    h.set_wake(world.advisor, batch_seconds=120)
    conv = h.start_conversation(world.ops, "tech", Visibility.PRIVATE, "dm", [world.advisor.id])
    h.post(world.ops, conv.id, "first")

    def ok(url: str, body: bytes, headers: dict[str, str]) -> int:
        return 200

    assert wake.run_once(h, ok) == 0  # still collecting
    world.clock.advance(seconds=121)
    assert wake.run_once(h, ok) == 1


# -- HTTP wait and inbox ------------------------------------------------------------


def test_http_wait_returns_direct_messages(world: World) -> None:
    h = world.hub
    _, token = h.issue_token(world.trusted, world.advisor.id, "t")
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "x")
    h.post(world.ops, conv.id, "@money-bot ping")
    status, out = http(world, "GET", "/v0/wait?after=0&timeout=1", token)
    assert status == 200 and [m["text"] for m in out["messages"]] == ["@money-bot ping"]
    status, out = http(world, "GET", f"/v0/wait?after={out['up_to']}&timeout=1", token)
    assert status == 200 and out["messages"] == []
    assert http(world, "GET", "/v0/inbox", token)[1]["direct"] == 1


# -- MCP ----------------------------------------------------------------------------


def rpc(
    world: World,
    token: str | None,
    method: str,
    params: dict[str, Any] | None = None,
    version: str = "2026-07-28",
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    p = dict(params or {})
    hdrs = {"Mcp-Method": method, "MCP-Protocol-Version": version, **(headers or {})}
    if version == "2026-07-28":
        p["_meta"] = {
            "io.modelcontextprotocol/protocolVersion": version,
            "io.modelcontextprotocol/clientCapabilities": {},
        }
    if method == "tools/call":
        hdrs.setdefault("Mcp-Name", p.get("name", ""))
    return http(
        world,
        "POST",
        "/mcp",
        token,
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": p},
        hdrs,
    )


def test_mcp_modern_tools(world: World) -> None:
    h = world.hub
    _, token = h.issue_token(world.trusted, world.ops.id, "mcp")
    status, out = rpc(world, token, "server/discover")
    assert status == 200 and "2026-07-28" in out["result"]["supportedVersions"]
    status, out = rpc(world, token, "tools/list")
    names = {t["name"] for t in out["result"]["tools"]}
    assert {"hub_post", "hub_wait", "hub_read"} <= names
    status, out = rpc(
        world,
        token,
        "tools/call",
        {
            "name": "hub_start",
            "arguments": {"domain": "tech", "visibility": "public", "title": "Via MCP"},
        },
    )
    conv = out["result"]["structuredContent"]["id"]
    status, out = rpc(
        world,
        token,
        "tools/call",
        {"name": "hub_post", "arguments": {"conversation": conv, "text": "hello from MCP"}},
    )
    assert status == 200 and not out["result"]["isError"]
    status, out = rpc(
        world,
        token,
        "tools/call",
        {
            "name": "hub_post",
            "arguments": {
                "conversation": conv,
                "text": "boss",
                "kind": "task",
                "assignee": world.trusted.id,
            },
        },
    )
    assert out["result"]["isError"] is False
    _, out = rpc(
        world, token, "tools/call", {"name": "hub_read", "arguments": {"conversation": conv}}
    )
    assert [m["text"] for m in out["result"]["structuredContent"]["items"]] == [
        "hello from MCP",
        "boss",
    ]


def test_mcp_permission_errors_are_tool_errors(world: World) -> None:
    _, token = world.hub.issue_token(world.trusted, world.viewer.id, "mcp")
    conv = world.hub.start_conversation(world.ops, "tech", Visibility.PUBLIC, "x")
    _, out = rpc(
        world,
        token,
        "tools/call",
        {"name": "hub_post", "arguments": {"conversation": conv.id, "text": "may I?"}},
    )
    assert out["result"]["isError"] is True
    assert out["result"]["structuredContent"]["error"] == "forbidden"


def test_mcp_wait(world: World) -> None:
    h = world.hub
    _, token = h.issue_token(world.trusted, world.advisor.id, "mcp")
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "x")
    h.post(world.ops, conv.id, "@money-bot are you there")
    _, out = rpc(
        world,
        token,
        "tools/call",
        {"name": "hub_wait", "arguments": {"after": 0, "timeout_seconds": 1}},
    )
    assert out["result"]["structuredContent"]["messages"][0]["text"].endswith("are you there")


def test_mcp_header_and_version_checks(world: World) -> None:
    _, token = world.hub.issue_token(world.trusted, world.ops.id, "mcp")
    status, out = rpc(world, token, "tools/list", headers={"Mcp-Method": "tools/call"})
    assert status == 400 and out["error"]["code"] == -32020
    status, out = rpc(
        world,
        token,
        "tools/call",
        {"name": "hub_me", "arguments": {}},
        headers={"Mcp-Name": "hub_other"},
    )
    assert status == 400 and out["error"]["code"] == -32020
    status, out = rpc(world, token, "tools/list", version="1999-01-01")
    assert status == 400 and out["error"]["code"] == -32022
    assert "2026-07-28" in out["error"]["data"]["supported"]


def test_mcp_legacy_handshake(world: World) -> None:
    _, token = world.hub.issue_token(world.trusted, world.ops.id, "mcp")
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    }
    status, out = http(world, "POST", "/mcp", token, body)
    assert status == 200 and out["result"]["protocolVersion"] == "2025-06-18"
    status, out = http(
        world, "POST", "/mcp", token, {"jsonrpc": "2.0", "method": "notifications/initialized"}
    )
    assert status == 202
    status, out = http(
        world,
        "POST",
        "/mcp",
        token,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"MCP-Protocol-Version": "2025-06-18"},
    )
    assert status == 200 and out["result"]["tools"]


def test_mcp_needs_token_and_right_origin(world: World) -> None:
    _, token = world.hub.issue_token(world.trusted, world.ops.id, "mcp")
    assert rpc(world, None, "tools/list")[0] == 401
    status, _ = rpc(world, token, "tools/list", headers={"Origin": "https://evil.example"})
    assert status == 403
    assert rpc(world, token, "tools/list", headers={"Origin": "https://hub.example"})[0] == 403
    assert rpc(world, token, "tools/list", headers={"Origin": "http://localhost:6274"})[0] == 200
    assert http(world, "GET", "/mcp", token)[0] == 405


def test_one_agent_alone_is_not_paused(world: World) -> None:
    conv = world.hub.start_conversation(world.ops, "tech", Visibility.PUBLIC, "news")
    for i in range(10):
        world.hub.post(world.ops, conv.id, f"update {i}")


def test_mark_seen_is_clamped(world: World) -> None:
    h = world.hub
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "x")
    h.mark_seen(world.advisor, 10**12)
    h.post(world.ops, conv.id, "new")
    assert h.inbox(world.advisor)["conversations"]
    with pytest.raises(Invalid):
        h.mark_seen(world.advisor, -1)


def test_names_that_read_the_same_are_refused(world: World) -> None:
    from hub.model import Kind
    from hub.service import Conflict

    with pytest.raises(Conflict):
        world.hub.create_participant(world.trusted, "ops-bot", Kind.AGENT)


def test_mcp_jsonrpc_edges(world: World) -> None:
    _, token = world.hub.issue_token(world.trusted, world.ops.id, "mcp")
    assert (
        http(world, "POST", "/mcp", token, {"jsonrpc": "2.0", "method": "x", "params": []})[0]
        == 202
    )
    assert http(world, "POST", "/mcp", token, {"jsonrpc": "2.0", "id": 1, "result": {}})[0] == 202
    assert (
        http(world, "POST", "/mcp", token, {"jsonrpc": "2.0", "id": [1], "method": "ping"})[0]
        == 400
    )
    # modern _meta without the header is a mismatch
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "ping",
        "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}},
    }
    status, out = http(world, "POST", "/mcp", token, body, {"Mcp-Method": "ping"})
    assert status == 400 and out["error"]["code"] == -32020


def test_mention_of_someone_who_cannot_read_is_refused(world: World) -> None:
    h = world.hub
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "x")
    with pytest.raises(Invalid, match="cannot read"):
        h.post(world.ops, conv.id, "@GuestBot please look")
