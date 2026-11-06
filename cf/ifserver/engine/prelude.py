#!/usr/bin/env python3
# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines shared imports, constants, schemas, configuration, and helpers required by later engine source parts.
# Because engine.core executes parts in order, this prelude establishes the common namespace used by the engine.
# Cross-cutting engine dependencies should be introduced here deliberately rather than through hidden import side effects.
# =============================================================================

"""Core CinterForge Interactive Fiction graph/traversal engine.

This module is intentionally orchestration-heavy but vocabulary-light.  Semantic
concepts live in logical subpackages under ``cinter.ifserver``; outside callers must import
only ``cinter.ifserver.main``.

The graph is the canonical intermediate representation for Interactive Fiction.
It is deliberately independent of Graphviz, Babylon.js, Inform, and individual
story titles. Graphviz is only a renderer; the JSON graph is authoritative.
"""
from __future__ import annotations

import base64
import concurrent.futures
import copy
import hashlib
import html
import itertools
import json
import math
import os
import random
import re
import select
import shlex
import signal
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# PTY/termios are Unix-only. Windows uses the bundled Dumb Frotz executable
# through ordinary subprocess pipes; importing pty on Windows imports tty,
# which imports the unavailable termios module and prevents IFPlayer from
# starting at all. Keep the Unix PTY synchronizer available only where the
# platform supports it.
if os.name != "nt":
    import pty
    import termios
else:
    pty = None
    termios = None

# Semantic concepts live in sibling modules.  The engine owns orchestration and
# VM traversal; these helpers own vocabulary/classification/action families so
# adding a new world concept does not require teaching the scheduler English.
from ..model.actor import ACTOR_ROLES, is_actor_role
from ..model.language.grammar import verb_supported
from ..model.world.liquid import (
    classify_node as classify_liquid_node,
    is_liquid_text,
    is_vessel_text,
    container_actions as liquid_container_actions,
    fluid_capability,
    annotate_vessel_node,
)
from ..model.world.plant import classify_node as classify_plant_node, actions as plant_actions, climbable_aliases as plant_climbable_aliases
from ..model.world.currency import classify_node as classify_currency_node, is_currency_text, is_value_text, actions as currency_actions
from ..model.character import is_character_text, relationship_effect, relationship_priority
from ..model.world.treasure import is_treasure_text, treasure_score_obligation, treasure_safe_to_spend
from ..model.world.food import is_food_text
from ..model.world.tool import is_tool_text
from ..model.reasoning.scheduler import HIGH_VALUE_ROLES
from ..model.reasoning.human_loop import HumanLoopSession
from ..model.reasoning.learnings import LearningStore
from ..model.world.rooms import classify_room_roles, is_guarded_orphan_room, ROOM_ROLE_COLORS, ROOM_MAP_COLORS
from ..model.concepts import OBJECT_TYPE_COLORS, OBJECT_TYPE_LABELS, object_type_color
# Import the complete file-backed vocabulary API/data surface.  vocabulary.py
# defines __all__ explicitly from data/semantic_language.json, so this brings only
# named vocabulary groups plus loader/edit helpers into the shared engine
# namespace.  This also prevents missing-symbol regressions when a new data
# group (for example FOOD_ITEM_TERMS) is referenced by an engine component.
from ..model.language.vocabulary import *
from ..model.concepts import annotate_node
from ..model.puzzle import PUZZLE_MODEL_SCHEMA, PUZZLE_TYPE_DEFINITIONS, refresh_puzzle_model
from ..model.world.device import actions as device_actions
from ..model.world.light import actions as light_actions, record_illumination_evidence
from ..model.world.power import record_power_evidence, powered_device_actions, battery_like
from ..model.reasoning.interaction import consequences as interaction_consequences, directed_interaction
from ..model.world.inventory import unexpected_inventory_losses
from ..model.world.portal import record_portal_evidence
from ..model.language.readable import actions as readable_actions, is_readable_text
from ..model.reasoning.clues import (record_clue, relink_all_clues, dialogue_candidates, clue_term_candidates, clue_supports_ordered_phrase, hydrate_clues_from_graph_history, refresh_clue_hypotheses, record_clue_hypothesis_result)
from ..model.language.dialogue import actions as dialogue_actions
from ..model.reasoning.puzzles import update_puzzle_lifecycle, record_solve_trace
from ..model.reasoning.pathfinding import bfs_actions
from ..model.devices.core.boss_runtime import BossRuntimeContext
from ..model.devices.core.boss_registry import BOSS_DEFINITIONS, advise_bosses, detect_bosses
from ..model.puzzles import PUZZLE_DEFINITIONS, PuzzleRuntimeContext, advise_puzzles
from ..model.devices import profiles_from_graph, get_device_definition
from .runtime_tools import hidden_subprocess_kwargs, resolve_graphviz_dot, resolve_graphviz_neato, resolve_zmachine_tester, runtime_tool_environment

