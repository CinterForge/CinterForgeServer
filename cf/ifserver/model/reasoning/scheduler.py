# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines generic scheduler policy and role priorities shared with the traversal engine.
# This module is part of the reasoning layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Generic scheduler policy shared by the legacy traversal engine and concepts.

The scheduler deliberately reasons in *obligations* and semantic importance,
not story-specific nouns. A Plant and a Character can both be actor-priority
without pretending they are the same kind of world entity.
"""
from __future__ import annotations
from ..actor import ACTOR_ROLES

HIGH_VALUE_ROLES = frozenset({"character", "plant", "liquid", "fluid", "currency", "portal", "portal_candidate", "vehicle", "treasure", "light"})


# Purpose: Whether a role should be reconsidered after a material capability change.
def role_needs_revisit(role: str) -> bool:
    """Whether a role should be reconsidered after a material capability change."""
    return str(role or "").casefold() in HIGH_VALUE_ROLES


# Purpose: Return whether actor priority.
def is_actor_priority(role: str) -> bool:
    """Return whether actor priority applies to the supplied value."""
    return str(role or "").casefold() in ACTOR_ROLES
