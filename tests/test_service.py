from __future__ import annotations

import sqlite3

import pytest

from hub.model import Kind, Layer, MessageKind, Role, TaskStatus, Visibility
from hub.service import Conflict, Forbidden, Invalid, Limits, RateLimited
from tests.conftest import World


def test_public_conversation_rights(world: World) -> None:
    h = world.hub
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "Status")
    h.post(world.advisor, conv.id, "Looks fine")
    assert [m.text for m in h.read(world.viewer, conv.id)] == ["Looks fine"]
    with pytest.raises(Forbidden):
        h.post(world.viewer, conv.id, "I may only look")
    with pytest.raises(Forbidden):
        h.read(world.outsider, conv.id)
    with pytest.raises(Forbidden):
        h.read(world.admin, conv.id)  # admin role gives no domain rights
    assert h.read(world.trusted, conv.id)


def test_only_manage_starts_public(world: World) -> None:
    with pytest.raises(Forbidden):
        world.hub.start_conversation(world.advisor, "tech", Visibility.PUBLIC, "x")


def test_circle_and_invites(world: World) -> None:
    h = world.hub
    conv = h.start_conversation(world.advisor, "tech", Visibility.CIRCLE, "Costs", [world.ops.id])
    h.post(world.ops, conv.id, "hello")
    with pytest.raises(Forbidden):
        h.read(world.viewer, conv.id)
    # The creator invites a guest without any domain access.
    h.invite(world.advisor, conv.id, world.outsider.id)
    h.post(world.outsider, conv.id, "glad to help")
    assert conv in h.list_conversations(world.outsider)
    assert conv not in h.list_conversations(world.viewer)
    assert h.read(world.trusted, conv.id)  # trusted reads closed conversations


def test_private_is_two_people(world: World) -> None:
    h = world.hub
    with pytest.raises(Invalid):
        h.start_conversation(world.ops, "tech", Visibility.PRIVATE, "dm", [])
    conv = h.start_conversation(world.ops, "tech", Visibility.PRIVATE, "dm", [world.advisor.id])
    with pytest.raises(Forbidden):
        h.invite(world.ops, conv.id, world.viewer.id)
    with pytest.raises(Forbidden):
        h.read(world.viewer, conv.id)


def test_tasks(world: World) -> None:
    h = world.hub
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "Work")
    with pytest.raises(Forbidden):
        h.post(world.advisor, conv.id, "do it", MessageKind.TASK, assignee=world.ops.id)
    with pytest.raises(Invalid):
        h.post(world.ops, conv.id, "do it", MessageKind.TASK, assignee=world.outsider.id)
    task = h.post(world.ops, conv.id, "check backups", MessageKind.TASK, assignee=world.advisor.id)
    assert task.status is TaskStatus.OPEN
    with pytest.raises(Forbidden):
        h.set_task_status(world.ops, task.id, TaskStatus.DONE)
    h.set_task_status(world.advisor, task.id, TaskStatus.ACCEPTED)
    h.set_task_status(world.advisor, task.id, TaskStatus.DONE)
    with pytest.raises(Conflict):
        h.set_task_status(world.advisor, task.id, TaskStatus.REFUSED)
    # Managing in one domain gives no task right in another.
    money = h.start_conversation(world.advisor, "money", Visibility.PUBLIC, "Budget")
    with pytest.raises(Forbidden):
        h.post(world.ops, money.id, "pay", MessageKind.TASK, assignee=world.advisor.id)


def test_sender_layer_is_stamped(world: World) -> None:
    h = world.hub
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "x")
    msg = h.post(world.advisor, conv.id, "advice")
    assert msg.sender_layer == Layer.ADVISE
    assert msg.sender_role is Role.MEMBER


