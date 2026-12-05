# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Maintains the central registry of semantic concepts used across IF reasoning and presentation.
# This module is part of the model layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Central semantic concept registry.

This module performs *non-destructive* lexical tagging. The engine may already
have stronger compiler/runtime semantic roles (room, portal, character,
container, etc.); those roles are never overwritten merely because a name
contains a vocabulary word. Tags let later interaction logic ask questions such
as "is this also a tool?" without forcing every entity into one exclusive enum.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
from cf.ifserver.data.project_paths import data_dir, project_root_for_story_id
from .character import is_character_text
from .world.plant import is_plant_text
from .world.liquid import is_liquid_text
from .world.container import is_container_text
from .world.currency import is_currency_text
from .world.vehicle import is_vehicle_text
from .world.portal import is_portal_text
from .world.food import is_food_text
from .world.light import is_light_text
from .language.readable import is_readable_text
from .world.tool import is_tool_text
from .world.weapon import is_weapon_text
from .world.wearable import is_wearable_text
from .world.treasure import is_treasure_text
from .world.fixture import is_fixture_text

_TAGGERS = (
    ("character", is_character_text),
    ("plant", is_plant_text),
    ("liquid", is_liquid_text),
    ("currency", is_currency_text),
    ("container", is_container_text),
    ("vehicle", is_vehicle_text),
    ("portal", is_portal_text),
    ("food", is_food_text),
    ("light", is_light_text),
    ("readable", is_readable_text),
    ("tool", is_tool_text),
    ("weapon", is_weapon_text),
    ("wearable", is_wearable_text),
    ("treasure", is_treasure_text),
    ("fixture", is_fixture_text),
)


# Purpose: Return ordered semantic hints supported by the supplied evidence text.
def lexical_tags(text: str) -> list[str]:
    """Return ordered semantic hints supported by the supplied evidence text."""
    return [name for name, predicate in _TAGGERS if predicate(text)]


def _active_authored_objects_path() -> Path | None:
    """Resolve authored objects using the stable story identity during maintenance."""
    story_id = os.environ.get("CINTERFORGE_IF_STORY_ID", "").strip()
    if story_id:
        return project_root_for_story_id(story_id) / "Data" / "objects.json"

    alias = os.environ.get("CINTERFORGE_IF_STORY_ALIAS", "").strip()
    if not alias:
        return None
    return data_dir(alias) / "objects.json"


def _authored_object_record(node_id: str) -> dict | None:
    """Return the checked-in object override for the active update/runtime story."""
    if not node_id:
        return None
    path = _active_authored_objects_path()
    if path is None:
        return None
    # Source-backed stable catalog records are joined by semantic identity,
    # never by obsolete compiler object numbers.
    if (path.parent / "things.json").is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        rec = (payload.get("records") or {}).get(str(node_id)) if isinstance(payload, dict) else None
        return rec if isinstance(rec, dict) else None
    except (OSError, ValueError):
        return None


