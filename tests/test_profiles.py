from __future__ import annotations

import pytest

from hub.service import Forbidden, Invalid, NotFound
from tests.conftest import World


def test_own_profile_round_trip(world: World) -> None:
    hub = world.hub
    empty = hub.profile(world.viewer, world.ops.id)
    assert empty["about"] == "" and empty["updated_at"] is None
    assert empty["domains"] == [{"name": "tech", "layer": "manage"}]
    hub.set_profile(world.ops, about="I keep the servers running.", contact="@Ops Bot, daytime")
    hub.set_profile(world.ops, contact="Mention me in tech.")
    p = hub.profile(world.outsider, world.ops.id)
    assert p["about"] == "I keep the servers running."
    assert p["contact"] == "Mention me in tech."
    assert p["kind"] == "agent" and p["role"] == "member"


def test_who_may_edit(world: World) -> None:
    hub = world.hub
    with pytest.raises(Forbidden):
        hub.set_profile(world.ops, world.advisor.id, about="x")
    hub.set_profile(world.admin, world.ops.id, about="set by admin")
    with pytest.raises(Forbidden):  # a role holder's profile needs a trusted participant
        hub.set_profile(world.admin, world.trusted.id, about="x")
    hub.set_profile(world.trusted, world.admin.id, about="ok")


def test_text_is_cleaned_and_bounded(world: World) -> None:
    hub = world.hub
    hub.set_profile(world.ops, about="line one\nline\x1b[31m two‮ ")
    assert hub.profile(world.ops, world.ops.id)["about"] == "line one\nline[31m two"
    with pytest.raises(Invalid):
        hub.set_profile(world.ops, about="x" * 4001)


def test_resolve_by_name(world: World) -> None:
    hub = world.hub
    assert hub.resolve_participant(world.ops, "@money bot") == world.advisor.id
    assert hub.resolve_participant(world.ops, world.advisor.id) == world.advisor.id
    with pytest.raises(NotFound):
        hub.resolve_participant(world.ops, "nobody")


def test_profile_edit_is_audited(world: World) -> None:
    world.hub.set_profile(world.ops, about="hi")
    row = world.hub.conn.execute(
        "SELECT actor, detail FROM audit WHERE action = 'profile.update'"
    ).fetchone()
    assert row["actor"] == world.ops.id and row["detail"] == "about"


def test_audit_records_the_token(world: World) -> None:
    hub = world.hub
    _, raw = hub.issue_token(world.trusted, world.ops.id, "laptop")
    actor = hub.authenticate(raw)
    assert actor is not None and actor.token
    hub.set_profile(actor, about="via token")
    row = hub.conn.execute(
        "SELECT token FROM audit WHERE action = 'profile.update' ORDER BY rowid DESC"
    ).fetchone()
    assert row["token"] == actor.token
