#!/usr/bin/env python3
"""Dungeon-master Device: Water."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='water',
    name='Water',
    kind='liquid_power_source',
    aliases=('water',),
    provides=('growth', 'power'),
    accepts=('container', 'plant', 'bucket'),
    requires=(),
    relationships=(DeviceRelationship('growth', 'plant', 'powers', 'water {target}', 'CCA validated transcript'), DeviceRelationship('power', 'bucket', 'powers', 'pour water in bucket', 'Zork II validated transcript')),
    evidence_policy='relationship',
    notes='',
)
