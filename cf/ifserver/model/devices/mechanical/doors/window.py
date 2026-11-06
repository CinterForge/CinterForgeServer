#!/usr/bin/env python3
"""Dungeon-master Device: Window."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='window',
    name='Window',
    kind='boundary',
    aliases=('window',),
    provides=('access',),
    accepts=('open',),
    requires=(),
    relationships=(DeviceRelationship('access', 'interior/exterior', 'provides', 'open window; enter window', 'Zork I validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
