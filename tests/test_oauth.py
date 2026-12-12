from __future__ import annotations

import base64
import hashlib
import io
import json
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from hub.api import make_app
from hub.service import Hub
from hub.store import connect
from tests.conftest import World

BASE = "https://hub.example"
REDIRECT = "http://127.0.0.1:33418/callback"


def call(
    world: World,
    method: str,
    path: str,
    body: Any = None,
    *,
    form: bool = False,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any, dict[str, str]]:
    app = make_app(lambda: Hub(connect(world.db), clock=world.clock), poll=0.01, public_url=BASE)
    if body is None:
        raw = b""
    elif form:
        raw = urlencode(body).encode()
    else:
        raw = json.dumps(body).encode()
    path, _, query = path.partition("?")
    env: dict[str, Any] = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "CONTENT_LENGTH": str(len(raw)),
        "wsgi.input": io.BytesIO(raw),
        "HTTP_HOST": "hub.example",
    }
    for k, v in (headers or {}).items():
        env["HTTP_" + k.upper().replace("-", "_")] = v
    got: dict[str, Any] = {}

    def start(status: str, hdrs: list[tuple[str, str]]) -> None:
        got["status"], got["headers"] = status, dict(hdrs)

    out = b"".join(app(env, start))
    data = (
        json.loads(out)
        if out and got["headers"].get("Content-Type", "").startswith("application/json")
        else out
    )
    return int(got["status"].split()[0]), data, got["headers"]


def pkce() -> tuple[str, str]:
    verifier = "v" * 20 + "erifier-for-tests-that-is-long-enough"
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def sign_in(world: World, pid: str) -> tuple[str, str]:
    tid, token = world.hub.issue_token(world.trusted, pid, "web")
    status, _, headers = call(
        world, "POST", "/v0/session", {"token": token}, headers={"X-Hub": "1"}
    )
    assert status == 200
    cookie = headers["Set-Cookie"].split(";", 1)[0]
    return tid, cookie


def flow(world: World, pid: str) -> tuple[dict[str, Any], str, str]:
    """Register, approve in the browser, swap the code. Returns (tokens, client, parent)."""
    status, client, _ = call(
        world,
        "POST",
        "/oauth/register",
        {"client_name": "Test Client", "redirect_uris": [REDIRECT]},
    )
    assert status == 201
    verifier, challenge = pkce()
    q = {
        "response_type": "code",
        "client_id": client["client_id"],
        "redirect_uri": REDIRECT,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "xyz",
        "resource": f"{BASE}/mcp",
    }
    status, info, _ = call(world, "GET", "/v0/oauth/request?" + urlencode(q))
    assert status == 200 and info["redirect_host"] == "127.0.0.1:33418"
    parent, cookie = sign_in(world, pid)
    status, out, _ = call(
        world,
        "POST",
        "/v0/oauth/decision",
        {"query": q, "approve": True},
        headers={"X-Hub": "1", "Cookie": cookie},
    )
    assert status == 200, out
    back = urlsplit(out["redirect"])
    params = {k: v[0] for k, v in parse_qs(back.query).items()}
    assert params["state"] == "xyz" and params["iss"] == BASE
    status, tokens, headers = call(
        world,
        "POST",
        "/oauth/token",
        {
            "grant_type": "authorization_code",
            "code": params["code"],
            "redirect_uri": REDIRECT,
            "client_id": client["client_id"],
            "code_verifier": verifier,
            "resource": f"{BASE}/mcp",
        },
        form=True,
    )
    assert status == 200, tokens
    assert headers["Cache-Control"] == "no-store"
    # A code works once.
    assert (
        call(
            world,
            "POST",
            "/oauth/token",
            {
                "grant_type": "authorization_code",
                "code": params["code"],
                "redirect_uri": REDIRECT,
                "client_id": client["client_id"],
                "code_verifier": verifier,
            },
            form=True,
        )[0]
        == 400
    )
    return tokens, client["client_id"], parent


def mcp_ping(world: World, token: str) -> int:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    return call(
        world,
        "POST",
        "/mcp",
        body,
        headers={"Authorization": f"Bearer {token}", "MCP-Protocol-Version": "2025-06-18"},
    )[0]


