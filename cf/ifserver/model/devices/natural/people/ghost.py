#!/usr/bin/env python3
"""Ghost Boss: elusive objects that require state-aware acquisition recovery."""
from __future__ import annotations
from dataclasses import dataclass
import re
from ...core.boss_runtime import BossAdvice, BossDefinition, BossRuntimeContext


@dataclass(frozen=True)
class RuntimeGhostRule:
    name: str
    trigger_baseline_index: int
    trigger_command: str
    success_pattern: str
    retry_command: str
    release_context_pattern: str = ""
    recovery_responses: tuple[tuple[str, str], ...] = ()
    post_success_command: str | None = None
    suppress_baseline_count: int = 1
    max_attempts: int = 16


DEFINITION = BossDefinition(
    boss_id="ghost",
    name="Ghost",
    category="stochastic_action",
    description="Elusive-object acquisition: park the plan, pursue or reposition when the object slips away, retry TAKE, and resume only after possession is observed.",
    response_patterns=(
        r"\b(?:yours for a moment|drops? from your grasp|slips? from your grasp)\b",
    ),
    command_patterns=(r"^\s*(?:get|take)\b",),
)


def advise(context: BossRuntimeContext) -> BossAdvice | None:
    text = context.text
    stochastic_failure = any(
        re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
        for pattern in DEFINITION.response_patterns
    )
    if not stochastic_failure and not context.active:
        return None
    if re.search(r"(?im)^\s*Taken\.\s*$", str(context.response or "")):
        return BossAdvice(boss_id=DEFINITION.boss_id, resolved=True, reason_code="acquisition_succeeded", priority=93)
    if context.has(r"(?im)^\s*On the Lake\s*$"):
        return BossAdvice(
            boss_id=DEFINITION.boss_id,
            actions=("dive",),
            repeatable_actions=("dive",),
            keep_active=True,
            reason_code="recover_acquisition_position",
            priority=93,
        )
    activation_command = str(context.runtime_state.get("activation_command") or context.command or "").strip()
    if re.match(r"(?i)^\s*(?:get|take)\b", activation_command):
        return BossAdvice(
            boss_id=DEFINITION.boss_id,
            actions=(activation_command,),
            repeatable_actions=(activation_command,),
            keep_active=True,
            reason_code="retry_stochastic_acquisition",
            priority=92,
        )
    return BossAdvice(boss_id=DEFINITION.boss_id, keep_active=True, reason_code="acquisition_pending", priority=90)
