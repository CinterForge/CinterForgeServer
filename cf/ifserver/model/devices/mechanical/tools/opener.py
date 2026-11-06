#!/usr/bin/env python3
"""Dungeon-master Device: Opener."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='opener',
    name='Opener',
    kind='probe_tool',
    aliases=('opener', 'letter opener'),
    provides=('probe', 'actuation'),
    accepts=('keyhole',),
    requires=(),
    relationships=(DeviceRelationship('probe', 'keyhole', 'provides', 'put opener in keyhole', 'Zork II validated command sequence'),),
    evidence_policy='relationship',
    notes='',
)
