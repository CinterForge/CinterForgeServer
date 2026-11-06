# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Provides canonical graph lookup helpers while keeping graph JSON authoritative over renderers.
# This module is part of the data layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Canonical graph lookup helpers. Graph JSON remains authoritative over any renderer."""
# Purpose: Handle node by ID for this operation.
def node_by_id(graph:dict,node_id:str):
    """Handle node by id for this stage of the Interactive Fiction pipeline."""
    return next((n for n in graph.get("nodes",[]) if str(n.get("id") or "")==str(node_id or "")),None)