SCHEMA_CANONICAL = "cinterforge.if.graph.v1"
SCHEMA_SESSION = "cinterforge.if.session_graph.v1"
DIRECTIONS = DIRECTION_COMMANDS
STRUCTURAL_RUNTIME_UNCONFIRMED_DIRECT_LIMIT = 12
DEFAULT_TIMEOUT_SECONDS = 12

# Presentation/checkpoint writers share one process and can publish the same
# stage directory from gameplay, checkpoint, and heartbeat threads.  Unique temp
# names prevent writer/writer collisions, while this lock also prevents a live
# directory refresh from interleaving the final replace window.
_ATOMIC_TEXT_WRITE_LOCK = threading.RLock()

# Purpose: Enforce the immutable build-time Graph boundary during IFPlayer runtime.
def _assert_if_runtime_write_allowed(path: Path) -> None:
    """Reject any runtime write beneath the frozen Graphs/STORY tree.

    ``--update-data`` does not set CINTERFORGE_IF_IMMUTABLE_GRAPH_ROOT and remains
    the sole owner of build-time graph artifacts.  IFPlayer sets the variable to
    the selected Graphs/STORY directory before starting Player/Solve/Puzzle
    runtime activity.  Every shared writer therefore fails before creating a
    temp file, directory, or replacement inside the deterministic world.
    """
    raw_root = str(os.environ.get("CINTERFORGE_IF_IMMUTABLE_GRAPH_ROOT") or "").strip()
    if not raw_root:
        return
    root = Path(raw_root).resolve()
    candidate = Path(path).resolve(strict=False)
    try:
        candidate.relative_to(root)
    except ValueError:
        return
    raise RuntimeError(
        f"runtime attempted to modify immutable Interactive Fiction Graph artifact: {candidate}; "
        f"only --update-data may write beneath {root}"
    )


# Purpose: Reject a runtime subsystem whose output root points into the frozen world.
def _assert_if_runtime_output_directory(output_dir: Path) -> None:
    """Fail before runtime startup if its mutable output tree is a Graph tree.

    This protects direct Path/shutil/subprocess writers in addition to the shared
    atomic writers.  IFPlayer sets the immutable root; update-data deliberately
    does not, so build-time publication remains legal.
    """
    raw_root = str(os.environ.get("CINTERFORGE_IF_IMMUTABLE_GRAPH_ROOT") or "").strip()
    if not raw_root:
        return
    root = Path(raw_root).resolve()
    candidate = Path(output_dir).resolve(strict=False)
    try:
        candidate.relative_to(root)
    except ValueError:
        return
    raise RuntimeError(
        f"Interactive Fiction runtime output directory is inside immutable Graph tree: {candidate}; "
        f"use a Runtime/STORY directory instead. Only --update-data may write beneath {root}"
    )


# Purpose: Durably replace a text artifact without exposing a partial file.
def _write_text_atomic(path: Path, text: str) -> None:
    """Durably replace a text artifact without exposing a partial file.

    Presentation is derived state and must never terminate gameplay because a
    concurrent publisher briefly changed the stage directory.  Serialize the
    write/replace window and retry a transient missing-temp/parent race with a
    freshly-created unique temp file.
    """
    _assert_if_runtime_write_allowed(path)
    with _ATOMIC_TEXT_WRITE_LOCK:
        last_error: OSError | None = None
        for _attempt in range(3):
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_name(
                f".{path.name}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp"
            )
            try:
                with temp.open("w", encoding="utf-8", newline="") as stream:
                    stream.write(text)
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    os.replace(temp, path)
                    return
                except FileNotFoundError as exc:
                    last_error = exc
                    # A concurrent stage refresh may have recreated the parent
                    # or removed a transient file.  Recreate and retry; never
                    # reuse a possibly-stale temp path.
                    continue
            finally:
                temp.unlink(missing_ok=True)
        if last_error is not None:
            raise last_error
        raise RuntimeError(f"failed to publish text artifact atomically: {path}")


