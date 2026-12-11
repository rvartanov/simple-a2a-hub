from __future__ import annotations

import dataclasses
import sqlite3
from typing import Any

import pytest

from hub import handbook as hb
from hub.privacy import findings
from hub.service import Conflict, Forbidden, Invalid, NotFound
from tests.conftest import World

PAGE = "# Hub\n\nThe hub runs on {{host}}.\n"


def test_versions_diff_and_restore(world: World) -> None:
    hub, admin = world.hub, world.admin
    assert hb.write(hub, admin, "services/hub", PAGE, 0, "first")["version"] == 1
    hb.write(hub, admin, "services/hub", PAGE + "\nBackups at 02:12.\n", 1, "backups")
    page = hb.read(hub, world.viewer, "services/hub")
    assert page["version"] == 2 and page["title"] == "Hub" and "02:12" in page["body"]
    assert "+Backups at 02:12." in hb.diff(hub, admin, "services/hub", 1, 2)["diff"]
    hb.restore(hub, admin, "services/hub", 1, 2)
    now = hb.read(hub, admin, "services/hub")
    assert now["version"] == 3 and now["restored_from"] == 1 and now["body"] == PAGE
    assert [v["version"] for v in hb.history(hub, admin, "services/hub")] == [3, 2, 1]
    assert hb.read(hub, admin, "services/hub", 2)["body"].endswith("02:12.\n")


def test_stale_base_is_a_conflict(world: World) -> None:
    hub, admin = world.hub, world.admin
    hb.write(hub, admin, "house", PAGE, 0)
    with pytest.raises(Conflict):
        hb.write(hub, admin, "house", PAGE + "x", 0)
    with pytest.raises(Conflict):  # a new page that already exists
        hb.write(hub, admin, "house", PAGE + "y", None)
    with pytest.raises(Invalid):
        hb.write(hub, admin, "house", PAGE, 1)  # nothing changed


def test_who_may_write(world: World) -> None:
    hub = world.hub
    with pytest.raises(Forbidden):
        hb.write(hub, world.ops, "momo", PAGE, 0)
    hb.write(hub, world.trusted, "momo", PAGE, 0)
    app = dataclasses.replace(world.admin, delegated=True)
    with pytest.raises(Forbidden):
        hb.write(hub, app, "other", PAGE, 0)
    assert hb.read(hub, app, "momo")["version"] == 1  # an app may read


def test_versions_are_kept_forever(world: World) -> None:
    hb.write(world.hub, world.admin, "house", PAGE, 0)
    with pytest.raises(sqlite3.DatabaseError):
        world.hub.conn.execute("UPDATE hb_version SET body = 'x'")
    with pytest.raises(sqlite3.DatabaseError):
        world.hub.conn.execute("DELETE FROM hb_version")
    with pytest.raises(sqlite3.DatabaseError):
        world.hub.conn.execute("DELETE FROM hb_page")


def test_search(world: World) -> None:
    hub, admin = world.hub, world.admin
    hb.write(hub, admin, "services/backups", "# Backups\n\nRestic copies the home folder.\n", 0)
    hb.write(hub, admin, "services/hub", PAGE, 0)
    hits = hb.search(hub, world.viewer, "resti")
    assert [h["path"] for h in hits] == ["services/backups"]
    assert "[Restic]" in hits[0]["snippet"]
    hb.write(hub, admin, "services/backups", "# Backups\n\nBorg now.\n", 1)
    assert hb.search(hub, admin, "restic") == []
    assert [p["path"] for p in hb.list_pages(hub, admin, "services/")] == [
        "services/backups",
        "services/hub",
    ]


@pytest.mark.parametrize("path", ["", "/a", "a/", "A", "a b", "a/../b", "a//b", "x" * 201])
def test_bad_paths(world: World, path: str) -> None:
    with pytest.raises(Invalid):
        hb.write(world.hub, world.admin, path, PAGE, 0)


def test_privacy_guard(world: World) -> None:
    for text in (
        # Built from parts so the repository holds no real-looking identifier.
        "server at " + ".".join(["203", "0", "113", "7"]),
        "mail someone" + "@" + "private-mail.test",
        "node box.tail0000" + ".ts" + ".net",
        "token hub_" + "a" * 30,
        "-----BEGIN OPENSSH PRIVATE KEY-----",
    ):
        assert findings(text), text
        with pytest.raises(Invalid):
            hb.write(world.hub, world.admin, "p", "# P\n" + text, 0)
    assert findings("listen on 127.0.0.1 and mail ops@example.com, version 1.10.7.1") == []


def test_unknown_page(world: World) -> None:
    with pytest.raises(NotFound):
        hb.read(world.hub, world.admin, "nope")


def test_write_is_audited_with_token(world: World) -> None:
    _, raw = world.hub.issue_token(world.trusted, world.admin.id, "t")
    actor = world.hub.authenticate(raw)
    assert actor is not None
    hb.write(world.hub, actor, "house", PAGE, 0)
    row = world.hub.conn.execute(
        "SELECT token, detail FROM audit WHERE action = 'handbook.write'"
    ).fetchone()
    assert row["token"] == actor.token and row["detail"] == "v1"


