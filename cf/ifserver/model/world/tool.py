# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Recognizes tools whose primary semantic value is enabling other actions.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Tool vocabulary for objects whose value is primarily enabling actions."""
from ..language.vocabulary import TOOL_ACTION_VERBS, TOOL_NOUNS, contains_any

# Purpose: Return whether tool text.
def is_tool_text(text: str) -> bool:
    """Return whether tool text applies to the supplied value."""
    return contains_any(text, TOOL_NOUNS)

# Purpose: Handle actions for this operation.
def actions(name: str, supported):
    """Handle actions for this stage of the Interactive Fiction pipeline."""
    return [f"{verb} {name}" for verb in TOOL_ACTION_VERBS if supported(verb)]
