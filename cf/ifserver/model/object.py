# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Provides generic fallback object actions for otherwise unclassified objects.
# This module is part of the model layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Generic object fallback actions.

Specific semantic modules should get first chance. This module supplies a safe,
bounded baseline for a real structural object that has no stronger category.
"""

from .language.vocabulary import OBJECT_ACTION_VERBS
# Purpose: Handle actions for this operation.
def actions(name, supported):
    """Handle actions for this stage of the Interactive Fiction pipeline."""
    return [f"{verb} {name}" for verb in OBJECT_ACTION_VERBS if supported(verb)]
