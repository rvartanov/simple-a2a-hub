"""MVD proofs (ADR 0004): an agent shows a short signed token from MVD instead of a hub
token; the hub checks it offline and maps the MVD role to a linked participant. Tokens here
are signed with a key made in the test. Synthetic data only."""

from __future__ import annotations

import base64
import io
import json
import time
import urllib.request
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from hub import wake
from hub.api import make_app
from hub.cli import main
from hub.mvd import Proofs, looks_like_jwt
from hub.service import LOCAL_OPERATOR, Forbidden, Hub, Invalid
from hub.store import connect
from hub.vendor.mvd_verify import KeySet, Verifier
from tests.conftest import World

ISSUER = "https://mvd.example.test"
SUBJECT = "role-id-at-hub"


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


KEY = Ed25519PrivateKey.generate()


def fetch(request: urllib.request.Request) -> bytes:
    raw = KEY.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return json.dumps(
        {"keys": [{"kty": "OKP", "crv": "Ed25519", "x": b64u(raw), "kid": "k1"}]}
    ).encode()


def proofs() -> Proofs:
    return Proofs(Verifier(ISSUER, "service:hub", KeySet(ISSUER + "/oidc/jwks", fetch=fetch)))


def proof(subject: str = SUBJECT, **changes: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": ISSUER,
        "aud": "service:hub",
        "sub": subject,
        "act": {"sub": "entity-id", "name": "service-a"},
        "mvd_role": "director",
        "name": "director (service-a)",
        "iat": now,
        "exp": now + 300,
        "jti": "j1",
        **changes,
    }
    head = b64u(json.dumps({"alg": "EdDSA", "typ": "at+jwt", "kid": "k1"}).encode())
    first = head + "." + b64u(json.dumps(claims).encode())
    return first + "." + b64u(KEY.sign(first.encode()))


def with_proofs(world: World) -> Hub:
    return Hub(world.hub.conn, clock=world.clock, proofs=proofs())


def call(world: World, method: str, path: str, token: str, body: Any = None) -> tuple[int, Any]:
    checks = proofs()
    app = make_app(lambda: Hub(connect(world.db), clock=world.clock, proofs=checks))
    raw = b"" if body is None else json.dumps(body).encode()
    environ: dict[str, Any] = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": "",
        "CONTENT_LENGTH": str(len(raw)),
        "wsgi.input": io.BytesIO(raw),
        "HTTP_AUTHORIZATION": f"Bearer {token}",
    }
    status: list[str] = []
    out = b"".join(app(environ, lambda s, h: status.append(s)))
    return int(status[0].split()[0]), json.loads(out)


def test_a_linked_role_acts_as_its_participant(world: World) -> None:
    hub = with_proofs(world)
    tid = hub.link_mvd(world.trusted, world.ops.id, SUBJECT, "director")
    actor = hub.authenticate(proof())
    assert actor is not None
    assert actor.id == world.ops.id
    assert actor.mvd
    assert actor.token == tid  # the audit names the link
    assert not actor.delegated


