from __future__ import annotations

import pytest

from hub.model import Visibility
from hub.service import Forbidden, Invalid
from tests.conftest import World


def test_split_move_rename_archive(world: World) -> None:
    h = world.hub
    mixed = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "Everything")
    a = h.post(world.ops, mixed.id, "about the podcast")
    b = h.post(world.advisor, mixed.id, "about the calendar")
    topic = h.new_conversation_like(world.trusted, mixed.id, "Calendar")
    assert topic.domain == "tech" and topic.visibility is Visibility.PUBLIC
    assert h.move_messages(world.trusted, [b.id], topic.id) == 1
    assert [m.text for m in h.read(world.viewer, topic.id)] == ["about the calendar"]
    assert [m.text for m in h.read(world.viewer, mixed.id)] == ["about the podcast"]
    h.rename_conversation(world.trusted, mixed.id, "Podcast")
    h.archive_conversation(world.trusted, topic.id)
    got = {c.id: c for c in h.list_conversations(world.viewer)}
    assert got[mixed.id].title == "Podcast" and got[topic.id].archived_at is not None
    h.archive_conversation(world.trusted, topic.id, archived=False)
    assert {c.id: c for c in h.list_conversations(world.viewer)}[topic.id].archived_at is None
    # Moving back undoes it.
    h.move_messages(world.trusted, [b.id], mixed.id)
    assert len(h.read(world.viewer, mixed.id)) == 2
    assert a.id


def test_only_trusted_tidies_and_never_widens_sight(world: World) -> None:
    h = world.hub
    pub = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "Open")
    circle = h.start_conversation(
        world.advisor, "tech", Visibility.CIRCLE, "Closed", [world.ops.id]
    )
    m = h.post(world.advisor, circle.id, "secret plan")
    with pytest.raises(Forbidden):
        h.rename_conversation(world.ops, pub.id, "x")
    with pytest.raises(Forbidden):
        h.move_messages(world.admin, [m.id], pub.id)
    with pytest.raises(Invalid):
        h.move_messages(world.trusted, [m.id], pub.id)  # circle -> public would widen
    other = h.start_conversation(
        world.advisor, "tech", Visibility.CIRCLE, "Other", [world.viewer.id]
    )
    with pytest.raises(Invalid):
        h.move_messages(world.trusted, [m.id], other.id)  # different members
    same = h.new_conversation_like(world.trusted, circle.id, "Closed, topic")
    assert set(h.members(world.trusted, same.id)) == set(h.members(world.trusted, circle.id))
    assert h.move_messages(world.trusted, [m.id], same.id) == 1


def test_a_move_needs_its_log_row_and_words_stay_fixed(world: World) -> None:
    import sqlite3

    h = world.hub
    one = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "One")
    two = h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "Two")
    m = h.post(world.ops, one.id, "hello")
    with pytest.raises(sqlite3.IntegrityError):
        h.conn.execute("UPDATE message SET conversation = ? WHERE id = ?", (two.id, m.id))
    with pytest.raises(sqlite3.IntegrityError):
        h.conn.execute("UPDATE message SET text = 'changed' WHERE id = ?", (m.id,))
    h.move_messages(world.trusted, [m.id], two.id)
    rows = h.conn.execute("SELECT from_conv, to_conv FROM message_move").fetchall()
    assert [tuple(r) for r in rows] == [(one.id, two.id)]
