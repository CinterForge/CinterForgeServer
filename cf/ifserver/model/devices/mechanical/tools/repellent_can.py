#!/usr/bin/env python3
"""Dungeon-master Device: Repellent Can."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='repellent_can',
    name='Repellent Can',
    kind='container_tool',
    aliases=('can', 'can of grue repellent'),
    provides=('protection',),
    accepts=('spray',),
    requires=(),
    relationships=(DeviceRelationship('protection', 'player', 'provides', 'spray repellent on me', 'Zork III validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
