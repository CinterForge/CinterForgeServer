#!/usr/bin/env python3
"""Earthquake Boss: randomized global world-state transition."""
from __future__ import annotations
from dataclasses import dataclass
import re
from ...core.boss_runtime import BossAdvice, BossDefinition, BossRuntimeContext
from ...core.base import DeviceDefinition


@dataclass(frozen=True)
class RuntimeEarthquakeRule:
    name: str
    trigger_command: str
    trigger_baseline_index: int
    event_pattern: str
    wait_command: str = "wait"
    max_waits: int = 32


DEFINITION = DeviceDefinition(
    device_id='earthquake',
    name='Earthquake',
    kind='environment_device',
    aliases=('earthquake',),
    provides=('world_state_transition',),
    accepts=('timing',),
    evidence_policy="runtime",
    notes='Environmental world-state device that changes geography or access when the event occurs.',
)


RUNTIME_DEFINITION = BossDefinition(
    boss_id="earthquake",
    name="Earthquake",
    category="asynchronous_world_state",
    description="Random global world-state transition; hold dependent actions and wait until the quake/opened-path state is actually observed.",
    response_patterns=(
        r"\b(?:earthquake|great tremor|dungeon shakes violently|violent shaking)\b",
        r"\b(?:gaping cleft|cleft opens up)\b",
        r"\bgreat iron door is rusted shut\b",
    ),
)


def advise(context: BossRuntimeContext) -> BossAdvice | None:
    text = context.text
    detected = RUNTIME_DEFINITION.matches(command=context.command, response=text)
    if not detected and not context.active:
        return None
    activation_command = str(context.runtime_state.get("activation_command") or "").strip()
    if re.search(r"(?is)(?:earthquake|great tremor|dungeon shakes violently|violent shaking|gaping cleft|cleft opens up)", text):
        retry = activation_command if activation_command and activation_command.casefold() != "wait" else ""
        return BossAdvice(
            boss_id=RUNTIME_DEFINITION.boss_id,
            actions=((retry,) if retry else ()),
            resolved=True,
            reason_code="world_transition_observed",
            priority=98,
        )
    if re.search(r"(?is)great iron door is rusted shut", text) or context.active:
        return BossAdvice(
            boss_id=RUNTIME_DEFINITION.boss_id,
            actions=("wait",),
            repeatable_actions=("wait",),
            keep_active=True,
            reason_code="wait_for_world_transition",
            priority=98,
        )
    return BossAdvice(boss_id=RUNTIME_DEFINITION.boss_id, reason_code="earthquake_observed", priority=70)
