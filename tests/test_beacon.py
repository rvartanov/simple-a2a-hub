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
