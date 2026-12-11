"""Passkeys: a small software authenticator (ES256, attestation "none")
drives the real py_webauthn checks, through the WSGI app."""

from __future__ import annotations

import hashlib
import json
import struct
from typing import Any

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url

from hub import passkeys
from hub.model import Kind, Role
from hub.service import Forbidden, Hub
from tests.conftest import World

URL = "https://hub.example.test"
RP = "hub.example.test"


def b64(b: bytes) -> str:
    return bytes_to_base64url(b)


class Device:
    """One passkey on one device."""

    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = b"cred-" + bytes(range(16))
        self.count = 0
        self.handle = b""

    def _cose(self) -> bytes:
        n = self.key.public_key().public_numbers()
        return cbor2.dumps(
            {1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")}
        )

    def _auth_data(self, attested: bool) -> bytes:
        self.count += 1
        flags = 0x01 | 0x04 | (0x40 if attested else 0)  # UP, UV, AT
        data = hashlib.sha256(RP.encode()).digest() + bytes([flags]) + struct.pack(">I", self.count)
        if attested:
            data += bytes(16) + struct.pack(">H", len(self.cred_id)) + self.cred_id + self._cose()
        return data

    def _client(self, kind: str, challenge: str, origin: str = URL) -> bytes:
        return json.dumps({"type": kind, "challenge": challenge, "origin": origin}).encode()

    def create(self, options: dict[str, Any]) -> dict[str, Any]:
        self.handle = base64url_to_bytes(options["user"]["id"])
        client = self._client("webauthn.create", options["challenge"])
        att = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": self._auth_data(True)})
        return {
            "id": b64(self.cred_id),
            "rawId": b64(self.cred_id),
            "type": "public-key",
            "response": {"clientDataJSON": b64(client), "attestationObject": b64(att)},
        }

    def get(self, options: dict[str, Any], origin: str = URL) -> dict[str, Any]:
        client = self._client("webauthn.get", options["challenge"], origin)
        auth = self._auth_data(False)
        sig = self.key.sign(auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {
            "id": b64(self.cred_id),
            "rawId": b64(self.cred_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": b64(client),
                "authenticatorData": b64(auth),
                "signature": b64(sig),
                "userHandle": b64(self.handle),
            },
        }


def test_add_passkey_then_sign_in_with_it(world: World) -> None:
    h: Hub = world.hub
    dev = Device()
    opts = passkeys.register_options(h, world.trusted, URL)
    assert opts["rp"]["id"] == RP
    added = passkeys.register(h, world.trusted, URL, dev.create(opts), "Phone")
    assert [p["name"] for p in passkeys.list_own(h, world.trusted)] == ["Phone"]

    lopts, binding = passkeys.login_options(h, URL)
    sid, actor = passkeys.login(h, URL, dev.get(lopts), binding)
    assert actor.id == world.trusted.id
    assert h.session_actor(sid) is not None

    # A challenge is single use, and bound to the browser that asked for it.
    with pytest.raises(Forbidden):
        passkeys.login(h, URL, dev.get(lopts), binding)
    lopts, binding = passkeys.login_options(h, URL)
    with pytest.raises(Forbidden):
        passkeys.login(h, URL, dev.get(lopts), "another-browser")
    # Another origin is refused.
    lopts, binding = passkeys.login_options(h, URL)
    with pytest.raises(Forbidden):
        passkeys.login(h, URL, dev.get(lopts, origin="https://evil.test"), binding)

    # Removing the passkey ends its sessions and stops sign-in.
    passkeys.remove(h, world.trusted, added["id"])
    assert h.session_actor(sid) is None
    lopts, binding = passkeys.login_options(h, URL)
    with pytest.raises(Forbidden):
        passkeys.login(h, URL, dev.get(lopts), binding)


def test_passkeys_are_for_people_and_need_the_public_address(world: World) -> None:
    h = world.hub
    with pytest.raises(Forbidden):
        passkeys.register_options(h, world.ops, URL)  # an agent
    assert world.trusted.kind is Kind.HUMAN and world.trusted.role is Role.TRUSTED
    with pytest.raises(Exception, match="public https"):
        passkeys.register_options(h, world.trusted, None)


def test_register_answer_must_match_its_person(world: World) -> None:
    h = world.hub
    other = h.create_participant(world.trusted, "Kim", Kind.HUMAN)
    dev = Device()
    opts = passkeys.register_options(h, world.trusted, URL)
    with pytest.raises(Forbidden):
        passkeys.register(h, other, URL, dev.create(opts), "Stolen")


def _call(world: World, method: str, path: str, headers: dict[str, str], body: Any = None):  # type: ignore[no-untyped-def]
    import io

    from hub.api import make_app
    from hub.store import connect

    app = make_app(lambda: Hub(connect(world.db), clock=world.clock), public_url=URL)
    raw = b"" if body is None else json.dumps(body).encode()
    environ: dict[str, Any] = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": "",
        "CONTENT_LENGTH": str(len(raw)),
        "wsgi.input": io.BytesIO(raw),
    }
    for k, v in headers.items():
        environ["HTTP_" + k.upper().replace("-", "_")] = v
    seen: list[Any] = []
    out = b"".join(app(environ, lambda s, h: seen.append((s, h))))
    status, hdrs = seen[0]
    cookies = [v.split(";")[0] for k, v in hdrs if k == "Set-Cookie"]
    return int(status.split()[0]), cookies, json.loads(out or b"null")


def test_passkey_sign_in_over_http(world: World) -> None:
    _, token = world.hub.issue_token(world.trusted, world.trusted.id, "web")
    auth = {"Authorization": f"Bearer {token}", "X-Hub": "1"}
    dev = Device()
    status, _, opts = _call(world, "POST", "/v0/passkeys/options", auth, {})
    assert status == 200
    status, _, added = _call(
        world, "POST", "/v0/passkeys", auth, {"credential": dev.create(opts), "name": "Laptop"}
    )
    assert status == 200 and added["name"] == "Laptop"

    status, cookies, lopts = _call(world, "POST", "/v0/session/passkey/options", {"X-Hub": "1"}, {})
    assert status == 200 and cookies[0].startswith("hub_pk=")
    status, cookies, me = _call(
        world, "POST", "/v0/session/passkey", {"X-Hub": "1", "Cookie": cookies[0]},
        {"credential": dev.get(lopts)},
    )  # fmt: skip
    assert status == 200 and me["id"] == world.trusted.id
    session = next(c for c in cookies if c.startswith("hub_session="))
    status, _, mine = _call(world, "GET", "/v0/passkeys", {"Cookie": session})
    assert status == 200 and [k["name"] for k in mine["passkeys"]] == ["Laptop"]

    # Without the browser's binding cookie the answer is refused.
    status, _, lopts = _call(world, "POST", "/v0/session/passkey/options", {"X-Hub": "1"}, {})
    status, _, _ = _call(
        world, "POST", "/v0/session/passkey", {"X-Hub": "1"}, {"credential": dev.get(lopts)}
    )
    assert status == 403
