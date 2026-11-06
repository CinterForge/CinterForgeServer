#!/usr/bin/env python3
"""Dungeon-master Device: Movable Wall."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='wall_panel',
    name='Movable Wall',
    kind='world_device',
    aliases=('wall', 'yellow wall', 'mahogany wall', 'white wall', 'pine wall'),
    provides=('movement', 'state_change'),
    accepts=('force',),
    requires=(),
    relationships=(DeviceRelationship('movement', 'maze configuration', 'provides', 'push {wall}', 'Zork III validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
