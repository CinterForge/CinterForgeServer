#!/usr/bin/env python3
"""Dungeon-master Device: Candles."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='candles',
    name='Candles',
    kind='light_source',
    aliases=('candles',),
    provides=('light',),
    accepts=('ignition',),
    requires=(DeviceRequirement('ignition', 'match', 'must be ignited'),),
    relationships=(DeviceRelationship('light', 'ritual darkness', 'provides', 'light candles with match', 'Zork I validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