def test_discovery_and_challenge(world: World) -> None:
    status, meta, _ = call(world, "GET", "/.well-known/oauth-protected-resource/mcp")
    assert status == 200 and meta["resource"] == f"{BASE}/mcp"
    status, meta, _ = call(world, "GET", "/.well-known/oauth-authorization-server")
    assert meta["code_challenge_methods_supported"] == ["S256"]
    status, _, headers = call(
        world, "POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    )
    assert status == 401
    assert "resource_metadata=" in headers["WWW-Authenticate"]


def test_full_flow_and_refresh_rotation(world: World) -> None:
    tokens, client, _ = flow(world, world.ops.id)
    assert mcp_ping(world, tokens["access_token"]) == 200
    status, new, _ = call(
        world,
        "POST",
        "/oauth/token",
        {
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": client,
        },
        form=True,
    )
    assert status == 200 and new["access_token"] != tokens["access_token"]
    # Reusing the old refresh token ends the whole family.
    status, _, _ = call(
        world,
        "POST",
        "/oauth/token",
        {
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": client,
        },
        form=True,
    )
    assert status == 400
    assert mcp_ping(world, new["access_token"]) == 401


def test_revoking_the_approving_token_ends_the_grant(world: World) -> None:
    tokens, client, parent = flow(world, world.ops.id)
    world.hub.revoke_token(world.trusted, parent)
    assert mcp_ping(world, tokens["access_token"]) == 401
    status, _, _ = call(
        world,
        "POST",
        "/oauth/token",
        {
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": client,
        },
        form=True,
    )
    assert status == 400


def test_bad_requests(world: World) -> None:
    assert (
        call(world, "POST", "/oauth/register", {"redirect_uris": ["http://evil.example/cb"]})[0]
        == 400
    )
    assert (
        call(world, "POST", "/oauth/register", {"redirect_uris": ["https://u:p@x.example/"]})[0]
        == 400
    )
    _, client, _ = call(world, "POST", "/oauth/register", {"redirect_uris": [REDIRECT]})
    q = {"client_id": client["client_id"], "redirect_uri": "https://other.example/cb"}
    assert call(world, "GET", "/v0/oauth/request?" + urlencode(q))[0] == 400
    # Decision needs a signed-in browser.
    q = {"client_id": client["client_id"], "redirect_uri": REDIRECT, "response_type": "code"}
    assert (
        call(
            world,
            "POST",
            "/v0/oauth/decision",
            {"query": q, "approve": True},
            headers={"X-Hub": "1"},
        )[0]
        == 401
    )
    # Without PKCE the client gets an error back, not a code.
    _, cookie = sign_in(world, world.ops.id)
    _s, out, _ = call(
        world,
        "POST",
        "/v0/oauth/decision",
        {"query": q, "approve": True},
        headers={"X-Hub": "1", "Cookie": cookie},
    )
    assert "error=invalid_request" in out["redirect"] and "code=" not in out["redirect"]
    _status, out, _ = call(
        world,
        "POST",
        "/v0/oauth/decision",
        {"query": q, "approve": False},
        headers={"X-Hub": "1", "Cookie": cookie},
    )
    assert "error=access_denied" in out["redirect"]
    # Wrong verifier.
    _verifier, challenge = pkce()
    q.update(code_challenge=challenge, code_challenge_method="S256")
    _, out, _ = call(
        world,
        "POST",
        "/v0/oauth/decision",
        {"query": q, "approve": True},
        headers={"X-Hub": "1", "Cookie": cookie},
    )
    code = parse_qs(urlsplit(out["redirect"]).query)["code"][0]
    assert (
        call(
            world,
            "POST",
            "/oauth/token",
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": REDIRECT,
                "client_id": client["client_id"],
                "code_verifier": "x" * 50,
            },
            form=True,
        )[0]
        == 400
    )


def test_consent_page_is_served(world: World) -> None:
    status, body, headers = call(world, "GET", "/oauth/authorize?client_id=x")
    assert status == 200 and b"oauth.js" in body
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]


def test_app_token_cannot_start_session_or_mint_tokens(world: World) -> None:
    tokens, _, _ = flow(world, world.trusted.id)
    access = tokens["access_token"]
    assert call(world, "POST", "/v0/session", {"token": access}, headers={"X-Hub": "1"})[0] == 403
    status, _, _ = call(
        world,
        "POST",
        f"/v0/participants/{world.trusted.id}/tokens",
        {"label": "x", "days": None},
        headers={"Authorization": f"Bearer {access}"},
    )
    assert status == 403
    status, _, _ = call(
        world,
        "PUT",
        f"/v0/participants/{world.ops.id}/wake",
        {"webhook_url": "https://example.invalid/h"},
        headers={"Authorization": f"Bearer {access}"},
    )
    assert status == 403


