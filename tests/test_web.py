from __future__ import annotations

import io
import json
from typing import Any

from hub.api import make_app
from hub.model import Visibility
from hub.service import Hub
from hub.store import connect
from tests.conftest import World


def request(
    world: World,
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
    body: Any = None,
    stream_seconds: float = 0.05,
) -> tuple[int, dict[str, str], bytes]:
    app = make_app(
        lambda: Hub(connect(world.db), clock=world.clock), poll=0.01, stream_seconds=stream_seconds
    )
    raw = b"" if body is None else json.dumps(body).encode()
    path, _, query = path.partition("?")
    environ: dict[str, Any] = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "CONTENT_LENGTH": str(len(raw)),
        "wsgi.input": io.BytesIO(raw),
    }
    for k, v in (headers or {}).items():
        environ["HTTP_" + k.upper().replace("-", "_")] = v
    seen: list[Any] = []
    out = b"".join(app(environ, lambda s, h: seen.append((s, h))))
    status, hdrs = seen[0]
    return int(status.split()[0]), dict(hdrs), out


def sign_in(world: World, pid: str) -> str:
    _, token = world.hub.issue_token(world.trusted, pid, "web")
    status, headers, _ = request(world, "POST", "/v0/session", {"X-Hub": "1"}, {"token": token})
    assert status == 200
    cookie = headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=Strict" in cookie
    return cookie.split(";")[0]


def test_static_pages_have_strict_headers(world: World) -> None:
    for path in ("/", "/static/app.js", "/static/app.css"):
        status, headers, body = request(world, "GET", path)
        assert status == 200 and body
        assert "script-src 'self'" in headers["Content-Security-Policy"]
        assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]


def test_session_login_needs_x_hub_and_valid_token(world: World) -> None:
    _, token = world.hub.issue_token(world.trusted, world.ops.id, "web")
    assert request(world, "POST", "/v0/session", {}, {"token": token})[0] == 403
    assert request(world, "POST", "/v0/session", {"X-Hub": "1"}, {"token": "hub_x"})[0] == 403


def test_cookie_session_and_csrf_guard(world: World) -> None:
    cookie = sign_in(world, world.ops.id)
    status, _, body = request(world, "GET", "/v0/me", {"Cookie": cookie})
    assert status == 200 and json.loads(body)["name"] == "Ops Bot"
    new = {"domain": "tech", "visibility": "public", "title": "Web"}
    assert request(world, "POST", "/v0/conversations", {"Cookie": cookie}, new)[0] == 403
    assert (
        request(world, "POST", "/v0/conversations", {"Cookie": cookie, "X-Hub": "1"}, new)[0] == 200
    )
    assert request(world, "DELETE", "/v0/session", {"Cookie": cookie, "X-Hub": "1"})[0] == 200
    assert request(world, "GET", "/v0/me", {"Cookie": cookie})[0] == 401


def test_session_expires(world: World) -> None:
    cookie = sign_in(world, world.ops.id)
    world.clock.advance(hours=13)
    assert request(world, "GET", "/v0/me", {"Cookie": cookie})[0] == 401


def test_conversation_stream(world: World) -> None:
    h = world.hub
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "Live")
    first = h.post(world.ops, conv.id, "one")
    h.post(world.advisor, conv.id, "two")
    _, token = h.issue_token(world.trusted, world.viewer.id, "t")
    auth = {"Authorization": f"Bearer {token}"}
    status, headers, body = request(
        world, "GET", f"/v0/conversations/{conv.id}/stream?after=0", auth
    )
    assert status == 200 and headers["Content-Type"].startswith("text/event-stream")
    text = body.decode()
    assert text.count("event: message") == 2 and '"one"' in text and '"two"' in text
    # Last-Event-ID resumes after the given message.
    resumed = request(
        world,
        "GET",
        f"/v0/conversations/{conv.id}/stream",
        {**auth, "Last-Event-ID": str(first.seq)},
    )[2].decode()
    assert '"one"' not in resumed and '"two"' in resumed


def test_stream_refuses_unreadable_conversation(world: World) -> None:
    h = world.hub
    circle = h.start_conversation(world.advisor, "tech", Visibility.CIRCLE, "c", [world.ops.id])
    _, token = h.issue_token(world.trusted, world.viewer.id, "t")
    status, _, _ = request(
        world, "GET", f"/v0/conversations/{circle.id}/stream", {"Authorization": f"Bearer {token}"}
    )
    assert status == 403


def test_inbox_stream_only_shows_readable(world: World) -> None:
    h = world.hub
    public = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "p")
    circle = h.start_conversation(world.advisor, "tech", Visibility.CIRCLE, "c", [world.ops.id])
    h.post(world.advisor, circle.id, "hidden from viewer")
    h.post(world.ops, public.id, "visible")
    _, token = h.issue_token(world.trusted, world.viewer.id, "t")
    text = request(world, "GET", "/v0/stream?after=0", {"Authorization": f"Bearer {token}"})[
        2
    ].decode()
    assert "visible" in text and "hidden from viewer" not in text


def test_stream_ends_when_blocked(world: World) -> None:
    h = world.hub
    _, token = h.issue_token(world.trusted, world.viewer.id, "t")
    h.set_active(world.admin, world.viewer.id, False)
    assert request(world, "GET", "/v0/stream", {"Authorization": f"Bearer {token}"})[0] == 401
