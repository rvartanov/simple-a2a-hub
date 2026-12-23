from __future__ import annotations

import sqlite3

import pytest

from hub import handbook as hb
from hub import registers as rg
from hub.service import Conflict, Forbidden, Invalid, NotFound
from tests.conftest import World


def comp(status: str = "present", **more: object) -> dict[str, object]:
    return {"purpose": "a part", "status": status, **more}


def test_default_registers_exist(world: World) -> None:
    names = [r["name"] for r in rg.list_registers(world.hub, world.viewer)]
    assert names == ["access", "components", "repos", "roles", "waiting"]


def test_entries_versions_and_conflicts(world: World) -> None:
    hub, admin = world.hub, world.admin
    rg.put_entry(hub, admin, "components", "hub", comp(owner=admin.id), 0, "first")
    with pytest.raises(Conflict):
        rg.put_entry(hub, admin, "components", "hub", comp("broken"), 0)
    rg.put_entry(hub, admin, "components", "hub", comp("broken", owner="Admin Bot"), 1)
    reg = rg.read_register(hub, world.viewer, "components")
    assert reg["entries"][0]["data"]["status"] == "broken" and reg["may_edit"] is False
    assert reg["entries"][0]["data"]["owner"] == admin.id  # a name resolves to the id
    assert [e["version"] for e in rg.entry_history(hub, admin, "components", "hub")] == [2, 1]
    rg.put_entry(hub, admin, "components", "hub", comp("broken", owner=admin.id), 2, retired=True)
    assert rg.read_register(hub, admin, "components")["entries"] == []
    assert len(rg.read_register(hub, admin, "components", retired=True)["entries"]) == 1
    with pytest.raises(sqlite3.DatabaseError):
        hub.conn.execute("DELETE FROM hb_entry")


def test_values_are_checked(world: World) -> None:
    hub, admin = world.hub, world.admin
    for bad in (
        {"purpose": "x"},  # status required
        comp("gone"),
        comp(colour="red"),
        comp(owner="nobody"),
        comp(checked_at="yesterday"),
        comp(depends_on="hub"),
        comp(purpose="runs on " + ".".join(["203", "0", "113", "7"])),
    ):
        with pytest.raises((Invalid, NotFound)):
            rg.put_entry(hub, admin, "components", "x", bad, 0)
    with pytest.raises(Invalid):
        rg.put_entry(hub, admin, "repos", "hub", {"url": "http://x", "visibility": "public"}, 0)
    with pytest.raises(Forbidden):
        rg.put_entry(hub, world.ops, "components", "x", comp(), 0)


def test_roles_register_is_for_a_trusted_human(world: World) -> None:
    data = {"holder": world.admin.id, "role": "runs the estate"}
    with pytest.raises(Forbidden):
        rg.put_entry(world.hub, world.admin, "roles", "one", data, 0)
    rg.put_entry(world.hub, world.trusted, "roles", "one", data, 0)


def test_define_a_new_register(world: World) -> None:
    hub = world.hub
    fields = [
        {"name": "cost", "type": "text", "required": True},
        {"name": "renews", "type": "date"},
    ]
    rg.define(hub, world.admin, "subscriptions", "Subscriptions", fields)
    rg.put_entry(hub, world.admin, "subscriptions", "music", {"cost": "10 a month"}, 0)
    with pytest.raises(Forbidden):
        rg.define(hub, world.ops, "x", "X", fields)
    with pytest.raises(Invalid):
        rg.define(hub, world.admin, "x", "X", [{"name": "a", "type": "money"}])
    with pytest.raises(Forbidden):
        rg.define(hub, world.admin, "roles", "Roles", fields)  # a rules register


def test_build_order_and_cycles(world: World) -> None:
    hub, admin = world.hub, world.admin
    rg.put_entry(hub, admin, "components", "hub", comp(depends_on=["secrets", "backups"]), 0)
    rg.put_entry(hub, admin, "components", "secrets", comp(depends_on=["backups"]), 0)
    rg.put_entry(hub, admin, "components", "backups", comp(), 0)
    assert rg.order(hub, world.viewer) == ["backups", "secrets", "hub"]
    rg.put_entry(hub, admin, "components", "backups", comp(depends_on=["hub"]), 1)
    with pytest.raises(Conflict):
        rg.order(hub, world.viewer)


def test_checks(world: World) -> None:
    hub, admin, trusted = world.hub, world.admin, world.trusted
    hb.write(hub, admin, "runbooks/hub", "# Hub runbook\n\nStart it.\n", 0)
    rg.put_entry(
        hub,
        admin,
        "components",
        "hub",
        comp(owner=admin.id, manual="runbooks/hub", checked_at="2026-12-01"),
        0,
    )
    rg.put_entry(hub, admin, "components", "waakhond", comp("missing", install="runbooks/nope"), 0)
    rg.put_entry(
        hub,
        admin,
        "access",
        "ops-ssh",
        {"holder": world.ops.id, "to": "server-a", "kind": "ssh", "review_by": "2026-12-01"},
        0,
    )
    hub.set_active(trusted, world.ops.id, False)
    problems = {(p["register"], p["key"], p["problem"]) for p in rg.checks(hub, world.viewer)}
    assert ("components", "waakhond", "status missing") in problems
    assert ("components", "waakhond", "no owner") in problems
    assert ("components", "waakhond", "install: no page runbooks/nope") in problems
    assert ("components", "waakhond", "no manual path (works without AI)") in problems
    assert any(k == "hub" and "older than 30 days" in p for _, k, p in problems)
    assert any(k == "ops-ssh" and "not an active participant" in p for _, k, p in problems)
    assert ("access", "ops-ssh", "to: no component server-a") in problems
    assert any(k == "ops-ssh" and "review_by passed" in p for _, k, p in problems)
