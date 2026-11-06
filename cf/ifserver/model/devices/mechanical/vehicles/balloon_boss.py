#!/usr/bin/env python3
"""Balloon Boss: turn-driven altitude, landing, anchoring, and departure."""
from __future__ import annotations
from dataclasses import dataclass
from ...core.boss_runtime import BossAdvice, BossDefinition, BossRuntimeContext


@dataclass(frozen=True)
class RuntimeBalloonRule:
    name: str
    start_baseline_index: int
    target_room_pattern: str
    land_command: str = "land"
    wait_command: str = "wait"
    max_waits: int = 16


DEFINITION = BossDefinition(
    boss_id="balloon",
    name="Balloon",
    category="turn_driven_vehicle",
    description="Wind/turn-driven balloon altitude and position; wait by observed location, land, anchor, and depart safely.",
    response_patterns=(r"\bballoon\b", r"\bbasket\b.{0,180}\b(?:rise|rises|rising|descend|descends|ledge|volcano)\b"),
)


def advise(context: BossRuntimeContext) -> BossAdvice | None:
    if not DEFINITION.matches(command=context.command, response=context.text) and not context.active:
        return None
    candidates = context.candidates_matching(r"\b(?:land|anchor|hook|wire|balloon|basket|wait)\b")
    if candidates:
        return BossAdvice(
            boss_id=DEFINITION.boss_id,
            actions=candidates[:5],
            repeatable_actions=tuple(a for a in candidates[:5] if a.casefold() == "wait"),
            keep_active=True,
            reason_code="balloon_state_control",
            priority=80,
        )
    return BossAdvice(
        boss_id=DEFINITION.boss_id,
        actions=("wait",),
        repeatable_actions=("wait",),
        keep_active=True,
        reason_code="advance_balloon_position",
        priority=76,
    )
