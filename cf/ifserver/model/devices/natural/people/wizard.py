#!/usr/bin/env python3
"""Wizard Boss: asynchronous spell/effect lifecycle including Magical Fence."""
from __future__ import annotations
from dataclasses import dataclass
import re
from ...core.boss_runtime import BossAdvice, BossDefinition, BossRuntimeContext


@dataclass(frozen=True)
class RuntimeWizardRule:
    name: str
    activation_pattern: str = ""
    expiration_pattern: str = ""
    effect_pattern: str = ""
    wait_command: str = "wait"
    max_waits: int = 16
    release_after_max_waits: bool = False
    retry_failed_baseline: bool = False


DEFINITION = BossDefinition(
    boss_id="wizard",
    name="Wizard",
    category="asynchronous_world_state",
    description="Antagonist spell lifecycle; temporary effects own parser input until observed expiration/recovery, including Magical Fence.",
    response_patterns=(
        r"\bWizard\b",
        r"\b(?:Feeble|Fear|Freeze|Ferment|Fierce|Float|Fall|Fence)\b",
        r"\binvisible fence of magical force\b",
    ),
)

_TEMPORARY_EFFECT = re.compile(
    r"(?is)(?:invisible fence of magical force|wizard.{0,180}\b(?:feeble|fear|freeze|ferment|fierce|float|fall)\b|\b(?:floating|frozen|feeble)\b)"
)
_EXPIRATION = re.compile(r"(?is)(?:spell.{0,120}(?:wears off|ends|expires)|no longer|fence.{0,120}(?:vanishes|disappears))")


def advise(context: BossRuntimeContext) -> BossAdvice | None:
    text = context.text
    detected = DEFINITION.matches(command=context.command, response=text)
    if not detected and not context.active:
        return None
    if _EXPIRATION.search(text):
        return BossAdvice(boss_id=DEFINITION.boss_id, resolved=True, reason_code="spell_expired", priority=84)
    if context.active or _TEMPORARY_EFFECT.search(text):
        return BossAdvice(
            boss_id=DEFINITION.boss_id,
            actions=("wait",),
            repeatable_actions=("wait",),
            keep_active=True,
            reason_code="wait_out_temporary_spell",
            priority=84,
        )
    return BossAdvice(boss_id=DEFINITION.boss_id, reason_code="wizard_observed", priority=60)
