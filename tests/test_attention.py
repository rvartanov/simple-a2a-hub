"""The overview: what waits for a participant. Made-up participants only."""

from __future__ import annotations

from pathlib import Path

import pytest

from hub import attention, handbook, registers, wake
from hub.model import MessageKind, Visibility
from hub.service import Conflict, Forbidden, Invalid
from tests.conftest import World
from tests.test_step3 import http


@pytest.fixture(autouse=True)
def _utc(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HUB_TZ", "UTC")


def _ids(world: World, who: object) -> list[str]:
    return [i["id"] for i in attention.overview(world.hub, who)["items"]]  # type: ignore[arg-type]


def test_direct_messages_become_items_and_read_clears_them(world: World) -> None:
    h = world.hub
    dm = h.start_conversation(world.ops, "tech", Visibility.PRIVATE, "dm", [world.advisor.id])
    pub = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "general")
    h.post(world.ops, dm.id, "can you look?")
    h.post(world.ops, pub.id, "just news")
    out = attention.overview(h, world.advisor)
    assert [i["id"] for i in out["items"]] == [f"conv:{dm.id}"]
    assert out["items"][0]["detail"] == "can you look?" and out["items"][0]["count"] == 1
    assert out["unread"] == [{"conversation": pub.id, "title": "general", "count": 1, "up_to": 2}]
    attention.act(h, world.advisor, f"conv:{dm.id}", "read")
    assert _ids(world, world.advisor) == []
    assert attention.overview(h, world.ops)["items"] == []  # own messages never wait


def test_tasks_with_their_next_actions(world: World) -> None:
    h = world.hub
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "work")
    task = h.post(world.ops, conv.id, "fix it", kind=MessageKind.TASK, assignee=world.advisor.id)
    item = next(i for i in attention.overview(h, world.advisor)["items"] if i["kind"] == "task")
    assert item["actions"] == ["accept", "refuse"]
    # Accepting is the decision: the task leaves the list at once and is
    # finished later from its conversation.
    attention.act(h, world.advisor, f"task:{task.id}", "accept")
    assert not [i for i in attention.overview(h, world.advisor)["items"] if i["kind"] == "task"]
    attention.act(h, world.advisor, f"task:{task.id}", "done")
    assert not [i for i in attention.overview(h, world.advisor)["items"] if i["kind"] == "task"]


def test_the_decider_sees_proposals_routes_and_waiting(world: World) -> None:
    h = world.hub
    handbook.propose(h, world.admin, "rules/house", "# House\n\nOne.\n", 0, "new rule")
    route, _ = wake.add_route(h, world.advisor, "push", "https://push.example.invalid/x")
    registers.put_entry(
        h,
        world.admin,
        "waiting",
        "thing",
        {"what": "Decide a thing", "since": "2030-01-01", "status": "open"},
        0,
    )
    out = attention.overview(h, world.trusted)
    kinds = [(i["type"], i["kind"]) for i in out["items"]]
    assert kinds[:2] == [("route", "decide"), ("proposal", "decide")] or kinds[:2] == [
        ("proposal", "decide"),
        ("route", "decide"),
    ]
    assert ("waiting", "waiting") in kinds and out["counts"]["decide"] == 2
    # Others do not see the decider's list.
    assert not [i for i in attention.overview(h, world.admin)["items"] if i["kind"] == "decide"]
    item = next(i for i in out["items"] if i["type"] == "route")
    wake.change_route(h, world.advisor, route["id"], {"url": "https://push.example.invalid/y"})
    with pytest.raises(Conflict):  # the address the decider saw has moved
        attention.act(h, world.trusted, item["id"], "approve", item["url"])
    attention.act(h, world.trusted, "waiting:thing", "close")
    assert "waiting:thing" not in _ids(world, world.trusted)


def test_rules_proposal_is_decided_from_the_overview(world: World) -> None:
    h = world.hub
    p = handbook.propose(h, world.admin, "rules/house", "# House\n\nOne.\n", 0, "new rule")
    with pytest.raises(Forbidden):
        attention.act(h, world.ops, f"proposal:{p['id']}", "accept")
    attention.act(h, world.trusted, f"proposal:{p['id']}", "accept")
    assert handbook.read(h, world.trusted, "rules/house")["body"].endswith("One.\n")


def test_later_hides_until_the_morning(world: World) -> None:
    h = world.hub
    dm = h.start_conversation(world.ops, "tech", Visibility.PRIVATE, "dm", [world.advisor.id])
    h.post(world.ops, dm.id, "ping")
    out = attention.act(h, world.advisor, f"conv:{dm.id}", "later")
    assert out["until"].startswith("2030-01-02T08:00")
    view = attention.overview(h, world.advisor)
    assert view["items"] == [] and [i["id"] for i in view["later"]] == [f"conv:{dm.id}"]
    assert view["later"][0]["until"].startswith("2030-01-02T08:00")  # never hidden, only set aside
    world.clock.advance(hours=21)
    assert _ids(world, world.advisor) == [f"conv:{dm.id}"]


def test_later_for_a_week_then_back_and_never_longer_than_a_week(world: World) -> None:
    h = world.hub
    dm = h.start_conversation(world.ops, "tech", Visibility.PRIVATE, "dm", [world.advisor.id])
    h.post(world.ops, dm.id, "ping")
    item = f"conv:{dm.id}"
    out = attention.act(h, world.advisor, item, "later", when="week")
    assert out["until"].startswith("2030-01-08T08:00")
    attention.act(h, world.advisor, item, "back")
    assert _ids(world, world.advisor) == [item]
    attention.act(h, world.advisor, item, "later")
    world.clock.advance(days=8)
    view = attention.overview(h, world.advisor)
    assert view["items"][0]["id"] == item and "later_since" in view["items"][0]
    with pytest.raises(Invalid, match="week"):
        attention.act(h, world.advisor, item, "later")
    with pytest.raises(Invalid):
        attention.act(h, world.advisor, item, "later", when="never")


