#!/usr/bin/env python3
"""Dungeon-master Device: Lid."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='lid',
    name='Lid',
    kind='closure',
    aliases=('lid',),
    provides=('closure',),
    accepts=('open', 'close'),
    requires=(),
    relationships=(DeviceRelationship('closure', 'machine', 'provides', 'open lid; close lid', 'Zork I validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
