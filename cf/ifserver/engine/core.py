#!/usr/bin/env python3
# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Assembles the physically separated Interactive Fiction engine source files into one shared runtime namespace.
# The ordered loader preserves the definition-order and shared-state behavior of the historical monolithic engine.
# Changing part order is an architectural change and must be tested against real traversal/resume behavior.
# =============================================================================

"""Shared-namespace loader for the refactored Interactive Fiction engine.

The historical engine was one very large module whose functions intentionally
share orchestration state.  The subsystem sources are executed in original
definition order into this one namespace, preserving those semantics while
keeping the implementation physically separated by responsibility.
"""
from __future__ import annotations

from pathlib import Path as _LoaderPath

_PARTS = ['prelude.py', 'zmachine.py', 'runtime_probe.py', 'navigation.py', 'objects.py', 'semantics.py', 'catalog.py', 'visualization.py', 'failures.py', 'traversal.py', 'source_topology.py', 'map_output.py']

# Purpose: Load subsystems.
def _load_subsystems() -> None:
    """Handle load subsystems for this stage of the Interactive Fiction pipeline."""
    root = _LoaderPath(__file__).resolve().parent
    namespace = globals()
    for part in _PARTS:
        path = root / part
        source = path.read_text(encoding="utf-8")
        exec(compile(source, str(path), "exec"), namespace, namespace)

_load_subsystems()
del _load_subsystems
