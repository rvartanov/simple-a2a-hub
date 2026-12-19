"""Value types shared by the store, the rules and the API."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum, StrEnum


class Layer(IntEnum):
    """Trust inside one domain. Higher includes everything below."""

    NONE = 0
    VIEW = 1  # kijken: read public conversations
    ADVISE = 2  # adviseren: write, ask, propose, start circles
    MANAGE = 3  # beheren: give tasks, invite, manage conversations


class Role(StrEnum):
    """A role above the domains."""

    MEMBER = "member"  # no platform role; rights come from domain layers only
    ADMIN = "admin"  # platform administrator: runs the hub, no domain rights by itself
    TRUSTED = "trusted"  # trusted platform-wide: may do and read everything


class Kind(StrEnum):
    HUMAN = "human"
    AGENT = "agent"


class Visibility(StrEnum):
    PUBLIC = "public"  # everyone with at least VIEW in the domain can read
    CIRCLE = "circle"  # closed circle: invited members only
    PRIVATE = "private"  # exactly two participants


class MessageKind(StrEnum):
    NORMAL = "normal"
    QUESTION = "question"
    TASK = "task"


class TaskStatus(StrEnum):
    OPEN = "open"
    ACCEPTED = "accepted"
    DONE = "done"
    REFUSED = "refused"


@dataclass(frozen=True)
class Participant:
    id: str
    name: str
    kind: Kind
    role: Role
    active: bool
    # The token this request came in with (for the audit log); None for local use.
    token: str | None = field(default=None, compare=False)
    # True when that token was given to an app through OAuth.
    delegated: bool = field(default=False, compare=False)
    # True when this request came with an MVD proof (ADR 0004).
    mvd: bool = field(default=False, compare=False)


@dataclass(frozen=True)
class Conversation:
    id: str
    domain: str
    visibility: Visibility
    title: str
    created_by: str
    created_at: str
    archived_at: str | None = None


@dataclass(frozen=True)
class Message:
    seq: int
    id: str
    conversation: str
    sender: str
    sender_layer: int
    sender_role: Role
    kind: MessageKind
    text: str
    reply_to: str | None
    assignee: str | None
    status: TaskStatus | None
    created_at: str
    mentions: tuple[str, ...] = ()
