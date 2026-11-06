# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines generic manipulable-device semantics.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Generic manipulable-device semantics for Interactive Fiction.

A device is broader than a switch/lever fixture: it includes readable scenery,
bridges, mechanisms, doors, controls, and other structural objects whose useful
operations are determined by the story's recovered grammar. The helper remains
story-agnostic and emits only verbs the runtime reports as supported.
"""
from __future__ import annotations

from ..language.vocabulary import DEVICE_ACTION_VERBS


# Purpose: Return grammar-bounded operations for a manipulable structural device.
def actions(name: str, supported) -> list[str]:
    """Return grammar-bounded operations for a manipulable structural device."""
    noun = " ".join(str(name or "").split())
    if not noun:
        return []
    return [f"{verb} {noun}" for verb in DEVICE_ACTION_VERBS if supported(verb)]
