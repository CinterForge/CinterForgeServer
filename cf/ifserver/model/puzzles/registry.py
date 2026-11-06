#!/usr/bin/env python3
"""Registry for shared deterministic Interactive Fiction puzzle mechanics.

Puzzle Cards fall through automatically: adding a module with ``DEFINITION`` and
``advise`` is enough to register it.  Traversal never needs another hand-edited
import list when a reusable deterministic mechanic is added.
"""
from __future__ import annotations

import importlib
from pathlib import Path

from .base import PuzzleAdvice, PuzzleDefinition, PuzzleRuntimeContext, clean_actions


def _discover_puzzle_modules():
    package = __package__ or "cinter.ifserver.model.puzzles"
    ignored = {"__init__", "base", "registry"}
    rows = []
    root = Path(__file__).parent
    for path in sorted(root.rglob("*.py"), key=lambda value: str(value.relative_to(root)).casefold()):
        name = path.stem
        if name in ignored or name.startswith("_"):
            continue
        relative = path.relative_to(root).with_suffix("")
        module_name = ".".join(relative.parts)
        module = importlib.import_module(f"{package}.{module_name}")
        if getattr(module, "DEFINITION", None) is None or not callable(getattr(module, "advise", None)):
            continue
        rows.append(module)
    return tuple(rows)


PUZZLE_MODULES = _discover_puzzle_modules()
PUZZLE_DEFINITIONS = tuple(module.DEFINITION for module in PUZZLE_MODULES)
_PUZZLE_BY_ID = {d.puzzle_id: d for d in PUZZLE_DEFINITIONS}


def get_puzzle_definition(puzzle_id: str) -> PuzzleDefinition | None:
    return _PUZZLE_BY_ID.get(str(puzzle_id or "").strip().casefold())


def advise_puzzles(context: PuzzleRuntimeContext, *, active_puzzle_ids: tuple[str, ...] = ()) -> tuple[PuzzleAdvice, ...]:
    rows: list[PuzzleAdvice] = []
    active_set = {str(value).strip().casefold() for value in active_puzzle_ids if str(value).strip()}
    fact_kinds = {str(f.get("kind") or "").strip().casefold() for f in context.facts}
    for module in PUZZLE_MODULES:
        pid = str(module.DEFINITION.puzzle_id).strip().casefold()
        active = pid in active_set
        if not active and pid not in fact_kinds:
            continue
        state = context.runtime_state.get(pid, {}) if isinstance(context.runtime_state.get(pid), dict) else {}
        advice = module.advise(PuzzleRuntimeContext(
            command=context.command, response=context.response, observation=context.observation,
            current_room_id=context.current_room_id, inventory=context.inventory,
            candidate_actions=context.candidate_actions, facts=context.facts, devices=context.devices,
            active=active, runtime_state=state,
        ))
        if advice is not None:
            rows.append(PuzzleAdvice(
                advice.puzzle_id, clean_actions(list(advice.actions)), bool(advice.keep_active),
                bool(advice.resolved), str(advice.reason_code or ""), int(advice.priority),
                dict(advice.state_updates or {}),
                tuple(str(value).strip() for value in getattr(advice, "reserved_devices", ()) if str(value).strip()),
            ))
    rows.sort(key=lambda r: (-r.priority, r.puzzle_id))
    return tuple(rows)
