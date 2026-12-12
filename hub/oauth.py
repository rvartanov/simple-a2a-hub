"""OAuth 2.1 for MCP clients (authorization code + PKCE, public clients).

The hub is both the authorization server and the resource server. A person
signs in to the web page as usual and approves a client; the client then gets
an ordinary hub token (short-lived) plus a rotating refresh token.

Every grant hangs on the token behind the browser session that approved it
(its "parent"): revoking that token, or blocking the participant, ends the
grant too, and a grant never outlives its parent.

Clients register themselves (RFC 7591); registration alone gives no access.
Public clients (PKCE only) and confidential ones (a client secret, sent in the
body or with HTTP Basic) are both accepted; PKCE S256 is always required.

The trusted person may approve a client *as an agent* (Robert, 12-12-2026: "zorg
dat ChatGPT een eigen agentidentiteit krijgt"): the grant then belongs to that
agent, hangs on a dedicated token of the agent and has only the agent's rights.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import unicodedata
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit

from hub.model import Kind, Participant, Role
from hub.service import Hub
from hub.tokens import new_token, token_hash

ACCESS_HOURS = 8
REFRESH_DAYS = 30
CODE_SECONDS = 120
MAX_CLIENTS = 200
SCOPE = "hub"
AS_AGENT_DAYS = 90  # a grant approved for an agent lasts at most this long
AUTH_METHODS = ["none", "client_secret_post", "client_secret_basic"]

_VERIFIER = re.compile(r"[A-Za-z0-9\-._~]{43,128}")


class OAuthError(Exception):
    """An OAuth error answer: ``error`` is the RFC code."""

    def __init__(self, error: str, description: str, status: int = 400) -> None:
        super().__init__(description)
        self.error = error
        self.description = description
        self.status = status


def _ts(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _redirect_ok(uri: str) -> bool:
    if len(uri) > 500 or any(c.isspace() for c in uri) or "#" in uri:
        return False
    parts = urlsplit(uri)
    if parts.username or parts.password or not parts.hostname:
        return False
    if parts.scheme == "https":
        return True
    # Native apps receive the code on a loopback address (RFC 8252).
    return parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "::1")


class OAuth:
    def __init__(self, hub: Hub, base_url: str) -> None:
        self.hub = hub
        self.base = base_url.rstrip("/")

    @property
    def resource(self) -> str:
        return f"{self.base}/mcp"

    # -- discovery ----------------------------------------------------------------

    def resource_metadata(self) -> dict[str, Any]:
        return {
            "resource": self.resource,
            "authorization_servers": [self.base],
            "scopes_supported": [SCOPE],
            "bearer_methods_supported": ["header"],
            "resource_name": "simple-a2a-hub",
        }

    def server_metadata(self) -> dict[str, Any]:
        return {
            "issuer": self.base,
            "authorization_endpoint": f"{self.base}/oauth/authorize",
            "token_endpoint": f"{self.base}/oauth/token",
            "registration_endpoint": f"{self.base}/oauth/register",
            "scopes_supported": [SCOPE],
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": AUTH_METHODS,
            "authorization_response_iss_parameter_supported": True,
        }

    # -- registration -------------------------------------------------------------

    def register(self, body: Any) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise OAuthError("invalid_client_metadata", "body must be a JSON object")
        uris = body.get("redirect_uris")
        if (
            not isinstance(uris, list)
            or not 1 <= len(uris) <= 5
            or not all(isinstance(u, str) and _redirect_ok(u) for u in uris)
        ):
            raise OAuthError(
                "invalid_redirect_uri", "1-5 redirect URIs, https or a loopback http address"
            )
        name = body.get("client_name", "MCP client")
        if not isinstance(name, str) or not name.strip():
            name = "MCP client"
        name = "".join(ch for ch in name if unicodedata.category(ch) not in ("Cc", "Cf"))
        name = " ".join(name.split())[:80] or "MCP client"
        method = body.get("token_endpoint_auth_method", "none")
        if method not in AUTH_METHODS:
            raise OAuthError("invalid_client_metadata", "method none, client_secret_post or _basic")
        cid = "oc_" + secrets.token_urlsafe(16)
        secret = None if method == "none" else "ocs_" + secrets.token_urlsafe(32)
        now = _ts(self.hub.clock())
        stale = _ts(self.hub.clock() - timedelta(days=1))
        with self.hub._tx() as c:
            # Clients nobody approved within a day are dropped, so registering
            # many cannot block the list for good.
            c.execute(
                "DELETE FROM oauth_client WHERE created_at < ? AND id NOT IN"
                " (SELECT client FROM oauth_code)",
                (stale,),
            )
            pending = c.execute(
                "SELECT count(*) FROM oauth_client WHERE id NOT IN (SELECT client FROM oauth_code)"
            ).fetchone()[0]
            if pending >= MAX_CLIENTS:
                raise OAuthError("invalid_client_metadata", "too many new clients; try later", 429)
            c.execute(
                "INSERT INTO oauth_client (id, name, redirect_uris, created_at, secret_hash,"
                " auth_method) VALUES (?, ?, ?, ?, ?, ?)",
                (cid, name, json.dumps(uris), now, token_hash(secret) if secret else None, method),
            )
        out = {
            "client_id": cid,
            "client_id_issued_at": int(self.hub.clock().timestamp()),
            "client_name": name,
            "redirect_uris": uris,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": method,
        }
        if secret:
            out["client_secret"] = secret
            out["client_secret_expires_at"] = 0
        return out

    # -- authorization ------------------------------------------------------------

    def check_request(self, q: dict[str, str]) -> dict[str, Any]:
        """Validate an authorization request. Errors here are shown on the page,
        never sent to the redirect URI, because it is not trusted yet."""
        row = self.hub.conn.execute(
            "SELECT * FROM oauth_client WHERE id = ?", (q.get("client_id", ""),)
        ).fetchone()
        if row is None:
            raise OAuthError("invalid_client", "unknown client")
        uris = json.loads(row["redirect_uris"])
        redirect = q.get("redirect_uri") or (uris[0] if len(uris) == 1 else "")
        if redirect not in uris:
            raise OAuthError("invalid_request", "redirect_uri is not registered for this client")
        if q.get("response_type", "code") != "code":
            raise OAuthError("unsupported_response_type", "only response_type=code")
        if "code_challenge" in q and (
            q.get("code_challenge_method") != "S256" or not _VERIFIER.fullmatch(q["code_challenge"])
        ):
            raise OAuthError("invalid_request", "PKCE S256 required")
        return {
            "client_id": row["id"],
            "client_name": row["name"],
            "redirect_uri": redirect,
            "redirect_host": urlsplit(redirect).netloc,
        }

    def _redirect(self, q: dict[str, str], redirect: str, **params: str) -> str:
        if q.get("state"):
            params["state"] = q["state"]
        params["iss"] = self.base
        sep = "&" if urlsplit(redirect).query else "?"
        return redirect + sep + urlencode(params)

    def agents_for(self, actor: Participant) -> list[dict[str, str]]:
        """Agents the actor may approve a client for: only the trusted person, and
        only active agents with the role member (never an admin)."""
        if actor.delegated or actor.role is not Role.TRUSTED or actor.kind is not Kind.HUMAN:
            return []
        rows = self.hub.conn.execute(
            "SELECT id, name FROM participant WHERE kind = ? AND role = ? AND active = 1"
            " ORDER BY name",
            (Kind.AGENT.value, Role.MEMBER.value),
        ).fetchall()
        return [{"id": r["id"], "name": r["name"]} for r in rows]

    def decide(
        self,
        actor: Participant,
        parent_token: str,
        q: dict[str, str],
        approve: bool,
        as_agent: str | None = None,
    ) -> str:
        """Return the URL to send the browser to, with a code or an error."""
        info = self.check_request(q)
        redirect = info["redirect_uri"]
        if not approve:
            return self._redirect(q, redirect, error="access_denied")
        if q.get("response_type") != "code":
            return self._redirect(q, redirect, error="unsupported_response_type")
        challenge = q.get("code_challenge", "")
        if q.get("code_challenge_method") != "S256" or not _VERIFIER.fullmatch(challenge):
            return self._redirect(
                q, redirect, error="invalid_request", error_description="PKCE S256 required"
            )
        resource = q.get("resource")
        if resource and resource.rstrip("/") not in (self.resource, self.base):
            return self._redirect(q, redirect, error="invalid_target")
        holder = actor.id
        if as_agent and as_agent != actor.id:
            if as_agent not in {a["id"] for a in self.agents_for(actor)}:
                raise OAuthError("access_denied", "you may not approve for that participant", 403)
            holder = as_agent
        code = secrets.token_urlsafe(32)
        now = self.hub.clock()
        with self.hub._tx() as c:
            if holder != actor.id:
                # The grant hangs on a token of its own for the agent, so revoking
                # that token (or blocking the agent) ends it, and it carries the
                # agent's rights only.
                # That token hangs in turn on the approving person's token, so
                # revoking theirs, blocking them or its expiry ends the grant too.
                approver = parent_token
                ends = _ts(now + timedelta(days=AS_AGENT_DAYS))
                cap = c.execute("SELECT expires_at FROM token WHERE id = ?", (approver,)).fetchone()
                if cap is not None and cap["expires_at"] is not None:
                    ends = min(ends, cap["expires_at"])
                parent_token = "t_" + secrets.token_hex(8)
                c.execute(
                    "INSERT INTO token (id, participant, hash, label, created_at, expires_at,"
                    " parent) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        parent_token,
                        holder,
                        token_hash(new_token()),  # never shown: only a parent
                        f"oauth approval: {info['client_name']}"[:60],
                        _ts(now),
                        ends,
                        approver,
                    ),
                )
                self.hub._audit(actor, "oauth.approve_as", info["client_id"], holder)
            c.execute(
                "INSERT INTO oauth_code (hash, client, participant, parent, redirect_uri,"
                " challenge, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    token_hash(code),
                    info["client_id"],
                    holder,
                    parent_token,
                    redirect,
                    challenge,
                    _ts(now + timedelta(seconds=CODE_SECONDS)),
                ),
            )
            self.hub._audit(actor, "oauth.approve", info["client_id"])
        return self._redirect(q, redirect, code=code)

    # -- tokens -------------------------------------------------------------------

    def token(self, form: dict[str, str], basic: tuple[str, str] | None = None) -> dict[str, Any]:
        form = dict(form)
        used = "client_secret_post" if form.get("client_secret") else "none"
        if basic is not None:
            if form.get("client_secret"):
                raise OAuthError("invalid_request", "send the client secret one way only")
            if form.get("client_id") not in (None, "", basic[0]):
                raise OAuthError("invalid_client", "client_id does not match", 401)
            form["client_id"], form["client_secret"] = basic
            used = "client_secret_basic"
        self._client_auth(form, used)
        grant = form.get("grant_type")
        resource = form.get("resource")
        if resource and resource.rstrip("/") not in (self.resource, self.base):
            raise OAuthError("invalid_target", "this server only issues tokens for its own MCP")
        if grant == "authorization_code":
            return self._from_code(form)
        if grant == "refresh_token":
            return self._from_refresh(form)
        raise OAuthError("unsupported_grant_type", "authorization_code or refresh_token")

    def _client_auth(self, form: dict[str, str], used: str) -> None:
        """The client authenticates the way it registered: a public client sends no
        secret, a confidential one its secret in the body or with Basic."""
        row = self.hub.conn.execute(
            "SELECT secret_hash, auth_method FROM oauth_client WHERE id = ?",
            (form.get("client_id", ""),),
        ).fetchone()
        if row is None:
            raise OAuthError("invalid_client", "unknown client", 401)
        method = row["auth_method"] or "none"
        if used != method:
            raise OAuthError("invalid_client", f"this client authenticates with {method}", 401)
        if method == "none":
            return
        given = form.get("client_secret") or ""
        if not row["secret_hash"] or not secrets.compare_digest(
            token_hash(given), row["secret_hash"]
        ):
            raise OAuthError("invalid_client", "client authentication failed", 401)

    def _from_code(self, form: dict[str, str]) -> dict[str, Any]:
        code = form.get("code", "")
        verifier = form.get("code_verifier", "")
        now = _ts(self.hub.clock())
        with self.hub._tx() as c:
            row = c.execute(
                "SELECT * FROM oauth_code WHERE hash = ?", (token_hash(code),)
            ).fetchone()
            if row is None or row["used_at"] is not None or row["expires_at"] <= now:
                raise OAuthError("invalid_grant", "code unknown, used or expired")
            c.execute("UPDATE oauth_code SET used_at = ? WHERE hash = ?", (now, row["hash"]))
        if row["client"] != form.get("client_id") or row["redirect_uri"] != form.get(
            "redirect_uri", row["redirect_uri"]
        ):
            raise OAuthError("invalid_grant", "client or redirect_uri does not match")
        digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        if not _VERIFIER.fullmatch(verifier) or not secrets.compare_digest(
            digest.rstrip(b"=").decode(), row["challenge"]
        ):
            raise OAuthError("invalid_grant", "PKCE check failed")
        return self._issue(row["client"], row["participant"], row["parent"], family=None)

    def _from_refresh(self, form: dict[str, str]) -> dict[str, Any]:
        refresh = form.get("refresh_token", "")
        now = _ts(self.hub.clock())
        row = self.hub.conn.execute(
            "SELECT * FROM oauth_refresh WHERE hash = ?", (token_hash(refresh),)
        ).fetchone()
        if row is None or row["client"] != form.get("client_id"):
            raise OAuthError("invalid_grant", "unknown refresh token")
        if row["used_at"] is not None:
            # A refresh token came back after it was swapped: someone has a copy.
            # End the whole family.
            self._revoke_family(row["family"])
            raise OAuthError("invalid_grant", "refresh token was already used")
        if row["expires_at"] <= now:
            raise OAuthError("invalid_grant", "refresh token expired")
        prev = self.hub.conn.execute(
            "SELECT revoked_at FROM token WHERE id = ?", (row["access"],)
        ).fetchone()
        if prev is None or prev["revoked_at"] is not None:
            self._revoke_family(row["family"])
            raise OAuthError("invalid_grant", "this grant was revoked")
        with self.hub._tx() as c:
            done = c.execute(
                "UPDATE oauth_refresh SET used_at = ? WHERE hash = ? AND used_at IS NULL",
                (now, row["hash"]),
            ).rowcount
        if not done:
            self._revoke_family(row["family"])
            raise OAuthError("invalid_grant", "refresh token was already used")
        return self._issue(row["client"], row["participant"], row["parent"], row["family"])

    def _parent_expiry(self, parent: str) -> str | None:
        """The parent token's end, checking the approving person's token as well
        when the grant was approved for an agent (the parent has a parent)."""
        now = _ts(self.hub.clock())
        ends: str | None = None
        current: str | None = parent
        for _ in range(2):
            if current is None:
                break
            row = self.hub.conn.execute(
                "SELECT t.expires_at, t.revoked_at, t.parent, p.active FROM token t "
                "JOIN participant p ON p.id = t.participant WHERE t.id = ?",
                (current,),
            ).fetchone()
            if (
                row is None
                or row["revoked_at"] is not None
                or not row["active"]
                or (row["expires_at"] is not None and row["expires_at"] <= now)
            ):
                raise OAuthError("invalid_grant", "the approval behind this grant has ended")
            if row["expires_at"] is not None:
                ends = row["expires_at"] if ends is None else min(ends, row["expires_at"])
            current = row["parent"]
        return ends

    def _issue(
        self, client: str, participant: str, parent: str, family: str | None
    ) -> dict[str, Any]:
        cap = self._parent_expiry(parent)
        now = self.hub.clock()
        access_exp = _ts(now + timedelta(hours=ACCESS_HOURS))
        refresh_exp = _ts(now + timedelta(days=REFRESH_DAYS))
        if cap is not None:
            access_exp, refresh_exp = min(access_exp, cap), min(refresh_exp, cap)
        name = self.hub.conn.execute(
            "SELECT name FROM oauth_client WHERE id = ?", (client,)
        ).fetchone()["name"]
        access, refresh = new_token(), secrets.token_urlsafe(32)
        tid = "t_" + secrets.token_hex(8)
        family = family or "f_" + secrets.token_hex(8)
        with self.hub._tx() as c:
            c.execute(
                "INSERT INTO token (id, participant, hash, label, created_at, expires_at, parent)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    tid,
                    participant,
                    token_hash(access),
                    f"oauth: {name}"[:60],
                    _ts(now),
                    access_exp,
                    parent,
                ),
            )
            c.execute(
                "INSERT INTO oauth_refresh (hash, client, participant, parent, family, access,"
                " expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (token_hash(refresh), client, participant, parent, family, tid, refresh_exp),
            )
        expires_in = int(
            (
                datetime.strptime(access_exp, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC) - now
            ).total_seconds()
        )
        return {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": max(expires_in, 0),
            "refresh_token": refresh,
            "scope": SCOPE,
        }

    def _revoke_family(self, family: str) -> None:
        now = _ts(self.hub.clock())
        with self.hub._tx() as c:
            c.execute(
                "UPDATE token SET revoked_at = ? WHERE revoked_at IS NULL AND id IN"
                " (SELECT access FROM oauth_refresh WHERE family = ?)",
                (now, family),
            )
            c.execute(
                "UPDATE oauth_refresh SET used_at = coalesce(used_at, ?) WHERE family = ?",
                (now, family),
            )


def session_token(hub: Hub, sid: str) -> str | None:
    """The token id behind a live browser session."""
    row = hub.conn.execute(
        "SELECT token FROM web_session WHERE hash = ? AND ended_at IS NULL", (token_hash(sid),)
    ).fetchone()
    return None if row is None else str(row["token"])
