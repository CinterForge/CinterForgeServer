#!/usr/bin/env python3
"""Old Man Boss: asynchronous actor whose arrival gates later commands."""
from __future__ import annotations
from dataclasses import dataclass
import re
from ...core.boss_runtime import BossAdvice, BossDefinition, BossRuntimeContext
from ...core.base import DeviceDefinition, DeviceRelationship


@dataclass(frozen=True)
class RuntimeOldManRule:
    name: str
    trigger_command: str
    absent_pattern: str
    presence_pattern: str
    probe_commands: tuple[str, ...] = ("sw", "ne")
    max_waits: int = 32


DEFINITION = DeviceDefinition(
    device_id='old_man',
    name='Old Man',
    kind='creature',
    aliases=('old man', 'man'),
    provides=('access',),
    accepts=('pacify', 'food'),
    requires=(),
    relationships=(DeviceRelationship('pacify', 'bread', 'accepts', 'give bread to man', 'Zork III validated transcript'),),
    evidence_policy='runtime',
    notes='Asynchronous Zork III actor; dependent commands probe the Engravings Room entrance cycle until his observed arrival.',
)

RUNTIME_DEFINITION = BossDefinition(
    boss_id='old_man',
    name='Old Man',
    category='asynchronous_actor',
    description='Own parser input while a required actor has not arrived; release only after presence is observed.',
    response_patterns=(r"\bold man\b", r"\bman (?:appears|arrives|is here)\b"),
)


def advise(context: BossRuntimeContext) -> BossAdvice | None:
    text = context.text
    if re.search(r"(?is)\b(?:old man|man appears|man arrives)\b", text):
        return BossAdvice(boss_id='old_man', resolved=True, reason_code='actor_present', priority=96)
    if context.active:
        return BossAdvice(boss_id='old_man', actions=('sw', 'ne'), repeatable_actions=('sw', 'ne'), keep_active=True, reason_code='wait_for_actor', priority=96)
    return None