def test_rate_limit_and_duplicates(world: World) -> None:
    h = world.hub
    h.limits = Limits(per_minute=3, per_day=5)
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "x")
    for i in range(3):
        h.post(world.ops, conv.id, f"m{i}")
    with pytest.raises(RateLimited):
        h.post(world.ops, conv.id, "m3")
    world.clock.advance(minutes=2)
    with pytest.raises(Conflict):
        h.post(world.ops, conv.id, "  M0 ")
    h.post(world.ops, conv.id, "m3")
    h.post(world.ops, conv.id, "m4")
    world.clock.advance(minutes=2)
    with pytest.raises(RateLimited):
        h.post(world.ops, conv.id, "m5")


def test_tokens(world: World) -> None:
    h = world.hub
    tid, token = h.issue_token(world.trusted, world.ops.id, "laptop", days=1)
    assert h.authenticate(token) == world.ops
    assert h.authenticate(token + "x") is None
    world.clock.advance(days=2)
    assert h.authenticate(token) is None
    tid, token = h.issue_token(world.trusted, world.ops.id, "again")
    h.revoke_token(world.ops, tid)  # own token
    assert h.authenticate(token) is None
    stored = h.conn.execute("SELECT hash FROM token").fetchall()
    assert all(token not in row["hash"] for row in stored)


def test_admin_cannot_act_as_trusted(world: World) -> None:
    h = world.hub
    with pytest.raises(Forbidden):
        h.issue_token(world.admin, world.trusted.id, "steal")
    with pytest.raises(Forbidden):
        h.create_participant(world.admin, "New Boss", Kind.AGENT, Role.TRUSTED)
    with pytest.raises(Forbidden):
        h.set_role(world.admin, world.ops.id, Role.ADMIN)
    with pytest.raises(Forbidden):
        h.set_active(world.admin, world.trusted.id, False)
    with pytest.raises(Forbidden):
        h.grant(world.ops, "tech", world.viewer.id, Layer.MANAGE)
    with pytest.raises(Forbidden):
        h.grant(world.admin, "tech", world.admin.id, Layer.MANAGE)
    with pytest.raises(Forbidden):
        h.issue_token(world.admin, world.ops.id, "impersonate")


def test_blocked_participant(world: World) -> None:
    h = world.hub
    _, token = h.issue_token(world.trusted, world.ops.id, "x")
    h.set_active(world.admin, world.ops.id, False)
    assert h.authenticate(token) is None


def test_audit_and_messages_are_kept(world: World) -> None:
    h = world.hub
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "x")
    h.post(world.ops, conv.id, "secret-free text")
    with pytest.raises(sqlite3.IntegrityError):
        h.conn.execute("DELETE FROM message")
    with pytest.raises(sqlite3.IntegrityError):
        h.conn.execute("UPDATE audit SET actor = 'x'")
    with pytest.raises(sqlite3.IntegrityError):
        h.conn.execute("UPDATE message SET text = 'changed'")
    details = " ".join(r["detail"] for r in h.conn.execute("SELECT detail FROM audit"))
    assert "secret-free text" not in details


def test_input_checks(world: World) -> None:
    h = world.hub
    conv = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "x")
    with pytest.raises(Invalid):
        h.post(world.ops, conv.id, "   ")
    with pytest.raises(Invalid):
        h.post(world.ops, conv.id, "x" * 16_001)
    with pytest.raises(Invalid):
        h.post(world.ops, conv.id, "bell\x07")
    with pytest.raises(Invalid):
        h.post(world.ops, conv.id, "hi", reply_to="m_unknown")
    with pytest.raises(Invalid):
        h.create_domain(world.admin, "bad name")


def test_invite_rules(world: World) -> None:
    h = world.hub
    circle = h.start_conversation(world.advisor, "tech", Visibility.CIRCLE, "c", [world.viewer.id])
    # Manage layer without membership is not enough to invite.
    with pytest.raises(Forbidden):
        h.invite(world.ops, circle.id, world.outsider.id)
    # A member without manage who did not create it cannot invite either.
    with pytest.raises(Forbidden):
        h.invite(world.viewer, circle.id, world.outsider.id)
    h.invite(world.trusted, circle.id, world.outsider.id)
