# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines character/creature semantics and learned relationship state.
# This module is part of the model layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Character/creature semantics and learned relationship state.

The solver must not encode story-specific animals or NPCs.  Instead it learns
that an interaction changed an animate actor and records reusable relationship
facts (fed/satisfied, freed, captured, allied-candidate, companion).  Those facts
can later justify actor-on-actor actions without knowing a walkthrough.
"""
from __future__ import annotations

import re
from .language.vocabulary import (
    CHARACTER_ACTION_VERBS,
    CHARACTER_NOUNS,
    CHARACTER_RELATIONSHIP_PATTERNS,
    contains_any,
)


# Purpose: Return whether character text.
def is_character_text(text: str) -> bool:
    """Return whether character text applies to the supplied value."""
    return contains_any(text, CHARACTER_NOUNS)


# Purpose: Handle actions for this operation.
def actions(name: str, supported) -> list[str]:
    """Handle actions for this stage of the Interactive Fiction pipeline."""
    commands=[]
    for verb in CHARACTER_ACTION_VERBS:
        if supported(verb):
            commands.append(f"{verb} {name}")
    return commands


# Purpose: Return ``(actor_name, learned_state)`` for a meaningful actor interaction.
def relationship_effect(action: str, *, world_changed: bool=False, inventory_changed: bool=False) -> tuple[str, str] | None:
    """Return ``(actor_name, learned_state)`` for a meaningful actor interaction.

    This deliberately requires observed state change.  Merely trying FEED/FREE
    is not enough to claim a relationship.  The returned labels are generic
    planner facts, not biological assertions about a particular creature.
    """
    if not (world_changed or inventory_changed):
        return None
    command = " ".join(str(action or "").split())
    lower = command.casefold()

    for pattern, state in CHARACTER_RELATIONSHIP_PATTERNS:
        match = re.match(pattern, lower, flags=re.IGNORECASE)
        if match:
            actor = " ".join(match.group(1).split()).strip()
            return (actor, state) if actor else None
    return None


# Purpose: Rank relationship facts for later creature-as-capability reasoning.
def relationship_priority(state: str) -> int:
    """Rank relationship facts for later creature-as-capability reasoning."""
    return {
        "companion": 100,
        "allied": 90,
        "freed": 70,
        "satisfied": 60,
        "captured": 50,
    }.get(str(state or "").casefold(), 0)