# Purpose: Atomically replace a disposable live-UI artifact without forcing fsync.
def _write_text_atomic_ephemeral(path: Path, text: str) -> None:
    """Atomically replace a disposable live-UI artifact without forcing fsync.

    Browser heartbeat/movement feeds are reconstructed continuously and are not
    checkpoint state.  Forcing a filesystem sync for each heartbeat or movement
    stalls the crawler for presentation work, especially on macOS/APFS.  A temp
    file plus os.replace is sufficient to prevent the browser from observing a
    partial JavaScript payload while keeping traversal off the durability path.
    """
    _assert_if_runtime_write_allowed(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(
        f".{path.name}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp"
    )
    try:
        with temp.open("w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


# Purpose: Fail with the exact producer path when a persisted mapping has non-string keys.
def _assert_json_object_keys(value: Any, path: str = "$") -> None:
    """Fail with the exact producer path when a persisted mapping has non-string keys."""
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                raise TypeError(
                    f"non-string JSON object key at {path}: {key!r} ({type(key).__name__})"
                )
            _assert_json_object_keys(child, f"{path}[{key!r}]")
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            _assert_json_object_keys(child, f"{path}[{index}]")


# Purpose: Durably replace a human-readable JSON artifact without exposing a partial file.
def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    """Durably replace a human-readable JSON artifact without exposing a partial file."""
    _assert_json_object_keys(payload)
    _write_text_atomic(path, json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n")


# Purpose: Durably replace a machine-only JSON artifact using compact encoding.
def _write_json_compact_atomic(path: Path, payload: dict[str, Any]) -> None:
    """Durably replace a machine-only JSON artifact using compact encoding.

    Native traversal resume files can contain hundreds of scheduler states and a
    very large attempted-action ledger. Pretty-printing and key-sorting that
    payload on every interrupt/resume was spending multiple seconds on pure JSON
    formatting. The resume reader does not depend on whitespace or key order, so
    keep canonical_graph.json readable while making traversal_resume.json cheap
    to serialize, fsync, and parse.
    """
    _assert_json_object_keys(payload)
    _write_text_atomic(
        path,
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n",
    )


# Purpose: Atomically replace *target* with the exact bytes from *source*.
def _copy_file_atomic(source: Path, target: Path) -> None:
    """Atomically replace *target* with the exact bytes from *source*."""
    _assert_if_runtime_write_allowed(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(
        f".{target.name}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp"
    )
    try:
        with source.open("rb") as src, temp.open("wb") as dst:
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)

# Traversal is deliberately frontier-driven. There is no default state-count
# ceiling: setup should continue until no newly discovered state remains. An
# explicit CINTERFORGE_IF_TRAVERSAL_MAX_STATES value is retained only as a
# maintainer/debug escape hatch; 0 means unlimited.
DEFAULT_MAX_STATES = 0
PIPELINE_REVISION = "if-graph-2026-09-01-v631-play-real-input-atlas"
TRAVERSAL_RESUME_VERSION = 3
TRAVERSAL_RESUME_KIND = "native-scheduler"
TRAVERSAL_CHECKPOINT_FORMAT = "cinterforge.if.traversal-checkpoint.v3"
MAX_RECOVERY_ANCHORS = 512
MATERIAL_ANCHOR_HISTORY = 8
PATHFINDER_RETRY_MEMORY_MAX = max(16, int(os.environ.get("CINTERFORGE_IF_PATHFINDER_RETRY_MEMORY_MAX", "256")))
PATHFINDER_RETRY_PREFIX_LENGTH = max(1, min(6, int(os.environ.get("CINTERFORGE_IF_PATHFINDER_RETRY_PREFIX_LENGTH", "3"))))

# VM probing is subprocess-backed, so several probes can make useful progress in
# parallel even though the canonical graph/scheduler remains single-writer.  A
# fixed pool of four was deliberately conservative for the first concurrent
# implementation, but it can still leave the scheduler visibly under-fed when
# one or two dfrotz restores hit slow saves.  Choose a bounded host-aware
# default: 4 workers on smaller machines, 6 on normal 8-11 CPU hosts, and 8 on
# 12+ CPU hosts.  Maintainers can still override either pool explicitly.
_HOST_CPU_COUNT = max(1, int(os.cpu_count() or 1))
_DEFAULT_GAMEPLAY_PROBE_WORKERS = 8 if _HOST_CPU_COUNT >= 12 else (6 if _HOST_CPU_COUNT >= 8 else 4)
_DEFAULT_RECOVERY_PROBE_WORKERS = 6 if _HOST_CPU_COUNT >= 12 else 4
RECOVERY_PROBE_WORKERS = max(1, min(12, int(os.environ.get(
    "CINTERFORGE_IF_RECOVERY_PROBE_WORKERS", str(_DEFAULT_RECOVERY_PROBE_WORKERS)
))))
RECOVERY_PROBE_PREFETCH = max(1, int(os.environ.get(
    "CINTERFORGE_IF_RECOVERY_PROBE_PREFETCH", str(RECOVERY_PROBE_WORKERS * 3)
)))
# Retained checkpoint saves were created by this exact pinned runtime.  A normal
# gameplay probe necessarily restores the save before executing its action, so
# doing a separate LOOK+INVENTORY restore on the hot scheduler path duplicates
# the most expensive operation without adding useful information.  Keep the
# validator available as an opt-in forensic/debug mode and for cold-reservoir
# recovery, but trust active retained anchors by default and let their first real
# gameplay probe validate them as a side effect.
RECOVERY_HOT_PATH_VALIDATION = str(os.environ.get(
    "CINTERFORGE_IF_RECOVERY_HOT_PATH_VALIDATION", "0"
)).strip().casefold() in {"1", "true", "yes", "on"}
GAMEPLAY_PROBE_WORKERS = max(1, min(12, int(os.environ.get(
    "CINTERFORGE_IF_GAMEPLAY_PROBE_WORKERS", str(_DEFAULT_GAMEPLAY_PROBE_WORKERS)
))))
# Keep more work queued than there are workers so a slow restore never drains
# the executable pool, while bounding each state's speculative window to avoid
# flooding the executor with stale sibling commands.
GAMEPLAY_PROBE_PREFETCH = max(1, int(os.environ.get(
    "CINTERFORGE_IF_GAMEPLAY_PROBE_PREFETCH", str(GAMEPLAY_PROBE_WORKERS * 2)
)))
# GAMEPLAY_PROBE_PREFETCH is the global amount of speculative work we are willing
# to have queued, not permission for one restored room to monopolize every VM
# worker. v346 allowed a single state to enqueue the whole global window (16 on
# an 8-worker host); if those restores were slow, every worker blocked on one
# room and the scheduler could do nothing except heartbeat. Give each state a
# small lane so repeated scheduler passes naturally fill the pool from different
# rooms/states.
GAMEPLAY_PROBE_PER_STATE_PREFETCH = max(1, min(
    GAMEPLAY_PROBE_WORKERS,
    int(os.environ.get("CINTERFORGE_IF_GAMEPLAY_PROBE_PER_STATE_PREFETCH", "2")),
))
STATE_VISIT_ATTEMPT_QUANTUM = max(1, int(os.environ.get("CINTERFORGE_IF_STATE_VISIT_ATTEMPTS", "4")))
STATE_VISIT_TIME_QUANTUM_SECONDS = max(0.10, float(os.environ.get("CINTERFORGE_IF_STATE_VISIT_SECONDS", "0.75")))
NATIVE_RESUME_REQUIRED_FIELDS = {
    "states", "queue", "fallback_queue", "attempted_keys", "transition_keys",
    "failed_actions", "last_room_discovery_attempt", "attempt_count",
    "attempts_since_last_room", "max_depth", "frontier_preferred_pops",
    "frontier_age_service_interval", "material_progress_generation",
    "material_inventory_seen", "material_rooms_seen",
    "semantic_forced_acquisition_attempts", "room_service_attempts",
    "room_service_attempt_budget", "deferred_room_states",
    "serviced_room_key", "serviced_room_capability_key",
    "serviced_room_attempt_start", "active_state_signature",
    "active_state_fallback", "current_node", "destination_planner_active",
    "planner_stall_attempts",
}


# Purpose: Handle native resume errors for this operation.
def _native_resume_errors(resume: dict[str, Any]) -> list[str]:
    """Handle native resume errors for this stage of the Interactive Fiction pipeline."""
    errors: list[str] = []
    missing = sorted(NATIVE_RESUME_REQUIRED_FIELDS - set(resume))
    if missing:
        errors.append("missing=" + ",".join(missing))
    if str(resume.get("kind") or "") != TRAVERSAL_RESUME_KIND:
        errors.append(f"kind={resume.get('kind')!r}")
    if int(resume.get("version") or 0) != TRAVERSAL_RESUME_VERSION:
        errors.append(f"version={resume.get('version')!r}")
    states = resume.get("states")
    if not isinstance(states, dict) or not states:
        errors.append("states-empty-or-invalid")
        states = {}
    state_sigs = {str(v) for v in states}
    for sig, saved in states.items():
        if not isinstance(saved, dict):
            errors.append(f"states[{sig!r}]-invalid")
            continue
        if str(saved.get("id") or "") != f"state:{sig}":
            errors.append(f"states[{sig!r}]-id={saved.get('id')!r}")
        if not str(saved.get("snapshot") or ""):
            errors.append(f"states[{sig!r}]-snapshot-missing")
        if not isinstance(saved.get("path"), list):
            errors.append(f"states[{sig!r}]-path-invalid")
    for field in ("queue", "fallback_queue"):
        values = resume.get(field)
        if not isinstance(values, list):
            errors.append(f"{field}-invalid")
            continue
        unknown = [str(v) for v in values if str(v) not in state_sigs]
        if unknown:
            errors.append(f"{field}-unknown-state={unknown[:3]}")
    if not isinstance(resume.get("failed_actions"), dict):
        errors.append("failed_actions-invalid")
    transitions = resume.get("transition_keys")
    if not isinstance(transitions, list):
        errors.append("transition_keys-invalid")
    else:
        for index, triple in enumerate(transitions):
            if not isinstance(triple, list) or len(triple) != 3:
                errors.append(f"transition_keys[{index}]-invalid")
                break
    if not isinstance(resume.get("room_service_attempts"), list):
        errors.append("room_service_attempts-invalid")
    if not isinstance(resume.get("semantic_forced_acquisition_attempts"), list):
        errors.append("semantic_forced_acquisition_attempts-invalid")
    attempted = resume.get("attempted_keys")
    if not isinstance(attempted, list):
        errors.append("attempted_keys-invalid")
        attempted = []
    attempt_count = int(resume.get("attempt_count") or 0)
    if attempt_count != len(attempted):
        errors.append(f"attempt_count={attempt_count} attempted_keys={len(attempted)}")
    for index, pair in enumerate(attempted):
        if not isinstance(pair, list) or len(pair) != 2:
            errors.append(f"attempted_keys[{index}]-invalid")
            break
        # Attempt history is deliberately independent of the bounded VM-save
        # pool.  A source state may have been retired as an executable recovery
        # anchor while its exact action ledger remains durable forever.
        # Therefore an attempted-key source is not required to exist in
        # resume.states.
    last_room = int(resume.get("last_room_discovery_attempt") or 0)
    if last_room < 0 or last_room > attempt_count:
        errors.append(f"last_room_discovery_attempt={last_room} attempt_count={attempt_count}")
    expected_since = max(0, attempt_count - last_room)
    saved_since = int(resume.get("attempts_since_last_room") or 0)
    if saved_since != expected_since:
        errors.append(f"attempts_since_last_room={saved_since} expected={expected_since}")
    try:
        actual_max_depth = max(
            (len(v.get("path") or []) for v in states.values() if isinstance(v, dict)),
            default=0,
        )
        if int(resume.get("max_depth") or 0) != actual_max_depth:
            errors.append(f"max_depth={resume.get('max_depth')!r} expected={actual_max_depth}")
    except Exception:
        errors.append("max_depth-invalid")
    service_start = int(resume.get("serviced_room_attempt_start") or 0)
    if service_start < 0 or service_start > attempt_count:
        errors.append(f"serviced_room_attempt_start={service_start} attempt_count={attempt_count}")
    current_node = str(resume.get("current_node") or "")
    if current_node and current_node.startswith("state:"):
        sig = current_node.split(":", 1)[1]
        if sig not in state_sigs:
            errors.append(f"current_node-unknown={current_node}")
    active_sig = str(resume.get("active_state_signature") or "")
    if active_sig and active_sig not in state_sigs:
        errors.append(f"active_state_signature-unknown={active_sig}")
    deferred = resume.get("deferred_room_states")
    if not isinstance(deferred, dict):
        errors.append("deferred_room_states-invalid")
    else:
        for room_key, parked in deferred.items():
            if not isinstance(parked, list):
                errors.append(f"deferred_room_states[{room_key!r}]-invalid")
                continue
            for value in parked:
                if not isinstance(value, list) or len(value) != 2 or str(value[0]) not in state_sigs:
                    errors.append(f"deferred_room_states[{room_key!r}]-bad-entry={value!r}")
                    break
    return errors


# Purpose: Repair checkpoint-only counters when the durable action ledger is sound.
def _repair_native_resume_derived_counter_drift(session: dict[str, Any]) -> dict[str, int] | None:
    """Repair checkpoint-only counters when the durable action ledger is sound.

    ``attempted_keys`` is the authoritative restart ledger.  Several historical
    checkpoint writers could compact executable VM states while deriving one or
    more scheduler counters from a different subset of that ledger.  The result
    is internally contradictory metadata even though the durable action history
    itself is complete.

    Repair is intentionally narrow: every validation error must be one of the
    three counters derived from ``attempted_keys``.  State references, queues,
    snapshots, transition records, and all other scheduler fields must already
    validate.  A checkpoint establishes a new stagnation/service baseline, so
    rebasing those cursors to the ledger length is lossless; lifetime progress is
    retained separately in canonical analysis.
    """
    resume = session.get("resume")
    if not isinstance(resume, dict):
        return None
    if not (str(resume.get("kind") or "") == TRAVERSAL_RESUME_KIND or int(resume.get("version") or 0) >= TRAVERSAL_RESUME_VERSION):
        return None
    errors = _native_resume_errors(resume)
    if not errors:
        return None
    repairable_prefixes = (
        "attempt_count=",
        "attempts_since_last_room=",
        "serviced_room_attempt_start=",
    )
    if any(not error.startswith(repairable_prefixes) for error in errors):
        return None
    attempted = resume.get("attempted_keys")
    if not isinstance(attempted, list) or any(not isinstance(pair, list) or len(pair) != 2 for pair in attempted):
        return None

    old_attempt_count = int(resume.get("attempt_count") or 0)
    old_service_start = int(resume.get("serviced_room_attempt_start") or 0)
    authoritative_count = len(attempted)
    resume["attempt_count"] = authoritative_count
    resume["last_room_discovery_attempt"] = authoritative_count
    resume["attempts_since_last_room"] = 0
    resume["serviced_room_attempt_start"] = min(max(0, old_service_start), authoritative_count)
    session["resume"] = resume
    return {
        "old": old_attempt_count,
        "new": authoritative_count,
        "service_old": old_service_start,
        "service_new": int(resume["serviced_room_attempt_start"]),
    }


# Purpose: Handle checkpoint resume kind for this operation.
def _checkpoint_resume_kind(session: dict[str, Any]) -> str:
    """Handle checkpoint resume kind for this stage of the Interactive Fiction pipeline."""
    resume = session.get("resume")
    if not isinstance(resume, dict):
        return "legacy-adoptable"
    if str(resume.get("kind") or "") == TRAVERSAL_RESUME_KIND or int(resume.get("version") or 0) >= TRAVERSAL_RESUME_VERSION:
        errors = _native_resume_errors(resume)
        if errors:
            raise RuntimeError(
                "native traversal checkpoint scheduler state is incomplete/corrupt: "
                + "; ".join(errors)
            )
        return "native"
    # v113 wrote scheduler fields under resume.version=2.  It is an older format
    # after v114, but it is still scheduler-aware and should be migrated in place
    # rather than thrown through graph-only legacy adoption.
    scheduler_v2_fields = {
        "frontier_preferred_pops", "material_progress_generation",
        "room_service_attempts", "deferred_room_states",
        "serviced_room_key", "serviced_room_capability_key",
        "serviced_room_attempt_start",
    }
    if int(resume.get("version") or 0) == 2 and scheduler_v2_fields.issubset(resume):
        return "native-v2"
    return "legacy-resumable"
