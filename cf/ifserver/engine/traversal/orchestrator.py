# =============================================================================
# CINTERFORGE IF TRAVERSAL COMPONENT
# Top-level traversal entry, transcript/player execution, canonical graph refresh.
# Loaded by engine/traversal.py into the shared engine namespace.
# =============================================================================

SOURCE = r'''# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Runs Agatha's authoritative traversal, scheduling, puzzle ownership, command execution, and checkpoint loop.
# This is the central runtime orchestrator: it selects work, submits probes, adopts verified progress, and publishes telemetry.
# Canonical VM state is single-writer; speculative workers may observe but must never independently commit game history.
# =============================================================================

"""Run Agatha\u2019s authoritative traversal scheduler, specialist expeditions, puzzle execution, checkpointing, telemetry, and live control service.

Architecture notes:
- Canonical solver/runtime state remains the source of truth.
- Persisted references should remain portable and relative to the story output tree.
- Presentation data may describe state but must never become a second mutable model.
- Authoritative VM mutation stays on the designated single-writer traversal path.
"""

from __future__ import annotations

import importlib
import secrets
from cinter.ifserver.engine.shutdown_policy import authorize_shutdown_request

# Purpose: Traverse zmachine.
def traverse_zmachine(runtime: Path, graph: dict[str, Any], output_dir: Path, *, max_states: int | None = None, render_frames: bool = True) -> dict[str, Any]:
    # Runtime state, saves, Puzzle Solver state, specialist state, and live UI
    # must never share the immutable --update-data Graph output directory.
    _assert_if_runtime_output_directory(output_dir)
    # Bind the engine to this STORY's staged vocabulary before any solver work
    # is resumed or generated.  load_vocabulary() also rebinds modules that
    # imported named vocabulary groups during engine assembly, so every semantic
    # helper sees Human-in-the-Loop edits immediately and consistently.
    """Handle traverse zmachine for this stage of the Interactive Fiction pipeline."""
    vocabulary_path = stage_vocabulary_data(output_dir)
    load_vocabulary(vocabulary_path, propagate=True)
    primary_play_agent = str(os.environ.get("CINTERFORGE_IF_PRIMARY_AGENT") or "Agatha").strip().title() or "Agatha"
    if primary_play_agent not in {"Agatha", "Holmes", "Perot", "Watson"}:
        primary_play_agent = "Agatha"
    print(
        f"[interactive_fiction] vocabulary loaded story={graph.get('story_id')} path={vocabulary_path}",
        flush=True,
    )

    # Unlimited by default. A positive explicit/environment limit is a debug
    # escape hatch only and is reported distinctly as state_limit_reached.
    if max_states is None:
        max_states = int(os.environ.get("CINTERFORGE_IF_TRAVERSAL_MAX_STATES", str(DEFAULT_MAX_STATES)))
    max_states = max(0, int(max_states))

    # Traversal VM saves live inside the story graph folder so interrupted or
    # subsequent maintainer runs can continue the exact frontier. Deleting the
    # story graph folder is therefore the explicit clean-start operation.
    snapshot_dir = output_dir / "TraversalState"
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    # Every durable VM snapshot owns a transcript sidecar.  A Quetzal save is
    # the machine state; these sidecars are the human-readable history that led
    # to that exact state.  Keeping them adjacent makes transcript history game
    # data just like the map/graph and lets save/restore move both together.
    def _snapshot_transcript_paths(snapshot: Path) -> tuple[Path, Path]:
        base = snapshot.with_suffix("")
        return (base.with_name(base.name + ".transcript.jsonl"),
                base.with_name(base.name + ".transcript.txt"))

    def _read_snapshot_transcript(snapshot: Path) -> list[dict[str, Any]]:
        jsonl_path, _ = _snapshot_transcript_paths(snapshot)
        if not jsonl_path.is_file():
            return []
        rows: list[dict[str, Any]] = []
        try:
            for line in jsonl_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                value = json.loads(line)
                if isinstance(value, dict):
                    rows.append(dict(value))
        except Exception:
            return []
        return rows

    def _write_snapshot_transcript(snapshot: Path, rows: list[dict[str, Any]]) -> None:
        jsonl_path, text_path = _snapshot_transcript_paths(snapshot)
        jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        json_tmp = jsonl_path.with_suffix(jsonl_path.suffix + ".tmp")
        text_tmp = text_path.with_suffix(text_path.suffix + ".tmp")
        json_tmp.write_text(
            "".join(json.dumps(dict(row), ensure_ascii=False) + "\n" for row in rows),
            encoding="utf-8",
        )
        text_parts: list[str] = []
        for row in rows:
            command = str(row.get("command") or row.get("text") or "").strip()
            response = str(row.get("response") or "").strip()
            if command:
                text_parts.append(f"> {command}")
            if response:
                text_parts.append(response)
            if command or response:
                text_parts.append("")
        text_tmp.write_text("\n".join(text_parts), encoding="utf-8")
        os.replace(json_tmp, jsonl_path)
        os.replace(text_tmp, text_path)

    def _extend_snapshot_transcript(
        parent_snapshot: Path | None, child_snapshot: Path, *, command: str, response: str,
        agent: str = "Agatha",
    ) -> None:
        rows = _read_snapshot_transcript(parent_snapshot) if parent_snapshot is not None else []
        rows.append({
            "sequence": len(rows) + 1,
            "agent": agent,
            "command": str(command or "").strip(),
            "response": str(response or "").strip(),
        })
        _write_snapshot_transcript(child_snapshot, rows)

    def _copy_snapshot_transcript(source_snapshot: Path, destination_snapshot: Path) -> None:
        source_jsonl, source_text = _snapshot_transcript_paths(source_snapshot)
        destination_jsonl, destination_text = _snapshot_transcript_paths(destination_snapshot)
        for source_sidecar, destination_sidecar in ((source_jsonl, destination_jsonl), (source_text, destination_text)):
            if source_sidecar.is_file():
                destination_sidecar.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_sidecar, destination_sidecar)

    # Complete chronological team transcript. Snapshot sidecars above answer
    # "how did this exact VM state get here?"; these files answer "what did the
    # whole expedition try?" and therefore include Agatha and every specialist,
    # including failed/no-change commands that never become canonical states.
    team_transcript_jsonl = output_dir / "complete_transcript.jsonl"
    team_transcript_text = output_dir / "complete_transcript.txt"
    team_transcript_lock = threading.Lock()

    def _append_complete_transcript(*, agent: str, command: str, response: str) -> None:
        command_text = str(command or "").strip()
        response_text = str(response or "").strip()
        if not command_text and not response_text:
            return
        with team_transcript_lock:
            sequence_value = 1
            if team_transcript_jsonl.is_file():
                try:
                    sequence_value = sum(1 for line in team_transcript_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()) + 1
                except OSError:
                    sequence_value = 1
            row = {
                "sequence": sequence_value,
                "agent": str(agent or "Agatha"),
                "command": command_text,
                "response": response_text,
            }
            team_transcript_jsonl.parent.mkdir(parents=True, exist_ok=True)
            with team_transcript_jsonl.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            with team_transcript_text.open("a", encoding="utf-8") as stream:
                stream.write(f"[{row['agent']}] > {command_text}\n")
                if response_text:
                    stream.write(response_text + "\n")
                stream.write("\n")

    def _transcript_rows_as_session_events(rows: list[dict[str, Any]], *, agent: str = "Player") -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        event_id = 1
        for row in rows:
            command = str(row.get("command") or "").strip()
            response = str(row.get("response") or "").strip()
            original_agent = str(row.get("agent") or agent).strip() or agent
            if command:
                events.append({"event_id": event_id, "agent": agent, "speaker": original_agent, "kind": "command", "text": command})
                event_id += 1
            if response:
                events.append({"event_id": event_id, "agent": agent, "speaker": "Game", "kind": "game", "text": response})
                event_id += 1
        return events

    # -------------------------------------------------------------------------
    # HUMAN-READABLE SOLUTION CHAINS
    # -------------------------------------------------------------------------
    # ``solutions.json`` is an optional graph-local test oracle.  It contains
    # human-readable goals and ordered steps, never structural object ids.  The
    # same chain representation can later be grown from runtime discoveries;
    # preloading it simply lets us test execution independently of discovery.
    solution_path = output_dir / "solutions.json"
    solution_lock = threading.RLock()

    def _normalize_solution_step(raw: dict[str, Any], solution_id: str, index: int) -> dict[str, Any] | None:
        step_id = re.sub(r"[^a-z0-9-]+", "-", str(raw.get("id") or f"step-{index+1}").strip().casefold()).strip("-")
        at = re.sub(r"\s+", " ", str(raw.get("at") or "")).strip()
        when = re.sub(r"\s+", " ", str(raw.get("when") or "")).strip()
        action = re.sub(r"\s+", " ", str(raw.get("do") or raw.get("action") or "")).strip()
        verify = re.sub(r"\s+", " ", str(raw.get("verify") or "")).strip()
        requires = [re.sub(r"\s+", " ", str(value)).strip() for value in (raw.get("requires") or []) if str(value).strip()]
        if not step_id or not action or not (at or when):
            return None
        result = {"id": step_id, "do": action, "requires": requires}
        if at: result["at"] = at
        if when: result["when"] = when
        if verify: result["verify"] = verify
        if bool(raw.get("repeat")): result["repeat"] = True
        return result

    def _normalize_solution(raw: dict[str, Any]) -> dict[str, Any] | None:
        solution_id = re.sub(r"[^a-z0-9-]+", "-", str(raw.get("id") or "").strip().casefold()).strip("-")
        goal = re.sub(r"\s+", " ", str(raw.get("goal") or "")).strip()
        if not solution_id or not goal or not isinstance(raw.get("steps"), list):
            return None
        steps = []
        for index, value in enumerate(raw.get("steps") or []):
            if not isinstance(value, dict):
                return None
            step = _normalize_solution_step(value, solution_id, index)
            if step is None:
                return None
            steps.append(step)
        if not steps:
            return None
        return {"id": solution_id, "goal": goal, "steps": steps}

    def _load_story_solutions() -> list[dict[str, Any]]:
        if not solution_path.is_file():
            return []
        try:
            payload = json.loads(solution_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RuntimeError(f"Invalid solution JSON: {solution_path}: {exc}") from exc
        rows = payload.get("solutions") if isinstance(payload, dict) else payload
        if not isinstance(rows, list):
            raise RuntimeError(f"solutions.json has the wrong schema: {solution_path}. Expected a top-level 'solutions' array.")
        normalized = []
        invalid = 0
        seen = set()
        for raw in rows:
            row = _normalize_solution(raw) if isinstance(raw, dict) else None
            if row is None or row["id"] in seen:
                invalid += 1
                continue
            seen.add(row["id"]); normalized.append(row)
        if invalid:
            raise RuntimeError(f"solutions.json contains {invalid} invalid or duplicate solution chain(s): {solution_path}")
        return normalized

    story_solutions = _load_story_solutions()
    solution_progress = graph.setdefault("analysis", {}).setdefault("story_solution_progress", {})
    solution_revision = hashlib.sha256(
        json.dumps(story_solutions, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:16] if story_solutions else ""
    if str(solution_progress.get("solution_revision") or "") != solution_revision:
        # Solution semantics changed. Do not inherit completion claims produced
        # by an older executor/schema; that would make a corrected walkthrough
        # silently skip work. This resets only the Solution oracle ledger, never
        # Agatha's canonical game save or learned world state.
        solution_progress.clear()
        solution_progress["solution_revision"] = solution_revision
    completed_solution_steps = {
        str(value) for value in (solution_progress.get("completed_steps") or []) if str(value)
    }

    def _solution_step_key(solution_id: str, step_id: str) -> str:
        return f"{str(solution_id).strip().casefold()}/{str(step_id).strip().casefold()}"

    def _publish_story_solutions() -> None:
        analysis = graph.setdefault("analysis", {})
        published = []
        completed_count = 0
        active_key = str(solution_progress.get("active_step") or "")
        for chain in story_solutions:
            chain_copy = dict(chain)
            published_steps = []
            for step in chain.get("steps") or []:
                step_copy = dict(step)
                key = _solution_step_key(str(chain.get("id") or ""), str(step.get("id") or ""))
                done = key in completed_solution_steps
                step_copy["status"] = "complete" if done else ("current" if key == active_key else "remaining")
                completed_count += int(done)
                published_steps.append(step_copy)
            chain_copy["steps"] = published_steps
            chain_copy["status"] = "complete" if published_steps and all(step.get("status") == "complete" for step in published_steps) else "active"
            published.append(chain_copy)
        analysis["story_solutions"] = published
        analysis["story_solution_count"] = len(story_solutions)
        analysis["story_solution_step_count"] = sum(len(row.get("steps") or []) for row in story_solutions)
        analysis["story_solution_completed_step_count"] = completed_count
        solution_progress["completed_steps"] = sorted(completed_solution_steps)

    def _complete_solution_action(action: str, rows: list[dict[str, Any]]) -> None:
        changed = False
        action_key = str(action or "").strip().casefold()
        for row in rows:
            if not bool(row.get("completes_step", True)):
                continue
            if str(row.get("action") or "").strip().casefold() != action_key:
                continue
            key = _solution_step_key(str(row.get("solution_id") or ""), str(row.get("step_id") or ""))
            if key not in completed_solution_steps:
                completed_solution_steps.add(key)
                changed = True
        if changed:
            solution_progress["completed_steps"] = sorted(completed_solution_steps)
            solution_progress["last_completed_action"] = str(action or "")
            solution_progress["last_completed_at"] = datetime.now(timezone.utc).isoformat()
            solution_progress.pop("active_step", None)
            _publish_story_solutions()

    _SOLUTION_STOP_WORDS = {
        "about", "after", "again", "against", "along", "and", "before", "bring", "complete",
        "discover", "every", "find", "from", "here", "into", "leads", "make", "near", "otherwise",
        "resolve", "should", "that", "the", "then", "there", "things", "this", "through", "toward",
        "understand", "where", "with", "gone", "available", "ready",
    }

    def _solution_context(probe: dict[str, Any]) -> str:
        room_observation = str(probe.get("observation") or "")
        room = _room_label(room_observation)
        visible_names = " ".join(str(obj.get("name") or "") for obj in _visible_structural_objects(graph, probe) if isinstance(obj, dict))
        inventory_names = " ".join(_inventory_names(probe))
        local_response = str(probe.get("raw_action_response") or probe.get("action_response") or "").strip()
        if not local_response:
            local_response = room_observation
            if room:
                index = local_response.casefold().rfind(room.casefold())
                if index >= 0: local_response = local_response[index:]
        return re.sub(r"\s+", " ", " ".join((room, visible_names, inventory_names, local_response))).casefold()

    def _solution_phrase_matches(phrase: str, context: str) -> bool:
        phrase = re.sub(r"\s+", " ", str(phrase or "")).strip().casefold()
        if not phrase: return True
        if phrase in context: return True
        tokens = [token for token in re.findall(r"[a-z][a-z0-9'-]*", phrase) if len(token) >= 3 and token not in _SOLUTION_STOP_WORDS]
        return bool(tokens and all(token in context for token in tokens[-2:]))

    # Solution room labels refer to canonical static room names. Successful
    # resolutions are stable for the life of this traversal, so do not rescan
    # every graph node for the same labels on every scheduler turn.  Misses are
    # deliberately not cached because v3 traversal enrichment can teach the
    # graph additional room identities later.
    solution_room_id_cache: dict[str, str] = {}

    def _solution_room_id(label: str) -> str:
        wanted = re.sub(r"\s+", " ", str(label or "")).strip().casefold()
        if not wanted:
            return ""
        cached = solution_room_id_cache.get(wanted)
        if cached:
            return cached
        exact = []
        fuzzy = []
        wanted_tokens = [t for t in re.findall(r"[a-z0-9]+", wanted) if len(t) >= 2 and t not in {"at", "in", "on", "of", "the"}]
        for node in graph.get("nodes", []) or []:
            if str(node.get("type") or "") != "object" or str(node.get("semantic_role") or "") != "room":
                continue
            name = re.sub(r"\s+", " ", str(node.get("name") or "")).strip().casefold()
            if not name:
                continue
            if name == wanted:
                exact.append(str(node.get("id") or ""))
            elif wanted in name or name in wanted:
                fuzzy.append((0, len(name), str(node.get("id") or "")))
            elif wanted_tokens and all(token in name for token in wanted_tokens):
                fuzzy.append((1, len(name), str(node.get("id") or "")))
        if exact:
            solution_room_id_cache[wanted] = exact[0]
            return exact[0]
        if fuzzy:
            fuzzy.sort()
            solution_room_id_cache[wanted] = fuzzy[0][2]
            return fuzzy[0][2]
        return ""

    def _solution_requirements_met(step: dict[str, Any], probe: dict[str, Any]) -> bool:
        requirements = list(step.get("requires") or [])
        if not requirements: return True
        inventory_context = " ".join(_inventory_names(probe)).casefold()
        return all(_solution_phrase_matches(requirement, inventory_context) for requirement in requirements)

    def _solution_step_already_satisfied(step: dict[str, Any], probe: dict[str, Any]) -> bool:
        """Recognize generic idempotent Solution steps from the live state.

        This intentionally covers only facts that are safe to infer without
        story knowledge: already carrying an acquired object, and a requested
        light/device already visibly active. Puzzle effects remain VM-verified.
        """
        action = re.sub(r"\s+", " ", str(step.get("do") or "")).strip().casefold()
        inventory_context = " ".join(_inventory_names(probe)).casefold()
        observation_context = _solution_context(probe)
        match = re.match(r"^(?:take|get|carry)\s+(.+)$", action)
        if match and _solution_phrase_matches(match.group(1), inventory_context):
            return True
        match = re.match(r"^(?:turn on|switch on|light|ignite)\s+(.+)$", action)
        if match and _solution_phrase_matches(match.group(1), inventory_context):
            active_words = ("providing light", " lit", "lighted", "switched on", "turned on")
            if any(word in observation_context or word in inventory_context for word in active_words):
                return True
        return False

    def _mark_solution_step_complete(step: dict[str, Any], reason: str) -> None:
        key = str(step.get("key") or "")
        if not key or key in completed_solution_steps:
            return
        completed_solution_steps.add(key)
        solution_progress["completed_steps"] = sorted(completed_solution_steps)
        solution_progress["last_completed_action"] = str(step.get("do") or "")
        solution_progress["last_completed_at"] = datetime.now(timezone.utc).isoformat()
        solution_progress["last_completion_reason"] = str(reason or "")
        solution_progress.pop("active_step", None)
        _publish_story_solutions()

    def _unfinished_solution_steps() -> list[dict[str, Any]]:
        rows = []
        with solution_lock:
            chains = [dict(row) for row in story_solutions]
        for chain_index, chain in enumerate(chains):
            for step_index, step in enumerate(chain.get("steps") or []):
                key = _solution_step_key(str(chain.get("id") or ""), str(step.get("id") or f"step-{step_index+1}"))
                if key in completed_solution_steps:
                    continue
                rows.append({
                    "key": key, "solution_id": str(chain.get("id") or ""), "solution_goal": str(chain.get("goal") or ""),
                    "step_id": str(step.get("id") or f"step-{step_index+1}"), "chain_index": chain_index, "step_index": step_index, **dict(step),
                })
        return rows

    def _story_solution_action_rows(probe: dict[str, Any]) -> list[dict[str, Any]]:
        """Return the first runnable deterministic Solution route/action.

        Solution chains and steps already have a strict authored order.  The old
        implementation nevertheless routed *every* unfinished step and sorted
        the resulting candidates by ``(chain_index, step_index, route_length)``.
        Because each chain/step pair is unique, route length can never outrank a
        later authored step.  Walking the ordered frontier and returning the
        first runnable step is therefore semantically equivalent, while avoiding
        dozens of graph scans/BFS traversals on every Agatha command.
        """
        if not story_solutions:
            return []
        room_info = _static_room_for_probe(graph, probe) or {}
        current_room_id = str(room_info.get("id") or probe.get("structural_room_id") or "").strip()
        context = _solution_context(probe)
        for step in _unfinished_solution_steps():
            if _solution_step_already_satisfied(step, probe):
                _mark_solution_step_complete(step, "already_satisfied")
                continue
            target_room_id = _solution_room_id(str(step.get("at") or ""))
            # ``at`` is a destination. A local ``when`` condition is tested only
            # after arrival; otherwise a condition such as "snake blocks passage"
            # would prevent the executor from ever routing to the snake. Steps
            # without an ``at`` remain event/condition driven.
            when = str(step.get("when") or "").strip()
            route: list[str] = []
            if target_room_id and current_room_id and target_room_id != current_room_id:
                route = (
                    _proven_room_path_actions(graph, current_room_id, target_room_id)
                    or _structural_path_actions(graph, current_room_id, target_room_id)
                )
                if not route:
                    continue
            elif when and not _solution_phrase_matches(when, context):
                continue
            if not _solution_requirements_met(step, probe):
                continue

            solution_progress["active_step"] = str(step.get("key") or "")
            _publish_story_solutions()
            common = {
                "repeat": bool(step.get("repeat")), "solution_id": str(step.get("solution_id") or ""),
                "solution_goal": str(step.get("solution_goal") or ""), "step_id": str(step.get("step_id") or ""),
                "at": str(step.get("at") or ""), "when": str(step.get("when") or ""),
                "requires": list(step.get("requires") or []), "verify": str(step.get("verify") or ""),
                "target_room_id": target_room_id,
            }
            if route:
                return [{"action": str(route[0]).strip().casefold(), "completes_step": False, "route": list(route), **common}]
            action = re.sub(r"\s+", " ", str(step.get("do") or "")).strip().casefold()
            return [{"action": action, "completes_step": True, **common}] if action else []
        return []

    def _story_solution_actions(probe: dict[str, Any]) -> tuple[str, ...]:
        return tuple(row["action"] for row in _story_solution_action_rows(probe))

    def _story_solution_repeat_actions(probe: dict[str, Any]) -> set[str]:
        return {row["action"] for row in _story_solution_action_rows(probe) if row.get("repeat") and row.get("completes_step", True)}

    _publish_story_solutions()

    loaded_sources = [str(solution_path)] if solution_path.is_file() else []
    print(
        f"[interactive_fiction] story solutions loaded story={graph.get('story_id')} "
        f"chains={len(story_solutions)} steps={sum(len(row.get('steps') or []) for row in story_solutions)} "
        f"sources={loaded_sources!r}", flush=True,
    )

    # -------------------------------------------------------------------------
    # HUMAN PLAYER INTERPRETER
    # -------------------------------------------------------------------------
    # Player is not a solver worker. Player owns a private Frotz save stream,
    # rooted at the same initial game state but completely independent of
    # Agatha's canonical traversal branch. Persisted save references are relative.
    player_state_dir = snapshot_dir / "Player"
    player_state_dir.mkdir(parents=True, exist_ok=True)
    player_state_path = player_state_dir / "player_session.json"
    player_lock = threading.Lock()
    verified_play_enabled = os.environ.get("CINTERFORGE_IF_PLAY_AVAILABLE", "1").strip() == "1"

    def _verified_play_seed() -> int:
        """Return the RNG seed frozen by --update-data for deterministic Play.

        Player's pristine Follow/Play save must be created under the same seed as
        the verified replay. The generic traversal ``start.sav`` is solver-owned
        and may have been created with a different probe seed. A restored Quetzal
        owns its saved RNG state, so launching Frotz later with the correct ``-s``
        value cannot repair a wrongly-seeded start save.
        """
        frozen_graph_dir = Path(os.environ.get("CINTERFORGE_IF_FROZEN_GRAPH_DIR", "")).expanduser()
        atlas_path = frozen_graph_dir / "deterministic_atlas.json"
        if not atlas_path.is_file():
            return 1
        payload = json.loads(atlas_path.read_text(encoding="utf-8"))
        return max(1, int(payload.get("random_seed") or 1))

    def _load_player_state() -> dict[str, Any]:
        """Load the human Player's independent interpreter/session state."""
        if player_state_path.is_file():
            try:
                value = json.loads(player_state_path.read_text(encoding="utf-8"))
                if isinstance(value, dict):
                    return value
            except Exception:
                pass
        return {"schema":"cinterforge.if.player-session.v1","current_location":"Game Start","current_room":"",
                "inventory":[],"visited_rooms":[],"seen_objects":[],"events":[],"commands_issued":0,
                "score_current":None,"score_maximum":((graph.get("analysis") or {}).get("scoring") or {}).get("maximum_score"),
                "score_rank":"","story_complete":False,"snapshot":"","last_command":"","last_response":"",
                "verified_play_pc":0 if verified_play_enabled else None,
                "verified_play_sequence":0 if verified_play_enabled else None}

    player_state = _load_player_state()
    # The deterministic Follow/Lead handoff must never infer walkthrough progress
    # from a room name.  The same structural room can be reached with different
    # inventory, puzzle flags, score, and random-event state.  Older Player state
    # files have no explicit proof counter: only a truly untouched session is
    # safely equivalent to verified Play command 0.
    if not verified_play_enabled:
        player_state["verified_play_pc"] = None
        player_state["verified_play_sequence"] = None
    else:
        if "verified_play_pc" not in player_state:
            player_state["verified_play_pc"] = 0 if int(player_state.get("commands_issued") or 0) == 0 else None
        if "verified_play_sequence" not in player_state:
            player_state["verified_play_sequence"] = 0 if player_state.get("verified_play_pc") == 0 else None

    def _story_known_score_maximum() -> int | None:
        """Return and persist the story-authored maximum score once disclosed.

        SCORE ceilings are story metadata, not branch-local gameplay state.  A
        Player/Agatha/specialist save can have a different current score, but once
        the story has said "out of a possible N" we should never regress the UI
        to ``/?`` merely because a later status-bar observation omits N.
        """
        scoring = graph.setdefault("analysis", {}).setdefault("scoring", {})
        value = scoring.get("maximum_score")
        if value is None:
            disclosed = str(scoring.get("score_probe_response") or "")
            if disclosed:
                parsed = _probe_score_max({"raw_action_response": disclosed})
                if parsed is not None:
                    value = int(parsed)
            # Older checkpoints may have persisted the SCORE transcript in the
            # session journal before ``analysis.scoring.maximum_score`` existed.
            # Recover that durable story disclosure on resume rather than showing
            # ``/?`` until somebody happens to issue SCORE again.
            if value is None:
                for journal_path in (
                    output_dir / "Sessions" / "Agatha.jsonl",
                    output_dir / "agatha_session_history.jsonl",
                ):
                    if not journal_path.is_file():
                        continue
                    try:
                        parsed = None
                        with journal_path.open("rb") as handle:
                            handle.seek(0, os.SEEK_END)
                            end = handle.tell()
                            chunk_size = 1024 * 1024
                            overlap = 512
                            while end > 0 and parsed is None:
                                start = max(0, end - chunk_size)
                                handle.seek(start, os.SEEK_SET)
                                chunk = handle.read(end - start).decode("utf-8", errors="replace")
                                parsed = _probe_score_max({"raw_action_response": chunk})
                                if start == 0:
                                    break
                                end = start + overlap
                    except Exception:
                        parsed = None
                    if parsed is not None:
                        value = int(parsed)
                        break
            if value is not None:
                scoring["maximum_score"] = int(value)
                scoring["completion_objective"] = f"score:{int(value)}/{int(value)}"
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    known_story_score_maximum = _story_known_score_maximum()
    if player_state.get("score_maximum") is None and known_story_score_maximum is not None:
        player_state["score_maximum"] = int(known_story_score_maximum)

    def _save_player_state() -> None:
        """Persist Player state atomically with STORY-relative references."""
        temporary_path = player_state_path.with_suffix(".json.tmp")
        temporary_path.write_text(json.dumps(player_state, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
        os.replace(temporary_path, player_state_path)

    player_saves_dir = player_state_dir / "Saves"
    player_saves_dir.mkdir(parents=True, exist_ok=True)
    player_saves_index_path = player_saves_dir / "player_saves.json"

    def _load_player_saves() -> list[dict[str, Any]]:
        """Load Player manual save-slot metadata without exposing filesystem paths."""
        if not player_saves_index_path.is_file():
            return []
        try:
            value = json.loads(player_saves_index_path.read_text(encoding="utf-8"))
            rows = value.get("saves") if isinstance(value, dict) else value
            return [dict(row) for row in (rows or []) if isinstance(row, dict)]
        except Exception:
            return []

    def _save_player_saves(rows: list[dict[str, Any]]) -> None:
        """Persist the Player manual save-slot index atomically."""
        temp = player_saves_index_path.with_suffix(".json.tmp")
        temp.write_text(json.dumps({"schema":"cinterforge.if.player-saves.v1","saves":rows}, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
        os.replace(temp, player_saves_index_path)

    def _player_save_rows_public() -> list[dict[str, Any]]:
        """Return browser-safe manual save metadata."""
        return [{k: row.get(k) for k in ("id","label","location","room","created_at","commands_issued","origin") if row.get(k) is not None} for row in _load_player_saves()]

    def _agatha_runnable_state(save_id: str) -> tuple[str, dict[str, Any]]:
        """Resolve one currently runnable authoritative Agatha checkpoint.

        Agatha's scheduler owns many top-level TraversalState saves.  Only states
        still present in the live resume ledger are offered for Player import; a
        retired/cold/speculative save must never be promoted merely because its
        file still happens to exist on disk.
        """
        resume = session.get("resume") if isinstance(session, dict) else None
        resume = resume if isinstance(resume, dict) else {}
        states = resume.get("states") if isinstance(resume.get("states"), dict) else {}
        sig = str(save_id or "").strip()
        state = states.get(sig)
        if not sig or not isinstance(state, dict):
            raise KeyError(f"Agatha save is no longer runnable: {sig or '<missing>'}")
        snapshot_name = Path(str(state.get("snapshot") or f"{sig}.sav")).name
        source = snapshot_dir / snapshot_name
        if not source.is_file():
            raise RuntimeError(f"Agatha save payload is missing: {snapshot_name}")
        return sig, state

    def _copy_agatha_save_to_player(save_id: str) -> dict[str, Any]:
        """Copy one runnable Agatha checkpoint into Player's durable save slots.

        This is deliberately a byte-for-byte copy.  Agatha's source save and
        canonical traversal ownership remain untouched; Player receives a new
        independent payload plus Player-save metadata and may restore it later.
        """
        with player_lock:
            sig, state = _agatha_runnable_state(save_id)
            snapshot_name = Path(str(state.get("snapshot") or f"{sig}.sav")).name
            source = snapshot_dir / snapshot_name

            rows = _load_player_saves()
            used = {str(row.get("id") or "") for row in rows}
            ordinal = 1
            while f"save-{ordinal}" in used:
                ordinal += 1
            player_save_id = f"save-{ordinal}"
            filename = f"{player_save_id}.sav"
            destination = player_saves_dir / filename

            # Publish the copy atomically so Restore can never observe a partial
            # Frotz save if Agatha's scheduler happens to checkpoint concurrently.
            fd, temporary_name = tempfile.mkstemp(
                prefix=f".{filename}.", suffix=".tmp", dir=str(player_saves_dir)
            )
            os.close(fd)
            temporary = Path(temporary_name)
            try:
                shutil.copy2(source, temporary)
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)
            source_transcript_rows = _read_snapshot_transcript(source)
            if not source_transcript_rows:
                # Legacy checkpoints predate snapshot transcript sidecars.  Their
                # exact parser path is still authoritative, so preserve the
                # commands now and attach any response we can identify from the
                # durable successful-command ledger without inventing text.
                command_ledger = list(session.get("successful_commands") or [])
                rebuilt: list[dict[str, Any]] = []
                ledger_index = 0
                for path_command in [str(value) for value in (state.get("path") or []) if str(value).strip()]:
                    matched_response = ""
                    for index in range(ledger_index, len(command_ledger)):
                        ledger_row = command_ledger[index]
                        if not isinstance(ledger_row, dict):
                            continue
                        if str(ledger_row.get("command") or "").casefold() == path_command.casefold():
                            matched_response = str(ledger_row.get("response") or "")
                            ledger_index = index + 1
                            break
                    rebuilt.append({"sequence": len(rebuilt) + 1, "agent": "Agatha", "command": path_command, "response": matched_response})
                if rebuilt:
                    _write_snapshot_transcript(source, rebuilt)
            _copy_snapshot_transcript(source, destination)

            location = str(state.get("label") or state.get("structural_room_id") or "Agatha checkpoint")
            room_id = str(state.get("structural_room_id") or "")
            path = [str(value) for value in (state.get("path") or []) if str(value).strip()]
            inventory = _inventory_object_phrases(str(state.get("inventory_text") or ""))

            # A Player takeover inherits two different kinds of state:
            #   1. the selected Agatha checkpoint's exact VM bytes (inventory,
            #      score, object positions, puzzle mutations, etc.); and
            #   2. Agatha's accumulated *canonical knowledge* at copy time.
            #
            # Rooms/Objects in the UI are discovery counters, not properties of
            # one historical Frotz save.  Initializing them from only the current
            # room/inventory made a takeover look as though the Player had forgotten
            # everything Agatha had already discovered.  Copy the authoritative
            # canonical discovery sets, then let Player extend them independently.
            inherited_rooms = sorted(_observed_static_room_ids(graph))
            if room_id and room_id not in inherited_rooms:
                inherited_rooms.append(room_id)

            object_catalog = _dashboard_object_catalog(
                graph, location_catalog=list(graph.get("locations") or [])
            )
            logistics_rows = list(((graph.get("logistics") or {}).get("items") or {}).values())
            found_by_z = {
                str(rec.get("z_object_id") or "").strip()
                for rec in logistics_rows
                if str(rec.get("z_object_id") or "").strip()
                and str(rec.get("status") or "found").casefold() != "not_found"
            }
            found_runtime_names = {
                _normalized_object_name(str(rec.get("name") or "")).casefold()
                for rec in logistics_rows
                if not str(rec.get("z_object_id") or "").strip()
                and str(rec.get("status") or "found").casefold() != "not_found"
                and _normalized_object_name(str(rec.get("name") or ""))
            }
            inherited_objects: list[str] = []
            for item in object_catalog:
                zid = str(item.get("z_object_id") or "").strip()
                name = _normalized_object_name(str(item.get("name") or ""))
                if not name:
                    continue
                found = zid in found_by_z if zid else name.casefold() in found_runtime_names
                if found and name not in inherited_objects:
                    inherited_objects.append(name)
            for name in inventory:
                if name not in inherited_objects:
                    inherited_objects.append(name)

            # Query SCORE against the copied checkpoint without mutating either
            # Agatha or Player.  A Quetzal save contains the exact story state,
            # but our Player-save index also needs the presentation metadata
            # exposed by story-authored SCORE output (current points, maximum,
            # and rank/title).  This makes a takeover inherit the checkpoint's
            # actual scoring state instead of the current graph-wide score.
            score_output = _run_commands(runtime, ["score"], restore_snapshot=source)
            score_probe = {"raw_action_response": score_output, "action_response": score_output}
            inherited_score = _probe_score(score_probe)
            inherited_score_max = _probe_score_max(score_probe)
            inherited_score_rank = _probe_score_rank(score_probe)
            if inherited_score_max is None:
                inherited_score_max = _story_known_score_maximum()

            row = {
                "id": player_save_id,
                "label": f"Agatha \u2014 {location}",
                "origin": "Agatha",
                "agatha_signature": sig,
                "location": location,
                "room": room_id,
                "inventory": inventory,
                "seen_objects": inherited_objects,
                "objects_found_count": int(_dashboard_object_progress(graph, object_catalog=object_catalog)[0]),
                "visited_rooms": inherited_rooms,
                "commands_issued": len(path),
                "score_current": int(inherited_score) if inherited_score is not None else None,
                "score_maximum": int(inherited_score_max) if inherited_score_max is not None else None,
                "score_rank": str(inherited_score_rank or ""),
                "last_command": path[-1] if path else "",
                "last_response": str(state.get("observation") or ""),
                "snapshot": f"TraversalState/Player/Saves/{filename}",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            rows.append(row)
            _save_player_saves(rows)
            return row

    def _new_player_game() -> dict[str, Any]:
        """Reset the Player/primary-agent Follow pair to the pristine story start.

        Named Player saves remain intact.  Any active Play/Solve worker is first
        stopped at the VM barrier so a stale command cannot land after the reset.
        In Frobozz the browser invokes this endpoint on all four children, which
        gives every title a fresh Player save plus a byte-identical primary-agent
        Follow checkpoint before CCA becomes the active world.
        """
        play_pause_requested.set()
        play_stop_requested.set()
        with play_ui_condition:
            play_ui_condition.notify_all()
        with vm_command_condition:
            traversal_pause_requested.set()
            vm_command_condition.notify_all()
        _wait_for_vm_pause_quiescence()
        solve_mode_enabled.clear()
        with run_mode_lock:
            run_mode_state.update(mode="idle", paused=True)
        session["exploration_status"] = "paused"
        with player_lock:
            current = player_state_dir / "player-current.sav"
            # Never copy traversal's generic start.sav into deterministic Play.
            # It can contain a different saved RNG lineage even when both worlds
            # are otherwise at move zero. Build Player's pristine save directly
            # under the verifier's frozen seed instead.
            current.unlink(missing_ok=True)
            for sidecar in _snapshot_transcript_paths(current):
                sidecar.unlink(missing_ok=True)
            _probe_snapshot(
                runtime,
                snapshot_dir=player_state_dir,
                save_snapshot=current,
                random_seed=_verified_play_seed(),
            )
            if not current.is_file():
                raise RuntimeError("could not create deterministic pristine Player start save")
            for sidecar in _snapshot_transcript_paths(current):
                sidecar.unlink(missing_ok=True)
            _clear_player_transition_return()
            greeting = _capture_interpreter_startup(runtime).strip()
            # Probe the freshly restored start state without replacing Player's
            # authoritative pristine save. _probe_snapshot requires an explicit
            # child save destination even for an observation-only no-action
            # probe; the old call omitted it and made New Game fail in every
            # real Frotz session before Follow/Play could start.
            probe_save = player_state_dir / "player-new-game-probe.sav"
            probe_save.unlink(missing_ok=True)
            for sidecar in _snapshot_transcript_paths(probe_save):
                sidecar.unlink(missing_ok=True)
            try:
                probe = _probe_snapshot(
                    runtime,
                    snapshot_dir=player_state_dir,
                    save_snapshot=probe_save,
                    restore_snapshot=current,
                )
            finally:
                probe_save.unlink(missing_ok=True)
                for sidecar in _snapshot_transcript_paths(probe_save):
                    sidecar.unlink(missing_ok=True)
            room_name = str(probe.get("label") or "Game Start")
            room_id = _player_room_id(room_name)
            inventory = _inventory_object_phrases(str(probe.get("inventory_text") or ""))
            if not greeting:
                greeting = str(probe.get("observation") or "").strip()
            transcript_rows = [{"sequence": 1, "agent": "Player", "command": "", "response": greeting}] if greeting else []
            _write_snapshot_transcript(current, transcript_rows)
            player_state.clear()
            player_state.update({
                "schema":"cinterforge.if.player-session.v1",
                "current_location":room_name, "current_room":room_id,
                "inventory":inventory, "visited_rooms":[room_id] if room_id else [],
                "seen_objects":list(inventory), "events":_transcript_rows_as_session_events(transcript_rows, agent="Player"),
                "commands_issued":0, "score_current":None,
                "score_maximum":_story_known_score_maximum(), "score_rank":"", "story_complete":False,
                "snapshot":str(current.relative_to(output_dir)),
                "last_command":"", "last_response":greeting,
                "verified_play_pc":0, "verified_play_sequence":0,
            })
            _save_player_state()
            _sync_primary_follow_from_player()
            _write_verified_follow_resume(0, 0)
            print(
                f"[interactive_fiction] Player New Game story={graph.get('story_id')} "
                f"room={room_name!r} verified_play_pc=0 verified_play_sequence=0 resume_checkpoint=reset",
                flush=True,
            )
            return _player_public_state()

    def _create_player_manual_save() -> dict[str, Any]:
        """Copy the current Player autosave into a durable named slot."""
        with player_lock:
            source = _player_snapshot_path()
            if source is None or not source.is_file():
                raise RuntimeError("Player has no runnable save yet; issue a command first")
            rows = _load_player_saves()
            used = {str(row.get("id") or "") for row in rows}
            ordinal = 1
            while f"save-{ordinal}" in used:
                ordinal += 1
            save_id = f"save-{ordinal}"
            filename = f"{save_id}.sav"
            destination = player_saves_dir / filename
            shutil.copy2(source, destination)
            _copy_snapshot_transcript(source, destination)
            row = {
                "id": save_id, "label": f"Save {ordinal}",
                "location": str(player_state.get("current_location") or "Game Start"),
                "room": str(player_state.get("current_room") or ""),
                "inventory": list(player_state.get("inventory") or []),
                "seen_objects": list(player_state.get("seen_objects") or []),
                "objects_found_count": int(player_state.get("objects_found_count") or len(player_state.get("seen_objects") or [])),
                "visited_rooms": list(player_state.get("visited_rooms") or []),
                "commands_issued": int(player_state.get("commands_issued") or 0),
                "verified_play_pc": player_state.get("verified_play_pc"),
                "verified_play_sequence": player_state.get("verified_play_sequence"),
                "score_current": player_state.get("score_current"),
                "score_maximum": player_state.get("score_maximum"),
                "score_rank": player_state.get("score_rank"),
                "story_complete": bool(player_state.get("story_complete", False)),
                "last_command": str(player_state.get("last_command") or ""),
                "last_response": str(player_state.get("last_response") or ""),
                "snapshot": f"TraversalState/Player/Saves/{filename}",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            rows.append(row); _save_player_saves(rows)
            return row

    def _restore_player_manual_save(save_id: str) -> dict[str, Any]:
        """Restore one Player manual save into the independent current Player stream."""
        with player_lock:
            rows = _load_player_saves()
            row = next((item for item in rows if str(item.get("id") or "") == str(save_id or "")), None)
            if row is None:
                raise KeyError(f"Player save not found: {save_id}")
            relative = str(row.get("snapshot") or "")
            source = output_dir / relative
            if not source.is_file():
                raise RuntimeError(f"Player save payload is missing: {relative}")
            current = player_state_dir / "player-current.sav"
            shutil.copy2(source, current)
            _copy_snapshot_transcript(source, current)
            transcript_events = _transcript_rows_as_session_events(_read_snapshot_transcript(source), agent="Player")
            player_state.pop("pending_commands", None)
            player_state.pop("pending_transcript_rows", None)
            player_state.update({
                "snapshot": str(current.relative_to(output_dir)),
                "current_location": str(row.get("location") or "Game Start"),
                "current_room": str(row.get("room") or ""),
                "inventory": list(row.get("inventory") or []),
                "seen_objects": list(row.get("seen_objects") or []),
                "objects_found_count": int(row.get("objects_found_count") or len(row.get("seen_objects") or [])),
                "visited_rooms": list(row.get("visited_rooms") or []),
                "commands_issued": int(row.get("commands_issued") or 0),
                "verified_play_pc": row.get("verified_play_pc"),
                "verified_play_sequence": row.get("verified_play_sequence"),
                "score_current": row.get("score_current"),
                "score_maximum": row.get("score_maximum") if row.get("score_maximum") is not None else _story_known_score_maximum(),
                "score_rank": row.get("score_rank"),
                "story_complete": bool(row.get("story_complete", False)),
                "last_command": str(row.get("last_command") or ""),
                "last_response": str(row.get("last_response") or ""),
                "events": transcript_events,
            })
            _save_player_state()
            _sync_primary_follow_from_player()
            return _player_public_state()

    def _delete_player_manual_save(save_id: str) -> None:
        """Delete one Player manual save slot and its private VM save payload."""
        with player_lock:
            rows = _load_player_saves()
            kept = []; removed = None
            for row in rows:
                if str(row.get("id") or "") == str(save_id or "") and removed is None:
                    removed = row
                else:
                    kept.append(row)
            if removed is None:
                raise KeyError(f"Player save not found: {save_id}")
            relative = str(removed.get("snapshot") or "")
            if relative:
                candidate = output_dir / relative
                if candidate.parent.resolve() == player_saves_dir.resolve():
                    candidate.unlink(missing_ok=True)
                    for sidecar in _snapshot_transcript_paths(candidate):
                        sidecar.unlink(missing_ok=True)
            _save_player_saves(kept)

    def _player_snapshot_path() -> Path | None:
        """Resolve Player's relative save reference or the shared pristine start save."""
        relative_name = str(player_state.get("snapshot") or "").strip()
        candidate = output_dir / relative_name if relative_name else None
        if candidate is not None and candidate.is_file():
            return candidate
        initial = snapshot_dir / "start.sav"
        return initial if initial.is_file() else None

    follow_mirror_dir = snapshot_dir / "Follow"
    follow_mirror_dir.mkdir(parents=True, exist_ok=True)
    follow_mirror_path = follow_mirror_dir / f"{primary_play_agent.casefold()}-current.sav"
    lead_live_checkpoint_path = follow_mirror_dir / f"{primary_play_agent.casefold()}-lead-live.sav"
    # Deterministic Follow/Lead resume is one atomic checkpoint: the exact
    # mirrored VM bytes plus the verified baseline PC and actual-I/O sequence
    # that produced those bytes.  Do not infer this from rooms or from a second
    # UI/session counter.
    follow_resume_state_path = follow_mirror_dir / f"{primary_play_agent.casefold()}-play-resume.json"
    follow_rollback_path = follow_mirror_dir / f"{primary_play_agent.casefold()}-play-rollback.sav"
    follow_rollback_state_path = follow_mirror_dir / f"{primary_play_agent.casefold()}-play-rollback.json"
    transition_return_path = player_state_dir / "player-transition-return.sav"
    transition_return_state_path = player_state_dir / "player-transition-return.json"

    def _sync_primary_follow_from_player() -> Path | None:
        """Keep the primary agent's Follow VM byte-identical to Player."""
        source = _player_snapshot_path()
        if source is None or not source.is_file():
            return None
        temporary = follow_mirror_path.with_suffix(f".sav.{os.getpid()}.tmp")
        shutil.copy2(source, temporary)
        os.replace(temporary, follow_mirror_path)
        _copy_snapshot_transcript(source, follow_mirror_path)
        return follow_mirror_path

    def _clear_verified_follow_resume() -> None:
        """Invalidate deterministic resume proof without touching the VM save."""
        follow_resume_state_path.unlink(missing_ok=True)

    def _capture_verified_follow_rollback() -> dict[str, Any] | None:
        """Preserve the immediately preceding verified Follow checkpoint.

        The replay engine can discover that the *previous* baseline transition
        landed on a stochastic branch only when the next Solution command is
        rejected.  Keep one exact VM+PC checkpoint behind the live Follow head so
        recovery can re-execute that transition instead of adopting an already
        divergent save.
        """
        try:
            resume = _load_verified_follow_resume()
        except Exception:
            return None
        if not follow_mirror_path.is_file():
            return None
        temporary = follow_rollback_path.with_suffix(f".sav.{os.getpid()}.tmp")
        shutil.copy2(follow_mirror_path, temporary)
        os.replace(temporary, follow_rollback_path)
        _copy_snapshot_transcript(follow_mirror_path, follow_rollback_path)
        payload = dict(resume)
        # The rollback checkpoint is a complete Follow synchronization point, not
        # just VM bytes/PC. Preserve the browser-facing room/inventory metadata
        # that was verified against those exact bytes so a recovery cannot restore
        # the VM while leaving Player visually stranded in the divergent room.
        payload["current_room"] = str(player_state.get("current_room") or "")
        payload["current_location"] = str(player_state.get("current_location") or "")
        payload["inventory"] = list(player_state.get("inventory") or [])
        payload["snapshot"] = str(follow_rollback_path.relative_to(output_dir))
        payload["snapshot_sha256"] = _sha256_file(follow_rollback_path)
        _write_json_atomic(follow_rollback_state_path, payload)
        return payload

    def _restore_verified_follow_rollback(reason: str) -> dict[str, Any] | None:
        """Restore Player/Follow to the one-step-behind verified checkpoint."""
        if not follow_rollback_path.is_file() or not follow_rollback_state_path.is_file():
            return None
        try:
            payload = json.loads(follow_rollback_state_path.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None
        expected = str(payload.get("snapshot_sha256") or "")
        if expected and _sha256_file(follow_rollback_path) != expected:
            return None
        pc = int(payload.get("baseline_pc") or 0)
        sequence = int(payload.get("atlas_sequence") or 0)
        with player_lock:
            current = player_state_dir / "player-current.sav"
            temporary = current.with_suffix(f".sav.{os.getpid()}.rollback.tmp")
            shutil.copy2(follow_rollback_path, temporary)
            os.replace(temporary, current)
            _copy_snapshot_transcript(follow_rollback_path, current)
            mirror_tmp = follow_mirror_path.with_suffix(f".sav.{os.getpid()}.rollback.tmp")
            shutil.copy2(follow_rollback_path, mirror_tmp)
            os.replace(mirror_tmp, follow_mirror_path)
            _copy_snapshot_transcript(follow_rollback_path, follow_mirror_path)
            rollback_room = str(payload.get("current_room") or "")
            rollback_location = str(payload.get("current_location") or rollback_room or "Unknown")
            rollback_inventory = list(payload.get("inventory") or [])
            player_state.update({
                "snapshot": str(current.relative_to(output_dir)),
                "current_room": rollback_room,
                "current_location": rollback_location,
                "inventory": rollback_inventory,
                "verified_play_pc": pc,
                "verified_play_sequence": sequence,
                "follow_sync_status": "catching_up",
                "follow_sync_room": rollback_room,
                "follow_sync_error": str(reason or ""),
                "last_command": "",
                "last_response": f"Player catching up from verified Lead checkpoint: {reason}",
                "story_complete": False,
            })
            player_state.pop("pending_commands", None)
            player_state.pop("pending_transcript_rows", None)
            _save_player_state()
            verified = {
                "schema": "cinterforge.if.verified-play-resume.v1",
                "story_id": str(graph.get("story_id") or ""),
                "agent": primary_play_agent,
                "baseline_pc": pc,
                "atlas_sequence": sequence,
                "snapshot": str(follow_mirror_path.relative_to(output_dir)),
                "snapshot_sha256": _sha256_file(follow_mirror_path),
            }
            _write_json_atomic(follow_resume_state_path, verified)
        print(
            f"[interactive_fiction] Player catch-up restored verified shared Lead checkpoint "
            f"story={graph.get('story_id')} pc={pc} sequence={sequence} "
            f"room={str(payload.get('current_location') or payload.get('current_room') or '')!r} "
            f"sha256={_sha256_file(follow_mirror_path)[:12]} reason={str(reason)!r}",
            flush=True,
        )
        return verified

    def _adopt_canonical_agatha_save_after_play_divergence(reason: str) -> dict[str, Any] | None:
        """Replace Player's divergent VM bytes with Agatha's authoritative save.

        This is the generic Follow/Lead safety net.  A deterministic playback
        branch can encounter stochastic state that makes the next Solution input
        invalid even though Agatha still owns a runnable canonical VM.  Do not
        invent a story-specific repair and do not guess a Solution PC from a room
        name.  Instead, abandon the divergent Player branch and atomically adopt
        Agatha's exact current save.

        Agatha traversal checkpoints do not carry deterministic-play PC proof, so
        the copied bytes deliberately invalidate verified_play_pc/sequence.  The
        Player is now safely rejoined to Agatha and may continue in Follow/manual
        mode; deterministic Lead can be re-entered only after a new exact proof
        checkpoint is established.
        """
        sig = str(canonical_agatha_signature or "").strip()
        state = state_by_sig.get(sig) if sig else None
        if not sig or not isinstance(state, dict):
            return None
        snapshot_name = Path(str(state.get("snapshot") or f"{sig}.sav")).name
        source = snapshot_dir / snapshot_name
        if not source.is_file():
            return None

        with player_lock:
            current = player_state_dir / "player-current.sav"
            temporary = current.with_suffix(f".sav.{os.getpid()}.agatha.tmp")
            shutil.copy2(source, temporary)
            os.replace(temporary, current)
            _copy_snapshot_transcript(source, current)

            room_id = str(state.get("structural_room_id") or "").strip()
            location = str(state.get("label") or room_id or "Agatha checkpoint")
            inventory = _inventory_object_phrases(str(state.get("inventory_text") or ""))
            transcript_rows = _read_snapshot_transcript(source)
            player_state.pop("pending_commands", None)
            player_state.pop("pending_transcript_rows", None)
            player_state.update({
                "snapshot": str(current.relative_to(output_dir)),
                "current_location": location,
                "current_room": room_id,
                "inventory": inventory,
                "commands_issued": len([v for v in (state.get("path") or []) if str(v).strip()]),
                "verified_play_pc": None,
                "verified_play_sequence": None,
                "last_command": "",
                "last_response": str(reason or ""),
                "story_complete": False,
                "events": _transcript_rows_as_session_events(transcript_rows, agent="Player")[-1000:],
            })
            if room_id and room_id not in player_state.setdefault("visited_rooms", []):
                player_state["visited_rooms"].append(room_id)
            for item in inventory:
                if item not in player_state.setdefault("seen_objects", []):
                    player_state["seen_objects"].append(item)
            player_state["objects_found_count"] = len(player_state.get("seen_objects") or [])
            _save_player_state()
            _sync_primary_follow_from_player()
            _clear_verified_follow_resume()

        print(
            f"[interactive_fiction] Player rejoined Agatha after Play divergence "
            f"story={graph.get('story_id')} reason={str(reason)!r} "
            f"agatha_state={sig[:16]!r} room={location!r} "
            f"verified_play_pc=None verified_play_sequence=None",
            flush=True,
        )
        return _player_public_state()

    def _adopt_live_lead_state(
        *, command: str, response: str, room_id: str,
        location: str, verified_play_pc: int, verified_play_sequence: int,
    ) -> dict[str, Any]:
        """Atomically adopt the JavaScript Lead VM checkpoint as Player/Follow."""
        exact_room = str(room_id or "").strip()
        if exact_room and exact_room not in valid_structural_room_ids:
            raise RuntimeError(f"live Lead state has invalid structural room ID: {exact_room!r}")
        if not lead_live_checkpoint_path.is_file():
            raise RuntimeError("JavaScript Lead did not publish its live checkpoint")

        with player_lock:
            current = player_state_dir / "player-current.sav"
            prior_rows = _read_snapshot_transcript(current) if current.is_file() else []
            row = {"agent": "Player", "command": str(command or ""), "response": str(response or "")}
            transcript_rows = list(prior_rows) + [row]
            for index, transcript_row in enumerate(transcript_rows, 1):
                transcript_row["sequence"] = index

            current_tmp = current.with_suffix(f".sav.{os.getpid()}.lead.tmp")
            shutil.copy2(lead_live_checkpoint_path, current_tmp)
            os.replace(current_tmp, current)
            mirror_tmp = follow_mirror_path.with_suffix(f".sav.{os.getpid()}.lead.tmp")
            shutil.copy2(lead_live_checkpoint_path, mirror_tmp)
            os.replace(mirror_tmp, follow_mirror_path)
            _write_snapshot_transcript(current, transcript_rows)
            _copy_snapshot_transcript(current, follow_mirror_path)

            player_state.pop("pending_commands", None)
            player_state.pop("pending_transcript_rows", None)
            player_state.update({
                "snapshot": str(current.relative_to(output_dir)),
                "current_room": exact_room,
                "current_location": str(location or exact_room or player_state.get("current_location") or ""),
                "commands_issued": int(player_state.get("commands_issued") or 0) + 1,
                "last_command": str(command or ""),
                "last_response": str(response or ""),
                "verified_play_pc": int(verified_play_pc),
                "verified_play_sequence": int(verified_play_sequence),
                "follow_sync_status": "synced" if exact_room else "synced_room_unresolved",
                "follow_sync_room": exact_room,
                "follow_sync_error": "",
                "story_complete": False,
            })
            if exact_room and exact_room not in player_state.setdefault("visited_rooms", []):
                player_state["visited_rooms"].append(exact_room)
            player_state["events"] = _transcript_rows_as_session_events(transcript_rows, agent="Player")
            _save_player_state()
            _write_verified_follow_resume(int(verified_play_pc), int(verified_play_sequence))

        return _player_public_state()

    def _write_verified_follow_resume(pc: int, sequence: int) -> dict[str, Any]:
        """Atomically bind the mirrored VM bytes to their verified Play position."""
        if not follow_mirror_path.is_file():
            raise RuntimeError("cannot checkpoint verified Follow state without mirrored VM save")
        payload = {
            "schema": "cinterforge.if.verified-play-resume.v1",
            "story_id": str(graph.get("story_id") or ""),
            "agent": primary_play_agent,
            "baseline_pc": int(pc),
            "atlas_sequence": int(sequence),
            "snapshot": str(follow_mirror_path.relative_to(output_dir)),
            "snapshot_sha256": _sha256_file(follow_mirror_path),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        _write_json_atomic(follow_resume_state_path, payload)
        return payload

    def _load_verified_follow_resume() -> dict[str, Any]:
        """Load the single authoritative deterministic resume checkpoint."""
        if not follow_resume_state_path.is_file():
            raise RuntimeError(
                "Lead has no verified Play resume checkpoint for this Player state. "
                "Start New Game for deterministic Follow or continue manually."
            )
        try:
            payload = json.loads(follow_resume_state_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RuntimeError(f"verified Play resume checkpoint is unreadable: {exc}") from exc
        if not isinstance(payload, dict) or payload.get("schema") != "cinterforge.if.verified-play-resume.v1":
            raise RuntimeError("verified Play resume checkpoint has an unsupported schema")
        if str(payload.get("story_id") or "") != str(graph.get("story_id") or ""):
            raise RuntimeError("verified Play resume checkpoint belongs to another story")
        relative = str(payload.get("snapshot") or "").strip()
        snapshot = output_dir / relative if relative else follow_mirror_path
        if snapshot.resolve() != follow_mirror_path.resolve() or not snapshot.is_file():
            raise RuntimeError("verified Play resume VM snapshot is missing")
        expected_hash = str(payload.get("snapshot_sha256") or "").strip().casefold()
        actual_hash = _sha256_file(snapshot).casefold()
        if not expected_hash or expected_hash != actual_hash:
            raise RuntimeError(
                "verified Play resume VM bytes do not match their program counter; "
                "refusing to guess from room/state presentation"
            )
        try:
            payload["baseline_pc"] = int(payload.get("baseline_pc"))
            payload["atlas_sequence"] = int(payload.get("atlas_sequence"))
        except (TypeError, ValueError) as exc:
            raise RuntimeError("verified Play resume program counter is corrupt") from exc
        return payload

    def _clear_player_transition_return() -> None:
        """Remove only the synthetic cross-title return checkpoint."""
        transition_return_path.unlink(missing_ok=True)
        transition_return_state_path.unlink(missing_ok=True)
        for sidecar in _snapshot_transcript_paths(transition_return_path):
            sidecar.unlink(missing_ok=True)

    def _save_player_transition_return(source_save: Path, state_before: dict[str, Any]) -> None:
        """Preserve the last runnable state before an intermediate story ending.

        The actual Player stream is allowed to consume the verified finishing
        command so the next title can begin automatically.  A Quetzal captured
        immediately before that command is retained separately so crossing back
        into this title returns to a live VM at the final boundary rather than a
        terminal interpreter screen.
        """
        if os.environ.get("CINTERFORGE_IF_ALL", "").strip() != "1":
            return
        story_key = str(graph.get("story_id") or "").casefold()
        if story_key.endswith("zork-iii-the-dungeon-master"):
            return
        temporary = transition_return_path.with_suffix(f".sav.{os.getpid()}.tmp")
        shutil.copy2(source_save, temporary)
        os.replace(temporary, transition_return_path)
        _copy_snapshot_transcript(source_save, transition_return_path)
        payload = dict(state_before)
        payload["snapshot"] = str(transition_return_path.relative_to(output_dir))
        _write_json_atomic(transition_return_state_path, payload)

    def _restore_player_transition_return() -> dict[str, Any]:
        """Restore the runnable pre-ending checkpoint used by a backward title crossing."""
        with player_lock:
            if not transition_return_path.is_file() or not transition_return_state_path.is_file():
                # A title that has not yet been completed already has a runnable
                # Player/Follow pair; returning to it must not manufacture state.
                _sync_primary_follow_from_player()
                return _player_public_state()
            saved = json.loads(transition_return_state_path.read_text(encoding="utf-8"))
            current = player_state_dir / "player-current.sav"
            shutil.copy2(transition_return_path, current)
            _copy_snapshot_transcript(transition_return_path, current)
            player_state.clear()
            player_state.update(saved)
            player_state["snapshot"] = str(current.relative_to(output_dir))
            player_state["events"] = _transcript_rows_as_session_events(
                _read_snapshot_transcript(current), agent="Player"
            )[-1000:]
            _save_player_state()
            _sync_primary_follow_from_player()
            return _player_public_state()

    def _player_room_id(room_name: str) -> str:
        """Bootstrap a Player room ID only when a printed title is structurally unique.

        This is intentionally *not* the normal Player movement resolver. Runtime
        Player commands carry exact room identity from the prior structural room
        through the proven transition graph via ``_propagated_structural_room_id``.
        Printed titles are display/bootstrap evidence only and must never replace
        structural identity for synchronization.
        """
        probe = {"label": str(room_name or "")}
        room = _static_room_for_probe(graph, probe) or {}
        return str(room.get("id") or "").strip()

    def _resume_player_state_if_available() -> bool:
        """Make Player immediately runnable from the newest durable private save.

        ``player_session.json`` is the normal authoritative autosave metadata. If
        its referenced VM payload still exists, preserve it exactly and merely
        hydrate presentation history from that save's transcript sidecar. If the
        metadata is missing/stale but a current or manual Player save exists,
        recover the newest runnable state instead of silently resetting Player.
        """
        player_state.setdefault("story_complete", False)
        relative = str(player_state.get("snapshot") or "").strip()
        current = output_dir / relative if relative else None
        if current is not None and current.is_file():
            if not list(player_state.get("events") or []):
                player_state["events"] = _transcript_rows_as_session_events(
                    _read_snapshot_transcript(current), agent="Player"
                )
            _save_player_state()
            return True

        # A previous command always advances this autosave. Prefer it over named
        # slots because it is the user's latest playable state. Metadata fields in
        # player_session.json remain authoritative for room/inventory/counters.
        current = player_state_dir / "player-current.sav"
        if current.is_file():
            player_state["snapshot"] = str(current.relative_to(output_dir))
            player_state["events"] = _transcript_rows_as_session_events(
                _read_snapshot_transcript(current), agent="Player"
            )
            _save_player_state()
            return True

        # Last-resort recovery for older builds that only persisted named slots.
        # Restore the newest slot's complete presentation metadata together with
        # its exact VM bytes so launch is still playable rather than a reset.
        candidates = []
        for row in _load_player_saves():
            source = output_dir / str(row.get("snapshot") or "")
            if source.is_file():
                candidates.append((str(row.get("created_at") or ""), row, source))
        if not candidates:
            return False
        _, row, source = max(candidates, key=lambda item: item[0])
        current = player_state_dir / "player-current.sav"
        shutil.copy2(source, current)
        _copy_snapshot_transcript(source, current)
        player_state.update({
            "snapshot": str(current.relative_to(output_dir)),
            "current_location": str(row.get("location") or "Game Start"),
            "current_room": str(row.get("room") or ""),
            "inventory": list(row.get("inventory") or []),
            "seen_objects": list(row.get("seen_objects") or []),
            "objects_found_count": int(row.get("objects_found_count") or len(row.get("seen_objects") or [])),
            "visited_rooms": list(row.get("visited_rooms") or []),
            "commands_issued": int(row.get("commands_issued") or 0),
            "verified_play_pc": row.get("verified_play_pc"),
            "verified_play_sequence": row.get("verified_play_sequence"),
            "score_current": row.get("score_current"),
            "score_maximum": row.get("score_maximum") if row.get("score_maximum") is not None else _story_known_score_maximum(),
            "score_rank": str(row.get("score_rank") or ""),
            "story_complete": bool(row.get("story_complete", False)),
            "last_command": str(row.get("last_command") or ""),
            "last_response": str(row.get("last_response") or ""),
            "events": _transcript_rows_as_session_events(_read_snapshot_transcript(current), agent="Player"),
        })
        _save_player_state()
        return True

    def _initialize_cinter_greeting_if_needed() -> None:
        """Ensure the loaded title owns a runnable persistent Player save.

        Existing Player state is resumed exactly.  Only a title with no runnable
        private save gets a pristine startup checkpoint.  This is required for
        both a standalone title and Frobozz: deterministic Follow/Lead binds its
        verified program counter to these exact Player/Follow VM bytes.  The first
        startup observation is the game's real welcome text and consumes no turn.
        """
        if _resume_player_state_if_available():
            return
        bootstrap = player_state_dir / "player-current.sav"
        greeting = _capture_interpreter_startup(runtime).strip()
        probe = _probe_snapshot(
            runtime,
            snapshot_dir=player_state_dir,
            save_snapshot=bootstrap,
            random_seed=_verified_play_seed(),
        )
        room_name = str(probe.get("label") or "Game Start")
        room_id = _player_room_id(room_name)
        if not greeting:
            greeting = str(probe.get("observation") or "").strip()
        inventory = _inventory_object_phrases(str(probe.get("inventory_text") or ""))
        transcript_rows = [{"sequence": 1, "agent": "Player", "command": "", "response": greeting}] if greeting else []
        _write_snapshot_transcript(bootstrap, transcript_rows)
        player_state.update(
            current_location=room_name,
            current_room=room_id,
            inventory=inventory,
            snapshot=str(bootstrap.relative_to(output_dir)),
            last_command="",
            last_response=greeting,
            story_complete=False,
            verified_play_pc=0,
            verified_play_sequence=0,
            events=_transcript_rows_as_session_events(transcript_rows, agent="Player"),
        )
        if room_id and room_id not in player_state.setdefault("visited_rooms", []):
            player_state["visited_rooms"].append(room_id)
        _save_player_state()

    _initialize_cinter_greeting_if_needed()
    _sync_primary_follow_from_player()
    # Safe one-time bootstrap for a genuinely untouched title.  Existing
    # nonzero legacy counters are deliberately not migrated: without an atomic
    # VM+PC checkpoint there is no proof those bytes correspond to that PC.
    if (
        verified_play_enabled
        and not follow_resume_state_path.is_file()
        and int(player_state.get("commands_issued") or 0) == 0
        and player_state.get("verified_play_pc") == 0
        and player_state.get("verified_play_sequence") == 0
    ):
        _write_verified_follow_resume(0, 0)

    def _player_public_state() -> dict[str, Any]:
        """Build browser-safe Player state without exposing machine-specific paths."""
        visited=list(player_state.get("visited_rooms") or []); inventory=list(player_state.get("inventory") or [])
        score_current=player_state.get("score_current"); score_maximum=player_state.get("score_maximum")
        if score_maximum is None:
            score_maximum = _story_known_score_maximum()
            if score_maximum is not None:
                player_state["score_maximum"] = int(score_maximum)
        score_rank=str(player_state.get("score_rank") or "")
        total_rooms=int((graph.get("analysis") or {}).get("location_count") or (graph.get("analysis") or {}).get("structural_room_count") or 0)
        total_objects=int(_live_object_progress()[1]) if "_live_object_progress" in locals() else 0
        objects_found_count = int(player_state.get("objects_found_count") or len(player_state.get("seen_objects") or []))
        story_title = str(graph.get("title") or graph.get("story_title") or graph.get("story_id") or "Interactive Fiction")
        if story_title.startswith("STORY-"):
            story_title = story_title[len("STORY-"):].replace("-", " ")
        story_complete = bool(player_state.get("story_complete", False))
        return {"story_title":story_title,"current_location":str(player_state.get("current_location") or "Game Start"),
                "current_room":str(player_state.get("current_room") or ""),"inventory":inventory,
                "follow_sync_status":str(player_state.get("follow_sync_status") or "synced"),
                "follow_sync_room":str(player_state.get("follow_sync_room") or player_state.get("current_room") or ""),
                "follow_sync_error":str(player_state.get("follow_sync_error") or ""),
                "inventory_items":[{"name":name,"role":"object","state":"current"} for name in inventory],
                "visited_rooms":visited,"seen_objects":list(player_state.get("seen_objects") or []),
                "events":list(player_state.get("events") or [])[-500:],"commands_issued":int(player_state.get("commands_issued") or 0),
                "verified_play_pc":player_state.get("verified_play_pc"),
                "verified_play_sequence":player_state.get("verified_play_sequence"),
                "score":f"{score_current if score_current is not None else '?'} / {score_maximum if score_maximum is not None else '?'}",
                "score_current":score_current,"score_maximum":score_maximum,"score_rank":score_rank,"rooms_found":f"{len(visited)} / {total_rooms}",
                "objects_found":f"{objects_found_count} / {total_objects}",
                "story_complete":story_complete,
                "last_command":str(player_state.get("last_command") or ""),"last_response":str(player_state.get("last_response") or ""),
                "room_contents":list(player_state.get("room_contents") or []),"known_exits":list(player_state.get("known_exits") or []),
                "known_puzzles":[]}

    def _player_followup_prompt(response: str) -> bool:
        """Return whether a human Player command is waiting for parser input.

        Human Player input must never consume traversal bookkeeping commands as
        answers to an interpreter clarification.  Keep this deliberately narrow:
        these are parser/input prompts, not arbitrary narrative questions.
        """
        text = re.sub(r"\s+", " ", str(response or "").casefold()).strip()
        if not text:
            return False
        prompt_markers = (
            "what do you want to",
            "which do you mean",
            "which one do you mean",
            "do you mean",
            "please answer yes or no",
            "answer yes or no",
            "yes or no",
            "are you sure",
            "would you like to",
        )
        return any(marker in text for marker in prompt_markers) or bool(_confirmation_followup_for_output(response))

    def _player_dry_response(source_save: Path, commands: list[str]) -> str:
        """Run only the human command sequence against a disposable restore.

        ``_run_commands`` still appends its normal QUIT shutdown sequence, but the
        Dumb Frotz line-type protocol lets us recover the response belonging to
        the final human input *before* that shutdown input is consumed.  Nothing
        from this dry run is persisted.
        """
        output = _run_commands(runtime, commands, restore_snapshot=source_save)
        if not commands:
            return ""
        final = commands[-1]
        occurrence = sum(1 for prior in commands[:-1] if re.sub(r"\s+", " ", prior).casefold().strip() == re.sub(r"\s+", " ", final).casefold().strip())
        scripted = list(commands) + ["quit", "y"]
        return (
            _raw_response_for_command_sequence(output, scripted, final, occurrence=occurrence)
            or _raw_action_response_from_output(output, final)
            or ""
        ).strip()

    def _execute_player_command(
        command: str, *, transition_boundary: bool = False,
        verified_play_pc: int | None | object = ...,
        verified_play_sequence: int | None | object = ...,
        authoritative_structural_room_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute one Player input and preserve deterministic-Play proof state.

        Human input owns the same durable VM as Follow/Lead.  Unless the caller
        explicitly supplies the verified PC/sequence produced by the deterministic
        executor, a human turn invalidates that proof.  This is intentional: room
        equality is not VM-state equality.
        """
        command=" ".join(str(command or "").split()).strip()
        if not command: raise ValueError("Player command is empty")
        with player_lock:
            source_save=_player_snapshot_path()
            if source_save is None:
                bootstrap=player_state_dir/"player-bootstrap.sav"
                probe=_probe_snapshot(runtime,snapshot_dir=player_state_dir,save_snapshot=bootstrap)
                source_save=bootstrap; player_state["snapshot"]=str(bootstrap.relative_to(output_dir))

            pending_commands = [str(value) for value in (player_state.get("pending_commands") or []) if str(value).strip()]
            pending_rows = [dict(row) for row in (player_state.get("pending_transcript_rows") or []) if isinstance(row, dict)]
            human_sequence = pending_commands + [command]
            state_before_command = json.loads(json.dumps(player_state))
            return_candidate = player_state_dir / "player-transition-candidate.sav"

            # First observe exactly the human sequence.  If the parser is asking
            # for clarification, stop here.  Do not append SAVE/LOOK/INVENTORY and
            # do not auto-answer it; the next Player entry is the answer.
            response = _player_dry_response(source_save, human_sequence)
            current_row = {
                "agent": "Player", "command": command, "response": response,
            }

            # Cross-title boundary commands (CCA BLAST, Zork I ENTER BARROW,
            # Zork II SOUTH) intentionally end the current VM.  A normal Player
            # turn probes the action and then asks Frotz to SAVE the resulting
            # state, but a completed story no longer accepts SAVE: it is waiting
            # at its RESTART/RESTORE/QUIT terminal prompt.  The runnable state we
            # need for backward travel is therefore the exact *pre-boundary*
            # checkpoint, already represented by source_save.  Commit the final
            # response and completion metadata without attempting an impossible
            # post-ending save.
            if transition_boundary:
                _save_player_transition_return(source_save, state_before_command)
                transcript_rows = list(_read_snapshot_transcript(source_save)) + list(pending_rows) + [current_row]
                for index, row in enumerate(transcript_rows, 1):
                    row["sequence"] = index
                _write_snapshot_transcript(source_save, transcript_rows)
                player_state.pop("pending_commands", None)
                player_state.pop("pending_transcript_rows", None)
                player_state["commands_issued"] = int(player_state.get("commands_issued") or 0) + 1
                player_state["last_command"] = command
                player_state["last_response"] = response
                completion_probe = {"raw_action_response": response, "action_response": response}
                observed_score = _probe_score(completion_probe)
                if observed_score is not None:
                    player_state["score_current"] = int(observed_score)
                observed_score_max = _probe_score_max(completion_probe)
                if observed_score_max is not None:
                    player_state["score_maximum"] = int(observed_score_max)
                elif player_state.get("score_maximum") is None:
                    known_maximum = _story_known_score_maximum()
                    if known_maximum is not None:
                        player_state["score_maximum"] = int(known_maximum)
                observed_score_rank = _probe_score_rank(completion_probe)
                if observed_score_rank:
                    player_state["score_rank"] = str(observed_score_rank)
                player_state["story_complete"] = True
                # The retained runnable VM is the pre-ending checkpoint, so a
                # post-ending deterministic PC would be a false proof for those
                # bytes.  Backward transition restores its own exact metadata.
                player_state["verified_play_pc"] = None
                player_state["verified_play_sequence"] = None
                player_state["events"] = _transcript_rows_as_session_events(transcript_rows, agent="Player")[-1000:]
                _save_player_state()
                _sync_primary_follow_from_player()
                _clear_verified_follow_resume()
                print(
                    f"[interactive_fiction] Player completed cross-title boundary story={graph.get('story_id')} "
                    f"command={command!r} score={player_state.get('score_current')}/{player_state.get('score_maximum')} "
                    f"return_checkpoint=preserved",
                    flush=True,
                )
                return _player_public_state()

            if _player_followup_prompt(response):
                rows = list(pending_rows) + [current_row]
                player_state["pending_commands"] = human_sequence
                player_state["pending_transcript_rows"] = rows
                player_state["commands_issued"] = int(player_state.get("commands_issued") or 0) + 1
                player_state["verified_play_pc"] = None if verified_play_pc is ... else verified_play_pc
                player_state["verified_play_sequence"] = None if verified_play_sequence is ... else verified_play_sequence
                player_state["last_command"] = command
                player_state["last_response"] = response
                durable_rows = _read_snapshot_transcript(source_save)
                combined_rows = list(durable_rows) + rows
                for index, row in enumerate(combined_rows, 1):
                    row["sequence"] = index
                player_state["events"] = _transcript_rows_as_session_events(combined_rows, agent="Player")[-1000:]
                _save_player_state()
                _clear_verified_follow_resume()
                print(
                    f"[interactive_fiction] player parser followup story={graph.get('story_id')} "
                    f"command={command!r} pending_depth={len(human_sequence)} response={response!r}",
                    flush=True,
                )
                return _player_public_state()

            # The parser returned to its ordinary command prompt. Preserve the
            # exact pre-command VM as a candidate return boundary; it becomes
            # durable only if this command completes an intermediate Frobozz
            # title. Then replay the exact human sequence once through the durable
            # snapshot path.
            return_candidate.unlink(missing_ok=True)
            for sidecar in _snapshot_transcript_paths(return_candidate):
                sidecar.unlink(missing_ok=True)
            if source_save.is_file():
                shutil.copy2(source_save, return_candidate)
                _copy_snapshot_transcript(source_save, return_candidate)
            next_save=player_state_dir/"player-next.sav"; next_save.unlink(missing_ok=True)
            action = _ordered_grammar_action(human_sequence) if len(human_sequence) > 1 else command
            probe=_probe_snapshot(runtime,snapshot_dir=player_state_dir,save_snapshot=next_save,
                                  restore_snapshot=source_save,action=action,eager_snapshot=True)
            current_save=player_state_dir/"player-current.sav"
            prior_transcript_rows = _read_snapshot_transcript(source_save)
            if next_save.is_file():
                os.replace(next_save,current_save); player_state["snapshot"]=str(current_save.relative_to(output_dir))
            elif source_save != current_save:
                shutil.copy2(source_save, current_save); player_state["snapshot"]=str(current_save.relative_to(output_dir))

            room_name=str(probe.get("label") or player_state.get("current_location") or "Unknown")
            prior_room_id = str(state_before_command.get("current_room") or "").strip()
            authoritative_room_id = str(authoritative_structural_room_id or "").strip()
            if authoritative_room_id:
                if authoritative_room_id not in valid_structural_room_ids:
                    raise RuntimeError(
                        f"authoritative Player structural room is not in frozen graph: {authoritative_room_id!r}"
                    )
                room_id = authoritative_room_id
                probe["structural_room_id"] = room_id
            else:
                # Interactive Player commands outside deterministic Play are not
                # allowed to manufacture room identity from printed text. Preserve
                # an exact VM-provided ID when available; otherwise keep the last
                # exact ID for non-authoritative presentation and let the caller
                # fail loudly if a structural transition proof is required.
                room_id = str(probe.get("structural_room_id") or prior_room_id or "").strip()
                if room_id and room_id not in valid_structural_room_ids:
                    room_id = ""
            # Runtime structural identity is ID data only. Room labels remain
            # presentation text and never participate in Player/Lead sync.
            inventory=_inventory_object_phrases(str(probe.get("inventory_text") or ""))
            transcript_rows = list(prior_transcript_rows) + list(pending_rows) + [current_row]
            for index, row in enumerate(transcript_rows, 1):
                row["sequence"] = index
            _write_snapshot_transcript(current_save, transcript_rows)
            player_state.pop("pending_commands", None)
            player_state.pop("pending_transcript_rows", None)
            player_state.update(current_location=room_name,current_room=room_id,inventory=inventory,
                                commands_issued=int(player_state.get("commands_issued") or 0)+1,last_command=command,last_response=response)
            if verified_play_pc is ...:
                player_state["verified_play_pc"] = None
            else:
                player_state["verified_play_pc"] = verified_play_pc
            if verified_play_sequence is ...:
                player_state["verified_play_sequence"] = None
            else:
                player_state["verified_play_sequence"] = verified_play_sequence
            if room_id and room_id not in player_state.setdefault("visited_rooms",[]): player_state["visited_rooms"].append(room_id)
            for item in inventory:
                if item not in player_state.setdefault("seen_objects", []):
                    player_state["seen_objects"].append(item)
                    player_state["objects_found_count"] = int(
                        player_state.get("objects_found_count") or (len(player_state["seen_objects"]) - 1)
                    ) + 1
            observed_score=_probe_score(probe)
            if observed_score is not None: player_state["score_current"]=int(observed_score)
            observed_score_max=_probe_score_max(probe)
            if observed_score_max is not None:
                player_state["score_maximum"]=int(observed_score_max)
                scoring = graph.setdefault("analysis", {}).setdefault("scoring", {})
                scoring["maximum_score"] = int(observed_score_max)
                scoring["completion_objective"] = f"score:{int(observed_score_max)}/{int(observed_score_max)}"
            elif player_state.get("score_maximum") is None:
                known_maximum = _story_known_score_maximum()
                if known_maximum is not None:
                    player_state["score_maximum"] = int(known_maximum)
            observed_score_rank=_probe_score_rank(probe)
            if observed_score_rank: player_state["score_rank"]=str(observed_score_rank)
            player_state["events"] = _transcript_rows_as_session_events(transcript_rows, agent="Player")[-1000:]
            score_now = player_state.get("score_current")
            score_max_now = player_state.get("score_maximum")
            became_complete = (
                score_now is not None and score_max_now is not None
                and int(score_max_now) > 0 and int(score_now) >= int(score_max_now)
            )
            if (transition_boundary or became_complete) and return_candidate.is_file():
                _save_player_transition_return(return_candidate, state_before_command)
            if transition_boundary:
                # Explicit Frobozz title-boundary input is the authoritative
                # completion signal. Score maximum alone is not sufficient: some
                # games can reach max score before their final parser command.
                player_state["story_complete"] = True
            return_candidate.unlink(missing_ok=True)
            for sidecar in _snapshot_transcript_paths(return_candidate):
                sidecar.unlink(missing_ok=True)
            _save_player_state()
            _sync_primary_follow_from_player()
            if verified_play_pc is ... or verified_play_sequence is ...:
                _clear_verified_follow_resume()
            elif verified_play_pc is None or verified_play_sequence is None:
                _clear_verified_follow_resume()
            else:
                _write_verified_follow_resume(int(verified_play_pc), int(verified_play_sequence))
            return _player_public_state()

    session_path = output_dir / "automated_traversal.json"
    fast_resume_path = output_dir / "traversal_resume.json"
    native_resume_backup_path = snapshot_dir / "native_resume.json"
    resume_source_path = (
        fast_resume_path if fast_resume_path.exists()
        else native_resume_backup_path if native_resume_backup_path.exists()
        else session_path
    )
    resume_session: dict[str, Any] | None = None
    resume_kind = "fresh"
    if resume_source_path.exists():
        try:
            candidate = json.loads(resume_source_path.read_text(encoding="utf-8"))
            resume_blob = candidate.get("resume") if isinstance(candidate, dict) else None

            # Adopt pre-v102 traversal folders. They already contain VM saves,
            # but their session JSON has no resume manifest. Recover every state
            # that still has a save and use those states as the resumed frontier.
            if not isinstance(resume_blob, dict):
                canonical_path = output_dir / "canonical_graph.json"
                saved_graph = json.loads(canonical_path.read_text(encoding="utf-8")) if canonical_path.exists() else {}
                runtime_sha = _sha256_file(runtime)
                if isinstance(saved_graph, dict) and str(saved_graph.get("runtime_sha256") or "") == runtime_sha:
                    recovered_states: dict[str, dict[str, Any]] = {}
                    for node in saved_graph.get("nodes", []):
                        if not isinstance(node, dict) or str(node.get("type") or "") != "state":
                            continue
                        node_id = str(node.get("id") or "")
                        if not node_id.startswith("state:"):
                            continue
                        sig = node_id.split(":", 1)[1]
                        snapshot = snapshot_dir / f"{sig}.sav"
                        if not snapshot.exists() and not node.get("path") and (snapshot_dir / "start.sav").exists():
                            snapshot = snapshot_dir / "start.sav"
                        if not snapshot.exists():
                            continue
                        recovered_states[sig] = {
                            "id": node_id, "label": str(node.get("name") or ""),
                            "observation": str(node.get("observation") or ""),
                            "inventory_text": str(node.get("inventory") or ""),
                            "path": list(node.get("path") or []), "snapshot": snapshot.name,
                            "arrival_action": node.get("arrival_action"),
                            "structural_room_id": node.get("structural_room_id"),
                            "terminal_status": node.get("terminal_status"),
                        }
                    if recovered_states:
                        # Salvage action history from legacy event logs. The VM
                        # frontier is the most valuable data, but throwing away
                        # thousands of already-issued commands causes a restart
                        # to replay the same parser matrix. Events record the
                        # source state and action for those probes, so recover
                        # the exact attempted-key set when possible.
                        recovered_attempted: set[tuple[str, str]] = set()
                        recovered_last_room_attempt = 0
                        for event in candidate.get("events", []):
                            if not isinstance(event, dict):
                                continue
                            source_id = str(event.get("from") or event.get("node") or "")
                            action = str(event.get("action") or event.get("command") or "").strip()
                            if source_id.startswith("state:") and action:
                                source_sig = source_id.split(":", 1)[1]
                                if source_sig in recovered_states:
                                    recovered_attempted.add((source_id, action))
                            if str(event.get("type") or "") == "room_discovered":
                                recovered_last_room_attempt = len(recovered_attempted)
                        candidate["story_id"] = graph.get("story_id")
                        candidate["runtime_sha256"] = runtime_sha
                        candidate["resume"] = {
                            "version": 2, "states": recovered_states,
                            "queue": list(recovered_states), "fallback_queue": [],
                            "attempted_keys": [list(v) for v in sorted(recovered_attempted)], "transition_keys": [],
                            "failed_actions": {}, "last_room_discovery_attempt": recovered_last_room_attempt,
                        }
                        resume_blob = candidate["resume"]
                        # Make legacy adoption durable immediately.  A SIGINT,
                        # crash, or parent-pipeline termination before the first
                        # normal traversal checkpoint must not make the next run
                        # classify the same folder as legacy again.
                        _write_json_atomic(session_path, candidate)
                        print(f"[interactive_fiction] legacy traversal adopted story={graph.get('story_id')} states={len(recovered_states)}; upgrading checkpoint in place", flush=True)
            if (
                isinstance(resume_blob, dict)
                and str(candidate.get("story_id") or "") == str(graph.get("story_id") or "")
                and str(candidate.get("runtime_sha256") or "") == str(graph.get("runtime_sha256") or "")
            ):
                resume_kind = _checkpoint_resume_kind(candidate)
                resume_session = candidate
        except Exception as exc:
            raise RuntimeError(
                f"Traversal checkpoint metadata could not be read for {graph.get('story_id')}: {exc}. "
                f"Checkpoint preserved at {output_dir}; delete that story graph folder explicitly to start over."
            ) from exc

    if resume_session is not None:
        resume_blob = dict(resume_session.get("resume") or {})
        state_by_sig: dict[str, dict[str, Any]] = {}
        missing_snapshots: list[str] = []
        for sig, saved in dict(resume_blob.get("states") or {}).items():
            if not isinstance(saved, dict):
                continue
            snapshot_name = str(saved.get("snapshot") or f"{sig}.sav")
            snapshot = snapshot_dir / Path(snapshot_name).name
            if not snapshot.exists():
                missing_snapshots.append(str(snapshot))
                continue
            restored = dict(saved)
            restored["signature"] = str(sig)
            restored["snapshot"] = str(snapshot)
            restored.setdefault("id", f"state:{sig}")
            restored.setdefault("path", [])
            restored.setdefault("arrival_action", None)
            state_by_sig[str(sig)] = restored
        _backfill_structural_room_ids(graph, state_by_sig)
        if missing_snapshots or not state_by_sig:
            raise RuntimeError(
                f"Traversal checkpoint is incomplete for {graph.get('story_id')}: "
                f"missing_snapshots={len(missing_snapshots)} valid_states={len(state_by_sig)}. "
                f"Checkpoint and VM saves are preserved at {output_dir}; delete that story graph folder explicitly to start over."
            )
        if resume_kind == "native":
            # Native restart restores the bounded set of VM states explicitly
            # referenced by the checkpoint. Unreferenced saves remain cold
            # insurance and are never deleted automatically.
            referenced = {Path(str(state.get("snapshot") or "")).name for state in state_by_sig.values()}
            cold_saves = [
                candidate_save
                for candidate_save in snapshot_dir.glob("*.sav")
                if candidate_save.name not in referenced
            ]
            analysis = graph.setdefault("analysis", {})
            analysis.pop("recovery_saves_deleted", None)
            analysis["recovery_saves_ignored_not_deleted"] = len(cold_saves)
            # v382 checkpoints intentionally referenced only one material anchor,
            # so older interrupted runs may already have useful VM states stranded
            # as "cold" saves. Recover those states from the canonical state nodes
            # now, while their exact signature/snapshot relationship is still
            # available. The normal bounded resume-compaction pass below will rank
            # them and promote only geographically/capability-useful anchors.
            recovered_cold = 0
            if cold_saves and len(state_by_sig) < MAX_RECOVERY_ANCHORS:
                cold_names = {candidate_save.name for candidate_save in cold_saves}
                for node in graph.get("nodes", []):
                    if len(state_by_sig) >= MAX_RECOVERY_ANCHORS:
                        break
                    if not isinstance(node, dict) or str(node.get("type") or "") != "state":
                        continue
                    node_id = str(node.get("id") or "")
                    if not node_id.startswith("state:"):
                        continue
                    sig = node_id.split(":", 1)[1]
                    if sig in state_by_sig:
                        continue
                    snapshot_name = f"{sig}.sav"
                    if snapshot_name not in cold_names:
                        continue
                    observation = str(node.get("observation") or "")
                    if str(node.get("terminal_status") or "") == "terminal_loss" or _room_label(observation).casefold() == "darkness":
                        continue
                    snapshot = snapshot_dir / snapshot_name
                    state_by_sig[sig] = {
                        "signature": sig,
                        "id": node_id,
                        "label": str(node.get("name") or ""),
                        "observation": observation,
                        "inventory_text": str(node.get("inventory") or ""),
                        "path": list(node.get("path") or []),
                        "snapshot": str(snapshot),
                        "arrival_action": node.get("arrival_action"),
                        "structural_room_id": node.get("structural_room_id"),
                        "terminal_status": node.get("terminal_status"),
                    }
                    recovered_cold += 1
                if recovered_cold:
                    _backfill_structural_room_ids(graph, state_by_sig)
            print(
                f"[interactive_fiction] recovery saves preserved cold story={graph.get('story_id')} "
                f"checkpoint_states={len(referenced)} cold_found={len(cold_saves)} "
                f"cold_recovered={recovered_cold} deleted=0",
                flush=True,
            )

    if resume_session is None:
        # A graph folder is the traversal lifetime boundary. Never delete orphaned
        # VM saves automatically: they may be the only recoverable copy after an
        # interrupted metadata write. A clean start is explicit deletion of the
        # story's Graphs/<STORY-id> directory.
        orphan_saves = list(snapshot_dir.glob("*.sav"))
        if orphan_saves:
            # Preserve orphaned VM states but do not let one stale/incomplete
            # checkpoint abort the entire multi-story update.  Move the saves
            # into a timestamped sibling archive, then start a clean traversal
            # for this story.  Nothing is deleted and the archive path is logged
            # loudly for manual recovery/forensics.
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            archive_dir = output_dir / "TraversalStateOrphaned" / stamp
            archive_dir.mkdir(parents=True, exist_ok=True)
            for orphan in orphan_saves:
                shutil.move(str(orphan), str(archive_dir / orphan.name))
                for sidecar in _snapshot_transcript_paths(orphan):
                    if sidecar.is_file():
                        shutil.move(str(sidecar), str(archive_dir / sidecar.name))
            print(
                f"[interactive_fiction] orphan traversal saves archived story={graph.get('story_id')} "
                f"count={len(orphan_saves)} archive={archive_dir}; starting fresh compatible session",
                flush=True,
            )
        start_snapshot = snapshot_dir / "start.sav"
        start = _probe_snapshot(
            runtime,
            snapshot_dir=snapshot_dir,
            save_snapshot=start_snapshot,
        )
        _write_snapshot_transcript(start_snapshot, [])
        start_id = f"state:{start['signature']}"
        start_room = _static_room_for_probe(graph, start)
        if start_room is not None:
            start["structural_room_id"] = str(start_room.get("id") or "")
        startup_intro = ""
        if os.environ.get("CINTERFORGE_IF_ALL", "").strip() == "1":
            # all-mode Sessions show only interpreter-authored launch prose.
            # Do not issue LOOK or QUIT just to populate presentation state.
            startup_intro = _capture_interpreter_startup(
                runtime, restore_snapshot=start_snapshot
            ).strip()
        state_by_sig = {start["signature"]: {**start, "id": start_id, "path": [], "snapshot": str(start_snapshot), "arrival_action": None}}
        queue: deque[str] = deque([start["signature"]])
        fallback_queue: deque[str] = deque()
        fallback_queued: set[str] = set()
        transition_keys: set[tuple[str, str, str]] = set()
        attempted_keys: set[tuple[str, str]] = set()
        failed_actions: dict[str, dict[str, Any]] = {}
        # Hard controller quarantine for a movement that the final canonical VM
        # gate has already rejected in this exact state.  This is intentionally
        # separate from retry scoring: once execution proves the action retired,
        # pathfinding must not submit it again until the exact state changes.
        canonical_exact_movement_retired_keys: set[tuple[str, str]] = set()
        graph.setdefault("nodes", []).append({"id": start_id, "type": "state", "name": start["label"], "observation": start["observation"], "inventory": start.get("inventory_text", ""), "path": [], "structural_room_id": start.get("structural_room_id")})
        graph.setdefault("edges", []).append({"from": "game", "to": start_id, "type": "starts_at"})
        session = {
            "schema": SCHEMA_SESSION,
            "mode": "automated-traversal",
            "story_id": graph.get("story_id"),
            "runtime_sha256": graph.get("runtime_sha256"),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "current_node": start_id,
            "visited_nodes": [start_id],
            "discovered_nodes": [start_id],
            "inventory": [start.get("inventory_text", "")] if start.get("inventory_text") else [],
            "events": [{"sequence": 0, "type": "start", "node": start_id, "path": []}],
            "max_states": max_states,
            "truncated": False,
            "exploration_status": "paused",
            "completion_node": None,
            "successful_commands": [],
            "last_command": "",
            "last_response": startup_intro,
            "startup_probe": {"command": "", "response": startup_intro, "preserved_start_snapshot": True} if startup_intro else {},
        }
        # HumanLoopSession is initialized later with the presentation/control layer.
        # Keep passive interpreter startup prose in session state here; the presentation
        # payload seeds that prose without touching human_loop before it exists.
        _ensure_logistics(graph, start)
        _update_item_ledger(graph, start)
        (output_dir / "successful_transcript.jsonl").write_text("", encoding="utf-8")
        (output_dir / "successful_transcript.txt").write_text("", encoding="utf-8")
        resumed = False
    else:
        session = resume_session
        # Normalize older resumable sessions before any code appends to fields
        # introduced by later traversal revisions. This is a schema migration,
        # not a reset: every existing value is preserved.
        session.setdefault("events", [])
        session.setdefault("visited_nodes", [])
        session.setdefault("discovered_nodes", [])
        session.setdefault("inventory", [])
        session.setdefault("successful_commands", [])
        session.setdefault("current_node", None)
        session.setdefault("completion_node", None)
        session.setdefault("truncated", False)
        session.setdefault("max_states", max_states)
        resume_blob = dict(session.get("resume") or {})
        if resume_kind == "native":
            native_errors = _native_resume_errors(resume_blob)
            if native_errors:
                raise RuntimeError(
                    f"native traversal checkpoint scheduler state is incomplete/corrupt for {graph.get('story_id')}: "
                    + "; ".join(native_errors)
                )
        saved_material_anchor_sig = str(resume_blob.get("material_anchor_signature") or "")
        if saved_material_anchor_sig not in state_by_sig:
            saved_current = str(resume_blob.get("current_node") or session.get("current_node") or "")
            saved_material_anchor_sig = saved_current.split(":", 1)[1] if saved_current.startswith("state:") else ""
        if saved_material_anchor_sig not in state_by_sig:
            saved_material_anchor_sig = str(resume_blob.get("active_state_signature") or "")
        if saved_material_anchor_sig not in state_by_sig:
            saved_material_anchor_sig = next(iter(state_by_sig), "")

        # Restore the bounded executable frontier exactly as checkpointed.  The
        # material-progress anchor is still the authoritative player continuation,
        # but it must not erase independent VM states that own unexplored exits.
        # Losing those states on every interrupt was the root cause of the crawl
        # repeatedly collapsing onto Outside Grate while the visualization showed
        # almost the whole structural graph as Unvisited.
        saved_queue = [
            str(sig) for sig in resume_blob.get("queue", [])
            if str(sig) in state_by_sig
        ]
        saved_fallback = [
            str(sig) for sig in resume_blob.get("fallback_queue", [])
            if str(sig) in state_by_sig and str(sig) not in saved_queue
        ]
        if not saved_queue and not saved_fallback and saved_material_anchor_sig:
            saved_queue = [saved_material_anchor_sig]
        queue = deque(saved_queue)
        fallback_queue = deque(saved_fallback)
        fallback_queued = set(fallback_queue)

        # Exact attempt keys are state-local scratch memory. Preserve them for
        # every restored executable state so restart does not replay the same
        # parser matrix from each recovered branch.
        restored_state_ids = set(state_by_sig)
        attempted_keys = {
            tuple(map(str, pair)) for pair in resume_blob.get("attempted_keys", [])
            if isinstance(pair, list) and len(pair) == 2
            and str(pair[0]).removeprefix("state:") in restored_state_ids
        }
        # v142 could collapse two structurally different same-title rooms onto
        # one semantic state.  Re-open only contradictory movement attempts so
        # this checkpoint can heal in place under room-qualified signatures.
        collapsed_attempts = _collapsed_structural_transition_attempts(graph) if resume_kind != "native" else set()
        reopened_attempts = attempted_keys.intersection(collapsed_attempts)
        if reopened_attempts:
            attempted_keys.difference_update(reopened_attempts)
            print(
                f"[interactive_fiction] structural state repair story={graph.get('story_id')} "
                f"reopened={len(reopened_attempts)}",
                flush=True,
            )
        transition_keys = {
            tuple(map(str, triple)) for triple in resume_blob.get("transition_keys", [])
            if isinstance(triple, list) and len(triple) == 3
            and str(triple[0]).removeprefix("state:") in restored_state_ids
        }
        failed_actions = dict(resume_blob.get("failed_actions") or {})
        canonical_exact_movement_retired_keys: set[tuple[str, str]] = set()
        stale_darkness_failures = [
            key for key, rec in failed_actions.items()
            if resume_kind != "native" and str((rec or {}).get("outcome") or "") == "blocked_darkness"
        ]
        for key in stale_darkness_failures:
            failed_actions.pop(key, None)
        if stale_darkness_failures:
            graph.setdefault("analysis", {})["resume_darkness_failures_reopened"] = len(stale_darkness_failures)
            print(
                f"[interactive_fiction] resume reopened stale darkness attempts "
                f"story={graph.get('story_id')} count={len(stale_darkness_failures)}",
                flush=True,
            )
        # Every restored VM state is already discovered/visited traversal
        # history. Older checkpoints can have incomplete overlay lists even
        # though their state snapshots are valid; rebuild those lists from the
        # authoritative saved-state frontier without discarding existing order.
        restored_node_ids = [str(state.get("id") or f"state:{sig}") for sig, state in state_by_sig.items()]
        session["visited_nodes"] = list(dict.fromkeys([*session.get("visited_nodes", []), *restored_node_ids]))
        session["discovered_nodes"] = list(dict.fromkeys([*session.get("discovered_nodes", []), *restored_node_ids]))
        # A completed checkpoint may have empty queues. Keep that result; only
        # an interrupted/running traversal should have a frontier to continue.
        # A resumed IFPlayer process still starts in Play mode.  Restore Agatha's
        # checkpoint, but do not execute it until the operator explicitly presses
        # Solve.
        session["exploration_status"] = "paused"
        session["resumed_at"] = datetime.now(timezone.utc).isoformat()
        resumed = True
        print(
            f"[interactive_fiction] traversal resume story={graph.get('story_id')} "
            f"kind={resume_kind} states={len(state_by_sig)} frontier={len(queue)} fallback={len(fallback_queue)} "
            f"attempts={len(attempted_keys)} since_room=0 material_anchor={saved_material_anchor_sig[:16]!r}",
            flush=True,
        )

    # A checkpoint can occur while a state has already been popped from a
    # frontier and is being serviced. Keep that scheduler slot explicit rather
    # than inferring/requeueing it from graph state on restart.
    scheduler_blob_now = dict((session.get("resume") or {})) if resumed else {}
    # Resume the exact VM state that was actively being serviced when the
    # checkpoint was written.  The material anchor is the durable rollback/base
    # state for worker generations; it is *not* necessarily Agatha's live VM
    # location at SIGINT.  Preferring the material anchor here made every restart
    # jump backward to the last material-progress state even though the checkpoint
    # contained a newer active state.
    resume_pending_active_sig = str(
        scheduler_blob_now.get("canonical_agatha_signature")
        or scheduler_blob_now.get("active_state_signature")
        or scheduler_blob_now.get("current_node", "").removeprefix("state:")
        or scheduler_blob_now.get("material_anchor_signature")
        or (saved_material_anchor_sig if resumed else "")
        or ""
    )
    resume_pending_active_fallback = False if resume_pending_active_sig else bool(scheduler_blob_now.get("active_state_fallback", False))
    if resumed and os.environ.get("CINTERFORGE_IF_ALL", "").strip() == "1":
        startup_state = state_by_sig.get(resume_pending_active_sig) or state_by_sig.get(saved_material_anchor_sig)
        startup_snapshot = Path(str((startup_state or {}).get("snapshot") or "")) if startup_state else None
        passive_intro = _capture_interpreter_startup(
            runtime, restore_snapshot=startup_snapshot if startup_snapshot and startup_snapshot.is_file() else None
        ).strip()
        if passive_intro:
            session["last_command"] = ""
            session["last_response"] = passive_intro
            session["startup_probe"] = {"command": "", "response": passive_intro, "preserved_start_snapshot": True}

    if resume_pending_active_sig and resume_pending_active_sig not in state_by_sig:
        if resume_kind == "native":
            raise RuntimeError(
                f"native traversal checkpoint scheduler state is incomplete/corrupt for {graph.get('story_id')}: "
                f"active state {resume_pending_active_sig!r} has no restored VM snapshot"
            )
        resume_pending_active_sig = ""
        resume_pending_active_fallback = False
    active_state_sig = ""
    active_state_fallback = False
    if resume_pending_active_sig:
        session["current_node"] = str(state_by_sig[resume_pending_active_sig].get("id") or f"state:{resume_pending_active_sig}")
    elif resumed and str(scheduler_blob_now.get("current_node") or ""):
        session["current_node"] = str(scheduler_blob_now.get("current_node"))

    # Agatha owns exactly one canonical executable VM state. Scheduler/frontier
    # selection, speculative probes, historical recovery anchors, and specialist
    # branches may inspect other saves, but none of them may silently become the
    # player. Only a successfully committed command executed FROM this signature
    # is allowed to advance it. This is deliberately independent of Solution mode:
    # single-authoritative-state ownership is a core runtime invariant.
    current_node_for_canonical = str(session.get("current_node") or "")
    persisted_canonical_sig = str(scheduler_blob_now.get("canonical_agatha_signature") or "")
    canonical_agatha_signature = (
        persisted_canonical_sig
        if persisted_canonical_sig in state_by_sig
        else (
            current_node_for_canonical.split(":", 1)[1]
            if current_node_for_canonical.startswith("state:") else ""
        )
    )
    if canonical_agatha_signature not in state_by_sig:
        canonical_agatha_signature = (
            str(resume_pending_active_sig or "")
            if str(resume_pending_active_sig or "") in state_by_sig else ""
        )
    if not canonical_agatha_signature and state_by_sig:
        canonical_agatha_signature = next(iter(state_by_sig))
    if canonical_agatha_signature:
        canonical_state_bootstrap = state_by_sig[canonical_agatha_signature]
        session["current_node"] = str(
            canonical_state_bootstrap.get("id") or f"state:{canonical_agatha_signature}"
        )
        if canonical_state_bootstrap.get("inventory_text"):
            session["inventory"] = list(_inventory_names(canonical_state_bootstrap))
    graph.setdefault("analysis", {})["canonical_agatha_signature"] = canonical_agatha_signature

    frames_dir = output_dir / "TraversalFrames"
    rendered_room_ids: set[str] = set()
    frame_index = 0
    major_view_revision = 0
    topology_view_revision = int(graph.setdefault("analysis", {}).get("topology_view_revision") or 0)
    canonical_svg_base = _typed_media_path(output_dir / "canonical_graph_base", ".svg")

    # Purpose: Handle refresh canonical graphviz base for this operation.
    def refresh_canonical_graphviz_base(reason: str, *, publish_svg: bool = True) -> None:
        """Refresh canonical graphviz base from current solver state."""
        nonlocal topology_view_revision
        """Re-run Graphviz at an authoritative visual synchronization barrier.

        A newly committed Agatha room is the primary synchronization barrier:
        gameplay waits while the canonical Graphviz geometry is recomputed, so
        the graph/map shown to the user always corresponds to the newly durable
        checkpoint.  Dynamic exit promotion may also change canonical topology
        between room commits and therefore still uses this helper immediately.

        When the caller is about to perform a full checkpoint, ``publish_svg``
        is false so this helper only refreshes the canonical Graphviz base.  The
        checkpoint then derives the dungeon map and writes all current visual
        artifacts exactly once from that new base.
        """
        graph["semantic"] = semantic_graph_view(graph)
        # Use the same product-owned resolver as initial graph generation.  Do
        # not silently fall back to a login-shell PATH inside traversal.
        graphviz_dot = resolve_graphviz_dot(required=False)
        existing_layout = graph.get("graphviz_layout")

        if graphviz_dot:
            # A maintainer/source runtime with Graphviz can refresh geometry at
            # topology synchronization barriers exactly as before.
            graph["graphviz_layout"] = _compute_canonical_graphviz_layout(graph)
            refreshed = render_graphviz(_canonical_room_dot(graph), output_dir / "canonical_graph", canonical_layout=True)
            refreshed_svg = Path(refreshed["svg"])
            canonical_svg_base.parent.mkdir(parents=True, exist_ok=True)
            _copy_file_atomic(refreshed_svg, canonical_svg_base)
        elif canonical_svg_base.is_file() and isinstance(existing_layout, dict) and (existing_layout.get("positions") or {}):
            # Packaged CinterForge does not ship Graphviz.  Its canonical world
            # geometry was generated by --update-data and is reused here.  Live
            # state continues to repaint over that geometry; only a genuinely
            # missing geometry artifact requires Graphviz generation.
            refreshed_svg = canonical_svg_base
            print(
                f"[interactive_fiction] canonical Graphviz geometry reused story={graph.get('story_id')} "
                f"reason={reason} source={canonical_svg_base}",
                flush=True,
            )
        else:
            # Missing geometry is not silently tolerated.  Fall through to the
            # normal generator so the error clearly states that Graphviz is
            # required to create the absent artifact.
            graph["graphviz_layout"] = _compute_canonical_graphviz_layout(graph)
            refreshed = render_graphviz(_canonical_room_dot(graph), output_dir / "canonical_graph", canonical_layout=True)
            refreshed_svg = Path(refreshed["svg"])
            canonical_svg_base.parent.mkdir(parents=True, exist_ok=True)
            _copy_file_atomic(refreshed_svg, canonical_svg_base)
        topology_view_revision += 1
        graph.setdefault("analysis", {})["topology_view_revision"] = topology_view_revision
        # Topology is shared by the 2D and 3D views.  Publish the glTF at the
        # same synchronization barrier so a room/edge change can never leave
        # current_gltf.gltf one topology revision behind ifplayer.svg.
        _write_current_gltf(graph, output_dir)
        if publish_svg:
            _write_state_dashboard_svg(graph, None, canonical_svg_base, refreshed_svg, command="", response="")
        print(
            f"[interactive_fiction] canonical Graphviz topology refreshed story={graph.get('story_id')} reason={reason}",
            flush=True,
        )

    # Resume compatibility barrier: migrate persisted semantic state and rebuild
    # the compact puzzle model before publishing *any* browser artifact.  Older
    # STORY folders can contain a perfectly valid graph plus stale generated
    # HTML/panel files; serving those first made a newly installed solver look as
    # though its Puzzle UI had not changed at all.
    _refresh_first_class_puzzles(graph)
    graph.setdefault("analysis", {})["runtime_pipeline_revision"] = PIPELINE_REVISION
    print(
        f"[interactive_fiction] runtime source story={graph.get('story_id')} "
        f"pipeline_revision={PIPELINE_REVISION!r} "
        f"puzzle_model_schema={str(((graph.get('analysis') or {}).get('puzzle_model') or {}).get('schema') or '')!r}",
        flush=True,
    )
    _publish_ifplayer_static_panels(graph, session, output_dir)
    _write_current_gltf(graph, output_dir)
    _initialize_card_thumbnails(output_dir, graph)
    _write_ifplayer_html(output_dir, major_revision=major_view_revision, story_title=str(graph.get("title") or "Interactive Fiction"))
    if render_frames:
        rendered_room_ids = _semantic_room_ids_for_session(graph, session)
        frame_base = frames_dir / f"{frame_index:04d}"
        frame_svg = _typed_media_path(frame_base, ".svg")
        _write_state_dashboard_svg(graph, session, canonical_svg_base, frame_svg, command="", response="")
        _extract_graph_svg_from_dashboard(frame_svg, _typed_media_path(output_dir / "ifplayer", ".svg"))
        _publish_ifplayer_static_panels(graph, session, output_dir)
        _write_current_gltf(graph, output_dir)
        major_view_revision += 1
        _write_ifplayer_html(output_dir, major_revision=major_view_revision, story_title=str(graph.get("title") or "Interactive Fiction"))
        frame_index += 1

    # Major renders keep both traversal SVG artifacts current.  The one-second
    # heartbeat is intentionally limited to ifplayer.svg: rewriting two
    # complete, multi-megabyte SVG documents every second is redundant and can
    # monopolize the Python interpreter long enough for the crawler to show
    # multi-second zero-attempt stalls.  ifplayer.svg is the explicit live
    # heartbeat artifact; automated_traversal.svg remains on the existing major
    # render/checkpoint cadence.
    live_traversal_svg = _typed_media_path(output_dir / "automated_traversal", ".svg")
    live_compat_svg = _typed_media_path(output_dir / "ifplayer", ".svg")
    if render_frames and not live_traversal_svg.is_file() and live_compat_svg.is_file():
        _copy_file_atomic(live_compat_svg, live_traversal_svg)
    live_player_svgs = [live_compat_svg]
    live_svg_write_lock = threading.Lock()
    live_state_lock = threading.Lock()
    live_stop = threading.Event()
    live_writer_errors: list[BaseException] = []
    # The blue player marker is presentation state, but its last *confirmed*
    # structural room is durable enough to survive a process restart.  A native
    # checkpoint can legitimately resume into an executable VM state whose exact
    # structural identity is temporarily unresolved (for example while duplicate-
    # title transition evidence is being replayed).  Starting this cache at an
    # empty room made every player indicator disappear until a later command
    # happened to re-establish exact identity.  Seed only the drawable anchor;
    # current_node/current_location still follow the restored canonical VM.
    persisted_drawable_room = str(
        scheduler_blob_now.get("last_drawable_player_room_id") or ""
    ).strip() if isinstance(scheduler_blob_now, dict) else ""
    valid_structural_room_ids = {
        str(node.get("id") or "").strip()
        for node in graph.get("nodes", [])
        if node.get("type") == "object"
        and str(node.get("semantic_role") or "") == "room"
        and str(node.get("id") or "").strip()
    }
    if persisted_drawable_room not in valid_structural_room_ids:
        persisted_drawable_room = ""

    # Frozen deterministic Play may encounter duplicate-description rooms (mazes)
    # whose replay row could not be named uniquely when the atlas was first
    # correlated.  The canonical graph is already enriched at build time, so a
    # unique structural_exit from the previous exact room is deterministic ID
    # evidence and does not require parsing or guessing from presentation text.
    _play_direction_aliases = {
        "n": "north", "north": "north", "s": "south", "south": "south",
        "e": "east", "east": "east", "w": "west", "west": "west",
        "ne": "northeast", "northeast": "northeast",
        "nw": "northwest", "northwest": "northwest",
        "se": "southeast", "southeast": "southeast",
        "sw": "southwest", "southwest": "southwest",
        "u": "up", "up": "up", "d": "down", "down": "down",
        "in": "in", "out": "out",
    }
    _play_structural_exits: dict[tuple[str, str], set[str]] = {}
    for _edge in graph.get("edges", []):
        if not isinstance(_edge, dict) or str(_edge.get("type") or "") != "structural_exit":
            continue
        _src = str(_edge.get("from") or "").strip()
        _dst = str(_edge.get("to") or "").strip()
        _action = re.sub(r"\s+", " ", str(_edge.get("action") or "").strip().casefold())
        _direction = _play_direction_aliases.get(_action, "")
        if _src in valid_structural_room_ids and _dst in valid_structural_room_ids and _direction:
            _play_structural_exits.setdefault((_src, _direction), set()).add(_dst)

    def _play_structural_successor(previous_room_id: str, command: str) -> str:
        direction = _play_direction_aliases.get(
            re.sub(r"\s+", " ", str(command or "").strip().casefold()), ""
        )
        if not previous_room_id or not direction:
            return ""
        targets = _play_structural_exits.get((previous_room_id, direction), set())
        return next(iter(targets)) if len(targets) == 1 else ""

    def _play_stationary_inventory_command(command: str) -> bool:
        """Return True only for parser inventory transfers that cannot move Player.

        This is structural command semantics, not response-text inference.  Keep
        the rule deliberately narrow: GET/TAKE/DROP of an object (including ALL)
        preserve the current room, while movement-like forms such as GET IN/ON/OFF
        are excluded.  Commands such as WAIT, ENTER, CLIMB, magic words, vehicles,
        and puzzle actions remain unresolved unless the deterministic atlas or
        canonical structural exits provide an exact destination.
        """
        words = re.findall(r"[a-z]+", str(command or "").casefold())
        if len(words) < 2 or words[0] not in {"get", "take", "drop"}:
            return False
        return words[1] not in {"in", "into", "inside", "on", "onto", "off", "out", "up", "down"}
    live_state = {
        "current_node": str(session.get("current_node") or ""),
        "current_room": persisted_drawable_room,
        "current_location": "Unknown",
        "movement_events": [],
    }

    if render_frames:
        _write_current_movement_js(output_dir, [])

    # Deterministic Play executor.  Play must execute the same baseline program
    # counter and Boss/reactive rules that --update-data used to prove the story.
    # ``verified_replay.jsonl`` is proof data, not a literal command script: it
    # includes conditional Boss injections, so flattening it and blindly feeding
    # every row back to the VM is incorrect (for example, attacking a dwarf that
    # is not present).  The IF-owned verifier reconstructs only the baseline PC
    # from that proof and generates Boss commands again from observed VM output.
    verified_replay_path = Path(os.environ.get("CINTERFORGE_IF_VERIFIED_REPLAY", "")).expanduser()
    solution_validation = importlib.import_module("cinter.ifserver.maintenance.solution_validation")
    play_baseline_commands: list[str] = []
    if verified_replay_path.is_file():
        play_baseline_commands = solution_validation.baseline_program_from_verified_replay(verified_replay_path)

    # Use the exact seed and structural room anchors frozen by --update-data for
    # the same runtime binary.  The deterministic atlas is stronger evidence
    # than reparsing a room title from the live response: it records the exact
    # structural room ID reached by every verified interpreter input, including
    # duplicate-description rooms that a printed-name lookup cannot distinguish.
    play_random_seed = 1
    play_atlas_observations: list[dict[str, Any]] = []
    try:
        frozen_graph_dir = Path(os.environ.get("CINTERFORGE_IF_FROZEN_GRAPH_DIR", "")).expanduser()
        atlas_path = frozen_graph_dir / "deterministic_atlas.json"
        if atlas_path.is_file():
            atlas_payload = json.loads(atlas_path.read_text(encoding="utf-8"))
            play_random_seed = max(1, int(atlas_payload.get("random_seed") or 1))
            # The deterministic atlas is a complete replay proof.  It contains
            # both actual interpreter inputs and program-counter control records
            # such as ``suppressed`` baseline commands.  Play's live callback is
            # intentionally invoked only for bytes actually sent to dfrotz, so
            # its strict validation stream must make the same distinction.
            # Otherwise the first baseline command after a Boss suppresses fixed
            # walkthrough attacks is compared with a non-input proof row and
            # deterministic Play stops even though the Boss returned control to
            # the story correctly.
            # Baseline PC synchronization is deliberately baseline-only.
            # Boss/event/conditional inputs are owned by the live reactive
            # controller and are invisible to the deterministic solution PC.
            # Their timing can legitimately move after a save/restore even with
            # the same seed, so requiring those proof rows here couples Play to
            # update-data's historical event timing and causes false divergence
            # (CCA dwarf GET AXE is the canonical example).
            play_atlas_observations = [
                dict(row) for row in (atlas_payload.get("observations") or [])
                if isinstance(row, dict)
                and str(row.get("kind") or "baseline").strip().casefold() == "baseline"
            ]
    except Exception as exc:
        raise RuntimeError(f"Play cannot read deterministic replay atlas: {exc}") from exc

    def _play_atlas_anchor(
        step: Any, executed_sequence: int, atlas_cursor: int
    ) -> tuple[str, str, dict[str, Any], int]:
        """Validate one baseline Play input against the frozen baseline atlas.

        The solution PC and atlas cursor advance *only* for baseline Solution
        commands. Boss/event/conditional commands are generated from the live VM
        and never consume deterministic baseline proof. This is the same ownership
        model used by update-data: reactive commands may happen at different input
        numbers after a save/restore without changing solution progress.
        """
        cursor = max(0, int(atlas_cursor))
        actual_kind = str(getattr(step, "kind", "") or "baseline").strip().casefold()

        # Reactive/Boss/parser-followup inputs are intentionally invisible to
        # baseline synchronization. Their live response still updates presentation
        # and Boss state; they simply cannot move or invalidate the Solution PC.
        if actual_kind != "baseline":
            return "", "", {}, cursor

        actual_command = re.sub(
            r"\s+", " ", str(getattr(step, "command", "") or "")
        ).strip().casefold()
        actual_pc = getattr(step, "baseline_index", None)

        if cursor >= len(play_atlas_observations):
            return "", "", {}, cursor

        # ``run_verified_program`` does not invoke Play's callback for a
        # baseline command that the shared PC/Boss engine deliberately suppresses
        # (for example CCA's DROP RUG after a pirate theft).  In that case the
        # next *actual* baseline input arrives with a later baseline_index.  The
        # atlas cursor must advance across those unsent Solution PCs as control
        # records; otherwise Play compares the next real command with the stale
        # suppressed command and reports a false divergence.
        #
        # This is safe because baseline_index is owned by the same shared replay
        # engine: a forward gap can only mean that one or more baseline PCs were
        # intentionally consumed without interpreter I/O.  We still fail on a
        # backwards PC or on any mismatch at the actual PC.
        if actual_pc is not None:
            try:
                actual_pc_int = int(actual_pc)
            except (TypeError, ValueError):
                actual_pc_int = None
            if actual_pc_int is not None:
                while cursor < len(play_atlas_observations):
                    skipped = play_atlas_observations[cursor]
                    skipped_pc = skipped.get("baseline_index")
                    try:
                        skipped_pc_int = int(skipped_pc) if skipped_pc is not None else None
                    except (TypeError, ValueError):
                        skipped_pc_int = None
                    if skipped_pc_int is None or skipped_pc_int >= actual_pc_int:
                        break
                    print(
                        f"[interactive_fiction] Play atlas consume suppressed baseline "
                        f"input={executed_sequence} atlas_baseline={cursor + 1} "
                        f"pc={skipped_pc!r} command={str(skipped.get('command') or '')!r}",
                        flush=True,
                    )
                    cursor += 1

        if cursor >= len(play_atlas_observations):
            return "", "", {}, cursor

        row = play_atlas_observations[cursor]
        expected_command = re.sub(
            r"\s+", " ", str(row.get("command") or "")
        ).strip().casefold()
        expected_pc = row.get("baseline_index")
        pc_matches = (expected_pc is None and actual_pc is None) or str(expected_pc) == str(actual_pc)
        if expected_command != actual_command or not pc_matches:
            raise RuntimeError(
                f"deterministic Play baseline diverged at input {executed_sequence}: "
                f"atlas_baseline={cursor + 1} expected_pc={expected_pc!r} actual_pc={actual_pc!r} "
                f"expected_command={str(row.get('command') or '')!r} "
                f"actual_command={str(getattr(step, 'command', '') or '')!r}"
            )

        cursor += 1
        room_id = str(row.get("structural_room_id") or "").strip()
        printed_room = str(row.get("printed_room") or "").strip()
        if not room_id:
            previous_room_id = ""
            for previous_row in reversed(play_atlas_observations[:cursor - 1]):
                previous_room_id = str(previous_row.get("structural_room_id") or "").strip()
                if previous_room_id:
                    break
            repair_basis = ""
            room_id = _play_structural_successor(previous_room_id, str(row.get("command") or ""))
            if room_id:
                repair_basis = "prior_room_plus_canonical_structural_exit"
            elif previous_room_id and _play_stationary_inventory_command(str(row.get("command") or "")):
                room_id = previous_room_id
                repair_basis = "stationary_inventory_command_preserves_structural_room"
            if not room_id and previous_room_id and bool(getattr(step, "terminal", False)):
                # A story-finishing input may end the VM without producing a
                # post-command room/status prompt.  There is no next structural
                # room to infer: keep the marker anchored to the last verified
                # room solely for terminal presentation/transition bookkeeping.
                room_id = previous_room_id
                repair_basis = "terminal_command_preserves_last_structural_room"
            if room_id:
                # Cache exact structural proof in-memory so later atlas holes can
                # continue from this ID without consulting presentation text.
                row["structural_room_id"] = room_id
                row["identity_basis"] = repair_basis
                print(
                    f"[interactive_fiction] Play atlas repaired structural anchor "
                    f"atlas_baseline={cursor} previous_room={previous_room_id!r} "
                    f"command={str(row.get('command') or '')!r} room_id={room_id!r} "
                    f"basis={repair_basis!r}",
                    flush=True,
                )
        if room_id and room_id not in valid_structural_room_ids:
            print(
                f"[interactive_fiction] Play atlas anchor is not a drawable structural room "
                f"step={executed_sequence} atlas_baseline={cursor} room_id={room_id!r}",
                flush=True,
            )
            return "", printed_room, row, cursor
        return room_id, printed_room, row, cursor

    class _PlayStopped(RuntimeError):
        """Internal cooperative stop used when the UI switches away from Play."""

    def _play_worker(lead_resume: dict[str, Any]) -> None:
        play_transcript_path = output_dir / "play_transcript.jsonl"
        play_transcript_path.unlink(missing_ok=True)
        executed_sequence = 0

        # Lead starts from the Player's exact durable VM state, regardless of the
        # route the human took to get there.  Do not require Player history to be
        # a prefix of the verified walkthrough.  Instead, align the current room
        # with the nearest room that exists on the verified Play atlas, using only
        # ordinary structural navigation when recovery is needed, then resume the
        # known-good baseline PC from that atlas point while restoring Player's
        # actual save bytes.  This keeps one game state and preserves arbitrary
        # human wandering before Agatha takes the lead.
        # The UI /run-mode entry point resolves and validates this checkpoint
        # synchronously before this worker is created.  Do not reload or infer a
        # replay position here: there is exactly one Follow -> Lead handoff path.
        lead_resume = dict(lead_resume)
        lead_restore_snapshot = follow_mirror_path
        lead_start_command_index = int(lead_resume["baseline_pc"])
        lead_atlas_sequence_base = int(lead_resume["atlas_sequence"])
        lead_resumed_from_player_state = lead_start_command_index > 0 or lead_atlas_sequence_base > 0

        # The checkpoint above is the sole authority for deterministic resume:
        # exact VM bytes and PC/sequence were committed together.  Player JSON
        # mirrors these numbers only for presentation/debugging and is never used
        # to choose the replay position.
        if not (0 <= lead_start_command_index <= len(play_baseline_commands)):
            raise RuntimeError(
                f"Player verified Play PC is outside the baseline: "
                f"pc={lead_start_command_index} baseline={len(play_baseline_commands)}"
            )
        if not (0 <= lead_atlas_sequence_base <= len(play_atlas_observations)):
            raise RuntimeError(
                f"Player verified Play sequence is outside the deterministic atlas: "
                f"sequence={lead_atlas_sequence_base} atlas={len(play_atlas_observations)}"
            )
        executed_sequence = lead_atlas_sequence_base
        atlas_cursor = lead_atlas_sequence_base

        print(
            f"[interactive_fiction] Lead verified handoff story={graph.get('story_id')} "
            f"player_commands={int(player_state.get('commands_issued') or 0)} "
            f"verified_play_pc={lead_start_command_index} "
            f"verified_play_sequence={lead_atlas_sequence_base} "
            f"resume_sha256={str(lead_resume.get('snapshot_sha256') or '')[:12]}",
            flush=True,
        )

        def publish_step(step: Any) -> None:
            nonlocal executed_sequence, atlas_cursor
            # The shared PC/Boss engine calls us only after dfrotz has completed
            # the response for one actual interpreter input.  Blocking here is
            # therefore safe and guarantees the next game command cannot run
            # before this turn has been rendered/painted in Play mode.
            if play_stop_requested.is_set() or live_stop.is_set():
                raise _PlayStopped("Play stopped by UI")
            while play_pause_requested.is_set() and not play_stop_requested.is_set() and not live_stop.is_set():
                time.sleep(0.05)
            if play_stop_requested.is_set() or live_stop.is_set():
                raise _PlayStopped("Play stopped by UI")

            executed_sequence += 1
            command = str(step.command or "").strip()
            response = str(step.response or "").strip()
            kind = str(step.kind or "").strip() or "baseline"
            baseline_index = step.baseline_index
            terminal_step = bool(getattr(step, "terminal", False))

            # Parse the authoritative room directly from the same continuous
            # dfrotz response used by update-data.  No LOOK, SAVE probe, or other
            # hidden parser command is issued here, so one visible Play command
            # consumes exactly one game input/turn.
            observed_room, observed_score, observed_moves = solution_validation._last_room_score(response)
            observed_room = str(observed_room or "").strip()
            # The verified atlas owns structural identity during deterministic
            # Play.  Response parsing remains a diagnostic/fallback only.  This
            # keeps Agatha's marker present even when dfrotz omits or formats the
            # room title in a way that the generic status parser cannot recover,
            # and it correctly handles same-description maze rooms by object ID.
            atlas_room_id, atlas_printed_room, atlas_row, atlas_cursor = _play_atlas_anchor(
                step, executed_sequence, atlas_cursor
            )
            room_id = atlas_room_id
            if kind == "baseline" and not room_id:
                # Structural identity is presentation/navigation metadata, not
                # the deterministic VM synchronization primitive.  The exact
                # Lead Quetzal + baseline PC remain authoritative even when an
                # atlas row cannot distinguish a duplicate-description room.
                # Preserve that exact checkpoint, mark room identity unresolved,
                # and continue until a later frozen row supplies an exact ID.
                # Never infer the ID from response text.
                print(
                    f"[interactive_fiction] Play structural room unresolved; preserving exact Lead checkpoint "
                    f"pc={baseline_index!r} command={command!r} atlas_sequence={atlas_cursor}",
                    flush=True,
                )
            if not observed_room and atlas_printed_room:
                observed_room = atlas_printed_room

            # Do not compare absolute score/move counters with the historical
            # update-data atlas here.  The shared PC/Boss engine is authoritative
            # for live execution and may inject a reactive command at a different
            # input boundary after SAVE/RESTORE (CCA dwarf timing is one example).
            # Such an injection legitimately shifts absolute move/score snapshots
            # without changing the baseline Solution PC.  The atlas is therefore
            # used only to prove baseline command/PC identity and to provide a
            # structural-room presentation anchor; live VM state is not required
            # to reproduce historical event timing.

            # Deterministic Lead owns the authoritative VM.  Do not execute the
            # same command in a second Player interpreter and then try to infer
            # whether both VMs landed in the same place.  The replay driver has
            # already exported Lead's exact live Quetzal state at this prompt.
            # Preserve the prior verified checkpoint for stochastic rollback,
            # then atomically adopt Lead's bytes as Player/Follow. Structural ID
            # and PC come from the frozen deterministic artifacts, never text.
            try:
                if kind == "baseline":
                    _capture_verified_follow_rollback()
                next_verified_pc = int(player_state.get("verified_play_pc") or 0)
                if kind == "baseline" and baseline_index is not None:
                    next_verified_pc = int(baseline_index)
                if terminal_step:
                    # Story-finishing inputs such as CCA BLAST complete without a
                    # new gameplay prompt, so the replay driver cannot export a
                    # post-command Quetzal.  The exact pre-finish checkpoint is
                    # already durable; publish the terminal atlas/response state
                    # and let the unified-world coordinator advance titles.
                    with player_lock:
                        player_state["current_room"] = str(room_id or player_state.get("current_room") or "")
                        player_state["current_location"] = str(
                            observed_room or player_state.get("current_location") or room_id or ""
                        )
                        player_state["last_command"] = command
                        player_state["last_response"] = response
                        player_state["verified_play_pc"] = next_verified_pc
                        player_state["verified_play_sequence"] = atlas_cursor
                        player_state["follow_sync_status"] = "terminal"
                        player_state["follow_sync_error"] = ""
                        _save_player_state()
                    print(
                        f"[interactive_fiction] Player accepted terminal Lead step "
                        f"story={graph.get('story_id')} pc={baseline_index} "
                        f"sequence={atlas_cursor} room={room_id!r} command={command!r}",
                        flush=True,
                    )
                else:
                    _adopt_live_lead_state(
                        command=command,
                        response=response,
                        room_id=str(room_id or player_state.get("current_room") or ""),
                        location=str(observed_room or player_state.get("current_location") or room_id or ""),
                        verified_play_pc=next_verified_pc,
                        verified_play_sequence=atlas_cursor,
                    )
            except Exception as exc:
                _clear_verified_follow_resume()
                graph.setdefault("analysis", {})["player_checkpoint_sync_error"] = str(exc)
                with player_lock:
                    player_state["follow_sync_status"] = "reattaching"
                    player_state["follow_sync_error"] = str(exc)
                    player_state["last_response"] = f"Player reattaching to Lead: {exc}"
                    _save_player_state()
                print(
                    f"[interactive_fiction] Lead paused for Player checkpoint transfer "
                    f"story={graph.get('story_id')} pc={baseline_index} command={command!r} error={exc}",
                    flush=True,
                )
                raise RuntimeError(f"Player checkpoint synchronization failed: {exc}") from exc

            session["last_command"] = command
            session["last_response"] = response
            session["commands_issued"] = int(session.get("commands_issued") or 0) + 1
            session["exploration_status"] = "running"

            play_io_row = {
                "step": executed_sequence,
                "baseline_total": len(play_baseline_commands),
                "seed": play_random_seed,
                "kind": kind,
                "baseline_index": baseline_index,
                "command": command,
                "response": response,
                "observed_room": observed_room,
                "room_id": room_id,
                "score": observed_score,
                "moves": observed_moves,
            }
            with play_transcript_path.open("a", encoding="utf-8") as play_io_handle:
                play_io_handle.write(json.dumps(play_io_row, ensure_ascii=False, sort_keys=True) + "\n")

            owner = "Boss" if kind != "baseline" else "Solution"
            print(
                f"[interactive_fiction] Play I/O step={executed_sequence} seed={play_random_seed} "
                f"owner={owner} kind={kind} pc={baseline_index} INPUT >>> {command}",
                flush=True,
            )
            print(
                f"[interactive_fiction] Play I/O step={executed_sequence} OUTPUT >>>\n{response}\n<<< OUTPUT",
                flush=True,
            )

            play_turn = human_loop.command_started(
                str(room_id or observed_room or "play"), command, agent=primary_play_agent
            )
            human_loop.command_game_response(
                str(room_id or observed_room or "play"), command, response,
                agent=primary_play_agent, turn_id=str(play_turn.get("turn_id") or ""),
            )

            with live_state_lock:
                previous_room_id = str(live_state.get("current_room") or "").strip()
                if observed_room:
                    live_state["current_location"] = observed_room
                if room_id:
                    live_state["current_room"] = room_id
                current_node_now = str(live_state.get("current_node") or "")
                current_room_now = str(live_state.get("current_room") or "")
                current_location_now = str(live_state.get("current_location") or "Unknown")
                if room_id and previous_room_id and previous_room_id != room_id:
                    movement_sequence = int(session.get("movement_sequence") or 0) + 1
                    session["movement_sequence"] = movement_sequence
                    movement_event = {
                        "sequence": movement_sequence,
                        "from_room": previous_room_id,
                        "to_room": room_id,
                        "command": command,
                        "kind": "direction" if _canonical_direction_from_action(command) else "action",
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    }
                    events = list(live_state.get("movement_events") or [])
                    events.append(movement_event)
                    live_state["movement_events"] = events[-32:]
                movement_events_now = list(live_state.get("movement_events") or [])[-32:]

            status_now = _live_status_snapshot(current_location_now)
            with play_ui_condition:
                play_sequence = int(play_ui_state.get("published") or 0) + 1
                play_ui_state["published"] = play_sequence
            _write_live_browser_state(
                current_node_now, current_room_now, current_location_now, status_now
            )
            _write_current_movement_js(output_dir, movement_events_now)
            live_movement_publish_cache["signature"] = tuple(
                (int(e.get("sequence") or 0), str(e.get("from_room") or ""), str(e.get("to_room") or ""))
                for e in movement_events_now
            )
            with live_svg_write_lock:
                _write_live_svg_targets(current_node_now, current_room_now, status=status_now)
            print(
                f"[interactive_fiction] Play step={executed_sequence} seed={play_random_seed} "
                f"ui_sequence={play_sequence} owner={owner} kind={kind} pc={baseline_index} "
                f"command={command!r} room={observed_room!r} moves={observed_moves!r}",
                flush=True,
            )

            # A timed Dumb-Frotz input request (T/t/D) is already counting down
            # while this callback publishes the completed step.  Waiting for a
            # browser acknowledgement here can let that request expire before
            # the replay driver submits the next verified command.  That exact
            # race stopped Zork II after leaving the balloon at Volcano Bottom.
            # Timed requests therefore publish without UI back-pressure; normal
            # parser prompts retain the existing acknowledgement pacing.
            timed_next_input = str(getattr(step, "next_input_marker", "") or "") in {"T", "t", "D"}
            if not timed_next_input:
                acknowledge_deadline = time.monotonic() + 3.0
                with play_ui_condition:
                    while (
                        int(play_ui_state.get("acknowledged") or 0) < play_sequence
                        and not play_stop_requested.is_set()
                        and not live_stop.is_set()
                        and time.monotonic() < acknowledge_deadline
                    ):
                        play_ui_condition.wait(timeout=0.05)
            if play_stop_requested.is_set() or live_stop.is_set():
                raise _PlayStopped("Play stopped by UI")

            # Verified Play/Follow must consume the complete deterministic
            # solution, including its final story-finishing input.  Earlier
            # builds deliberately paused one input early for a manual handoff,
            # which made a successful Follow run appear to fail at N-1/N and
            # left standalone stories unfinished.  Completion semantics are
            # now identical for standalone and unified-world playback.
            if not timed_next_input:
                time.sleep(0.10)

        try:
            print(
                f"[interactive_fiction] Play PC/Boss engine start story={graph.get('story_id')} "
                f"baseline_commands={len(play_baseline_commands)} seed={play_random_seed} "
                f"start_pc={lead_start_command_index} start_sequence={lead_atlas_sequence_base} "
                f"entry=v2",
                flush=True,
            )
            result = solution_validation.run_verified_program(
                runtime,
                verified_replay_path,
                story_id=str(graph.get("story_id") or ""),
                random_seed=play_random_seed,
                timeout=max(180, len(play_baseline_commands) * 3),
                step_callback=publish_step,
                step_snapshot_path=lead_live_checkpoint_path,
                restore_snapshot=lead_restore_snapshot,
                start_command_index=lead_start_command_index,
                interpreter_backend="javascript",
            )
            if result.terminal_reason:
                raise RuntimeError(
                    f"PC/Boss replay ended early: {result.terminal_reason}; "
                    f"commands_sent={result.commands_sent} last_response={result.last_response[-1200:]!r}"
                )
            if play_atlas_observations and atlas_cursor != len(play_atlas_observations):
                raise RuntimeError(
                    f"deterministic Play baseline count diverged after Lead resume: "
                    f"expected_final={len(play_atlas_observations)} actual_final={atlas_cursor} "
                    f"actual_inputs={executed_sequence}"
                )
            with run_mode_lock:
                run_mode_state["paused"] = True
                run_mode_state["play_recovery_attempts"] = 0
            play_pause_requested.set()
            session["exploration_status"] = "complete"
            with live_state_lock:
                current_node_done = str(live_state.get("current_node") or "")
                current_room_done = str(live_state.get("current_room") or "")
                current_location_done = str(live_state.get("current_location") or "Unknown")
            _write_live_browser_state(
                current_node_done, current_room_done, current_location_done,
                _live_status_snapshot(current_location_done),
            )
            print(
                f"[interactive_fiction] deterministic Play complete story={graph.get('story_id')} "
                f"actual_inputs={executed_sequence} baseline_commands={len(play_baseline_commands)}",
                flush=True,
            )
        except _PlayStopped:
            return
        except BaseException as exc:
            graph.setdefault("analysis", {})["play_error"] = str(exc)
            error_text = str(exc)

            # First-line generic recovery is the verified one-step-behind Follow
            # checkpoint.  A stochastic transition is often not known to be bad
            # until the *next* baseline command is rejected, so restoring the live
            # head would merely restore the divergence.  Roll back one verified
            # baseline and automatically re-run from there with a fresh Frotz
            # process/RNG continuation.
            retryable = (
                "PC/Boss replay ended early" in error_text
                or "deterministic Play baseline diverged" in error_text
                or "deterministic Play baseline count diverged" in error_text
                or "Player mirror synchronization failed" in error_text
                or "Player checkpoint synchronization failed" in error_text
            )
            recovery_attempts = int(run_mode_state.get("play_recovery_attempts") or 0)
            rollback_resume = None
            if retryable and recovery_attempts < 6 and not play_stop_requested.is_set() and not live_stop.is_set():
                try:
                    rollback_resume = _restore_verified_follow_rollback(error_text)
                except Exception as recovery_exc:
                    print(
                        f"[interactive_fiction] verified Play rollback recovery failed "
                        f"story={graph.get('story_id')} error={recovery_exc}",
                        flush=True,
                    )
            if rollback_resume is not None:
                with run_mode_lock:
                    run_mode_state.update(mode="play", paused=False, play_recovery_attempts=recovery_attempts + 1)
                session["exploration_status"] = "running"
                play_pause_requested.clear()
                play_stop_requested.clear()
                print(
                    f"[interactive_fiction] deterministic Play retry from verified Agatha Follow save "
                    f"story={graph.get('story_id')} attempt={recovery_attempts + 1}/6 "
                    f"pc={rollback_resume.get('baseline_pc')} error={error_text}",
                    flush=True,
                )
                retry_thread = threading.Thread(
                    target=_play_worker, args=(dict(rollback_resume),),
                    name="if-deterministic-play-recovery", daemon=True,
                )
                play_thread["thread"] = retry_thread
                retry_thread.start()
                return

            # If bounded verified rollback cannot recover, Player is disposable;
            # adopt Agatha's current canonical solver VM exactly.  This final
            # fallback intentionally pauses because a solver checkpoint has no
            # deterministic Solution-PC proof.
            adopted = None
            try:
                adopted = _adopt_canonical_agatha_save_after_play_divergence(error_text)
            except Exception as recovery_exc:
                print(
                    f"[interactive_fiction] Player could not rejoin Agatha after Play divergence "
                    f"story={graph.get('story_id')} error={recovery_exc}",
                    flush=True,
                )
            session["exploration_status"] = "ready_for_player" if adopted is not None else "play_failed"
            with run_mode_lock:
                run_mode_state["paused"] = True
                run_mode_state["play_recovery_attempts"] = 0
                if adopted is not None:
                    run_mode_state["mode"] = "idle"
            play_pause_requested.set()
            if adopted is not None:
                print(
                    f"[interactive_fiction] deterministic Play divergence recovered by Agatha canonical save "
                    f"story={graph.get('story_id')} error={error_text}",
                    flush=True,
                )
            else:
                print(
                    f"[interactive_fiction] deterministic Play failed story={graph.get('story_id')} error={error_text}",
                    flush=True,
                )

    def _set_run_mode(mode: str, action: str) -> dict[str, Any]:
        mode = mode.strip().lower(); action = action.strip().lower()
        if mode not in {"play", "solve"}: raise ValueError("mode must be play or solve")
        with run_mode_lock:
            current_mode = str(run_mode_state.get("mode") or "idle")
            paused = bool(run_mode_state.get("paused", True))
        if action == "pause":
            if current_mode != mode: raise RuntimeError(f"cannot pause {mode}; {current_mode} is selected")
            if mode == "play": play_pause_requested.set()
            else:
                with vm_command_condition: traversal_pause_requested.set(); vm_command_condition.notify_all()
                _wait_for_vm_pause_quiescence()
            with run_mode_lock: run_mode_state.update(mode=mode, paused=True)
            session["exploration_status"] = "paused"
        elif mode == "play":
            # Z-machine Play/Lead is browser-owned.  This endpoint publishes only
            # operator state; CIFAgents drives the verified program through
            # the same CinterZMachineRuntime instance used by human Player commands.
            # Python must never launch or proxy a Z-machine interpreter here.
            play_pause_requested.set()
            play_stop_requested.set()
            solve_mode_enabled.clear()
            with vm_command_condition:
                traversal_pause_requested.set()
                vm_command_condition.notify_all()
            with run_mode_lock:
                run_mode_state.update(mode="play", paused=(action == "pause"))
            session["exploration_status"] = "paused" if action == "pause" else "running"
        else:
            # Solve remains on the authoritative canonical VM lane.  Switching
            # from paused Play is safe because Play used only its private saves.
            play_pause_requested.set(); play_stop_requested.set()
            solve_mode_enabled.set()
            if current_mode != "solve":
                for session_agent in ("Agatha", "Perot", "Holmes", "Watson"):
                    human_loop.append_event(speaker="System", kind="session_start", text="", agent=session_agent)
            with vm_command_condition:
                if world_runtime_active.is_set():
                    traversal_pause_requested.clear()
                else:
                    traversal_pause_requested.set()
                vm_command_condition.notify_all()
            with run_mode_lock: run_mode_state.update(mode="solve", paused=False)
            session["exploration_status"] = "running"

        # Run-mode controls are part of the live presentation contract.  Publish
        # the changed mode/paused state synchronously before replying so the next
        # browser poll cannot overwrite the button with the pre-click snapshot.
        with live_state_lock:
            current_node_now = str(live_state.get("current_node") or "")
            current_room_now = str(live_state.get("current_room") or "")
            current_location_now = str(live_state.get("current_location") or "Unknown")
        _write_live_browser_state(
            current_node_now, current_room_now, current_location_now,
            _live_status_snapshot(current_location_now),
        )
        return {"ok": True, "mode": str(run_mode_state.get("mode")), "paused": bool(run_mode_state.get("paused")), "state": session.get("exploration_status")}

    # Purpose: Resolve the live player to an exact room whenever one is known.
    def _room_for_live_state(current_node: str, state: dict[str, Any] | None) -> tuple[str, str]:
        """Resolve the live player to an exact room whenever one is known.

        The scheduler often carries a transient state dictionary while the
        canonical graph node identified by ``current_node`` has already been
        backfilled with a structural room object ID.  Prefer that canonical
        evidence.  For repeated printed room titles, never fall back to the
        synthetic name-derived semantic room: doing that makes every distinct
        ``Maze``-style location appear to be the same anonymous room even while
        traversal is moving between exact structural locations.

        Stories without recovered structural rooms still retain the normal
        runtime-name fallback, so this remains generic across IF engines and
        story sources rather than depending on any CCA room names.
        """
        canonical_state: dict[str, Any] | None = None
        wanted_node = str(current_node or "").strip()
        if wanted_node:
            for candidate in graph.get("nodes", []):
                if (candidate.get("type") == "state"
                        and str(candidate.get("id") or "") == wanted_node):
                    canonical_state = candidate
                    break

        candidates = [candidate for candidate in (canonical_state, state) if candidate]
        if not candidates:
            return "", "Unknown"

        structural_rooms = [
            node for node in graph.get("nodes", [])
            if node.get("type") == "object"
            and str(node.get("semantic_role") or "") == "room"
            and str(node.get("id") or "").strip()
        ]
        structural_ids = {str(node.get("id") or "").strip() for node in structural_rooms}

        # Exact room IDs are authoritative.  Canonical current-node evidence is
        # checked first, then the transient scheduler state as supplemental data.
        for candidate in candidates:
            exact_id = str(candidate.get("structural_room_id") or "").strip()
            if exact_id and exact_id in structural_ids:
                room_id, room_name = _semantic_room_identity_for_state(graph, candidate)
                return room_id, (room_name or "Unknown")

        # Restoring an older frontier snapshot can make it the live VM state before
        # that state's exact structural room ID has been copied into the scheduler
        # dictionary.  The canonical transition graph may already contain enough
        # evidence to recover it (especially in repeated-title maze families).
        # Repair that identity synchronously on the state-change path so the player
        # marker never disappears merely because background/checkpoint backfill has
        # not run yet.  This uses the same story-agnostic structural transition
        # propagation as checkpoint repair; it does not move the VM or choose an
        # action.
        if structural_rooms:
            repaired = _backfill_structural_room_ids(graph, state_by_sig)
            if repaired:
                canonical_state = None
                if wanted_node:
                    for candidate in graph.get("nodes", []):
                        if (candidate.get("type") == "state"
                                and str(candidate.get("id") or "") == wanted_node):
                            canonical_state = candidate
                            break
                candidates = [candidate for candidate in (canonical_state, state) if candidate]
                for candidate in candidates:
                    exact_id = str(candidate.get("structural_room_id") or "").strip()
                    if exact_id and exact_id in structural_ids:
                        room_id, room_name = _semantic_room_identity_for_state(graph, candidate)
                        return room_id, (room_name or "Unknown")

        preferred = canonical_state or state
        assert preferred is not None
        room_id, room_name = _semantic_room_identity_for_state(graph, preferred)

        # Once a structural room table exists, the live player is allowed onto
        # structural room IDs only. There is no name-derived physical-room
        # fallback, even for a unique title. An unresolved state remains
        # visually unresolved until propagation/backfill assigns its exact ID.
        if structural_rooms and room_id not in structural_ids:
            return "", (room_name or "Unknown")

        return room_id, (room_name or "Unknown")

    live_object_catalog_cache: dict[str, Any] = {
        "ledger_size": -1,
        "location_count": -1,
        "catalog": None,
    }
    # Live UI publication is cause-driven. The heartbeat still fires once per
    # second, but expensive room/inventory/map detail is recomputed only when
    # the exact VM state or material graph generation changes.
    live_detail_cache: dict[str, Any] = {"key": None, "value": None}
    live_status_cache: dict[str, Any] = {
        "state_count": -1,
        "max_depth": 0,
        "material_generation": -1,
        "traversed_rooms": "",
    }
    live_movement_publish_cache: dict[str, Any] = {"signature": None}

    # v538: count every authoritative Agatha command selection, not merely
    # unique (state, action) propositions.  attempted_keys is intentionally a
    # deduplication set and therefore cannot answer the operator's question
    # "is Agatha actively trying things?".  This live counter advances as soon
    # as a command owns the authoritative lane, including commands that later
    # fail, are rejected, or produce no state change.
    agatha_command_activity: dict[str, Any] = {
        "issued": int((graph.get("analysis") or {}).get("agatha_commands_issued") or 0),
        "completed": int((graph.get("analysis") or {}).get("agatha_commands_completed") or 0),
        "started_monotonic": time.monotonic(),
        "baseline_issued": int((graph.get("analysis") or {}).get("agatha_commands_issued") or 0),
        "current_action": "",
        "ifplayer": "",
        "phase": "idle",
        "serial": 0,
        "planning_cycles": 0,
    }
    agatha_command_inflight: set[tuple[str, str]] = set()
    agatha_command_turn_ids: dict[tuple[str, str], str] = {}
    agatha_command_response_callbacks: set[str] = set()
    agatha_cancelled_turn_ids: set[str] = set()

    # Purpose: Handle agatha command started for this operation.
'''
