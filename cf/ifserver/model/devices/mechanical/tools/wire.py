#!/usr/bin/env python3
"""Dungeon-master Device: Wire."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='wire',
    name='Wire',
    kind='tether',
    aliases=('wire',),
    provides=('tether', 'anchor'),
    accepts=('hook',),
    requires=(),
    relationships=(DeviceRelationship('tether', 'hook', 'provides', 'tie wire to hook', 'Zork II validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
