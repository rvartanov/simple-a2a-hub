from __future__ import annotations

import pytest

from hub import policy
from hub.model import Kind, Layer, Participant, Role, Visibility


def who(role: Role = Role.MEMBER, active: bool = True) -> Participant:
    return Participant(id="p_x", name="x", kind=Kind.AGENT, role=role, active=active)


@pytest.mark.parametrize(
    ("layer", "read", "post", "start"),
    [
        (Layer.NONE, False, False, False),
        (Layer.VIEW, True, False, False),
        (Layer.ADVISE, True, True, False),
        (Layer.MANAGE, True, True, True),
    ],
)
def test_public_layers(layer: Layer, read: bool, post: bool, start: bool) -> None:
    p = who()
    assert policy.can_read(p, Visibility.PUBLIC, layer, False) is read
    assert policy.can_post(p, Visibility.PUBLIC, layer, False) is post
    assert policy.can_start(p, Visibility.PUBLIC, layer) is start


@pytest.mark.parametrize("vis", [Visibility.CIRCLE, Visibility.PRIVATE])
def test_closed_needs_membership_not_layer(vis: Visibility) -> None:
    p = who()
    assert not policy.can_read(p, vis, Layer.MANAGE, is_member=False)
    assert policy.can_read(p, vis, Layer.NONE, is_member=True)
    assert policy.can_post(p, vis, Layer.NONE, is_member=True)


def test_admin_has_no_domain_rights_by_role() -> None:
    p = who(Role.ADMIN)
    assert policy.can_administer(p)
    assert not policy.can_set_role(p)
    assert not policy.can_read(p, Visibility.PUBLIC, Layer.NONE, False)
    assert not policy.can_give_task(p, Layer.NONE)


def test_trusted_does_everything() -> None:
    p = who(Role.TRUSTED)
    assert policy.can_read(p, Visibility.PRIVATE, Layer.NONE, False)
    assert policy.can_post(p, Visibility.CIRCLE, Layer.NONE, False)
    assert policy.can_set_role(p)
    assert policy.can_give_task(p, Layer.NONE)


def test_blocked_does_nothing() -> None:
    p = who(Role.TRUSTED, active=False)
    assert not policy.can_read(p, Visibility.PUBLIC, Layer.MANAGE, True)
    assert not policy.can_post(p, Visibility.PUBLIC, Layer.MANAGE, True)
    assert not policy.can_administer(p)
    assert not policy.can_give_task(p, Layer.MANAGE)


def test_tasks_need_manage() -> None:
    assert not policy.can_give_task(who(), Layer.ADVISE)
    assert policy.can_give_task(who(), Layer.MANAGE)


def test_private_never_gets_a_third_member() -> None:
    assert not policy.can_invite(who(Role.TRUSTED), Visibility.PRIVATE, Layer.MANAGE, True)
    assert policy.can_invite(who(), Visibility.CIRCLE, Layer.ADVISE, is_creator=True)
    assert not policy.can_invite(who(), Visibility.CIRCLE, Layer.ADVISE, is_creator=False)
