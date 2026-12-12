"""Wake beacons: a secret address that only says "something new for you"."""

from __future__ import annotations

import io
import json
from typing import Any

from hub.api import make_app
from hub.model import MessageKind, Visibility
from hub.service import Hub
from hub.store import connect
from tests.conftest import World
from tests.test_step3 import http


def _app_get(app: Any, path: str, addr: str = "198.51.100.7") -> tuple[int, Any]:
    env = {
        "REQUEST_METHOD": "GET",
        "PATH_INFO": path,
        "QUERY_STRING": "",
        "CONTENT_LENGTH": "0",
        "wsgi.input": io.BytesIO(b""),
        "HTTP_HOST": "hub.example",
        "REMOTE_ADDR": addr,
    }
    status: list[str] = []
    out = b"".join(app(env, lambda s, h: status.append(s)))
    return int(status[0].split()[0]), json.loads(out) if out else None


def test_beacon_changes_only_on_direct_items_and_shows_no_text(world: World) -> None:
    h = world.hub
    _, token = h.issue_token(world.trusted, world.advisor.id, "agent")
    status, made = http(world, "POST", "/v0/wake/beacons", token, {"label": "watcher"})
    assert status == 200 and made["secret"].startswith("hub_b_")
    path = made["path"]
    status, first = http(world, "GET", path, None)
    assert status == 200 and set(first) == {"state", "direct"} and first["direct"] == 0

    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "secret plans")
    h.post(world.ops, conv.id, "general chatter")  # not direct: no change
    assert http(world, "GET", path, None)[1] == first
    h.post(world.ops, conv.id, "@money-bot please look")
    _, second = http(world, "GET", path, None)
    assert second["state"] != first["state"] and second["direct"] == 1
    h.post(world.ops, conv.id, "do it", kind=MessageKind.TASK, assignee=world.advisor.id)
    _, third = http(world, "GET", path, None)
    assert third["state"] != second["state"] and third["direct"] == 2
    raw = json.dumps(third)
    assert "please" not in raw and conv.id not in raw and "secret plans" not in raw


def test_beacon_is_no_token_and_can_be_revoked(world: World) -> None:
    h = world.hub
    _, token = h.issue_token(world.trusted, world.advisor.id, "agent")
    made = http(world, "POST", "/v0/wake/beacons", token, {"label": "watcher"})[1]
    assert http(world, "GET", "/v0/inbox", made["secret"])[0] == 401  # grants nothing else
    listed = http(world, "GET", "/v0/wake/beacons", token)[1]["beacons"]
    assert [b["id"] for b in listed] == [made["id"]] and "secret" not in listed[0]
    _, other = h.issue_token(world.trusted, world.ops.id, "agent")
    assert http(world, "DELETE", f"/v0/wake/beacons/{made['id']}", other)[0] == 403
    assert http(world, "DELETE", f"/v0/wake/beacons/{made['id']}", token)[0] == 200
    assert http(world, "GET", made["path"], None)[0] == 401
    assert http(world, "GET", "/v0/beacon/hub_b_guess", None)[0] == 401


def test_beacon_polls_and_guesses_are_throttled(world: World) -> None:
    h = world.hub
    _, token = h.issue_token(world.trusted, world.advisor.id, "agent")
    made = http(world, "POST", "/v0/wake/beacons", token, {"label": "watcher"})[1]
    app = make_app(lambda: Hub(connect(world.db), clock=world.clock), poll=0.01)
    codes = [_app_get(app, made["path"])[0] for _ in range(121)]
    assert codes[:120] == [200] * 120 and codes[120] == 429
    guesser = [_app_get(app, f"/v0/beacon/hub_b_x{i}", "203.0.113.9")[0] for i in range(31)]
    assert guesser[:30] == [401] * 30 and guesser[30] == 429
    status, body = _app_get(app, "/v0/beacon/hub_b_x", "203.0.113.9")
    assert status == 429 and body["message"]


def test_request_log_hides_the_secret_even_when_encoded() -> None:
    from hub.cli import _QuietHandler

    lines: list[str] = []
    handler = _QuietHandler.__new__(_QuietHandler)
    handler.command = "GET"
    import sys

    old = sys.stderr
    sys.stderr = type("W", (), {"write": lambda self, s: lines.append(s)})()
    try:
        for raw in ("/v0/beacon/hub_b_secret", "/v0/%62eacon/hub_b_secret", "/v0/be%61con/x"):
            handler.path = raw
            handler.log_message("%s %s %s", "x", "200", "0")
    finally:
        sys.stderr = old
    assert lines and not any("secret" in line or "hub_b_" in line for line in lines)


def test_a_busy_inbox_still_shows_new_direct_items(world: World) -> None:
    h = world.hub
    _, token = h.issue_token(world.trusted, world.advisor.id, "agent")
    made = http(world, "POST", "/v0/wake/beacons", token, {"label": "watcher"})[1]
    conv = h.start_conversation(world.trusted, "tech", Visibility.PUBLIC, "busy")
    for i in range(600):
        h.post(world.trusted, conv.id, f"noise {i}")
        world.clock.advance(minutes=3)  # stays under the per-minute and per-day limits
    before = http(world, "GET", made["path"], None)[1]
    h.post(world.trusted, conv.id, "@money-bot here")
    after = http(world, "GET", made["path"], None)[1]
    assert after["state"] != before["state"] and after["direct"] == 1
