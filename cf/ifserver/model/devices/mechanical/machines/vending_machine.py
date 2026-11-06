#!/usr/bin/env python3
"""Dungeon-master Device: Vending Machine."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='vending_machine',
    name='Vending Machine',
    kind='exchange_machine',
    aliases=('vending machine', 'machine'),
    provides=('exchange',),
    accepts=('payment', 'value', 'selection', 'actuation'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='Specific source card for vending-machine-shaped exchange mechanisms. No canned purchase command is inferred; runtime/structural evidence must establish accepted payment and output.',
)
