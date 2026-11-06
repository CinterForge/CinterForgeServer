#!/usr/bin/env python3
"""Shared primitives for deterministic Interactive Fiction puzzle mechanics."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping
from ..devices.core.base import DeviceProfile, DeviceRequirement
from ..devices.registry import relationship_actions

@dataclass(frozen=True)
class PuzzleDefinition:
    puzzle_id: str
    name: str
    category: str
    description: str
    required_capabilities: tuple[str, ...] = ()
    device_requirements: tuple[DeviceRequirement, ...] = ()
    evidence: tuple[str, ...] = ()

@dataclass(frozen=True)
class PuzzleRuntimeContext:
    command: str = ""
    response: str = ""
    observation: str = ""
    current_room_id: str = ""
    inventory: tuple[str, ...] = ()
    candidate_actions: tuple[str, ...] = ()
    facts: tuple[Mapping[str, Any], ...] = ()
    devices: tuple[DeviceProfile, ...] = ()
    active: bool = False
    runtime_state: Mapping[str, Any] = field(default_factory=dict)
    @property
    def text(self) -> str:
        return "\n".join(v for v in (self.response, self.observation) if v)
    def has(self, pattern: str) -> bool:
        return bool(re.search(pattern, self.text, flags=re.IGNORECASE | re.MULTILINE | re.DOTALL))

@dataclass(frozen=True)
class PuzzleAdvice:
    puzzle_id: str
    actions: tuple[str, ...] = ()
    keep_active: bool = False
    resolved: bool = False
    reason_code: str = ""
    priority: int = 50
    state_updates: Mapping[str, Any] = field(default_factory=dict)
    # Devices named here are owned by this active Puzzle lifecycle. Generic
    # exploration/local-service must not consume, drop, give, or otherwise
    # manipulate them unless the Puzzle itself selected that command. TAKE/GET
    # remains allowed so the solver can acquire a missing prerequisite.
    reserved_devices: tuple[str, ...] = ()

def clean_actions(actions):
    out=[]; seen=set()
    for value in actions:
        action=re.sub(r"\s+", " ", str(value or "")).strip(); key=action.casefold()
        if action and key not in seen:
            seen.add(key); out.append(action)
    return tuple(out)

def advise_from_fact(definition: PuzzleDefinition, context: PuzzleRuntimeContext) -> PuzzleAdvice | None:
    """Generic deterministic ownership for declarative puzzle modules.

    Discovery/traversal publishes a fact with ``kind == puzzle_id`` and an
    evidence-derived ordered action list.  The puzzle then owns those actions
    until the fact reports resolved.  This keeps source modules explicit while
    refusing to manufacture title-specific commands from noun names alone.
    """
    facts=[dict(f) for f in context.facts if str(f.get("kind") or "").casefold()==definition.puzzle_id]
    fact=facts[0] if facts else {}
    if not fact and not context.active:
        return None
    resolved=bool(fact.get("resolved"))
    actions=clean_actions(tuple(str(v) for v in (fact.get("actions") or ()) if str(v).strip()))
    # If discovery has identified the puzzle/target but has not already supplied
    # an exact action list, ask the explicit Device cards for evidence-backed
    # command shapes.  This is the key Puzzle -> Device handoff: Puzzles declare
    # requirements; Devices own the concrete relationships.
    if not actions and not resolved and context.devices:
        target=str(fact.get("capability_target") if "capability_target" in fact else (fact.get("target") or fact.get("blocker") or fact.get("blocks") or "")).strip()
        required=list(definition.required_capabilities)
        required.extend(req.capability for req in definition.device_requirements)
        derived=[]
        for capability in dict.fromkeys(str(v) for v in required if str(v)):
            derived.extend(relationship_actions(
                context.devices, capability, target=target, inventory=context.inventory
            ))
        actions=clean_actions(derived)
    updates=dict(context.runtime_state or {}); updates.update(dict(fact.get("state_updates") or {}))
    reserved_devices = clean_actions(tuple(
        str(v) for v in (fact.get("reserved_devices") or ()) if str(v).strip()
    ))
    return PuzzleAdvice(
        definition.puzzle_id, actions=actions, keep_active=not resolved,
        resolved=resolved,
        reason_code=str(fact.get("reason_code") or ("resolved" if resolved else "device_requirements_pending")),
        priority=int(fact.get("priority") or 70), state_updates=updates,
        reserved_devices=reserved_devices,
    )
