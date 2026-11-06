#!/usr/bin/env python3
"""Dungeon-master Device: Display Case."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='case',
    name='Display Case',
    kind='container_bank',
    aliases=('case', 'trophy case'),
    provides=('containment', 'bank'),
    accepts=('treasure',),
    requires=(),
    relationships=(DeviceRelationship('bank', 'treasure score', 'provides', 'put {treasure} in case', 'Zork I validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
