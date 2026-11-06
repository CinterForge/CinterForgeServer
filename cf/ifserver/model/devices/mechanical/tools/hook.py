#!/usr/bin/env python3
"""Dungeon-master Device: Hook."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='hook',
    name='Hook',
    kind='anchor',
    aliases=('hook',),
    provides=('anchor',),
    accepts=('tether',),
    requires=(),
    relationships=(DeviceRelationship('anchor', 'balloon', 'provides', 'tie wire to hook', 'Zork II validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
