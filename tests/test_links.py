from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from hub.service import Hub
from hub.store import connect
from tests.conftest import World


def _cli(db: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed arguments, test only
        [sys.executable, "-m", "hub", "--db", str(db), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_link_command_prints_a_join_link(tmp_path: Path) -> None:
    db = tmp_path / "hub.db"
    assert _cli(db, "init").returncode == 0
    assert _cli(db, "participant", "Guest Person", "--kind", "human").returncode == 0
    out = _cli(db, "link", "Guest Person", "--base", "https://hub.example/")
    assert out.returncode == 0, out.stderr
    link = out.stdout.strip()
    assert link.startswith("https://hub.example/#join=hub_")
    token = link.split("#join=", 1)[1]
    hub = Hub(connect(db))
    who = hub.authenticate(token)
    assert who is not None and who.name == "Guest Person"
    sid, _ = hub.start_session(token)
    assert hub.session_actor(sid) is not None


def test_link_needs_https_base(tmp_path: Path) -> None:
    db = tmp_path / "hub.db"
    _cli(db, "init")
    _cli(db, "participant", "Guest Person", "--kind", "human")
    assert _cli(db, "link", "Guest Person", "--base", "http://hub.example").returncode == 2


def test_guest_sees_only_conversations_it_is_in(world: World) -> None:
    from hub.model import Kind, Visibility

    h = world.hub
    guest = h.create_participant(world.trusted, "Visitor", Kind.HUMAN)
    circle = h.start_conversation(world.ops, "tech", Visibility.CIRCLE, "with guest", [guest.id])
    h.start_conversation(world.ops, "tech", Visibility.PUBLIC, "not for guest")
    assert [c.id for c in h.list_conversations(guest)] == [circle.id]
    h.post(guest, circle.id, "hello, I am the guest")