def test_http_routes(world: World) -> None:
    import io
    import json

    from hub.api import make_app
    from hub.service import Hub
    from hub.store import connect

    app = make_app(lambda: Hub(connect(world.db), clock=world.clock), poll=0.01)
    _, admin = world.hub.issue_token(world.trusted, world.admin.id, "t")
    _, reader = world.hub.issue_token(world.trusted, world.viewer.id, "t")

    def call(
        method: str, path: str, token: str, body: object = None, qs: str = ""
    ) -> tuple[int, Any]:
        raw = b"" if body is None else json.dumps(body).encode()
        env = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": qs,
            "CONTENT_LENGTH": str(len(raw)),
            "wsgi.input": io.BytesIO(raw),
            "REMOTE_ADDR": "127.0.0.1",
            "HTTP_AUTHORIZATION": f"Bearer {token}",
        }
        got: dict[str, Any] = {}
        out = b"".join(app(env, lambda s, h, *r: got.update(status=s)))
        return int(got["status"][:3]), json.loads(out or b"{}")

    body = {"path": "services/hub", "body": PAGE, "base_version": 0}
    assert call("PUT", "/v0/handbook/page", reader, body)[0] == 403
    assert call("PUT", "/v0/handbook/page", admin, body) == (
        200,
        {"path": "services/hub", "version": 1, "title": "Hub"},
    )
    status, page = call("GET", "/v0/handbook/page", reader, qs="path=services/hub")
    assert status == 200 and page["body"] == PAGE
    assert call("GET", "/v0/handbook/search", reader, qs="q=runs")[1][0]["path"] == "services/hub"
    assert call("GET", "/v0/handbook/page", reader, qs="path=x&version=abc")[0] == 400


def test_log(world: World) -> None:
    hub = world.hub
    hb.log(hub, world.ops, "change", "Restarted the hub after an upgrade.", "services/hub")
    hb.log(hub, world.admin, "decision", "Robert, 11-12-2026: the handbook lives in the hub.")
    with pytest.raises(Forbidden):
        hb.log(hub, world.ops, "decision", "I decide.")
    with pytest.raises(Invalid):
        hb.log(hub, world.ops, "gossip", "x")
    with pytest.raises(Invalid):
        hb.log(hub, world.ops, "note", "box at " + ".".join(["203", "0", "113", "7"]))
    lines = hb.read_log(hub, world.viewer)
    assert [x["kind"] for x in lines] == ["decision", "change"]
    assert hb.read_log(hub, world.viewer, author=world.ops.id)[0]["page"] == "services/hub"
    assert hb.read_log(hub, world.viewer, kind="decision")[0]["author"] == world.admin.id
    assert len(hb.read_log(hub, world.viewer, before=lines[0]["seq"])) == 1
    with pytest.raises(sqlite3.DatabaseError):
        hub.conn.execute("DELETE FROM hb_log")
    app = dataclasses.replace(world.ops, delegated=True)
    with pytest.raises(Forbidden):
        hb.log(hub, app, "note", "from an app")


def test_rules_change_only_through_proposal_approved_by_a_human(world: World) -> None:
    hub = world.hub
    with pytest.raises(Forbidden):
        hb.write(hub, world.trusted, "rules/house", PAGE, 0)
    with pytest.raises(Forbidden):
        hb.propose(hub, world.ops, "rules/house", PAGE, 0)  # members do not propose rules
    p = hb.propose(hub, world.admin, "rules/house", PAGE, 0, "first rules")
    assert hb.proposal(hub, world.admin, p["id"])["may_decide"] is False
    with pytest.raises(Forbidden):
        hb.review(hub, world.admin, p["id"], "accept")  # an agent never approves rules
    got = hb.review(hub, world.trusted, p["id"], "accept", "ok")
    assert got == {"id": p["id"], "status": "accepted", "version": 1}
    page = hb.read(hub, world.viewer, "rules/house")
    assert page["class"] == "rules" and page["author"] == world.admin.id
    assert "approved by Alex" in page["reason"]
    with pytest.raises(Conflict):
        hb.review(hub, world.trusted, p["id"], "reject")


def test_proposal_on_a_moved_page_conflicts(world: World) -> None:
    hub = world.hub
    hb.write(hub, world.admin, "services/hub", PAGE, 0)
    p = hb.propose(hub, world.ops, "services/hub", PAGE + "more\n", 1)
    assert "+more" in hb.proposal(hub, world.admin, p["id"])["diff"]
    hb.write(hub, world.admin, "services/hub", PAGE + "other\n", 1)
    with pytest.raises(Conflict):
        hb.review(hub, world.admin, p["id"], "accept")
    with pytest.raises(Forbidden):
        hb.review(hub, world.admin, p["id"], "withdraw")
    assert hb.review(hub, world.ops, p["id"], "withdraw")["status"] == "withdrawn"
    assert hb.proposals(hub, world.viewer) == []


def test_own_and_domain_pages(world: World) -> None:
    hub = world.hub
    hb.write(hub, world.admin, "agents/ops", PAGE, 0)
    hb.write(hub, world.admin, "services/tech", PAGE, 0)
    with pytest.raises(Forbidden):
        hb.set_meta(hub, world.admin, "agents/ops", "own", world.ops.id)
    hb.set_meta(hub, world.trusted, "agents/ops", "own", "Ops Bot")
    hb.set_meta(hub, world.trusted, "services/tech", "domain", domain="tech")
    hb.write(hub, world.ops, "agents/ops", PAGE + "mine\n", 1)
    hb.write(hub, world.ops, "services/tech", PAGE + "managed\n", 1)  # manage layer
    with pytest.raises(Forbidden):
        hb.write(hub, world.advisor, "services/tech", PAGE + "x\n", 2)
    hb.propose(hub, world.advisor, "services/tech", PAGE + "x\n", 2)  # advise layer
    with pytest.raises(Forbidden):
        hb.propose(hub, world.viewer, "services/tech", PAGE + "y\n", 2)  # view only
    with pytest.raises(Invalid):
        hb.set_meta(hub, world.trusted, "services/tech", "domain", domain="nope")
