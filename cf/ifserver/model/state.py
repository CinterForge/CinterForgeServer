# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines exact VM-state identity helpers; saved snapshots, not room names, are authoritative states.
# This module is part of the model layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Exact VM-state identity helpers. Saved snapshots, not room names, are authoritative crawler states."""
# Purpose: Handle exact state ID for this operation.
def exact_state_id(probe:dict)->str:
    """Handle exact state id for this stage of the Interactive Fiction pipeline."""
    return str(probe.get("signature") or probe.get("state_signature") or "")
