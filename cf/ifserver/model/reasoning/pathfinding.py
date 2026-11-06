# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Provides pathfinding primitives over proven and structural room graphs.
# This module is part of the reasoning layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Pathfinding primitives for proven and structural room graphs.

Pathfinding is deliberately puzzle-blind. Callers construct adjacency from
runtime-proven or compiled edges, then ask for a shortest action sequence. Any
blocked edge is reported back to puzzle/capability logic rather than solved here.
"""
from __future__ import annotations
from collections import deque


# Purpose: Return a shortest action path while preserving adjacency insertion order.
def bfs_actions(start: str, target: str, adjacency: dict[str, list[tuple[str, str]]]) -> list[str]:
    """Return a shortest action path while preserving adjacency insertion order."""
    if not start or not target or start == target:
        return []
    queue=deque([(start,[])])
    seen={start}
    while queue:
        node,path=queue.popleft()
        for nxt,action in adjacency.get(node,[]):
            if not nxt or nxt in seen:
                continue
            next_path=path+[action]
            if nxt==target:
                return next_path
            seen.add(nxt)
            queue.append((nxt,next_path))
    return []
