"""Explicit action transition table.

Only transitions listed here may mutate action state. Anything else is recorded
as a transition issue and left unchanged, so a malformed stream cannot silently
create a valid-looking state.
"""

from __future__ import annotations

from sentinel.domain.state import ActionStatus

ALLOWED_ACTION_TRANSITIONS: dict[ActionStatus, frozenset[ActionStatus]] = {
    ActionStatus.REQUESTED: frozenset(
        {ActionStatus.AUTHORIZED, ActionStatus.FAILED, ActionStatus.CANCELLED}
    ),
    ActionStatus.AUTHORIZED: frozenset(
        {ActionStatus.EXECUTED, ActionStatus.FAILED, ActionStatus.CANCELLED}
    ),
    ActionStatus.EXECUTED: frozenset({ActionStatus.CONFIRMED}),
    ActionStatus.CONFIRMED: frozenset(),
    ActionStatus.FAILED: frozenset(),
    ActionStatus.CANCELLED: frozenset(),
}


def is_allowed_transition(from_status: ActionStatus, to_status: ActionStatus) -> bool:
    return to_status in ALLOWED_ACTION_TRANSITIONS.get(from_status, frozenset())
