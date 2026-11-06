# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Provides compiled structural-world helpers independent of exploration scheduling policy.
# This module is part of the data layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Compiled structural-world helpers independent of runtime exploration policy."""
# Purpose: Handle structural edges for this operation.
def structural_edges(graph:dict):
    """Handle structural edges for this stage of the Interactive Fiction pipeline."""
    return [e for e in graph.get("edges",[]) if e.get("type")=="structural_exit"]
