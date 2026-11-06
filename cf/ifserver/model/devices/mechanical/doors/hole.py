#!/usr/bin/env python3
"""Dungeon-master Device: Hole."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='hole',
    name='Hole',
    kind='placement_target',
    aliases=('hole',),
    provides=('containment',),
    accepts=('brick', 'weight'),
    requires=(),
    relationships=(DeviceRelationship('containment', 'brick', 'accepts', 'put brick in hole', 'Zork II validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
