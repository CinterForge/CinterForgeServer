#!/usr/bin/env python3
"""Dungeon-master Device: Pentagram."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='pentagram',
    name='Pentagram',
    kind='placement_target',
    aliases=('pentagram',),
    provides=('placement_target', 'ritual'),
    accepts=('placement', 'sphere'),
    requires=(),
    relationships=(DeviceRelationship('placement', 'black sphere', 'accepts', 'put black sphere in pentagram', 'Zork II validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
