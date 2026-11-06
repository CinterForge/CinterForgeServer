#!/usr/bin/env python3
"""Dungeon-master Device: Sphere."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='sphere',
    name='Sphere',
    kind='placement_key',
    aliases=('sphere', 'red sphere', 'blue sphere', 'clear sphere', 'black sphere'),
    provides=('placement', 'vision'),
    accepts=('stand', 'pentagram'),
    requires=(),
    relationships=(DeviceRelationship('placement', 'matching stand', 'provides', 'put sphere on stand', 'Zork II validated transcript'), DeviceRelationship('placement', 'pentagram', 'provides', 'put black sphere in pentagram', 'Zork II validated transcript')),
    evidence_policy='relationship',
    notes='',
)
