#!/usr/bin/env python3
"""Dungeon-master Device: Bear."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='bear',
    name='Bear',
    kind='creature',
    aliases=('bear',),
    provides=('force',),
    accepts=('pacify', 'food'),
    requires=(),
    relationships=(DeviceRelationship('pacify', 'tasty food', 'accepts', 'give food to bear', 'CCA validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