def test_revoking_the_access_token_ends_the_grant(world: World) -> None:
    tokens, client, _ = flow(world, world.ops.id)
    tid = world.hub.conn.execute("SELECT id FROM token WHERE parent IS NOT NULL").fetchone()["id"]
    world.hub.revoke_token(world.trusted, tid)
    status, _, _ = call(
        world,
        "POST",
        "/oauth/token",
        {
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": client,
        },
        form=True,
    )
    assert status == 400


def test_unapproved_clients_expire(world: World) -> None:
    from hub import oauth

    for _ in range(oauth.MAX_CLIENTS):
        world.hub.conn.execute(
            "INSERT INTO oauth_client (id, name, redirect_uris, created_at)"
            " VALUES (hex(randomblob(8)), 'x', '[]', '2029-01-01')"
        )
    assert call(world, "POST", "/oauth/register", {"redirect_uris": [REDIRECT]})[0] == 201
    status, out, _ = call(
        world, "POST", "/oauth/register", {"client_name": "Evil‮ppa", "redirect_uris": [REDIRECT]}
    )
    assert status == 201 and "‮" not in out["client_name"]


def _approve(
    world: World, client: dict[str, Any], cookie: str, as_agent: str | None = None
) -> tuple[int, Any, str]:
    verifier, challenge = pkce()
    q = {
        "response_type": "code",
        "client_id": client["client_id"],
        "redirect_uri": client["redirect_uris"][0],
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "s",
    }
    body: dict[str, Any] = {"query": q, "approve": True}
    if as_agent:
        body["as"] = as_agent
    status, out, _ = call(
        world, "POST", "/v0/oauth/decision", body, headers={"X-Hub": "1", "Cookie": cookie}
    )
    if status != 200:
        return status, out, verifier
    code = parse_qs(urlsplit(out["redirect"]).query)["code"][0]
    return status, code, verifier


def test_confidential_client_with_secret_post_and_basic(world: World) -> None:
    status, client, _ = call(
        world,
        "POST",
        "/oauth/register",
        {
            "client_name": "ChatGPT",
            "redirect_uris": ["https://chatgpt.com/connector_platform_oauth_redirect"],
            "token_endpoint_auth_method": "client_secret_post",
        },
    )
    assert status == 201 and client["client_secret"].startswith("ocs_")
    _, cookie = sign_in(world, world.trusted.id)
    form = {
        "grant_type": "authorization_code",
        "redirect_uri": client["redirect_uris"][0],
        "client_id": client["client_id"],
    }
    # Without the secret, or with a wrong one: refused.
    _, code, verifier = _approve(world, client, cookie)
    assert (
        call(
            world,
            "POST",
            "/oauth/token",
            {**form, "code": code, "code_verifier": verifier},
            form=True,
        )[0]
        == 401
    )
    _, code, verifier = _approve(world, client, cookie)
    bad = {**form, "code": code, "code_verifier": verifier, "client_secret": "ocs_wrong"}
    assert call(world, "POST", "/oauth/token", bad, form=True)[0] == 401
    # With the secret in the body.
    _, code, verifier = _approve(world, client, cookie)
    good = {
        **form,
        "code": code,
        "code_verifier": verifier,
        "client_secret": client["client_secret"],
    }
    status, tokens, _ = call(world, "POST", "/oauth/token", good, form=True)
    assert status == 200 and mcp_ping(world, tokens["access_token"]) == 200
    # Refresh, with the secret the same way.
    status, again, _ = call(
        world,
        "POST",
        "/oauth/token",
        {
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
        },
        form=True,
    )
    assert status == 200 and again["access_token"] != tokens["access_token"]


