#!/usr/bin/env python3
"""Dungeon-master Device: Dungeon Master."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='master',
    name='Dungeon Master',
    kind='creature_helper',
    aliases=('master', 'dungeon master'),
    provides=('actuation', 'coordination'),
    accepts=('command',),
    requires=(),
    relationships=(DeviceRelationship('coordination', 'final controls', 'provides', 'master, turn dial/push button', 'Zork III validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
