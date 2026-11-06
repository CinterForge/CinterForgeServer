#!/usr/bin/env python3
"""Magic Compass Device: resolve ambiguous fixed-topology room identity.

The Magic Compass does not pathfind and does not invent maze routes.  Its only
job is to keep ambiguous runtime room prose from corrupting the authoritative
structural graph.  Compiler-tagged MazeRoom/DiffmazeRoom objects retain their
fixed decoded exits; observations made while the exact room ID is unknown are
kept as transient candidate evidence until the runtime behavior identifies one
structural room.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Callable

from ...core.base import DeviceDefinition


DEFINITION = DeviceDefinition(
    device_id="magic_compass",
    name="Magic Compass",
    kind="navigation_identity_guard",
    aliases=("magic compass",),
    provides=("structural_identity_guard",),
    accepts=("runtime_navigation_evidence",),
    evidence_policy="structural",
    notes=(
        "Protects compiler-proven fixed topology when several structural rooms "
        "share the same player-visible identity. Runtime movement narrows the "
        "current room ID but never rewrites authoritative outbound topology."
    ),
)

# Hard story-structure evidence.  No printed-name heuristic is used to decide
# whether the Device owns a structural room.
_MAGIC_COMPASS_ROOM_CLASSES = frozenset({"mazeroom", "diffmazeroom"})

# These edge bases are decoded from the story itself.  They are immutable map
# evidence.  Runtime-learned/correlated edges are intentionally absent.
AUTHORITATIVE_STRUCTURAL_EDGE_BASES = frozenset({
    "z_room_property",
    "z_room_property_via_portal",
    "z_portal_reverse_connection",
    "z_room_property_packed_routine",
})


def is_magic_compass_room_node(node: dict[str, Any] | None) -> bool:
    """Return True only when compiler/source class metadata proves ownership."""
    if not isinstance(node, dict):
        return False
    classes = {str(value or "").casefold().strip() for value in (node.get("classes") or ())}
    return bool(classes & _MAGIC_COMPASS_ROOM_CLASSES)


def magic_compass_room_ids(graph: dict[str, Any]) -> frozenset[str]:
    """Return exact structural room IDs protected by the Magic Compass."""
    return frozenset(
        str(node.get("id") or "").strip()
        for node in (graph.get("nodes") or ())
        if node.get("type") == "object"
        and node.get("semantic_role") == "room"
        and str(node.get("id") or "").strip()
        and is_magic_compass_room_node(node)
    )


def is_magic_compass_room_id(graph: dict[str, Any], room_id: str) -> bool:
    """Return True when ``room_id`` is one of the compiler-tagged rooms."""
    wanted = str(room_id or "").strip()
    if not wanted:
        return False
    for node in graph.get("nodes", ()):
        if str(node.get("id") or "").strip() == wanted:
            return is_magic_compass_room_node(node)
    return False


def magic_compass_family_room_ids(graph: dict[str, Any], room_id: str) -> tuple[str, ...]:
    """Return guarded rooms in the same compiler-proven family as ``room_id``.

    A contradiction can disprove an exact cell without disproving the family that
    the compiler assigned it to.  This matters when two unrelated guarded
    families intentionally share the same printed title (CCA's MazeRoom and
    DiffmazeRoom both print ``Maze``).  Re-opening identity must never widen from
    one proven family to the other merely because a revisit omits the long room
    description.
    """
    wanted = str(room_id or "").strip()
    source = next((
        node for node in graph.get("nodes", ())
        if isinstance(node, dict) and str(node.get("id") or "").strip() == wanted
    ), None)
    if not is_magic_compass_room_node(source):
        return ()
    source_classes = {
        str(value or "").casefold().strip()
        for value in (source.get("classes") or ())
        if str(value or "").casefold().strip() in _MAGIC_COMPASS_ROOM_CLASSES
    }
    if not source_classes:
        return ()
    return tuple(sorted({
        str(node.get("id") or "").strip()
        for node in graph.get("nodes", ())
        if isinstance(node, dict)
        and str(node.get("id") or "").strip()
        and is_magic_compass_room_node(node)
        and source_classes.intersection({
            str(value or "").casefold().strip() for value in (node.get("classes") or ())
        })
    }))


def magic_compass_candidates_for_observation(
    graph: dict[str, Any],
    printed_name: str,
    observation: str = "",
    *,
    room_printed_name: Callable[[dict[str, Any] | None], str] | None = None,
    room_description: Callable[[dict[str, Any] | None], str] | None = None,
) -> tuple[str, ...]:
    """Return compiler-tagged structural IDs compatible with visible room prose.

    Printed text is used only to choose among already-tagged structural rooms; it
    never creates Device membership.  A recovered long description narrows the
    set when the story gives distinct prose to different members of the class.
    """
    wanted = " ".join(str(printed_name or "").split()).casefold()
    if not wanted or room_printed_name is None:
        return ()
    rows: list[dict[str, Any]] = []
    for node in graph.get("nodes", ()):
        if not is_magic_compass_room_node(node):
            continue
        visible = " ".join(str(room_printed_name(node) or "").split()).casefold()
        if visible == wanted:
            rows.append(node)
    if not rows:
        return ()

    if room_description is not None and observation:
        observed = re.sub(r"\s+", " ", str(observation)).casefold().strip()
        described = [
            node for node in rows
            if str(room_description(node) or "").strip()
            and str(room_description(node) or "").strip() in observed
        ]
        if described:
            rows = described
    return tuple(sorted({str(node.get("id") or "") for node in rows if node.get("id")}))


def magic_compass_transition_candidates(
    graph: dict[str, Any],
    source_candidates: tuple[str, ...] | list[str],
    direction: str,
    *,
    failed: bool,
    target_printed_name: str = "",
    room_printed_name: Callable[[dict[str, Any] | None], str] | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Narrow an ambiguous source set and derive compatible destinations.

    Returns ``(compatible_sources, compatible_destinations)``.  Only immutable
    compiler-decoded structural exits participate.  This is identity evidence,
    not route learning, and therefore never mutates ``graph``.
    """
    wanted_direction = str(direction or "").casefold().strip()
    sources = tuple(sorted({str(value) for value in source_candidates if str(value)}))
    if not sources or not wanted_direction:
        return sources, ()

    nodes_by_id = {
        str(node.get("id") or ""): node
        for node in graph.get("nodes", ())
        if isinstance(node, dict) and node.get("id")
    }
    wanted_target = " ".join(str(target_printed_name or "").split()).casefold()
    compatible_sources: set[str] = set()
    destinations: set[str] = set()

    for source_id in sources:
        exits = [
            edge for edge in graph.get("edges", ())
            if isinstance(edge, dict)
            and edge.get("type") == "structural_exit"
            and str(edge.get("from") or "") == source_id
            and str(edge.get("action") or "").casefold().strip() == wanted_direction
            and str(edge.get("basis") or "") in AUTHORITATIVE_STRUCTURAL_EDGE_BASES
            and str(edge.get("to") or "") in nodes_by_id
        ]
        if failed:
            if not exits:
                compatible_sources.add(source_id)
            continue
        for edge in exits:
            destination_id = str(edge.get("to") or "")
            if wanted_target and room_printed_name is not None:
                visible = " ".join(str(room_printed_name(nodes_by_id.get(destination_id)) or "").split()).casefold()
                if visible != wanted_target:
                    continue
            compatible_sources.add(source_id)
            destinations.add(destination_id)

    return tuple(sorted(compatible_sources)), tuple(sorted(destinations))


def magic_compass_belief_token(candidates: tuple[str, ...] | list[str]) -> str:
    """Return a stable non-room token for one transient candidate set."""
    values = tuple(sorted({str(value) for value in candidates if str(value)}))
    if not values:
        return ""
    digest = hashlib.sha256("|".join(values).encode("utf-8")).hexdigest()[:16]
    return f"magic-compass:{digest}"


__all__ = [
    "DEFINITION",
    "AUTHORITATIVE_STRUCTURAL_EDGE_BASES",
    "is_magic_compass_room_node",
    "magic_compass_room_ids",
    "is_magic_compass_room_id",
    "magic_compass_family_room_ids",
    "magic_compass_candidates_for_observation",
    "magic_compass_transition_candidates",
    "magic_compass_belief_token",
]
