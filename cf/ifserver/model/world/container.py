# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Recognizes containers and liquid vessels and generates their reusable interactions.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Container and liquid-vessel recognition.

All vessels are containers, but not all containers are plausible liquid vessels:
a cage can hold a bird but should not generate FILL/POUR liquid churn.
"""
from ..language.vocabulary import CONTAINER_NOUNS, VESSEL_NOUNS, contains_any

# Purpose: Return whether container text.
def is_container_text(text):
    """Return whether container text applies to the supplied value."""
    return contains_any(text, CONTAINER_NOUNS)
# Purpose: Return whether vessel text.
def is_vessel_text(text):
    """Return whether vessel text applies to the supplied value."""
    return contains_any(text, VESSEL_NOUNS)
