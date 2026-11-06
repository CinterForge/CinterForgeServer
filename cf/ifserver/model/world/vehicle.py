# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines vehicle semantics for stateful traversal mechanisms.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Vehicle semantics for stateful traversal mechanisms."""
from ..language.vocabulary import VEHICLE_ACTION_VERBS, VEHICLE_NOUNS, contains_any

# Purpose: Return whether vehicle text.
def is_vehicle_text(text):
    """Return whether vehicle text applies to the supplied value."""
    return contains_any(text, VEHICLE_NOUNS)
# Purpose: Handle actions for this operation.
def actions(name, supported):
    """Handle actions for this stage of the Interactive Fiction pipeline."""
    return [f"{verb} {name}" for verb in VEHICLE_ACTION_VERBS if supported(verb)]
