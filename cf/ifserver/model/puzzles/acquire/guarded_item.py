#!/usr/bin/env python3
"""Dungeon-master Puzzle: Get a Guarded Item."""
from __future__ import annotations

import re

from ..base import PuzzleAdvice, PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='guarded_item',
    name='Get a Guarded Item',
    category='Getting Items',
    description='Acquire a needed object that is guarded by a character; resolve the character interaction before taking the item.',
    required_capabilities=('combat',),
    device_requirements=(DeviceRequirement('combat', 'creature', 'provider must match the guarding character'),),
    evidence=('Character and desired item occupy the same exact room; explicit Device relationships provide the interaction.',),
)

# A guarded-item interaction is complete when the interpreter explicitly reports
# that the guard has been neutralized or removed.  These are outcome words, not
# story/noun knowledge: the same lifecycle applies to any character that guards
# an item.  Keeping this recognition in the Puzzle means traversal refactors do
# not have to infer liveness from stale room prose after a state-changing action.
_NEUTRALIZED = re.compile(
    r"\b(?:vanquish(?:ed)?|defeat(?:ed)?|slain|killed|dead|dies|died|"
    r"unconscious|incapacitated|flees|fled|runs? away|scurries away|"
    r"vanishes|vanished|disappears|disappeared)\b",
    flags=re.IGNORECASE | re.MULTILINE,
)
_COMBAT_COMMAND = re.compile(r"^\s*(?:attack|kill|fight|strike|hit)\b", flags=re.IGNORECASE)


def _active_row(context: PuzzleRuntimeContext) -> dict:
    # ``puzzles.registry.advise_puzzles`` passes each Puzzle only its own
    # lifecycle row, not the outer puzzle-runtime ledger.  Treat the context
    # value itself as authoritative state so post-action evidence can resolve
    # the active guard interaction on the same turn.
    return dict(context.runtime_state or {})


def advise(context: PuzzleRuntimeContext):
    # Resolve the currently-owned guard interaction from authoritative parser
    # evidence before consulting the structural fact again.  In multi-turn parser
    # exchanges (for example ATTACK -> confirmation -> affirmative answer), the
    # runtime probe reports the whole response against the initiating command, so
    # this sees the actual world-state transition rather than the prompt alone.
    active = _active_row(context)
    response = str(context.response or '')
    if bool(active.get('active')) and _COMBAT_COMMAND.search(str(context.command or '')) and _NEUTRALIZED.search(response):
        updates = dict(active)
        updates.update({
            'resolved_room_id': str(active.get('room_id') or context.current_room_id or ''),
            'resolved_guard': str(active.get('guard') or ''),
            'resolved_item': str(active.get('item') or ''),
        })
        return PuzzleAdvice(
            puzzle_id=DEFINITION.puzzle_id,
            actions=(),
            keep_active=False,
            resolved=True,
            reason_code='guard_neutralized',
            priority=86,
            state_updates=updates,
        )

    return advise_from_fact(DEFINITION, context)
