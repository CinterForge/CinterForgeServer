# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Recognizes wearable objects and reversible equipment actions.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Wearable-object vocabulary and reversible equipment actions."""

from ..language.vocabulary import WEARABLE_ACTION_VERBS, WEARABLE_NOUNS

# Purpose: Return whether wearable text.
def is_wearable_text(text: str) -> bool:
    """Return whether wearable text applies to the supplied value."""
    words=set(str(text or "").casefold().replace("-"," ").split())
    return bool(words & WEARABLE_NOUNS)

# Purpose: Handle actions for this operation.
def actions(name: str, supported):
    """Handle actions for this stage of the Interactive Fiction pipeline."""
    return [f"{verb} {name}" for verb in WEARABLE_ACTION_VERBS if supported(verb)]
