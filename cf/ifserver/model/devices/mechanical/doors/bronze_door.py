#!/usr/bin/env python3
"""Dungeon-master Device: Lockable Door / Grate."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='bronze_door',
    name='Lockable Door / Grate',
    kind='portal',
    aliases=('door', 'bronze door', 'steel grate', 'grate', 'chain', 'trap door', 'secret door', 'wooden door', 'stone door'),
    provides=('access',),
    accepts=('unlock', 'open', 'force', 'lubrication'),
    requires=(),
    relationships=(),
    evidence_policy='structural',
    notes='',
)
