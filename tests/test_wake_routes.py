"""Wake routes: each participant chooses how it is woken. Made-up addresses only."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import replace
from typing import Any

import pytest

from hub import wake
from hub.model import Visibility
from hub.service import Forbidden, Invalid, NotFound
from tests.conftest import World
from tests.test_step3 import http

ROUTINE = "https://api.anthropic.com/v1/claude_code/routines/trig_example1/fire"


class Recorder:
    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.calls: list[tuple[str, bytes, dict[str, str]]] = []
        self.error: Exception | None = None

    def __call__(self, url: str, body: bytes, headers: dict[str, str]) -> int:
        self.calls.append((url, body, headers))
        if self.error:
            raise self.error
        return self.status


@pytest.fixture(autouse=True)
def _utc_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HUB_TZ", "UTC")
    monkeypatch.setenv("HUB_QUIET", "23-8")  # the test clock starts at 12:00 UTC


def _dm(world: World, text: str = "hello @money-bot") -> None:
    conv = world.hub.start_conversation(
        world.ops, "tech", Visibility.PRIVATE, "dm", [world.advisor.id]
    )
    world.hub.post(world.ops, conv.id, text)


def test_new_address_waits_for_trusted_approval(world: World) -> None:
    h = world.hub
    route, secret = wake.add_route(h, world.advisor, "webhook", "https://hooks.example.invalid/a")
    assert route["status"] == "pending" and secret and secret.startswith("whsec_")
    rec = Recorder()
    _dm(world)
    assert wake.run_once(h, rec) == 0  # pending routes are never called
    with pytest.raises(Forbidden):
        wake.approve_route(h, world.admin, route["id"])  # admin is not trusted
    assert wake.approve_route(h, world.trusted, route["id"])["status"] == "active"
    _dm(world, "again")
    assert wake.run_once(h, rec) == 1


def test_routine_url_is_active_at_once_and_checked(world: World) -> None:
    h = world.hub
    with pytest.raises(Invalid):
        wake.add_route(h, world.advisor, "claude-routine", ROUTINE)  # needs its token
    with pytest.raises(Invalid):
        wake.add_route(
            h, world.advisor, "claude-routine", "https://evil.invalid/fire", secret="x" * 12
        )
    route, secret = wake.add_route(
        h, world.advisor, "claude-routine", ROUTINE, secret="tok-" + "a" * 20
    )
    assert route["status"] == "active" and route["approved_by"] == "auto" and secret is None


def test_secrets_are_never_listed(world: World) -> None:
    h = world.hub
    wake.add_route(
        h,
        world.advisor,
        "openclaw",
        "http://gw.example.invalid/hooks/wake",
        secret="s3cret-token-x",
    )
    wake.add_route(h, world.advisor, "webhook", "https://hooks.example.invalid/b")
    listed = json.dumps(wake.list_routes(h, world.advisor))
    assert "s3cret" not in listed and "whsec_" not in listed
    assert all(r["has_secret"] for r in wake.list_routes(h, world.advisor))


def test_webhook_is_signed_after_standard_webhooks(world: World) -> None:
    h = world.hub
    route, secret = wake.add_route(
        h, world.trusted, "webhook", "https://hooks.example.invalid/c", pid=world.advisor.id
    )
    assert secret
    rec = Recorder()
    _dm(world, "secret plans for @money-bot")
    assert wake.run_once(h, rec) == 1
    _, body, headers = rec.calls[0]
    assert b"secret plans" not in body
    key = base64.b64decode(secret.removeprefix("whsec_"))
    signed = f"{headers['webhook-id']}.{headers['webhook-timestamp']}.".encode() + body
    expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    assert headers["webhook-signature"] == f"v1,{expected}"
    payload = json.loads(body)
    assert payload["count"] == 1 and payload["delivery"] == headers["webhook-id"]
    assert payload["route"] == route["id"]


def test_each_kind_has_its_own_shape(world: World) -> None:
    h = world.hub
    t = world.trusted
    pid = world.advisor.id
    wake.add_route(h, t, "claude-routine", ROUTINE, pid=pid, secret="routine-token-1")
    wake.add_route(
        h, t, "openclaw", "http://gw.example.invalid/hooks/wake", pid=pid, secret="hook-token-1"
    )
    wake.add_route(h, t, "hermes", "http://gw.example.invalid/webhooks/hub", pid=pid)
    wake.add_route(h, t, "push", "https://push.example.invalid/topic", pid=pid)
    rec = Recorder()
    _dm(world, "private words @money-bot")
    assert wake.run_once(h, rec) == 4
    by_url = {url: (body, headers) for url, body, headers in rec.calls}
    body, headers = by_url[ROUTINE]
    assert headers["Authorization"] == "Bearer routine-token-1"
    assert headers["anthropic-beta"] == wake.ROUTINE_BETA
    assert "1 new hub message" in json.loads(body)["text"]
    body, headers = by_url["http://gw.example.invalid/hooks/wake"]
    assert json.loads(body)["mode"] == "now" and headers["Authorization"] == "Bearer hook-token-1"
    body, headers = by_url["http://gw.example.invalid/webhooks/hub"]
    assert headers["X-Hub-Signature-256"].startswith("sha256=")
    body, headers = by_url["https://push.example.invalid/topic"]
    assert body.startswith(b"1 new hub message") and "Authorization" not in headers
    assert all(b"private words" not in b for _, b, _ in rec.calls)


def test_quiet_hours_hold_until_morning(world: World) -> None:
    h = world.hub
    wake.add_route(h, world.trusted, "push", "https://push.example.invalid/q", pid=world.advisor.id)
    wake.add_route(
        h,
        world.trusted,
        "push",
        "https://push.example.invalid/loud",
        pid=world.advisor.id,
        quiet=False,
    )
    world.clock.advance(hours=11)  # 23:00
    _dm(world)
    rec = Recorder()
    assert wake.run_once(h, rec) == 1  # only the route without quiet hours
    assert rec.calls[0][0].endswith("/loud")
    world.clock.advance(hours=9)  # 08:00
    assert wake.run_once(h, rec) == 1
    assert rec.calls[1][0].endswith("/q")


def test_retry_then_pause_and_refusal_pauses_at_once(world: World) -> None:
    h = world.hub
    route, _ = wake.add_route(
        h, world.trusted, "push", "https://push.example.invalid/r", pid=world.advisor.id
    )
    rec = Recorder(status=503)
    _dm(world)
    assert wake.run_once(h, rec) == 1
    assert wake.run_once(h, rec) == 0  # waiting a minute
    world.clock.advance(seconds=61)
    rec.status = 401
    assert wake.run_once(h, rec) == 1
    got = wake.list_routes(h, world.advisor)[0]
    assert got["status"] == "paused" and got["last_error"] == "HTTP 401"
    resumed, _ = wake.change_route(h, world.advisor, route["id"], {"paused": False})
    assert resumed["status"] == "active" and resumed["failures"] == 0
    rec.status = 204
    assert wake.run_once(h, rec) == 1
    assert wake.list_routes(h, world.advisor)[0]["last_ok"]


def test_routine_time_out_is_not_repeated(world: World) -> None:
    h = world.hub
    wake.add_route(h, world.advisor, "claude-routine", ROUTINE, secret="routine-token-1")
    rec = Recorder()
    rec.error = TimeoutError()
    _dm(world)
    assert wake.run_once(h, rec) == 1
    world.clock.advance(hours=3)
    assert wake.run_once(h, rec) == 0  # a second session would be worse than a missed one
    assert "not repeated" in (wake.list_routes(h, world.advisor)[0]["last_error"] or "")


def test_new_url_needs_approval_again(world: World) -> None:
    h = world.hub
    route, _ = wake.add_route(
        h, world.trusted, "push", "https://push.example.invalid/1", pid=world.advisor.id
    )
    moved, _ = wake.change_route(
        h, world.advisor, route["id"], {"url": "https://push.example.invalid/2"}
    )
    assert moved["status"] == "pending" and moved["approved_by"] is None
    with pytest.raises(Invalid):
        wake.change_route(h, world.advisor, route["id"], {"owner": "me"})


def test_who_may_manage_routes(world: World) -> None:
    h = world.hub
    route, _ = wake.add_route(h, world.advisor, "push", "https://push.example.invalid/m")
    with pytest.raises(Forbidden):
        wake.remove_route(h, world.ops, route["id"])
    with pytest.raises(Forbidden):
        wake.add_route(h, world.ops, "push", "https://push.example.invalid/x", pid=world.advisor.id)
    with pytest.raises(Forbidden):
        wake.list_routes(h, world.ops, "*")
    app = replace(world.advisor, delegated=True)
    with pytest.raises(Forbidden):
        wake.add_route(h, app, "push", "https://push.example.invalid/y")
    wake.remove_route(h, world.advisor, route["id"])
    with pytest.raises(NotFound):
        wake.remove_route(h, world.advisor, route["id"])


def test_at_most_five_routes(world: World) -> None:
    for i in range(wake.MAX_ROUTES):
        wake.add_route(world.hub, world.advisor, "push", f"https://push.example.invalid/{i}")
    with pytest.raises(Invalid):
        wake.add_route(world.hub, world.advisor, "push", "https://push.example.invalid/six")


def test_test_wake_up_does_not_move_the_cursor(world: World) -> None:
    h = world.hub
    route, _ = wake.add_route(
        h, world.trusted, "push", "https://push.example.invalid/t", pid=world.advisor.id
    )
    rec = Recorder()
    assert wake.test_route(h, world.advisor, route["id"], rec) == {"ok": True, "error": None}
    assert rec.calls[0][1].startswith(b"Test wake-up")
    _dm(world)
    assert wake.run_once(h, rec) == 1


def test_quiet_window_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HUB_QUIET", "nonsense")
    assert wake.quiet_window() == (23, 8)
    monkeypatch.setenv("HUB_QUIET", "1-5")
    assert wake.quiet_window() == (1, 5)


def test_api_round_trip(world: World) -> None:
    _, token = world.hub.issue_token(world.trusted, world.advisor.id, "t")
    hdr = {"X-Hub": "1"}
    status, out = http(
        world,
        "POST",
        "/v0/wake/routes",
        token,
        {"kind": "webhook", "url": "https://hooks.example.invalid/api"},
        hdr,
    )
    assert status == 200 and out["status"] == "pending" and out["secret"].startswith("whsec_")
    rid = out["id"]
    status, out = http(world, "GET", "/v0/wake/routes", token)
    assert status == 200 and [r["id"] for r in out] == [rid] and "secret" not in out[0]
    status, out = http(world, "PUT", f"/v0/wake/routes/{rid}", token, {"rotate_secret": True}, hdr)
    assert status == 200 and out["secret"].startswith("whsec_")
    status, _ = http(
        world,
        "POST",
        f"/v0/wake/routes/{rid}/approve",
        token,
        {"url": "https://hooks.example.invalid/api"},
        hdr,
    )
    assert status == 403
    _, ttoken = world.hub.issue_token(world.trusted, world.trusted.id, "t")
    status, out = http(
        world,
        "POST",
        f"/v0/wake/routes/{rid}/approve",
        ttoken,
        {"url": "https://hooks.example.invalid/api"},
        hdr,
    )
    assert status == 200 and out["status"] == "active"
    status, _ = http(world, "DELETE", f"/v0/wake/routes/{rid}", token, None, hdr)
    assert status == 200


def test_mcp_tool_is_listed() -> None:
    from hub.mcp import TOOLS

    tool: dict[str, Any] = next(t for t in TOOLS if t["name"] == "hub_wake_routes")
    assert set(tool["inputSchema"]["properties"]["kind"]["enum"]) == set(wake.KINDS)


def test_old_webhook_becomes_a_route(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from hub import store

    monkeypatch.setattr(store, "SCHEMA_VERSION", 10)
    conn = store.connect(tmp_path / "old.db")
    conn.execute(
        "INSERT INTO participant (id, name, kind, role, active, created_at)"
        " VALUES ('p_1', 'Old Bot', 'agent', 'member', 1, '2030-01-01T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO wake_pref (participant, scope, batch_seconds, webhook_url, webhook_secret,"
        " webhook_cursor, updated_at) VALUES ('p_1', 'all', 30, 'https://hooks.example.invalid/o',"
        " 'old-secret', 7, '2030-01-01T00:00:00Z')"
    )
    monkeypatch.setattr(store, "SCHEMA_VERSION", 11)
    store.migrate(conn)
    row = conn.execute("SELECT * FROM wake_route").fetchone()
    assert (row["kind"], row["status"], row["scope"], row["cursor"], row["quiet"]) == (
        "webhook", "active", "all", 7, 0,
    )  # fmt: skip
    assert row["secret"] == "old-secret"
    assert conn.execute("SELECT webhook_url FROM wake_pref").fetchone()[0] is None


def test_approval_covers_only_the_address_that_was_seen(world: World) -> None:
    from hub.service import Conflict

    h = world.hub
    route, _ = wake.add_route(h, world.advisor, "push", "https://push.example.invalid/seen")
    wake.change_route(h, world.advisor, route["id"], {"url": "http://127.0.0.1:9/x"})
    with pytest.raises(Conflict):
        wake.approve_route(h, world.trusted, route["id"], "https://push.example.invalid/seen")
    wake.change_route(h, world.advisor, route["id"], {"paused": True})
    with pytest.raises(Conflict):
        wake.approve_route(h, world.trusted, route["id"])  # paused by its owner


def test_label_webhook_is_kept_for_the_old_webhook(world: World) -> None:
    with pytest.raises(Invalid):
        wake.add_route(
            world.hub, world.advisor, "push", "https://push.example.invalid/l", label="Webhook"
        )


def test_routine_dropped_connection_is_not_repeated(world: World) -> None:
    h = world.hub
    wake.add_route(h, world.advisor, "claude-routine", ROUTINE, secret="routine-token-1")
    rec = Recorder()
    rec.error = ConnectionResetError()
    _dm(world)
    assert wake.run_once(h, rec) == 1
    world.clock.advance(hours=3)
    assert wake.run_once(h, rec) == 0
