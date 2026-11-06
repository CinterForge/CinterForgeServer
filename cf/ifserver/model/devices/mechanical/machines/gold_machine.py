#!/usr/bin/env python3
"""Dungeon-master Device: Golden Machine / Temporizer."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='gold_machine',
    name='Golden Machine / Temporizer',
    kind='transport_machine',
    aliases=('gold machine', 'golden machine', 'temporizer'),
    provides=('transport', 'transformation'),
    accepts=('selection', 'actuation', 'positioning', 'player'),
    requires=(),
    relationships=(DeviceRelationship('transport', 'player', 'provides', 'turn dial to {value}; sit on seat; push button', 'Zork III validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
