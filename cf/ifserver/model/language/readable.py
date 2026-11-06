# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines interactions for readable objects and textual clue surfaces.
# This module is part of the language layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Readable-object semantics for Interactive Fiction.

A readable is any object whose purpose or runtime behavior can expose written
information. Lexical hints are intentionally broad, but successful READ evidence
can promote any object dynamically even when its noun is unusual.
"""
from __future__ import annotations
from .vocabulary import READABLE_ACTION_VERBS, READABLE_NOUNS, contains_any

# Purpose: Return whether readable text.
def is_readable_text(text: str) -> bool:
    """Return whether readable text applies to the supplied value."""
    return contains_any(text, READABLE_NOUNS)

# Purpose: Handle actions for this operation.
def actions(name: str, supported):
    """Handle actions for this stage of the Interactive Fiction pipeline."""
    return [f"{verb} {name}" for verb in READABLE_ACTION_VERBS if supported(verb)]
