#!/usr/bin/env python3
"""Dungeon-master Device: Shovel."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='shovel',
    name='Shovel',
    kind='tool',
    aliases=('shovel',),
    provides=('digging',),
    accepts=('ground',),
    requires=(),
    relationships=(DeviceRelationship('digging', 'sand', 'provides', 'dig sand with shovel', 'Zork I validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
