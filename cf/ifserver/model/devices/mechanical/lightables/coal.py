#!/usr/bin/env python3
"""Dungeon-master Device: Coal."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='coal',
    name='Coal',
    kind='material',
    aliases=('coal',),
    provides=('material',),
    accepts=('container', 'machine'),
    requires=(),
    relationships=(DeviceRelationship('material', 'machine', 'input', 'put coal in machine', 'Zork I validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