def test_trusted_person_approves_a_client_as_an_agent(world: World) -> None:
    h = world.hub
    _, client, _ = call(
        world,
        "POST",
        "/oauth/register",
        {"client_name": "ChatGPT", "redirect_uris": [REDIRECT]},
    )
    _, cookie = sign_in(world, world.trusted.id)
    status, listed, _ = call(world, "GET", "/v0/oauth/agents", headers={"Cookie": cookie})
    ids = [a["id"] for a in listed["agents"]]
    assert world.advisor.id in ids and world.admin.id not in ids  # never an admin
    status, code, verifier = _approve(world, client, cookie, as_agent=world.advisor.id)
    assert status == 200
    status, tokens, _ = call(
        world,
        "POST",
        "/oauth/token",
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "client_id": client["client_id"],
            "code_verifier": verifier,
        },
        form=True,
    )
    assert status == 200
    me = call(world, "GET", "/v0/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert me[0] == 200 and me[1]["id"] == world.advisor.id  # the agent, not the person
    # The grant hangs on a token of the agent: revoking it ends the grant.
    parent = h.conn.execute(
        "SELECT parent FROM token WHERE hash = ?",
        (hashlib.sha256(tokens["access_token"].encode()).hexdigest(),),
    ).fetchone()["parent"]
    owner = h.conn.execute("SELECT participant FROM token WHERE id = ?", (parent,)).fetchone()
    assert owner["participant"] == world.advisor.id
    h.revoke_token(world.trusted, parent)
    assert mcp_ping(world, tokens["access_token"]) == 401


def test_only_the_trusted_person_may_approve_as_an_agent(world: World) -> None:
    _, client, _ = call(
        world, "POST", "/oauth/register", {"client_name": "X", "redirect_uris": [REDIRECT]}
    )
    _, cookie = sign_in(world, world.ops.id)
    assert call(world, "GET", "/v0/oauth/agents", headers={"Cookie": cookie})[1]["agents"] == []
    status, out, _ = _approve(world, client, cookie, as_agent=world.advisor.id)
    assert status == 403 and out["error"] == "access_denied"
    _, tcookie = sign_in(world, world.trusted.id)
    status, out, _ = _approve(world, client, tcookie, as_agent=world.admin.id)
    assert status == 403


def test_no_openid_configuration(world: World) -> None:
    assert call(world, "GET", "/.well-known/openid-configuration")[0] == 404


def _agent_grant(world: World) -> tuple[dict[str, Any], str]:
    _, client, _ = call(
        world, "POST", "/oauth/register", {"client_name": "ChatGPT", "redirect_uris": [REDIRECT]}
    )
    approver, cookie = sign_in(world, world.trusted.id)
    _, code, verifier = _approve(world, client, cookie, as_agent=world.advisor.id)
    status, tokens, _ = call(
        world,
        "POST",
        "/oauth/token",
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "client_id": client["client_id"],
            "code_verifier": verifier,
        },
        form=True,
    )
    assert status == 200
    return tokens, approver


def test_agent_grant_ends_with_the_approvers_token(world: World) -> None:
    tokens, approver = _agent_grant(world)
    assert mcp_ping(world, tokens["access_token"]) == 200
    world.hub.revoke_token(world.trusted, approver)
    assert mcp_ping(world, tokens["access_token"]) == 401


def test_agent_grant_ends_on_a_role_change(world: World) -> None:
    from hub.model import Role

    tokens, _ = _agent_grant(world)
    world.hub.set_role(world.trusted, world.advisor.id, Role.ADMIN)
    assert mcp_ping(world, tokens["access_token"]) == 401


def test_client_must_use_its_registered_method(world: World) -> None:
    _, client, _ = call(
        world,
        "POST",
        "/oauth/register",
        {
            "client_name": "C",
            "redirect_uris": [REDIRECT],
            "token_endpoint_auth_method": "client_secret_post",
        },
    )
    _, cookie = sign_in(world, world.trusted.id)
    _, code, verifier = _approve(world, client, cookie)
    basic = base64.b64encode(f"{client['client_id']}:{client['client_secret']}".encode()).decode()
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT,
        "code_verifier": verifier,
    }
    status, out, headers = call(
        world, "POST", "/oauth/token", form, form=True, headers={"Authorization": f"Basic {basic}"}
    )
    assert status == 401 and headers.get("WWW-Authenticate", "").startswith("Basic")
    both = {**form, "client_secret": client["client_secret"]}
    status, out, _ = call(
        world, "POST", "/oauth/token", both, form=True, headers={"Authorization": f"Basic {basic}"}
    )
    assert status == 400 and out["error"] == "invalid_request"


def test_basic_client(world: World) -> None:
    _, client, _ = call(
        world,
        "POST",
        "/oauth/register",
        {
            "client_name": "B",
            "redirect_uris": [REDIRECT],
            "token_endpoint_auth_method": "client_secret_basic",
        },
    )
    _, cookie = sign_in(world, world.trusted.id)
    _, code, verifier = _approve(world, client, cookie)
    basic = base64.b64encode(f"{client['client_id']}:{client['client_secret']}".encode()).decode()
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT,
        "code_verifier": verifier,
    }
    status, tokens, _ = call(
        world, "POST", "/oauth/token", form, form=True, headers={"Authorization": f"Basic {basic}"}
    )
    assert status == 200 and mcp_ping(world, tokens["access_token"]) == 200
