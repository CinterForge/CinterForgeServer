#!/usr/bin/env python3
# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Provides the single public entry point for the CinterForge Interactive Fiction subsystem.
# It deliberately exposes only the stable graph/traversal API needed by callers outside cinter.ifserver.
# Internal package organization can therefore evolve without forcing unrelated CinterServer code to change imports.
# =============================================================================

"""Public entry point for all CinterForge Interactive Fiction graph work.

External build/update code imports only this module.  Internal implementation is
split across logical model packages plus :mod:`engine`; keeping this boundary
stable lets the IF subsystem continue to evolve without leaking internal module
layout into the rest of CinterForge.
"""
from __future__ import annotations

from .model.devices.core.boss_runtime import BossRuntimeContext
from .model.devices.core.boss_registry import BOSS_DEFINITIONS, advise_bosses, detect_bosses, get_boss_definition
from .model.puzzles import PUZZLE_DEFINITIONS, PuzzleRuntimeContext, advise_puzzles, get_puzzle_definition

from .engine import (
    PIPELINE_REVISION,
    build_canonical_if_graph,
    prepare_canonical_if_graph,
    publish_verified_replay_atlas,
    enrich_zstructure_from_traversal,
    static_zmachine_graph,
    traverse_zmachine,
)

__all__ = [
    "BOSS_DEFINITIONS",
    "BossRuntimeContext",
    "advise_bosses",
    "detect_bosses",
    "get_boss_definition",
    "PUZZLE_DEFINITIONS",
    "PuzzleRuntimeContext",
    "advise_puzzles",
    "get_puzzle_definition",
    "PIPELINE_REVISION",
    "build_canonical_if_graph",
    "prepare_canonical_if_graph",
    "publish_verified_replay_atlas",
    "enrich_zstructure_from_traversal",
    "static_zmachine_graph",
    "traverse_zmachine",
]
