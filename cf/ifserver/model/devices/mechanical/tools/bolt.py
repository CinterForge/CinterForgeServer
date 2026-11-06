#!/usr/bin/env python3
"""Dungeon-master Device: Bolt."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='bolt',
    name='Bolt',
    kind='control',
    aliases=('bolt',),
    provides=('actuation',),
    accepts=('force', 'wrench'),
    requires=(),
    relationships=(DeviceRelationship('actuation', 'flood control', 'provides', 'turn bolt with wrench', 'Zork I validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
