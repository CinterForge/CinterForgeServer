#!/usr/bin/env python3
"""Dungeon-master Device: Newspaper."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='newspaper',
    name='Newspaper',
    kind='fuel',
    aliases=('newspaper',),
    provides=('power',),
    accepts=('ignition', 'receptacle'),
    requires=(DeviceRequirement('ignition', 'match', 'must be burning'),),
    relationships=(DeviceRelationship('power', 'balloon', 'powers', 'burn newspaper with match', 'Zork II validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