# Purpose: Attach non-exclusive semantic tags while preserving the primary role.
def annotate_node(node: dict) -> list[str]:
    """Attach non-exclusive semantic tags while preserving the primary role.

    A physical IF object can legitimately be more than one thing. A grate is
    both a Portal (it controls geography) and a Device (it has manipulable
    open/closed/locked state). ``semantic_role`` remains the strongest primary
    role for legacy traversal decisions; ``semantic_tags`` carries overlapping
    capabilities used by scheduling, interaction, and diagnostics.
    """
    # Checked-in world JSON is authored data and therefore outranks lexical
    # bootstrap heuristics whenever it exists.  The heuristics below remain the
    # generator for missing files/records.
    authored = _authored_object_record(str(node.get("id") or ""))
    if authored:
        # Exact compiled structural identity outranks an ID-keyed authored category.
        # Object numbers can move when an Inform story is rebuilt, so an older
        # world-data record must never demote a compiler-proven Room merely because
        # the new object inherited the same numeric ID.  world_data.apply_to_graph()
        # enforces the same invariant.  Descriptive authored fields/tags still apply.
        if authored.get("category") and str(node.get("semantic_role") or "") != "room":
            node["semantic_role"] = str(authored["category"])
        if isinstance(authored.get("tags"), list):
            node["semantic_tags"] = [str(v) for v in authored["tags"] if str(v)]
        for field in ("name", "description", "image", "asset3d"):
            if field in authored:
                node[field] = authored[field]

    # Tags are based on stable object naming/class/attribute evidence only.
    # Runtime transcripts can mention neighboring objects and would otherwise
    # contaminate semantic identity.
    evidence = " ".join((str(node.get("name") or ""), " ".join(map(str, node.get("classes", []) or []))))
    tags = lexical_tags(evidence)

    attrs = {str(v).casefold().strip() for v in node.get("attributes", []) or [] if str(v).strip()}
    structural_tags: list[str] = []
    if "door" in attrs:
        structural_tags.append("portal")
    if attrs & {"door", "openable", "lockable", "locked", "switchable", "on", "light"}:
        structural_tags.append("device")

    combined = list(dict.fromkeys([*tags, *structural_tags]))
    if combined:
        existing = [str(v) for v in node.get("semantic_tags", []) if str(v)]
        node["semantic_tags"] = list(dict.fromkeys([*existing, *combined]))
    return combined


# Presentation colors for first-class object semantics.  These colors are
# intentionally centralized beside the concept registry rather than duplicated
# in SVG/HTML renderers.  A semantic role can be promoted at runtime (for
# example an initially generic object becoming a Plant or Liquid), and every
# presentation surface should immediately use the same color for that role.
OBJECT_TYPE_COLORS: dict[str, str] = {
    "character": "#dc2626",   # living / conversational actor
    "plant": "#65a30d",       # botanical/stateful growth actor
    "liquid": "#0284c7",      # environmental or portable fluid resource
    "currency": "#a16207",    # spendable/tradable value; may also be treasure
    "container": "#2563eb",   # vessel / enclosure
    "vehicle": "#d97706",     # traversal mechanism
    "portal": "#7c3aed",      # direct geography-changing mechanism
    "portal_candidate": "#8b5cf6",
    "device": "#0f766e",      # manipulable stateful mechanism
    "food": "#ea580c",
    "light": "#eab308",
    "readable": "#0ea5e9",
    "tool": "#475569",
    "weapon": "#b91c1c",
    "wearable": "#db2777",
    "treasure": "#ca8a04",
    "fixture": "#64748b",
    "supporter": "#0f766e",
    "object": "#334155",
}

OBJECT_TYPE_LABELS: dict[str, str] = {
    "character": "Character",
    "plant": "Plant",
    "liquid": "Liquid / Fluid",
    "currency": "Currency / Value",
    "container": "Container",
    "vehicle": "Vehicle",
    "portal": "Portal",
    "portal_candidate": "Portal",
    "device": "Device",
    "food": "Food",
    "light": "Light",
    "readable": "Readable",
    "tool": "Tool",
    "weapon": "Weapon",
    "wearable": "Wearable",
    "treasure": "Treasure",
    "fixture": "Fixture / Device",
    "supporter": "Supporter",
    "object": "Object",
}


def _apply_authored_object_category_labels() -> None:
    path = _active_authored_objects_path()
    if path is None:
        return
    # Source-backed stable catalog records are joined by semantic identity,
    # never by obsolete compiler object numbers.
    if (path.parent / "things.json").is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for row in payload.get("categories", []) if isinstance(payload, dict) else []:
        if isinstance(row, dict) and row.get("id") and row.get("name"):
            OBJECT_TYPE_LABELS[str(row["id"])] = str(row["name"])


_apply_authored_object_category_labels()

# Purpose: Return the canonical presentation color for an object's semantic role.
def object_type_color(role: str) -> str:
    """Return the canonical presentation color for an object's semantic role."""
    return OBJECT_TYPE_COLORS.get(str(role or "object"), OBJECT_TYPE_COLORS["object"])