def test_bad_items_and_actions(world: World) -> None:
    with pytest.raises(Invalid):
        attention.act(world.hub, world.advisor, "nothing", "read")
    with pytest.raises(Invalid):
        attention.act(world.hub, world.advisor, "task:m_1", "explode")


def test_existing_history_counts_as_read_after_upgrade(world: World) -> None:
    # A participant without read marks sees only what is new; RECENT_DAYS caps old backlog.
    h = world.hub
    pub = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "general")
    h.post(world.ops, pub.id, "old news")
    world.clock.advance(days=attention.RECENT_DAYS + 1)
    assert attention.overview(h, world.advisor)["unread"] == []


def test_api(world: World) -> None:
    h = world.hub
    _, token = h.issue_token(world.trusted, world.advisor.id, "t")
    dm = h.start_conversation(world.ops, "tech", Visibility.PRIVATE, "dm", [world.advisor.id])
    h.post(world.ops, dm.id, "hello")
    status, out = http(world, "GET", "/v0/attention", token)
    assert status == 200 and out["total"] == 1
    status, _ = http(world, "POST", f"/v0/conversations/{dm.id}/read", token, {}, {"X-Hub": "1"})
    assert status == 200
    status, out = http(world, "GET", "/v0/attention", token)
    assert out["total"] == 0
    status, out = http(
        world, "POST", "/v0/attention/act", token, {"item": "x:y", "action": "read"}, {"X-Hub": "1"}
    )
    assert status == 400


def test_proposal_card_shows_what_changes_and_the_source(world: World) -> None:
    h = world.hub
    handbook.propose(h, world.admin, "rules/house", "# House\n\nOne.\n", 0, "start")
    first = attention.overview(h, world.trusted)["items"][0]
    attention.act(h, world.trusted, first["id"], "accept")
    handbook.propose(
        h,
        world.admin,
        "rules/house",
        "# House\n\nOne.\nTwo, see https://example.invalid/pr/28.\n",
        1,
        "add two (https://example.invalid/design)",
    )
    item = next(i for i in attention.overview(h, world.trusted)["items"] if i["type"] == "proposal")
    assert item["page_title"] == "House" and item["page_class"] == "rules" and not item["new_page"]
    assert item["added"] == ["Two, see https://example.invalid/pr/28."] and item["removed"] == []
    assert item["links"] == ["https://example.invalid/design", "https://example.invalid/pr/28"]


def test_route_card_names_the_host(world: World) -> None:
    wake.add_route(world.hub, world.advisor, "push", "https://push.example.invalid/x")
    item = next(
        i for i in attention.overview(world.hub, world.trusted)["items"] if i["type"] == "route"
    )
    assert item["host"] == "push.example.invalid" and item["route_kind"] == "push"


def test_admin_records_a_requested_house_rule_with_its_source(world: World) -> None:
    h = world.hub
    with pytest.raises(Forbidden, match="source"):
        handbook.write(h, world.admin, "rules/house", "# House\n\nOne.\n", 0, "new")
    with pytest.raises(Forbidden):  # too short to name a request
        handbook.write(h, world.admin, "rules/house", "# House\n\nOne.\n", 0, "new", source="ok")
    with pytest.raises(Forbidden):  # only the platform admin, never a member
        handbook.write(
            h, world.ops, "rules/house", "# House\n\nOne.\n", 0, "new", source="chat 11-12"
        )
    out = handbook.write(
        h,
        world.admin,
        "rules/house",
        "# House\n\nOne.\n",
        0,
        "new",
        source="chat 11-12, 'write it down'",
    )
    page = handbook.read(h, world.trusted, "rules/house")
    assert out["version"] == 1 and "at the maintainer's request: chat 11-12" in page["reason"]
    line = handbook.read_log(h, world.trusted)[0]
    assert line["kind"] == "decision" and "at the maintainer's request" in line["text"]


def test_admin_decides_a_rules_proposal_only_with_a_source(world: World) -> None:
    h = world.hub
    p = handbook.propose(h, world.admin, "rules/house", "# House\n\nOne.\n", 0, "new rule")
    with pytest.raises(Forbidden):
        handbook.review(h, world.admin, p["id"], "accept")
    out = handbook.review(
        h, world.admin, p["id"], "accept", "hub, 11-12 14:15, maintainer: '1 yes'"
    )
    assert out["status"] == "accepted"
    assert "at the maintainer's request" in handbook.read(h, world.trusted, "rules/house")["reason"]


def test_cli_gives_a_person_a_push_route(tmp_path: Path) -> None:
    from hub import cli

    db = str(tmp_path / "hub.db")
    cli.main(["--db", db, "init"])
    cli.main(["--db", db, "participant", "Sam", "--kind", "human", "--role", "trusted"])
    sf = tmp_path / "s"
    sf.write_text("tk_example\n")
    cli.main(
        ["--db", db, "wake-routes", "--add-push", "Sam", "http://127.0.0.1:9/topic",
         "--secret-file", str(sf)]
    )  # fmt: skip
    import sqlite3

    row = sqlite3.connect(db).execute("SELECT kind, status, secret FROM wake_route").fetchone()
    assert row == ("push", "active", "tk_example")
