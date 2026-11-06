# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Tracks powered-device capability, depletion, batteries, and repair dependency evidence.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Generic powered-device capability and dependency memory for Interactive Fiction."""
from __future__ import annotations
import re

from ..language.vocabulary import (
    BATTERY_INSTALL_ACTION_FORMS,
    FRESH_BATTERY_PHRASES,
    POWER_BATTERY_EVIDENCE_PHRASES,
    POWER_DEPLETION_PHRASES,
    POWER_DEVICE_COMMAND_PATTERN,
)
from typing import Any


# Purpose: Handle norm for this operation.
def _norm(value: Any) -> str:
    """Handle norm for this stage of the Interactive Fiction pipeline."""
    return re.sub(r"\s+", " ", str(value or "")).strip()


# Purpose: Handle device from action for this operation.
def _device_from_action(action: str) -> str:
    """Handle device from action for this stage of the Interactive Fiction pipeline."""
    text = _norm(action)
    match = re.match(POWER_DEVICE_COMMAND_PATTERN, text, flags=re.I)
    return _norm(match.group(1)) if match else ""


# Purpose: Learn power state and required power capabilities only from runtime prose.
def record_power_evidence(graph: dict[str, Any], *, room_id: str, action: str, response: str, observation: str, state: str) -> None:
    """Learn power state and required power capabilities only from runtime prose."""
    text = _norm(" ".join((response, observation)))
    low = text.casefold()
    action_device = _device_from_action(action)
    analysis = graph.setdefault("analysis", {})
    memory = analysis.setdefault("power_memory", {"schema": "cinterforge.if.power.v1", "devices": {}})

    named_device = ""
    # Prefer explicit prose such as "the batteries in your lamp are dead".
    match = re.search(r"(?:battery|batteries)\s+in\s+(?:your\s+|the\s+)?([a-z0-9' -]{2,48}?)\s+(?:is|are|seem|seems)\s+(?:dead|spent|exhausted)", low)
    if match:
        named_device = _norm(match.group(1))
    device = named_device or action_device
    if not device:
        return

    rec = memory.setdefault("devices", {}).setdefault(device.casefold(), {
        "name": device, "powered": True, "power_state": "unknown",
        "power_source_type": "unknown", "required_power_capabilities": [],
        "required_power_items": [], "evidence": [],
    })
    if any(phrase in low for phrase in POWER_BATTERY_EVIDENCE_PHRASES):
        rec["power_source_type"] = "battery"
        if "battery" not in rec.setdefault("required_power_capabilities", []):
            rec["required_power_capabilities"].append("battery")
    if any(phrase in low for phrase in POWER_DEPLETION_PHRASES):
        rec["power_state"] = "depleted"
    if any(phrase in low for phrase in FRESH_BATTERY_PHRASES):
        rec["power_source_type"] = "battery"
        if "battery" not in rec.setdefault("required_power_capabilities", []):
            rec["required_power_capabilities"].append("battery")
    evidence = rec.setdefault("evidence", [])
    sample = {"state": state, "room_id": room_id or None, "action": _norm(action), "text": text[:700]}
    if sample not in evidence[-16:]:
        evidence.append(sample)
        if len(evidence) > 32:
            del evidence[:-32]


# Purpose: Handle battery like for this operation.
def battery_like(name: str) -> bool:
    """Handle battery like for this stage of the Interactive Fiction pipeline."""
    low = _norm(name).casefold()
    return bool(re.search(r"\bbatter(?:y|ies)\b", low))


# Purpose: Return evidence-backed repair actions for depleted powered devices.
def powered_device_actions(graph: dict[str, Any], inventory_names: list[str], supported) -> tuple[list[str], list[dict[str, Any]]]:
    """Return evidence-backed repair actions for depleted powered devices."""
    memory = ((graph.get("analysis") or {}).get("power_memory") or {}).get("devices") or {}
    batteries = [_norm(name) for name in inventory_names if battery_like(name)]
    if not batteries:
        return [], []
    actions: list[str] = []
    plans: list[dict[str, Any]] = []
    for rec in memory.values():
        if str(rec.get("power_state") or "") != "depleted":
            continue
        if "battery" not in [str(v).casefold() for v in rec.get("required_power_capabilities", []) or []]:
            continue
        device = _norm(rec.get("name"))
        if not device:
            continue
        for battery in batteries[:3]:
            for verb, prep in BATTERY_INSTALL_ACTION_FORMS:
                if supported(verb):
                    command = f"{verb} {battery} {prep} {device}"
                    if command not in actions:
                        actions.append(command)
        plans.append({
            "kind": "restore_powered_device", "device": device,
            "power_source_type": "battery", "resources": batteries[:3],
            "reason": "runtime_evidence_device_power_depleted",
        })
    return actions, plans
