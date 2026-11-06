#!/usr/bin/env python3
"""Bank Boss: inventory-capacity planning and safe staging."""
from __future__ import annotations
from dataclasses import dataclass
from ...core.boss_runtime import BossAdvice, BossDefinition, BossRuntimeContext
from ...core.base import DeviceDefinition


@dataclass(frozen=True)
class RuntimeBankRule:
    name: str
    trigger_command: str = ""
    trigger_baseline_index: int = 0
    stage_commands: tuple[str, ...] = ()
    capacity_failure_pattern: str = ""
    capacity_command_pattern: str = ""
    recovery_room_pattern: str = ""
    recovery_commands: tuple[str, ...] = ()


DEFINITION = DeviceDefinition(
    device_id='bank',
    name='Bank',
    kind='container_bank',
    aliases=('bank',),
    provides=('bank', 'containment'),
    accepts=('treasure', 'inventory'),
    evidence_policy="runtime",
    notes='Reusable staging/storage device for inventory-capacity planning and safe multi-trip retrieval.',
)


RUNTIME_DEFINITION = BossDefinition(
    boss_id="bank",
    name="Bank",
    category="inventory_planning",
    description="Inventory-capacity/staging mechanic: deposit safe load, split work into feasible batches, make multiple trips, and retrieve staged objects later.",
    response_patterns=(
        r"\b(?:carrying|carry|load|hands?)\b.{0,180}\b(?:too much|too many|full|can't|cannot)\b",
        r"\b(?:too much|too many)\b.{0,120}\b(?:carry|carrying|holding|load|things?)\b",
        r"\bholding too many things\b",
    ),
)


def advise(context: BossRuntimeContext) -> BossAdvice | None:
    if not RUNTIME_DEFINITION.matches(command=context.command, response=context.text) and not context.active:
        return None
    # Never invent which object is safe to stage. Let the semantic candidate
    # generator supply DROP/PUT actions grounded in current inventory/room data.
    candidates = context.candidates_matching(r"^\s*(?:drop|put|leave|deposit)\b")
    return BossAdvice(
        boss_id=RUNTIME_DEFINITION.boss_id,
        actions=candidates[:6],
        keep_active=bool(candidates),
        reason_code="inventory_staging_needed",
        priority=81,
    )
