# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Recognizes food-like objects and their safe generic action vocabulary.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Food recognition/action vocabulary.

Food stays an object unless runtime evidence proves more specific behavior. The
module supplies semantic evidence and appropriate verbs without changing core
traversal policy by itself.
"""
from ..language.vocabulary import FOOD_ACTION_VERBS, FOOD_NOUNS, contains_any

# Purpose: Return whether food text.
def is_food_text(text: str) -> bool:
    """Return whether food text applies to the supplied value."""
    return contains_any(text, FOOD_NOUNS)

# Purpose: Handle actions for this operation.
def actions(name: str, supported):
    """Handle actions for this stage of the Interactive Fiction pipeline."""
    return [f"{verb} {name}" for verb in FOOD_ACTION_VERBS if supported(verb)]
