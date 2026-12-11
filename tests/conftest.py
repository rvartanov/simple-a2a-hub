"""Fixtures with made-up participants. No real names, addresses or data."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from hub.model import Kind, Layer, Participant, Role
from hub.service import LOCAL_OPERATOR, Hub
from hub.store import connect


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now += timedelta(**kw)


@dataclass
class World:
    hub: Hub
    clock: Clock
    db: Path
    trusted: Participant  # like "the human in charge"
    admin: Participant  # platform administrator agent
    ops: Participant  # manage in "tech"
    advisor: Participant  # advise in "tech", manage in "money"
    viewer: Participant  # view in "tech"
    outsider: Participant  # no domain access


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    clock = Clock()
    db = tmp_path / "hub.db"
    hub = Hub(connect(db), clock=clock)
    op = LOCAL_OPERATOR
    trusted = hub.create_participant(op, "Alex", Kind.HUMAN, Role.TRUSTED)
    admin = hub.create_participant(op, "Admin Bot", Kind.AGENT, Role.ADMIN)
    ops = hub.create_participant(op, "Ops Bot", Kind.AGENT)
    advisor = hub.create_participant(op, "Money Bot", Kind.AGENT)
    viewer = hub.create_participant(op, "Reader Bot", Kind.AGENT)
    outsider = hub.create_participant(op, "Guest Bot", Kind.AGENT)
    for name in ("tech", "money"):
        hub.create_domain(op, name)
    hub.grant(op, "tech", ops.id, Layer.MANAGE)
    hub.grant(op, "tech", advisor.id, Layer.ADVISE)
    hub.grant(op, "money", advisor.id, Layer.MANAGE)
    hub.grant(op, "tech", viewer.id, Layer.VIEW)
    yield World(hub, clock, db, trusted, admin, ops, advisor, viewer, outsider)
    hub.conn.close()
