#!/usr/bin/env python3
"""Hooded Figure Boss: Zork III's non-lethal mercy combat lifecycle."""
from __future__ import annotations
from dataclasses import dataclass
import re
from ...core.boss_runtime import BossAdvice, BossDefinition, BossRuntimeContext
from .rogue import RuntimeCombatRule


@dataclass(frozen=True)
class RuntimeHoodedFigureRule(RuntimeCombatRule):
    name: str = "Hooded Figure"
    release_command: str = "take hood"
    release_pattern: str = (
        r"(?is)(?:"
        r"you\s+slowly\s+remove\s+the\s+hood.{0,900}(?:"
        r"sight\s+of\s+your\s+own\s+face|"
        r"body\s+of\s+your\s+hooded\s+opponent|"
        r"cloak\s+remains\s+on\s+the\s+ground"
        r")|"
        r"body\s+of\s+your\s+hooded\s+opponent.{0,240}(?:fades|cloak\s+remains)"
        r")"
    )


DEFINITION = BossDefinition(
    boss_id="hooded_figure",
    name="Hooded Figure",
    category="stateful_combat",
    description="Non-lethal staged combat: observe opponent wound bands, probe hood removal, resume after rejection, and release only after successful mercy/hood state.",
    response_patterns=(
        r"\bhooded figure\b",
        r"\bfigure appears to be badly hurt and defenseless\b",
        r"\bcloak remains on the ground\b",
    ),
    command_patterns=(r"^\s*(?:attack figure|take hood)\s*$",),
)

_RELEASED = RuntimeHoodedFigureRule(trigger_command="attack figure", attack_command="attack figure", victory_pattern="").release_pattern


def advise(context: BossRuntimeContext) -> BossAdvice | None:
    text = context.text
    detected_response = any(re.search(p, text, flags=re.IGNORECASE | re.MULTILINE) for p in DEFINITION.response_patterns)
    if not detected_response and not context.active:
        return None
    if re.search(_RELEASED, text, flags=re.IGNORECASE | re.MULTILINE):
        return BossAdvice(
            boss_id=DEFINITION.boss_id,
            actions=("take cloak",),
            resolved=True,
            reason_code="hood_release_observed",
            priority=100,
        )
    if re.search(r"(?is)figure\s+(?:appears\s+to\s+be\s+)?badly\s+(?:hurt|wounded)\s+and\s+(?:is\s+)?(?:defenseless|defenceless)", text):
        return BossAdvice(
            boss_id=DEFINITION.boss_id,
            actions=("take hood",),
            repeatable_actions=("take hood",),
            keep_active=True,
            reason_code="mercy_window",
            priority=100,
        )
    if re.search(r"(?is)cannot\s+get\s+close\s+enough.{0,100}remove\s+the\s+hood", text):
        return BossAdvice(
            boss_id=DEFINITION.boss_id,
            actions=("attack figure",),
            repeatable_actions=("attack figure",),
            keep_active=True,
            reason_code="hood_probe_rejected",
            priority=100,
        )
    return BossAdvice(
        boss_id=DEFINITION.boss_id,
        actions=("attack figure",),
        repeatable_actions=("attack figure",),
        keep_active=True,
        reason_code="continue_mercy_combat",
        priority=99,
    )
