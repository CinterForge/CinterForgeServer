#!/usr/bin/env python3
"""Dungeon-master Device: Sack."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='sack',
    name='Sack',
    kind='container',
    aliases=('sack',),
    provides=('containment',),
    accepts=('open', 'device'),
    requires=(),
    relationships=(DeviceRelationship('containment', 'garlic', 'provides', 'open sack; take garlic', 'Zork I validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
