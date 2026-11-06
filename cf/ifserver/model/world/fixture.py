# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Recognizes interactive fixtures such as switches, levers, and mechanisms.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Interactive fixture vocabulary for switches, levers and mechanisms."""
from ..language.vocabulary import FIXTURE_ACTION_VERBS, FIXTURE_NOUNS, contains_any

# Purpose: Return whether fixture text.
def is_fixture_text(text: str) -> bool:
    """Return whether fixture text applies to the supplied value."""
    return contains_any(text, FIXTURE_NOUNS)

# Purpose: Handle actions for this operation.
def actions(name: str, supported):
    """Handle actions for this stage of the Interactive Fiction pipeline."""
    return [f"{verb} {name}" for verb in FIXTURE_ACTION_VERBS if supported(verb)]
