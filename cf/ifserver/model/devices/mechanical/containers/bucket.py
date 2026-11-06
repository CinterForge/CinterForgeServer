#!/usr/bin/env python3
"""Dungeon-master Device: Bucket."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='bucket',
    name='Bucket',
    kind='container_transport',
    aliases=('bucket', 'wooden bucket'),
    provides=('containment', 'transport'),
    accepts=('liquid', 'player'),
    requires=(),
    relationships=(DeviceRelationship('containment', 'water', 'holds', 'pour water in bucket', 'Zork II validated transcript'), DeviceRelationship('transport', 'player', 'moves', 'enter bucket', 'Zork II validated transcript')),
    evidence_policy='semantic',
    notes='',
)
