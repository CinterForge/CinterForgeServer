# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Recognizes weapon-like objects as advisory capabilities without forcing puzzle solutions.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Weapon vocabulary. Classification is advisory, never a puzzle solution."""

from ..language.vocabulary import WEAPON_ACTION_VERBS, WEAPON_NOUNS

# Purpose: Return whether weapon text.
def is_weapon_text(text: str) -> bool:
    """Return whether weapon text applies to the supplied value."""
    words=set(str(text or "").casefold().replace("-"," ").split())
    return bool(words & WEAPON_NOUNS)

# Purpose: Handle actions for this operation.
def actions(name: str, supported):
    """Handle actions for this stage of the Interactive Fiction pipeline."""
    return [f"{verb} {name}" for verb in WEAPON_ACTION_VERBS if supported(verb)]
