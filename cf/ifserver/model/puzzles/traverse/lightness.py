#!/usr/bin/env python3
"""Lightness puzzle: temporarily suppress illumination when darkness is required."""
from __future__ import annotations

import re

from ..base import PuzzleAdvice, PuzzleDefinition, PuzzleRuntimeContext, clean_actions
from ...language.vocabulary import DARKNESS_REQUIRED_PHRASES


DEFINITION = PuzzleDefinition(
    puzzle_id="lightness",
    name="Lightness",
    category="Getting Past Things",
    description=(
        "Temporarily remove or extinguish portable illumination when observed world "
        "evidence proves that an action or traversal requires darkness."
    ),
)


def _requires_darkness(text: str) -> bool:
    folded = re.sub(r"\s+", " ", str(text or "")).strip().casefold()
    return bool(folded) and any(str(phrase).casefold() in folded for phrase in DARKNESS_REQUIRED_PHRASES)


def _is_light_suppression(command: str) -> bool:
    value = re.sub(r"\s+", " ", str(command or "")).strip().casefold()
    return bool(re.match(r"^(?:turn\s+off|switch\s+off|extinguish|douse|snuff|drop)\b", value))


def advise(context: PuzzleRuntimeContext) -> PuzzleAdvice | None:
    state = dict(context.runtime_state or {})
    facts = [dict(row) for row in context.facts if str(row.get("kind") or "").casefold() == "lightness"]
    fact = facts[0] if facts else {}
    active = bool(context.active or state.get("active"))
    command = re.sub(r"\s+", " ", str(context.command or "")).strip()
    response = str(context.response or "")

    source_room_id = str(fact.get("source_room_id") or state.get("source_room_id") or context.current_room_id or "").strip()
    blocked_action = str(fact.get("blocked_action") or state.get("blocked_action") or "").strip()
    light_name = str(fact.get("light_name") or state.get("light_name") or "").strip()
    phase = str(fact.get("phase") or state.get("phase") or "").strip()
    suppression_actions = clean_actions(tuple(str(v) for v in (fact.get("actions") or ()) if str(v).strip()))

    updates = {
        "source_room_id": source_room_id,
        "blocked_action": blocked_action,
        "light_name": light_name,
        "phase": phase,
    }

    # Direct parser/world evidence is the only thing allowed to create this
    # ownership from a live turn.  Merely carrying a lit lamp is never enough.
    if response and _requires_darkness(response):
        if command and not _is_light_suppression(command):
            updates["blocked_action"] = command
            blocked_action = command
        updates["active"] = True
        updates["phase"] = "darkness_required"
        return PuzzleAdvice(
            DEFINITION.puzzle_id,
            actions=suppression_actions,
            keep_active=True,
            reason_code="darkness_required",
            priority=98,
            state_updates=updates,
            reserved_devices=((light_name,) if light_name else ()),
        )

    # Once light has been suppressed, retry the exact action that positive
    # evidence told us was blocked by illumination.  Literal Darkness prose at
    # this point does not release ownership to the opposite Darkness Puzzle.
    if active and command and _is_light_suppression(command):
        updates["phase"] = "light_suppressed"
        actions = (blocked_action,) if blocked_action else ()
        return PuzzleAdvice(
            DEFINITION.puzzle_id,
            actions=actions,
            keep_active=True,
            reason_code="retry_without_light",
            priority=99,
            state_updates=updates,
            reserved_devices=((light_name,) if light_name else ()),
        )

    # The previously blocked action succeeding without another explicit
    # requires-darkness refusal proves that the Lightness obligation is done.
    if active and blocked_action and command.casefold() == blocked_action.casefold() and response and not _requires_darkness(response):
        updates["phase"] = "traversed"
        return PuzzleAdvice(
            DEFINITION.puzzle_id,
            resolved=True,
            reason_code="dark_required_action_succeeded",
            priority=99,
            state_updates=updates,
        )

    if fact:
        updates["active"] = True
        if suppression_actions:
            return PuzzleAdvice(
                DEFINITION.puzzle_id,
                actions=suppression_actions,
                keep_active=True,
                reason_code=str(fact.get("reason_code") or "suppress_light"),
                priority=98,
                state_updates=updates,
                reserved_devices=((light_name,) if light_name else ()),
            )
        if blocked_action:
            return PuzzleAdvice(
                DEFINITION.puzzle_id,
                actions=(blocked_action,),
                keep_active=True,
                reason_code="retry_without_light",
                priority=98,
                state_updates=updates,
                reserved_devices=((light_name,) if light_name else ()),
            )

    if active:
        return PuzzleAdvice(
            DEFINITION.puzzle_id,
            keep_active=True,
            reason_code="darkness_required",
            priority=98,
            state_updates=updates,
            reserved_devices=((light_name,) if light_name else ()),
        )
    return None
