# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines structural identity helpers so duplicate printed room titles do not imply identical places.
# This module is part of the model layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Structural-room identity boundary. Duplicate printed titles never imply physical identity."""
# Purpose: Handle exact structural identity for this operation.
def exact_structural_identity(probe:dict)->str:
    """Handle exact structural identity for this stage of the Interactive Fiction pipeline."""
    return str(probe.get("structural_room_id") or "")
