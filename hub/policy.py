"""Who may do what. Pure functions, no storage, so every rule is testable.

Rules (docs/adr/0001):

- TRUSTED may do and read everything.
- ADMIN runs the hub (participants, domains, tokens, layers 1-3) but has no
  rights inside a domain by that role alone.
- Inside a domain the layer decides: VIEW reads public conversations, ADVISE
  also writes and starts circles and private chats, MANAGE also gives tasks,
  invites and starts public conversations.
- Circle and private conversations are readable and writable by their members
  only (and by TRUSTED). An invited member needs no domain layer.
- An inactive (blocked) participant may do nothing.
"""

from __future__ import annotations

from hub.model import Layer, Participant, Role, Visibility


def _is_trusted(p: Participant) -> bool:
    return p.active and p.role is Role.TRUSTED


def can_administer(p: Participant) -> bool:
    """Manage participants, domains, tokens and layers 1-3."""
    return p.active and p.role in (Role.ADMIN, Role.TRUSTED)


def can_set_role(p: Participant) -> bool:
    """Only TRUSTED gives or takes a platform role."""
    return _is_trusted(p)


def can_read(p: Participant, visibility: Visibility, layer: Layer, is_member: bool) -> bool:
    if not p.active:
        return False
    if _is_trusted(p):
        return True
    if visibility is Visibility.PUBLIC:
        return layer >= Layer.VIEW
    return is_member


def can_post(p: Participant, visibility: Visibility, layer: Layer, is_member: bool) -> bool:
    if not p.active:
        return False
    if _is_trusted(p):
        return True
    if visibility is Visibility.PUBLIC:
        return layer >= Layer.ADVISE
    return is_member


def can_start(p: Participant, visibility: Visibility, layer: Layer) -> bool:
    if not p.active:
        return False
    if _is_trusted(p):
        return True
    if visibility is Visibility.PUBLIC:
        return layer >= Layer.MANAGE
    return layer >= Layer.ADVISE


def can_invite(p: Participant, visibility: Visibility, layer: Layer, is_creator: bool) -> bool:
    """Add someone to a circle. Private chats never get a third member."""
    if not p.active or visibility is not Visibility.CIRCLE:
        return False
    return _is_trusted(p) or is_creator or layer >= Layer.MANAGE


def can_give_task(p: Participant, layer: Layer) -> bool:
    """A task (opdracht) is only given inside one's own managed domain."""
    if not p.active:
        return False
    return _is_trusted(p) or layer >= Layer.MANAGE


def can_set_task_status(p: Participant, assignee: str) -> bool:
    if not p.active:
        return False
    return _is_trusted(p) or p.id == assignee
