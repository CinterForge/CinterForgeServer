#!/usr/bin/env python3
"""Dungeon-master Device: Thief."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='thief_device',
    name='Thief',
    kind='creature',
    aliases=('thief',),
    provides=('relocate', 'steal'),
    accepts=('payment', 'pacify', 'combat'),
    requires=(),
    relationships=(DeviceRelationship('payment', 'egg', 'accepts', 'give egg to thief', 'Zork I validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='Reactive theft/combat lifecycle remains owned by the Thief Boss; this Device profile exposes deterministic exchange relationships.',
)
