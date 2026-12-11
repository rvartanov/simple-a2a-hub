from __future__ import annotations

import io
import json
from typing import Any

from hub.api import client_address, make_app
from hub.service import Hub
from hub.store import connect
from tests.conftest import World


def _app(world: World) -> Any:
    return make_app(
        lambda: Hub(connect(world.db), clock=world.clock),
        poll=0.01,
        public_url="https://hub.example",
        failed_auth_limit=3,
        registrations_per_hour=2,
    )


def _call(
    app: Any,
    method: str,
    path: str,
    *,
    ip: str = "203.0.113.7",
    token: str | None = None,
    body: Any = None,
) -> tuple[int, dict[str, str]]:
    raw = b"" if body is None else json.dumps(body).encode()
    env: dict[str, Any] = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": "",
        "CONTENT_LENGTH": str(len(raw)),
        "wsgi.input": io.BytesIO(raw),
        "REMOTE_ADDR": "127.0.0.1",
        "HTTP_X_FORWARDED_FOR": ip,
    }
    if token:
        env["HTTP_AUTHORIZATION"] = f"Bearer {token}"
    got: dict[str, Any] = {}
    b"".join(app(env, lambda s, h, *r: got.update(status=s, headers=dict(h))))
    return int(got["status"][:3]), got["headers"]


def test_failed_sign_ins_are_throttled_per_address(world: World) -> None:
    app = _app(world)
    _, good = world.hub.issue_token(world.trusted, world.ops.id, "t")
    for _ in range(3):
        assert _call(app, "GET", "/v0/me", token="hub_wrong")[0] == 401
    assert _call(app, "GET", "/v0/me", token=good)[0] == 429  # this address waits
    assert _call(app, "GET", "/v0/me", token=good, ip="198.51.100.9")[0] == 200
    assert _call(app, "GET", "/v0/health")[0] == 200


def test_registrations_are_throttled(world: World) -> None:
    app = _app(world)
    body = {"redirect_uris": ["http://127.0.0.1:9/cb"]}
    assert _call(app, "POST", "/oauth/register", body=body)[0] == 201
    assert _call(app, "POST", "/oauth/register", body=body)[0] == 201
    assert _call(app, "POST", "/oauth/register", body=body)[0] == 429


def test_client_address_trusts_forwarding_only_from_local_proxy() -> None:
    assert (
        client_address({"REMOTE_ADDR": "127.0.0.1", "HTTP_X_FORWARDED_FOR": "1.2.3.4, 203.0.113.7"})
        == "203.0.113.7"
    )
    assert (
        client_address({"REMOTE_ADDR": "198.51.100.1", "HTTP_X_FORWARDED_FOR": "203.0.113.7"})
        == "198.51.100.1"
    )


def test_hsts_header(world: World) -> None:
    _, headers = _call(_app(world), "GET", "/v0/health")
    assert headers["Strict-Transport-Security"].startswith("max-age=")
