# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Normalizes and learns causal consequences of directed object and actor interactions.
# This module is part of the reasoning layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Normalize and learn consequences of Interactive Fiction interactions.

Besides classifying state changes, this module extracts generic object-on-object
relations from successful commands.  Traversal can store those relations as
causal evidence and later replay the same affordance against equivalent targets.
"""
from __future__ import annotations

import re

from ..language.vocabulary import DIRECTED_INTERACTION_PATTERNS


# Purpose: Handle normalized text for this operation.
def normalized_text(value: str) -> str:
    """Handle normalized text for this stage of the Interactive Fiction pipeline."""
    return " ".join(str(value or "").split())


# Purpose: Handle consequences for this operation.
def consequences(source: dict, target: dict) -> set[str]:
    """Handle consequences for this stage of the Interactive Fiction pipeline."""
    events=set()
    if str(source.get("structural_room_id") or "") != str(target.get("structural_room_id") or ""):
        events.add("player_location_changed")
    if normalized_text(source.get("observation")) != normalized_text(target.get("observation")):
        events.add("target_or_world_state_changed")
    if normalized_text(source.get("inventory_text")) != normalized_text(target.get("inventory_text")):
        events.add("inventory_changed")
    if not events:
        events.add("nothing_changed")
    return events


# Purpose: Parse a two-entity command into a reusable causal relation.
def directed_interaction(action: str) -> dict | None:
    """Parse a two-entity command into a reusable causal relation."""
    command=" ".join(str(action or "").split())
    patterns = DIRECTED_INTERACTION_PATTERNS
    for pattern, source_group, target_group in patterns:
        match=re.match(pattern, command, flags=re.IGNORECASE)
        if match:
            return {
                "verb": match.group(1).casefold(),
                "source": normalized_text(match.group(source_group)).casefold(),
                "target": normalized_text(match.group(target_group)).casefold(),
                "command": command.casefold(),
            }
    return None
