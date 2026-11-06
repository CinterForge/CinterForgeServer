#!/usr/bin/env python3
"""Dungeon-master Device: Keyhole."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='keyhole',
    name='Keyhole',
    kind='mechanism',
    aliases=('keyhole',),
    provides=('transfer', 'probe'),
    accepts=('probe', 'opener'),
    requires=(),
    relationships=(DeviceRelationship('probe', 'letter opener', 'accepts', 'put opener in keyhole', 'Zork II validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
