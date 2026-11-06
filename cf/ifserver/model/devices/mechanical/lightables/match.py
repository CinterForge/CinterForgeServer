#!/usr/bin/env python3
"""Dungeon-master Device: Match."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='match',
    name='Match',
    kind='ignition_source',
    aliases=('match', 'matches'),
    provides=('ignition', 'light'),
    accepts=('fuel',),
    requires=(),
    relationships=(DeviceRelationship('ignition', 'candles', 'powers', 'light candles with match', 'Zork I validated transcript'), DeviceRelationship('ignition', 'newspaper', 'powers', 'burn newspaper with match', 'Zork II validated transcript'), DeviceRelationship('ignition', 'string', 'powers', 'burn string with match', 'Zork II validated transcript')),
    evidence_policy='semantic',
    notes='',
)
