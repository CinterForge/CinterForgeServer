# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Provides base helpers for transferable environmental substances.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Base helpers for transferable environmental substances.

Liquid is the first implemented substance category. The base module exists so
future categories (powder, gas, granular material, etc.) can share transfer and
container semantics without being bolted directly into the crawler.
"""
from __future__ import annotations

from ..language.vocabulary import SUBSTANCE_ROLE_WORDS

SUBSTANCE_ROLES = SUBSTANCE_ROLE_WORDS


# Purpose: Return whether substance role.
def is_substance_role(role: str) -> bool:
    """Return whether substance role applies to the supplied value."""
    return str(role or "").casefold() in SUBSTANCE_ROLES
