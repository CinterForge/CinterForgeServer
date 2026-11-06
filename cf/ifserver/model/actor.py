# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines actor and revisit semantics for stateful entities.
# This module is part of the model layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Shared actor/revisit semantics for stateful Interactive Fiction entities.

Actors are *scheduler behavior*, not a taxonomy. Characters and Plants are
separate semantic categories, but both can become important persistent revisit
targets after an interaction proves that their state can change. Keeping this
policy separate prevents the traversal engine from having to know why an entity
is interesting; it only needs to know that an actor obligation exists.
"""
from __future__ import annotations

ACTOR_ROLES = frozenset({"character", "plant"})


# Purpose: Return whether a semantic role participates in actor-style revisits.
def is_actor_role(role: str) -> bool:
    """Return whether a semantic role participates in actor-style revisits."""
    return str(role or "").casefold() in ACTOR_ROLES


# Purpose: An actor becomes stateful when either world text or carried state changes.
def interaction_changed_state(*, observation_changed: bool, inventory_changed: bool) -> bool:
    """An actor becomes stateful when either world text or carried state changes."""
    return bool(observation_changed or inventory_changed)
