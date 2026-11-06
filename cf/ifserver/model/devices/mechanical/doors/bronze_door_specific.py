#!/usr/bin/env python3
"""Dungeon-master Device: Bronze Door."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='bronze_door_specific',
    name='Bronze Door',
    kind='lockable_boundary',
    aliases=('bronze door',),
    provides=('access',),
    accepts=('unlock', 'open'),
    requires=(),
    relationships=(DeviceRelationship('unlock', 'key', 'accepts', 'unlock bronze door with key', 'Zork III validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
