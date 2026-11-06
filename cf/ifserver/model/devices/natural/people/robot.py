#!/usr/bin/env python3
"""Robot Boss: autonomous helper actions that mutate navigation/world state."""
from __future__ import annotations
from dataclasses import dataclass
from ...core.boss_runtime import BossAdvice, BossDefinition, BossRuntimeContext


@dataclass(frozen=True)
class RuntimeRobotRule:
    trigger_command: str
    target_room_pattern: str
    retry_command: str
    return_commands: tuple[tuple[str, str], ...]
    trigger_baseline_index: int | None = None
    trigger_room_pattern: str = ""
    hub_room_pattern: str = ""
    max_attempts: int = 64


DEFINITION = BossDefinition(
    boss_id="robot",
    name="Robot",
    category="autonomous_agent",
    description="Autonomous/helper actions mutate machinery or navigation state; observe resulting state and retry from a known hub when needed.",
    response_patterns=(r"\brobot\b", r"\btriangular button\b"),
)


def advise(context: BossRuntimeContext) -> BossAdvice | None:
    if not DEFINITION.matches(command=context.command, response=context.text) and not context.active:
        return None
    candidates = context.candidates_matching(r"\b(?:robot|button)\b")
    return BossAdvice(
        boss_id=DEFINITION.boss_id,
        actions=candidates[:4],
        keep_active=False,
        reason_code="autonomous_helper_local_actions",
        priority=72,
    )
