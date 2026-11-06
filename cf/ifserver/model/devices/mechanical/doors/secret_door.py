#!/usr/bin/env python3
"""Dungeon-master Device: Secret Door."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='secret_door',
    name='Secret Door',
    kind='hidden_boundary',
    aliases=('secret door',),
    provides=('access',),
    accepts=('open', 'reveal'),
    requires=(),
    relationships=(DeviceRelationship('access', 'hidden passage', 'provides', 'open secret door', 'Zork II/Zork III validated transcripts'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
