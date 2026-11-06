#!/usr/bin/env python3
"""Dungeon-master Device: Collar."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='collar',
    name='Collar',
    kind='restraint',
    aliases=('collar',),
    provides=('pacify', 'restraint'),
    accepts=('creature',),
    requires=(),
    relationships=(DeviceRelationship('pacify', 'cerberus', 'provides', 'put collar on cerberus', 'Zork II validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
