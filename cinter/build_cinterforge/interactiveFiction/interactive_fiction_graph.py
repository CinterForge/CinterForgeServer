#!/usr/bin/env python3
"""Compatibility forwarding module for the modular Interactive Fiction engine.

The implementation now lives under ``cinter/ifplayer``. Compatibility loading uses
:mod:`importlib` so older build callers can continue to mirror the public entry module.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
import importlib as _importlib

_public = _importlib.import_module("cinter.ifplayer.main")
PIPELINE_REVISION = _public.PIPELINE_REVISION
build_canonical_if_graph = _public.build_canonical_if_graph
enrich_zstructure_from_traversal = _public.enrich_zstructure_from_traversal
static_zmachine_graph = _public.static_zmachine_graph
traverse_zmachine = _public.traverse_zmachine

__all__ = [
    "PIPELINE_REVISION", "build_canonical_if_graph",
    "enrich_zstructure_from_traversal", "static_zmachine_graph", "traverse_zmachine",
]
