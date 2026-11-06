#!/usr/bin/env python3
"""Dungeon-master Device: Book."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='book',
    name='Book',
    kind='knowledge_device',
    aliases=('book',),
    provides=('knowledge', 'ritual'),
    accepts=('read',),
    requires=(),
    relationships=(DeviceRelationship('knowledge', 'ritual', 'provides', 'read book', 'Zork I validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
