#!/usr/bin/env python3
"""Dungeon-master Device: Colored Sphere Stands."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='colored_stands',
    name='Colored Sphere Stands',
    kind='placement_target',
    aliases=('diamond stand', 'ruby stand', 'sapphire stand', 'stand'),
    provides=('placement_target',),
    accepts=('placement', 'sphere'),
    requires=(),
    relationships=(DeviceRelationship('placement', 'sphere', 'accepts', 'put {sphere} on {stand}', 'Zork II validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
