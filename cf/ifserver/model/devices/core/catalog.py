#!/usr/bin/env python3
"""Automatic registry of dungeon-master Device source modules.

Device Cards fall through automatically: any module anywhere under this package that exports
a ``DEFINITION`` is part of the toolkit.  Infrastructure modules are ignored.
This removes the second hand-maintained registry that previously let a Device
source file exist without ever reaching Puzzle runtime.
"""
from __future__ import annotations

import importlib
from pathlib import Path

from .base import DeviceDefinition


def _discover_device_modules():
    package = (__package__.rsplit(".", 1)[0] if __package__ else "cinter.ifserver.model.devices")
    ignored = {
        "__init__", "base", "capabilities", "catalog", "mining", "registry", "toolkit", "boss_registry", "boss_runtime",
    }
    rows = []
    root = Path(__file__).parent.parent
    for path in sorted(root.rglob("*.py"), key=lambda value: str(value.relative_to(root)).casefold()):
        name = path.stem
        if name in ignored or name.startswith("_"):
            continue
        relative = path.relative_to(root).with_suffix("")
        module_name = ".".join(relative.parts)
        module = importlib.import_module(f"{package}.{module_name}")
        definition = getattr(module, "DEFINITION", None)
        if not isinstance(definition, DeviceDefinition):
            continue
        rows.append(module)
    return tuple(rows)


DEVICE_MODULES = _discover_device_modules()




DEVICE_DEFINITIONS = tuple(module.DEFINITION for module in DEVICE_MODULES)
# Compatibility aliases for older callers. Everything is now physically a Device;
# Character-card membership is derived from the people/animals/machines folders.
PHYSICAL_DEVICE_DEFINITIONS = DEVICE_DEFINITIONS
_CHARACTER_PREFIXES = ("natural.people.", "natural.animals.", "mechanical.machines.")
CHARACTER_CARD_DEFINITIONS = tuple(
    module.DEFINITION for module in DEVICE_MODULES
    if module.__name__.rsplit(".devices.", 1)[-1].startswith(_CHARACTER_PREFIXES)
    and isinstance(getattr(module, "DEFINITION", None), DeviceDefinition)
)
DEVICE_BY_ID = {definition.device_id: definition for definition in DEVICE_DEFINITIONS}


def get_device_definition(device_id: str):
    return DEVICE_BY_ID.get(str(device_id or "").strip().casefold())