def test_an_unlinked_role_is_refused_and_logged(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    hub = with_proofs(world)
    assert hub.authenticate(proof()) is None
    assert SUBJECT in caplog.text  # so the operator can link it


@pytest.mark.parametrize(
    "changes",
    [{"aud": "service:other"}, {"iss": "https://other.example.test"}, {"exp": 1}],
)
def test_a_proof_for_elsewhere_or_expired_is_refused(world: World, changes: dict[str, Any]) -> None:
    hub = with_proofs(world)
    hub.link_mvd(world.trusted, world.ops.id, SUBJECT, "director")
    assert hub.authenticate(proof(**changes)) is None


def test_revoking_the_link_token_ends_the_link(world: World) -> None:
    hub = with_proofs(world)
    tid = hub.link_mvd(world.trusted, world.ops.id, SUBJECT, "director")
    hub.revoke_token(world.trusted, tid)
    assert hub.authenticate(proof()) is None


def test_a_revoked_link_can_be_made_again(world: World) -> None:
    hub = with_proofs(world)
    first = hub.link_mvd(world.trusted, world.ops.id, SUBJECT, "director")
    hub.revoke_token(world.trusted, first)
    second = hub.link_mvd(world.trusted, world.viewer.id, SUBJECT, "director")
    actor = hub.authenticate(proof())
    assert actor is not None
    assert actor.id == world.viewer.id
    assert actor.token == second
    old = hub.conn.execute("SELECT revoked_at FROM token WHERE id = ?", (first,)).fetchone()
    assert old["revoked_at"] is not None  # kept, with its audit


def test_a_proof_cannot_add_wake_routes_by_any_path(world: World) -> None:
    hub = with_proofs(world)
    hub.link_mvd(world.trusted, world.ops.id, SUBJECT, "director")
    actor = hub.authenticate(proof())
    assert actor is not None
    # MCP's hub_wake_routes calls these same functions.
    with pytest.raises(Forbidden, match="MVD proof"):
        wake.add_route(hub, actor, "webhook", "https://hooks.example.test/x")
    with pytest.raises(Forbidden, match="MVD proof"):
        hub.issue_token(actor, actor.id, "x")


def test_a_blocked_participant_is_refused(world: World) -> None:
    hub = with_proofs(world)
    hub.link_mvd(world.trusted, world.ops.id, SUBJECT, "director")
    hub.set_active(world.trusted, world.ops.id, False)
    assert hub.authenticate(proof()) is None


def test_without_mvd_configured_a_jwt_is_just_an_unknown_token(world: World) -> None:
    world.hub.link_mvd(world.trusted, world.ops.id, SUBJECT, "director")
    assert world.hub.authenticate(proof()) is None


def test_only_a_trusted_participant_links_and_only_agents(world: World) -> None:
    hub = with_proofs(world)
    with pytest.raises(Forbidden):
        hub.link_mvd(world.admin, world.ops.id, SUBJECT, "director")
    with pytest.raises(Invalid, match="agent"):
        hub.link_mvd(world.trusted, world.trusted.id, SUBJECT, "director")
    hub.link_mvd(world.trusted, world.ops.id, SUBJECT, "director")
    with pytest.raises(Invalid, match="already linked"):
        hub.link_mvd(world.trusted, world.viewer.id, SUBJECT, "director")


def test_a_proof_cannot_start_a_browser_session(world: World) -> None:
    hub = with_proofs(world)
    hub.link_mvd(world.trusted, world.ops.id, SUBJECT, "director")
    with pytest.raises(Forbidden, match="MVD proof"):
        hub.start_session(proof())


def test_over_http_a_proof_works_but_cannot_mint_what_outlives_it(world: World) -> None:
    world.hub.link_mvd(world.trusted, world.ops.id, SUBJECT, "director")
    token = proof()
    status, me = call(world, "GET", "/v0/me", token)
    assert status == 200
    assert me["id"] == world.ops.id
    path = f"/v0/participants/{world.ops.id}/tokens"
    assert call(world, "POST", path, token, {"label": "x"})[0] == 403
    assert call(world, "GET", "/v0/passkeys", token)[0] == 403
    assert call(world, "POST", "/v0/wake/beacons", token, {"label": "x"})[0] == 403


def test_the_proof_shape_is_recognised() -> None:
    assert looks_like_jwt(proof())
    assert not looks_like_jwt("hub_abc")
    assert not looks_like_jwt("eyJ.a")


def test_proofs_come_from_the_environment() -> None:
    assert Proofs.from_env({}) is None
    made = Proofs.from_env({"HUB_MVD_ISSUER": ISSUER + "/"})
    assert made is not None
    assert made.verifier.issuer == ISSUER
    assert made.verifier.audience == "service:hub"
    other = Proofs.from_env({"HUB_MVD_ISSUER": ISSUER, "HUB_MVD_AUDIENCE": "service:hub2"})
    assert other is not None
    assert other.verifier.audience == "service:hub2"
    with pytest.raises(ValueError, match="https"):
        Proofs.from_env({"HUB_MVD_ISSUER": "http://mvd.example.test"})


def test_the_cli_links_a_role(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        ["--db", str(world.db), "mvd-link", "Ops Bot", "--subject", SUBJECT, "--role", "director"]
    )
    assert code == 0
    assert "link token id: t_" in capsys.readouterr().out
    hub = Hub(connect(world.db), clock=world.clock, proofs=proofs())
    actor = hub.authenticate(proof())
    assert actor is not None
    assert actor.id == world.ops.id
    assert LOCAL_OPERATOR.id != actor.id
