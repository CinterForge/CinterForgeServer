#!/usr/bin/env python3
"""Darkness puzzle: acquire, prepare, and use portable illumination before retrying a dark edge."""
from __future__ import annotations

import re
from ..base import PuzzleAdvice, PuzzleDefinition, PuzzleRuntimeContext, clean_actions
from ...devices.core.capabilities import LIGHT

DEFINITION = PuzzleDefinition(
    puzzle_id="darkness",
    name="Too Dark",
    category="Getting Past Things",
    description="Recover from a darkness-blocked traversal by acquiring and preparing a portable light source, then retry the blocked edge.",
    required_capabilities=(LIGHT,),
)

_DARK_PATTERNS = (
    r"\bdarkness\b",
    r"\bpitch dark\b",
    r"\btoo dark\b",
    r"\bcan't see a thing\b",
    r"\bcannot see a thing\b",
    r"\bit is dark\b",
    r"\bit's dark\b",
)
_POSITIVE_LIGHT_PATTERNS = (
    r"\b(?:lamp|lantern|torch|light|candle)\b.{0,80}\b(?:on|lit|lighted|burning|glowing)\b",
    r"\b(?:turn|switch)(?:ed)? on\b",
    r"\b(?:light|lit|ignite|ignited)\b",
)


def _is_dark(text: str) -> bool:
    return any(re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE | re.DOTALL) for pattern in _DARK_PATTERNS)


def advise(context: PuzzleRuntimeContext) -> PuzzleAdvice | None:
    state = dict(context.runtime_state or {})
    facts = [dict(row) for row in context.facts if str(row.get("kind") or "") == "darkness"]
    fact = facts[0] if facts else {}

    active = bool(context.active or state.get("active"))
    command = re.sub(r"\s+", " ", context.command).strip()
    response = str(context.response or "")
    dark_response = _is_dark(response)

    blocked_action = str(fact.get("blocked_action") or state.get("blocked_action") or "").strip()
    source_room_id = str(fact.get("source_room_id") or state.get("source_room_id") or "").strip()
    light_name = str(fact.get("light_name") or state.get("light_name") or "").strip()
    phase = str(fact.get("phase") or state.get("phase") or "").strip()
    actions = clean_actions(tuple(str(v) for v in (fact.get("actions") or ()) if str(v).strip()))

    updates = {
        "source_room_id": source_room_id,
        "blocked_action": blocked_action,
        "light_name": light_name,
        "phase": phase,
    }

    # Once the exact formerly-dark traversal succeeds, release ownership.
    if active and blocked_action and command.casefold() == blocked_action.casefold() and response and not dark_response:
        updates["phase"] = "traversed"
        return PuzzleAdvice(
            DEFINITION.puzzle_id,
            resolved=True,
            reason_code="dark_edge_traversed",
            state_updates=updates,
            priority=97,
        )

    # A failed retry proves that illumination is still not ready. Keep the
    # obligation alive; the next scheduler context will provide the current
    # acquisition/activation/return action derived from shared capability data.
    if dark_response:
        updates["active"] = True
        updates["phase"] = "darkness_observed"
        return PuzzleAdvice(
            DEFINITION.puzzle_id,
            keep_active=True,
            reason_code="darkness_observed",
            state_updates=updates,
            priority=96,
            reserved_devices=((light_name,) if light_name else ()),
        )

    # Runtime evidence that a light command succeeded is useful state, but the
    # puzzle is not solved until the blocked movement itself succeeds.
    if active and response and any(re.search(pattern, response, flags=re.IGNORECASE | re.DOTALL) for pattern in _POSITIVE_LIGHT_PATTERNS):
        updates["phase"] = "light_ready"
        if blocked_action and not actions:
            actions = (blocked_action,)
        return PuzzleAdvice(
            DEFINITION.puzzle_id,
            actions=actions,
            keep_active=True,
            reason_code="light_activation_observed",
            state_updates=updates,
            priority=96,
            reserved_devices=((light_name,) if light_name else ()),
        )

    if fact:
        updates["active"] = True
        if actions:
            return PuzzleAdvice(
                DEFINITION.puzzle_id,
                actions=actions,
                keep_active=True,
                reason_code=str(fact.get("reason_code") or "recover_from_darkness"),
                state_updates=updates,
                priority=95,
                reserved_devices=((light_name,) if light_name else ()),
            )
        # Preserve the obligation while normal pathfinding travels toward a
        # known light source/dependency. The traversal layer supplies the route.
        return PuzzleAdvice(
            DEFINITION.puzzle_id,
            keep_active=True,
            reason_code=str(fact.get("reason_code") or "light_capability_required"),
            state_updates=updates,
            priority=45,
            reserved_devices=((light_name,) if light_name else ()),
        )

    if active:
        return PuzzleAdvice(
            DEFINITION.puzzle_id,
            keep_active=True,
            reason_code="light_capability_required",
            state_updates=updates,
            priority=40,
            reserved_devices=((light_name,) if light_name else ()),
        )
    return None
