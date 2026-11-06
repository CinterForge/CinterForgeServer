#!/usr/bin/env python3
"""Dungeon-master Device: Oil."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='oil',
    name='Oil',
    kind='liquid_power_source',
    aliases=('oil',),
    provides=('lubrication',),
    accepts=('container', 'hinge'),
    requires=(),
    relationships=(DeviceRelationship('lubrication', 'door', 'powers', 'oil door', 'CCA validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
