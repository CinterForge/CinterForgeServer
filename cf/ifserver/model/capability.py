# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Derives reusable capability identifiers from exact VM state and observations.
# This module is part of the model layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Capability identifiers derived from exact VM state.

Inventory nouns alone are insufficient: containment and resource state matter.
The legacy engine computes the authoritative detailed fingerprint; concept
modules use these helpers to name promoted capabilities consistently.
"""
from __future__ import annotations

# Purpose: Handle fluid for this operation.
def fluid(resource: str, container: str) -> str:
    """Handle fluid for this stage of the Interactive Fiction pipeline."""
    return f"fluid:{str(resource or '').casefold()}@{str(container or '').casefold()}"

# Purpose: Handle actor revisit for this operation.
def actor_revisit(role: str, object_id: str) -> str:
    """Handle actor revisit for this stage of the Interactive Fiction pipeline."""
    return f"actor:{str(role or '').casefold()}:{object_id}"
