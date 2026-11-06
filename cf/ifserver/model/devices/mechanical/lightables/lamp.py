#!/usr/bin/env python3
"""Dungeon-master Device: Lamp / Lantern."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='lamp',
    name='Lamp / Lantern',
    kind='light_source',
    aliases=('lamp', 'lantern', 'brass lantern', 'torch'),
    provides=('light',),
    accepts=(),
    requires=(DeviceRequirement('power', '', 'portable illumination may consume power/fuel'),),
    relationships=(DeviceRelationship('light', 'darkness', 'solves', 'turn on {device}', 'CCA/Zork I/II/III validated transcripts'),),
    evidence_policy='semantic',
    notes='',
)
