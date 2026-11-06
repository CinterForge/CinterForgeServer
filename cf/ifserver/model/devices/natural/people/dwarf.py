#!/usr/bin/env python3
"""Dwarf Boss: stochastic hostile appearances and projectile attacks."""
from __future__ import annotations
from ...core.boss_runtime import BossAdvice, BossDefinition, BossRuntimeContext

DEFINITION = BossDefinition(
    boss_id="dwarf",
    name="Dwarf",
    category="actor_combat",
    description="Random hostile actor appearances/attacks that may require an immediate counterattack and weapon recovery.",
    response_patterns=(
        r"\b(?:threatening\s+)?(?:little\s+)?dwarf\b.{0,180}\b(?:throws?|knife|axe)\b",
        r"\bdwarf\b.{0,180}\b(?:attacks?|misses?|hits?|killed)\b",
    ),
)


def advise(context: BossRuntimeContext) -> BossAdvice | None:
    text = context.text
    if not DEFINITION.matches(command=context.command, response=text) and not context.active:
        return None
    lowered_inventory = " ".join(context.inventory).casefold()
    lowered_text = text.casefold()
    if any(token in lowered_text for token in ("dwarf is dead", "dwarf vanishes", "dwarf disappears")):
        recovery = () if "axe" in lowered_inventory else (("get axe",) if "axe" in lowered_text else ())
        return BossAdvice(
            boss_id=DEFINITION.boss_id, actions=recovery, resolved=True,
            reason_code="dwarf_gone", priority=96,
        )
    if "axe" in lowered_inventory:
        return BossAdvice(
            boss_id=DEFINITION.boss_id,
            actions=("throw axe at dwarf",),
            repeatable_actions=("throw axe at dwarf",),
            keep_active=True,
            reason_code="hostile_dwarf_counterattack",
            priority=95,
        )
    if "axe" in lowered_text:
        return BossAdvice(
            boss_id=DEFINITION.boss_id,
            actions=("get axe",),
            keep_active=True,
            reason_code="recover_axe",
            priority=92,
        )
    return BossAdvice(boss_id=DEFINITION.boss_id, keep_active=True, reason_code="dwarf_present", priority=80)
