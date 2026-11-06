#!/usr/bin/env python3
"""Dungeon-master Device: Coffin."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='coffin',
    name='Coffin',
    kind='container',
    aliases=('coffin',),
    provides=('containment',),
    accepts=('open',),
    requires=(),
    relationships=(DeviceRelationship('containment', 'contents', 'provides', 'open coffin', 'Zork I validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
