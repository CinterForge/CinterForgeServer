# =============================================================================
# CINTERFORGE IF TRAVERSAL COMPONENT
# Live status, evidence, control server, UI/SVG/checkpoint publication.
# Loaded by engine/traversal.py into the shared engine namespace.
# =============================================================================

SOURCE = r'''    def _live_object_progress() -> tuple[int, int]:
        # The heartbeat runs once per second and must never trigger semantic
        # reconstruction.  Rebuild the human-facing object catalog only when
        # the runtime ledger or first-class location catalog has actually grown;
        # otherwise reuse it and only reconcile the cheap mutable status fields.
        """Handle live object progress for this stage of the Interactive Fiction pipeline."""
        ledger_size = len(((graph.get("logistics") or {}).get("items") or {}))
        location_rows = list(graph.get("locations") or [])
        location_count = len(location_rows)
        catalog = live_object_catalog_cache.get("catalog")
        if (
            not isinstance(catalog, list)
            or int(live_object_catalog_cache.get("ledger_size", -1)) != ledger_size
            or int(live_object_catalog_cache.get("location_count", -1)) != location_count
        ):
            catalog = _dashboard_object_catalog(graph, location_catalog=location_rows)
            live_object_catalog_cache["catalog"] = catalog
            live_object_catalog_cache["ledger_size"] = ledger_size
            live_object_catalog_cache["location_count"] = location_count
        return _dashboard_object_progress(graph, object_catalog=catalog)

    # Purpose: Handle live status snapshot for this operation.
    def _live_status_snapshot(current_location: str) -> dict[str, Any]:
        # Frequently changing counters remain live, but expensive aggregates are
        # memoized until the state/material generation that can affect them changes.
        """Handle live status snapshot for this stage of the Interactive Fiction pipeline."""
        attempts = len(attempted_keys)
        static_locations = int(
            graph.get("analysis", {}).get("location_count")
            or graph.get("analysis", {}).get("structural_room_count")
            or 0
        )
        objects_found, objects_total = _live_object_progress()
        state_count = len(state_by_sig)
        if int(live_status_cache.get("state_count", -1)) != state_count:
            live_status_cache["state_count"] = state_count
            live_status_cache["max_depth"] = max(
                (len(state.get("path", [])) for state in state_by_sig.values()),
                default=0,
            )
        current_material_generation = int(material_progress_generation)
        if (
            int(live_status_cache.get("material_generation", -1)) != current_material_generation
            or not str(live_status_cache.get("traversed_rooms") or "")
        ):
            live_status_cache["material_generation"] = current_material_generation
            if static_locations and any(
                node.get("type") == "object" and node.get("semantic_role") == "room"
                for node in graph.get("nodes", [])
            ):
                traversed = len(_observed_static_room_ids(graph))
            else:
                traversed = len(material_rooms_seen)
            live_status_cache["traversed_rooms"] = f"{traversed} / {static_locations}"

        scoring = graph.setdefault("analysis", {}).setdefault("scoring", {})
        current_score = scoring.get("current_score")
        maximum_score = _story_known_score_maximum()
        if current_score is None:
            current_node = str(session.get("current_node") or "")
            current_sig = current_node.split("state:", 1)[1] if current_node.startswith("state:") else current_node
            current_probe = state_by_sig.get(current_sig) or {}
            observed_score = _probe_score(current_probe)
            if observed_score is not None:
                current_score = int(observed_score)
                scoring["current_score"] = int(observed_score)
        score_text = (
            f"{int(current_score)} / {int(maximum_score)}"
            if current_score is not None and maximum_score is not None
            else f"{int(current_score)} / ?"
            if current_score is not None
            else f"? / {int(maximum_score)}"
            if maximum_score is not None
            else "? / ?"
        )
        # Persist the three progression dimensions in one explicit model.  The
        # UI consumes the same values, and checkpoints retain them for resume.
        analysis = graph.setdefault("analysis", {})
        analysis["progress_objectives"] = {
            "schema": "cinterforge.if.progress-objectives.v1",
            "rooms": {
                "current": int(str(live_status_cache.get("traversed_rooms") or "0 / 0").split("/")[0].strip() or 0),
                "target": int(static_locations),
            },
            "objects": {"current": int(objects_found), "target": int(objects_total)},
            "score": {
                "current": int(current_score) if current_score is not None else None,
                "target": int(maximum_score) if maximum_score is not None else None,
                "known": maximum_score is not None,
            },
        }
        return {
            "current_location": current_location or "Unknown",
            "objects_found": f"{objects_found} / {objects_total}",
            "objects_found_count": objects_found,
            "objects_total": objects_total,
            "score": score_text,
            "score_current": int(current_score) if current_score is not None else None,
            "score_maximum": int(maximum_score) if maximum_score is not None else None,
            "active_run_seconds": round(_active_run_seconds(), 1),
            "attempted_actions": attempts,
            "story_solution_count": int((graph.get("analysis") or {}).get("story_solution_count") or 0),
            "commands_issued": int(agatha_command_activity.get("issued") or 0),
            "commands_completed": int(agatha_command_activity.get("completed") or 0),
            "commands_per_minute": 0.0 if traversal_pause_requested.is_set() else round(
                max(0, int(agatha_command_activity.get("issued") or 0) - int(agatha_command_activity.get("baseline_issued") or 0))
                / max(1.0 / 60.0, (time.monotonic() - float(agatha_command_activity.get("started_monotonic") or time.monotonic())) / 60.0),
                1,
            ),
            "command_activity": "paused" if traversal_pause_requested.is_set() else str(agatha_command_activity.get("phase") or "idle"),
            "current_command": str(agatha_command_activity.get("current_action") or ""),
            "command_serial": int(agatha_command_activity.get("serial") or 0),
            "planning_cycles": int(agatha_command_activity.get("planning_cycles") or 0),
            "state_count": state_count,
            "transition_count": len(transition_keys),
            "traversed_rooms": str(live_status_cache.get("traversed_rooms") or f"0 / {static_locations}"),
            "frontier": len(queue),
            "fallback": len(fallback_queue),
            "attempts_since_room": max(0, attempts - last_room_discovery_attempt),
            "max_depth": int(live_status_cache.get("max_depth") or 0),
            "stagnation": str(graph.get("analysis", {}).get("stagnation_level") or "normal"),
            "exploration_status": str(session.get("exploration_status") or "running"),
        }

    # Presentation-only specialist telemetry. These rows are never checkpointed and
    # never participate in authoritative state selection. The player remains the
    # sole committer; specialists only report runtime-confirmed speculative positions.
    specialist_live_lock = threading.Lock()
    specialist_live: dict[str, dict[str, Any]] = {}

    # v441: specialists execute on private VM/save streams, but useful findings
    # must not die with those private branches.  Publish *advisory* evidence into
    # a separate blackboard that Agatha may use for prioritization/reproduction.
    # Nothing in this blackboard is canonical truth: only Agatha's authoritative
    # replay can promote a finding into the canonical graph/state.
    specialist_evidence_lock = threading.Lock()
    specialist_evidence: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    specialist_material_replan_requested = threading.Event()

    # Purpose: Publish specialist evidence.
    def _publish_specialist_evidence(
        kind: str, worker_name: str, *, room_id: str, action: str = "",
        to_room: str = "", response: str = "", signature: str = "",
        source_inventory_text: str = "", resulting_inventory_text: str = "",
    ) -> None:
        """Handle publish specialist evidence for this stage of the Interactive Fiction pipeline."""
        kind = str(kind or "").strip()
        worker_name = str(worker_name or "").strip()
        room_id = str(room_id or "").strip()
        action = re.sub(r"\s+", " ", str(action or "")).strip()
        to_room = str(to_room or "").strip()
        if not kind or not worker_name or not room_id:
            return
        key = (kind, room_id, action, to_room)
        now = time.monotonic()
        source_inventory = tuple(dict.fromkeys(_inventory_names({"inventory_text": source_inventory_text})))
        resulting_inventory = tuple(dict.fromkeys(_inventory_names({"inventory_text": resulting_inventory_text})))
        prerequisites: dict[str, Any] = {}
        if source_inventory:
            source_room_name = str(learning_room_names.get(room_id) or learning_node_names.get(room_id) or "").casefold().strip()
            discriminating: set[str] = set()
            for failed in failed_actions.values():
                if re.sub(r"\s+", " ", str(failed.get("action") or "")).strip().casefold() != action.casefold():
                    continue
                failed_room = str(failed.get("room") or "").casefold().strip()
                if source_room_name and failed_room and source_room_name != failed_room:
                    continue
                failed_inventory = set(_inventory_names({"inventory_text": str(failed.get("inventory") or "")}))
                discriminating.update(item for item in source_inventory if item not in failed_inventory)
            if discriminating:
                prerequisites["inventory"] = sorted(discriminating)

        with specialist_evidence_lock:
            existing = dict(specialist_evidence.get(key) or {})
            duplicate_current_generation = bool(
                existing
                and int(existing.get("material_generation") or -1) == int(material_progress_generation)
            )
            if not existing and _specialist_discovery_is_material(kind, room_id, action, to_room):
                _register_specialist_material_discovery(
                    worker_name, kind=kind, room_id=room_id, action=action, to_room=to_room,
                    prerequisites=prerequisites,
                )
            row = dict(existing)
            row.update({
                "kind": kind, "worker": worker_name, "room_id": room_id,
                "action": action, "to_room": to_room,
                "response": str(response or "")[-700:],
                "signature": str(signature or ""),
                "source_inventory": list(source_inventory),
                "resulting_inventory": list(resulting_inventory),
                "prerequisites": prerequisites,
                "material_generation": int(material_progress_generation),
                "last_seen": now,
                "count": int(row.get("count") or 0) + 1,
            })
            specialist_evidence[key] = row
            # Semantic successes are durable *advisory* puzzle evidence. They do
            # not become canonical state merely because a specialist found them,
            # but they must survive a material-generation change long enough for
            # Agatha to reproduce/consume them. Runtime edges remain expedition
            # routing evidence and are deliberately not persisted here.
            if kind == "service_success":
                analysis = graph.setdefault("analysis", {})
                durable = list(analysis.get("specialist_advisory_evidence") or ())
                durable_key = (room_id, action)
                replaced = False
                for index, prior in enumerate(durable):
                    if (str(prior.get("room_id") or ""), str(prior.get("action") or "")) == durable_key:
                        merged = dict(prior)
                        merged.update({
                            "kind": kind, "room_id": room_id, "action": action,
                            "to_room": to_room,
                            "response": str(response or "")[-700:],
                            "signature": str(signature or ""),
                            "source_inventory": list(source_inventory),
                            "resulting_inventory": list(resulting_inventory),
                            "prerequisites": prerequisites,
                            "worker": worker_name,
                            "last_material_generation": int(material_progress_generation),
                            "count": int(prior.get("count") or 0) + 1,
                        })
                        durable[index] = merged
                        replaced = True
                        break
                if not replaced:
                    durable.append({
                        "kind": kind, "room_id": room_id, "action": action,
                        "to_room": to_room,
                        "response": str(response or "")[-700:],
                        "signature": str(signature or ""), "worker": worker_name,
                        "source_inventory": list(source_inventory),
                        "resulting_inventory": list(resulting_inventory),
                        "prerequisites": prerequisites,
                        "first_material_generation": int(material_progress_generation),
                        "last_material_generation": int(material_progress_generation),
                        "count": 1,
                    })
                analysis["specialist_advisory_evidence"] = durable[-256:]
            # Keep the blackboard bounded. Prefer current-material, recent facts.
            if len(specialist_evidence) > 1024:
                ranked = sorted(
                    specialist_evidence.items(),
                    key=lambda kv: (
                        int(kv[1].get("material_generation") or -1) == int(material_progress_generation),
                        float(kv[1].get("last_seen") or 0.0),
                    ),
                    reverse=True,
                )[:768]
                specialist_evidence.clear()
                specialist_evidence.update(ranked)
        # Do not flood the log/worker blackboard with a second or third proof of
        # the exact same edge/action during one material generation. The shared
        # expedition runtime-edge set already makes the first proof available to
        # every specialist.
        if duplicate_current_generation and kind == "runtime_edge":
            return
        specialist_statement, specialist_why, specialist_category = _specialist_learning_text(
            kind, room_id, action, to_room, response
        )
        specialist_learning = learning_store.learn(
            source=worker_name, kind=f"specialist_{kind}", statement=specialist_statement,
            learning_key=f"specialist:{worker_name}:{kind}:{room_id}:{action}:{to_room}",
            context={"room_id": room_id, "action": action, "to_room": to_room,
                     "material_generation": int(material_progress_generation)},
            evidence=str(response or "")[-700:],
        )
        learning_store.revise(
            str(specialist_learning.get("id") or ""), why=specialist_why, category=specialist_category
        )
        print(
            f"[interactive_fiction] specialist evidence published story={graph.get('story_id')} "
            f"name={worker_name} kind={kind!r} room={room_id!r} action={action!r} "
            f"to_room={to_room!r} material_generation={material_progress_generation} canonical_commit=False",
            flush=True,
        )

    # Purpose: Handle current specialist evidence for this operation.
    def _current_specialist_evidence() -> list[dict[str, Any]]:
        """Return bounded live specialist proofs, including prior knowledge generations.

        Specialist evidence is knowledge, not VM state. A later canonical material
        generation must not erase a still-unreproduced proof or one leg of a short
        proven route. Canonical validation/disproof decides whether Agatha trusts it;
        generation tags remain provenance only.
        """
        with specialist_evidence_lock:
            return [dict(row) for row in specialist_evidence.values()]

    # Purpose: Handle specialist advisory actions for this operation.
    def _specialist_advisory_actions(room_id: str) -> list[str]:
        """Handle specialist advisory actions for this stage of the Interactive Fiction pipeline."""
        room_id = str(room_id or "").strip()
        if not room_id:
            return []
        rows = [
            row for row in _current_specialist_evidence()
            if str(row.get("kind") or "") == "service_success"
            and str(row.get("room_id") or "") == room_id
            and str(row.get("action") or "").strip()
        ]
        # Include durable semantic successes from earlier material generations.
        # They remain advisory until Agatha reproduces them herself.
        rows.extend(
            dict(row) for row in (graph.get("analysis", {}).get("specialist_advisory_evidence") or ())
            if str(row.get("kind") or "") == "service_success"
            and str(row.get("room_id") or "") == room_id
            and str(row.get("action") or "").strip()
        )
        # Inventory-only mutations are private-branch bookkeeping, not puzzle
        # solutions.  Replaying TAKE/GET/DROP learned from a specialist can make
        # Agatha discard required capabilities (and previously caused a scout's
        # experimental DROP FOOD to be promoted into the canonical VM).  Routes
        # and genuine semantic service actions remain advisory; inventory state
        # itself is never copied from a specialist branch.
        rows = [
            row for row in rows
            if str(row.get("action") or "").strip().split(" ", 1)[0].casefold()
            not in {"take", "get", "drop", "inventory", "i"}
        ]
        # Inventory-only mutations are private-branch bookkeeping, not puzzle
        # solutions.  Replaying TAKE/GET/DROP learned from a specialist can make
        # Agatha discard required capabilities (and previously caused a scout's
        # experimental DROP FOOD to be promoted into the canonical VM).  Routes
        # and genuine semantic service actions remain advisory; inventory state
        # itself is never copied from a specialist branch.
        rows = [
            row for row in rows
            if str(row.get("action") or "").strip().split(" ", 1)[0].casefold()
            not in {"take", "get", "drop", "inventory", "i"}
        ]
        rows.sort(key=lambda row: (-int(row.get("count") or 0), -float(row.get("last_seen") or 0.0)))
        return list(dict.fromkeys(str(row.get("action") or "").strip() for row in rows if str(row.get("action") or "").strip()))

    def _specialist_team_advisory_actions(room_id: str, worker_name: str) -> list[str]:
        """Return successful local puzzle actions learned by another specialist.

        Specialists share knowledge like a group chat, but never share private VM
        state. If Holmes proves a local manipulation, Perot or Watson facing the
        same room puzzle may replay that command once in their own exact state.
        """
        room_id = str(room_id or "").strip()
        worker_name = str(worker_name or "").strip()
        if not room_id:
            return []
        rows = [
            row for row in _current_specialist_evidence()
            if str(row.get("kind") or "") == "service_success"
            and str(row.get("room_id") or "") == room_id
            and str(row.get("worker") or "") != worker_name
            and str(row.get("action") or "").strip()
        ]
        rows.extend(
            dict(row) for row in (graph.get("analysis", {}).get("specialist_advisory_evidence") or ())
            if str(row.get("kind") or "") == "service_success"
            and str(row.get("room_id") or "") == room_id
            and str(row.get("worker") or "") != worker_name
            and str(row.get("action") or "").strip()
        )
        rows.sort(key=lambda row: (-int(row.get("count") or 0), -float(row.get("last_seen") or 0.0)))
        return list(dict.fromkeys(str(row.get("action") or "").strip() for row in rows))[:8]

    # Purpose: Return private-agent runtime edges matching an Agatha replay.
    def _specialist_action_novelty_key(action: str) -> str:
        """Return a conservative semantic dedupe key for specialist service actions.

        Normalize only parser forms that are very likely to express the same
        experiment. This key is used for both successful-action sharing and
        team-wide negative/in-flight suppression, so it must not collapse verbs
        whose different semantics could matter to the story.
        """
        normalized = re.sub(r"\s+", " ", str(action or "")).strip().casefold()
        if not normalized:
            return ""
        head, _, tail = normalized.partition(" ")
        if head in {"take", "get"}:
            return f"take {tail}".strip()
        activation = re.fullmatch(r"(?:turn|switch) on (.+)", normalized)
        if activation:
            return f"activate {activation.group(1)}"
        if head in {"light", "ignite"} and tail:
            return f"activate {tail}"
        deactivation = re.fullmatch(r"(?:turn|switch) off (.+)", normalized)
        if deactivation:
            return f"deactivate {deactivation.group(1)}"
        return normalized

    def _specialist_team_service_key(room_id: str, semantic_sig: str, action: str) -> tuple[int, str, str, str]:
        """Build the state-local team coordination key for one service experiment."""
        return (
            int(material_progress_generation),
            str(room_id or "").strip(),
            str(semantic_sig or "").strip(),
            _specialist_action_novelty_key(action),
        )

    def _specialist_team_service_is_suppressed(
        worker_name: str, room_id: str, semantic_sig: str, action: str
    ) -> bool:
        """Return whether another specialist already owns/disproved this experiment."""
        key = _specialist_team_service_key(room_id, semantic_sig, action)
        if not all(key[1:]):
            return False
        with specialist_team_service_lock:
            row = dict(specialist_team_service_attempts.get(key) or {})
        if not row:
            return False
        # The worker that owns an in-flight claim is allowed to proceed. A
        # completed negative result suppresses everyone for this exact semantic
        # state until material progress changes.
        return str(row.get("status") or "") == "negative" or str(row.get("worker") or "") != str(worker_name or "")

    def _claim_specialist_team_service_action(
        worker_name: str, room_id: str, semantic_sig: str, action: str
    ) -> bool:
        """Atomically claim one service experiment for a specialist."""
        key = _specialist_team_service_key(room_id, semantic_sig, action)
        if not all(key[1:]):
            return True
        with specialist_team_service_lock:
            existing = specialist_team_service_attempts.get(key)
            if existing:
                if str(existing.get("worker") or "") == str(worker_name or "") and str(existing.get("status") or "") == "inflight":
                    return True
                return False
            specialist_team_service_attempts[key] = {
                "worker": str(worker_name or ""),
                "status": "inflight",
                "action": re.sub(r"\s+", " ", str(action or "")).strip(),
            }
        return True

    def _finish_specialist_team_service_action(
        worker_name: str, room_id: str, semantic_sig: str, action: str, *, keep_negative: bool
    ) -> None:
        """Resolve a team service claim after the private VM returns."""
        key = _specialist_team_service_key(room_id, semantic_sig, action)
        if not all(key[1:]):
            return
        with specialist_team_service_lock:
            existing = specialist_team_service_attempts.get(key)
            if not existing or str(existing.get("worker") or "") != str(worker_name or ""):
                return
            if keep_negative:
                existing = dict(existing)
                existing["status"] = "negative"
                specialist_team_service_attempts[key] = existing
            else:
                specialist_team_service_attempts.pop(key, None)
            # Bound memory defensively. Material-generation scoping makes older
            # rows useless once canonical progress advances.
            if len(specialist_team_service_attempts) > 2048:
                current_generation = int(material_progress_generation)
                stale = [k for k in specialist_team_service_attempts if int(k[0]) != current_generation]
                for stale_key in stale:
                    specialist_team_service_attempts.pop(stale_key, None)
                    if len(specialist_team_service_attempts) <= 1536:
                        break

    def _specialist_service_success_keys(room_id: str) -> set[str]:
        """Return successful specialist service actions already worth handing to Agatha."""
        room_id = str(room_id or "").strip()
        if not room_id:
            return set()
        rows = [
            row for row in _current_specialist_evidence()
            if str(row.get("kind") or "") == "service_success"
            and str(row.get("room_id") or "") == room_id
        ]
        rows.extend(
            dict(row) for row in (graph.get("analysis", {}).get("specialist_advisory_evidence") or ())
            if str(row.get("kind") or "") == "service_success"
            and str(row.get("room_id") or "") == room_id
        )
        return {
            key for key in (_specialist_action_novelty_key(str(row.get("action") or "")) for row in rows)
            if key
        }

    def _specialist_target_novelty_fingerprint(
        target: str, planner_snapshot: dict[str, Any]
    ) -> str:
        """Fingerprint the *reason* a room is useful specialist work.

        Branch-local ``visited_targets`` is intentionally discarded when a scout
        rejoins Agatha.  Without a durable knowledge fingerprint that made every
        re-fork forget what the team had already serviced, so specialists could
        revisit the same room and re-prove the same actions indefinitely.

        The fingerprint deliberately excludes attempt counters, evidence text, and
        material-generation numbers.  Those change frequently without creating a
        new scouting question.  A target becomes novel again only when canonical
        observation/frontier/semantic debt or the actual unresolved puzzle shape
        changes.
        """
        target = str(target or "").strip()
        if not target:
            return ""
        observed = target in set(_observed_static_room_ids(graph))
        target_fields = (
            "geographic_target_rooms", "hydration_character_rooms",
            "hydration_device_rooms", "hydration_object_rooms",
        )
        reasons = {
            field: bool(target in {str(v) for v in planner_snapshot.get(field) or () if str(v)})
            for field in target_fields
        }
        puzzle_shape: list[dict[str, Any]] = []
        for puzzle in graph.get("unsolved_puzzles", []) or []:
            if not isinstance(puzzle, dict) or str(puzzle.get("source_room_id") or "") != target:
                continue
            objectives = []
            for objective in puzzle.get("owed_objectives", []) or []:
                if not isinstance(objective, dict):
                    continue
                objectives.append({
                    "id": str(objective.get("id") or ""),
                    "type": str(objective.get("objective_type") or ""),
                    "action": str(objective.get("action") or ""),
                    "target": str(objective.get("target") or objective.get("object_id") or ""),
                    "status": str(objective.get("status") or ""),
                })
            constraints = []
            for constraint in puzzle.get("constraints", []) or []:
                if not isinstance(constraint, dict):
                    continue
                constraints.append({
                    "id": str(constraint.get("id") or ""),
                    "action": str(constraint.get("action") or ""),
                    "status": str(constraint.get("status") or ""),
                    "blockers": sorted(str(v) for v in constraint.get("blockers") or () if str(v)),
                })
            puzzle_shape.append({
                "id": str(puzzle.get("id") or ""),
                "kind": str(puzzle.get("kind") or ""),
                "status": str(puzzle.get("status") or ""),
                "blockers": sorted(str(v) for v in puzzle.get("blocker_names") or () if str(v)),
                "objectives": sorted(objectives, key=lambda row: (row["id"], row["action"], row["target"])),
                "constraints": sorted(constraints, key=lambda row: (row["id"], row["action"])),
            })
        # Before Agatha has canonically entered a room, the specialist team's
        # only useful question is "has a scout reached it?"  Pathfinder target
        # categories can reshuffle as advisory evidence arrives; including those
        # transient labels would make the same specialist-only room appear novel
        # again after every replan.  Once Agatha observes it, semantic/puzzle debt
        # becomes the reason a specialist may legitimately return.
        payload = {
            "target": target,
            "observed_by_agatha": bool(observed),
            "reasons": reasons if observed else {"specialist_only_territory": True},
            "puzzles": sorted(puzzle_shape, key=lambda row: row["id"]) if observed else [],
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:20]

    def _mark_specialist_target_serviced(
        worker_name: str, target: str, planner_snapshot: dict[str, Any]
    ) -> None:
        """Persist team-wide scout coverage without promoting private VM state."""
        target = str(target or "").strip()
        fingerprint = _specialist_target_novelty_fingerprint(target, planner_snapshot)
        if not target or not fingerprint:
            return
        analysis = graph.setdefault("analysis", {})
        coverage = dict(analysis.get("specialist_target_novelty") or {})
        previous = dict(coverage.get(target) or {})
        coverage[target] = {
            "fingerprint": fingerprint,
            "worker": str(worker_name or ""),
            "service_count": int(previous.get("service_count") or 0) + 1,
            "last_material_generation": int(material_progress_generation),
        }
        # The number of structural rooms is bounded; retain a defensive cap for
        # malformed/custom stories while preferring the most recently serviced.
        if len(coverage) > 1024:
            ranked = sorted(
                coverage.items(),
                key=lambda item: int((item[1] or {}).get("last_material_generation") or -1),
                reverse=True,
            )[:1024]
            coverage = dict(ranked)
        analysis["specialist_target_novelty"] = coverage
        analysis["specialist_unique_targets_serviced"] = len(coverage)

    def _specialist_runtime_edge_matches(room_id: str, action: str, to_room: str = "") -> list[dict[str, Any]]:
        """Return private-agent runtime edges matching an Agatha replay.

        These rows are advisory evidence only.  The caller uses them strictly for
        provenance/logging after Agatha has independently replayed the command.
        """
        room_id = str(room_id or "").strip()
        action = re.sub(r"\s+", " ", str(action or "")).strip()
        to_room = str(to_room or "").strip()
        if not room_id or not action:
            return []
        rows = [
            row for row in _current_specialist_evidence()
            if str(row.get("kind") or "") in {"runtime_edge", "service_success"}
            and str(row.get("room_id") or "") == room_id
            and re.sub(r"\s+", " ", str(row.get("action") or "")).strip() == action
            and (not to_room or str(row.get("to_room") or "") == to_room)
        ]
        rows.sort(key=lambda row: (-int(row.get("count") or 0), -float(row.get("last_seen") or 0.0)))
        return rows

    # Expedition lifetime is keyed to the definitive material restore point,
    # never to the continuously-refreshing advisory/pathfinder generation.
    specialist_expedition_key: tuple[int, str] | None = None
    specialist_expedition_slots: dict[str, dict[str, Any]] = {}
    # Team-chat capability debt: when any specialist proves that an edge is dark,
    # siblings inherit the LIGHT requirement immediately.  This is advisory team
    # memory only; each specialist still satisfies it in its own private VM state.
    specialist_shared_darkness_requirements: dict[tuple[str, str], dict[str, Any]] = {}
    specialist_team_revision = {"darkness": 0}

    # Team-wide negative service memory. Specialists keep private VM state, but
    # they should not independently spend commands disproving the same action in
    # the same visible semantic state. Keys include the material generation and
    # semantic signature so a canonical state change naturally re-opens the
    # question. In-flight claims prevent two workers from launching the same
    # experiment concurrently; only no-change/parser-rejected results remain as
    # negative evidence. Successful actions continue through the existing shared
    # advisory-success path.
    specialist_team_service_lock = threading.Lock()
    specialist_team_service_attempts: dict[tuple[int, str, str, str], dict[str, Any]] = {}

    # The generated viewer is a static artifact, so it cannot signal the crawler
    # by writing a file. Expose one loopback-only control endpoint while traversal
    # is alive. The browser posts PAUSE/RESUME here; no repository/network address
    # is exposed and no control survives the process that owns this exact frontier.
    traversal_pause_requested = threading.Event()
    # Set only by the explicit UI Quit lifecycle action. Unlike SIGINT, Quit is
    # a clean operator-requested termination: the scheduler stops at its next
    # safe boundary, persists ordinary final state, and the process returns 0.
    operator_quit_requested = threading.Event()
    # Runtime lifetime is supervisor-owned. Browser/page lifecycle code receives
    # no shutdown capability; this placeholder exists only for the shared policy
    # call signature and is never exported to presentation JavaScript.
    operator_shutdown_token = ""
    # Explicit operator run-mode state.  Play is deterministic verified replay;
    # Solve is autonomous Agatha + specialists.  Startup is idle and quiescent.
    solve_mode_enabled = threading.Event()
    run_mode_lock = threading.Lock()
    run_mode_state = {"mode": "idle", "paused": True}
    # In IFPlayer ``all`` mode every world process remains initialized and its
    # loopback presentation server stays responsive, but only Cinter's current
    # world is permitted to advance gameplay.  This is deliberately separate
    # from operator Pause: inspecting another agent's SVG never wakes that world.
    world_runtime_active = threading.Event()
    if os.environ.get("CINTERFORGE_IF_WORLD_ACTIVE", "1").strip() != "0":
        world_runtime_active.set()
    # Presentation cadence is independent from interpreter readiness.  all-mode
    # can leave every world runnable while freezing expensive JSON/SVG heartbeat
    # work for worlds the unified UI is not currently viewing.
    presentation_runtime_active = threading.Event()
    presentation_runtime_active.set()

    # Browser presentation is change-driven.  There is no periodic UI heartbeat:
    # interpreter/state publication notifies one long-lived browser wait request,
    # and the browser fetches only the artifact(s) that actually changed.
    live_change_condition = threading.Condition(threading.Lock())
    live_change_revision = {"live": 0, "movement": 0}

    def _mark_live_change(kind: str) -> None:
        key = "movement" if str(kind or "").casefold() == "movement" else "live"
        with live_change_condition:
            live_change_revision[key] = int(live_change_revision.get(key) or 0) + 1
            live_change_condition.notify_all()

    play_pause_requested = threading.Event(); play_pause_requested.set()
    play_stop_requested = threading.Event()
    play_thread = {"thread": None}
    # Play is command-by-command visual playback.  The worker publishes one
    # completed VM turn and waits for the browser to acknowledge that exact
    # sequence before advancing.  Solve never uses this handshake.
    play_ui_condition = threading.Condition(threading.Lock())
    play_ui_state = {"published": 0, "acknowledged": 0}
    traversal_pause_requested.set()
    # Active run time deliberately excludes operator pauses.  Keep the clock in
    # graph analysis so a resumed ifplayer run continues the same elapsed timer
    # instead of resetting to zero.
    run_clock: dict[str, float | None] = {
        "accumulated": float((graph.get("analysis") or {}).get("active_run_seconds") or 0.0),
        "segment_started": None,
        "paused_since": time.monotonic(),
    }

    def _active_run_seconds() -> float:
        accumulated = float(run_clock.get("accumulated") or 0.0)
        segment_started = run_clock.get("segment_started")
        if segment_started is not None and not traversal_pause_requested.is_set():
            accumulated += max(0.0, time.monotonic() - float(segment_started))
        graph.setdefault("analysis", {})["active_run_seconds"] = accumulated
        return accumulated

    # Global Pause is a hard VM-command barrier, not merely an Agatha scheduler
    # flag.  Every background gameplay/specialist/recovery probe enters through
    # this condition before it can touch the interpreter.  The /pause endpoint
    # sets the barrier atomically, then waits for commands that had already
    # started to drain before it reports PAUSED to the browser.
    vm_command_condition = threading.Condition(threading.Lock())
    vm_command_active = {"count": 0}
    specialist_pause_lock = threading.Lock()
    # Solution replay owns the specialists only while Agatha has a concrete
    # runnable Solution route/action. A missing, partial, unresolved, or
    # conditional Solution therefore falls through to the ordinary solver.
    solution_execution_owned = threading.Event()
    paused_specialists: set[str] = set()

    def _run_vm_command_when_unpaused(callable_obj, /, *args: Any, **kwargs: Any):
        """Run one interpreter operation only while global traversal is unpaused."""
        with vm_command_condition:
            while traversal_pause_requested.is_set() and not live_stop.is_set():
                vm_command_condition.wait(timeout=0.10)
            if live_stop.is_set():
                raise RuntimeError("Interactive Fiction traversal stopped while VM command was waiting for Resume")
            vm_command_active["count"] = int(vm_command_active.get("count") or 0) + 1
        try:
            return callable_obj(*args, **kwargs)
        finally:
            with vm_command_condition:
                vm_command_active["count"] = max(0, int(vm_command_active.get("count") or 0) - 1)
                vm_command_condition.notify_all()

    def _wait_for_vm_pause_quiescence() -> None:
        """Wait until every interpreter command that beat Pause to the barrier finishes."""
        with vm_command_condition:
            while int(vm_command_active.get("count") or 0) > 0 and not live_stop.is_set():
                vm_command_condition.wait(timeout=0.05)

    def _specialist_is_paused(name: str) -> bool:
        """Return whether one named private specialist session is paused by the operator."""
        with specialist_pause_lock:
            return str(name or "").title() in paused_specialists

    traversal_control_server = None
    traversal_control_thread: threading.Thread | None = None
    traversal_control_port = 0
    latest_card_payload: dict[str, Any] = {}

    # Human-in-the-Loop is intentionally asynchronous.  Browser input is recorded
    # immediately and consumed by the scheduler on its next ordinary turn; Agatha
    # never blocks waiting for an operator response.
    learning_store = LearningStore(output_dir, story_id=str(graph.get("story_id") or ""))

    # Human-facing learnings must never expose structural IDs such as object:260.
    # Resolve graph identities once through the same dungeon-map names shown in
    # the rest of the UI. Internal IDs remain in learning context for stable
    # machine references, but the statement/why fields are written for people.
    learning_room_names = {
        str(room.get("id") or ""): str(room.get("name") or "").strip()
        for room in ((graph.get("dungeon_map") or {}).get("rooms") or [])
        if str(room.get("id") or "").strip()
    }
    learning_node_names = {
        str(node.get("id") or ""): str(node.get("matched_room_name") or node.get("name") or "").strip().strip("()")
        for node in (graph.get("nodes") or [])
        if str(node.get("id") or "").strip()
    }

    def _learning_place_name(entity_id: str) -> str:
        """Handle learning place name for this stage of the Interactive Fiction pipeline."""
        entity_id = str(entity_id or "").strip()
        return learning_room_names.get(entity_id) or learning_node_names.get(entity_id) or "an unknown location"

    def _specialist_learning_text(kind: str, room_id: str, action: str, to_room: str, response: str) -> tuple[str, str, str]:
        """Handle specialist learning text for this stage of the Interactive Fiction pipeline."""
        source_name = _learning_place_name(room_id)
        target_name = _learning_place_name(to_room) if to_room else ""
        action_text = str(action or "").strip() or "an action"
        if kind == "runtime_edge" and target_name:
            if target_name.casefold() == source_name.casefold():
                target_phrase = f"another {target_name}"
            else:
                target_phrase = target_name
            return (
                f"From {source_name}, {action_text.upper()} leads to {target_phrase}.",
                "This is a route a specialist actually reproduced at runtime, so Agatha can use it when planning navigation.",
                "Verified route",
            )
        response_text = " ".join(str(response or "").split()).strip()
        statement = f"At {source_name}, trying \u201c{action_text}\u201d produced a useful result"
        if response_text:
            statement += f": {response_text[:500]}"
        else:
            statement += "."
        return (statement, "This may be a puzzle action Agatha can reproduce on her authoritative game state.", "Puzzle evidence")

    # Migrate already-persisted v559 structural specialist learnings in place so
    # the current solve immediately becomes readable without discarding history.
    for existing_learning in learning_store.snapshot().get("learnings") or []:
        context = dict(existing_learning.get("context") or {})
        kind_name = str(existing_learning.get("kind") or "")
        if not kind_name.startswith("specialist_"):
            continue
        specialist_kind = kind_name.removeprefix("specialist_")
        statement, why, category = _specialist_learning_text(
            specialist_kind, str(context.get("room_id") or ""), str(context.get("action") or ""),
            str(context.get("to_room") or ""), str(existing_learning.get("evidence") or ""),
        )
        learning_store.revise(str(existing_learning.get("id") or ""), statement=statement, why=why, category=category)

    human_loop = HumanLoopSession(output_dir, story_id=str(graph.get("story_id") or ""), learning_store=learning_store)
    human_preferred_hypothesis_id = ""
    # Semantic-language persistence is owned by staged STORY semantic_language.json loaded
    # at traversal entry.  There is deliberately no second "human vocabulary"
    # sidecar: Human-in-the-Loop edits update the same data file the solver and
    # browser read.
    human_loop.append_event(
        speaker="System", kind="session",
        text=f"{primary_play_agent} Human-in-the-Loop session ready",
        agent=primary_play_agent,
    )

    # Purpose: Start traversal control server.
    def _start_traversal_control_server() -> None:
        """Handle start traversal control server for this stage of the Interactive Fiction pipeline."""
        nonlocal traversal_control_server, traversal_control_thread, traversal_control_port
        if not render_frames or traversal_control_server is not None:
            return
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        def _delete_agatha_game_save(save_id: str) -> None:
            """Delete one non-current runnable Agatha checkpoint from the live frontier."""
            sig = str(save_id or "").strip()
            state = state_by_sig.get(sig)
            if not sig or not isinstance(state, dict):
                raise KeyError(f"Unknown game save: {sig or '<missing>'}")
            protected = {str(canonical_agatha_signature or ""), str(resume_pending_active_sig or "")}
            if sig in protected:
                raise RuntimeError("The current Agatha save cannot be deleted")
            snapshot_name = Path(str(state.get("snapshot") or f"{sig}.sav")).name
            state_by_sig.pop(sig, None)
            while sig in queue:
                queue.remove(sig)
            while sig in fallback_queue:
                fallback_queue.remove(sig)
            fallback_queued.discard(sig)
            # Delete the VM payload only when no surviving state references it.
            # start.sav is a shared bootstrap asset and must never be removed here.
            if snapshot_name and snapshot_name != "start.sav":
                still_used = any(
                    Path(str(row.get("snapshot") or f"{other}.sav")).name == snapshot_name
                    for other, row in state_by_sig.items() if isinstance(row, dict)
                )
                if not still_used:
                    try:
                        (snapshot_dir / snapshot_name).unlink(missing_ok=True)
                    except Exception:
                        pass
            checkpoint("game_save_deleted", quick=True)

        # Authoritative checked-in IFPlayer source root.  Traversal components are
        # assembled and executed inside engine/traversal.py, so __file__ names the
        # assembled traversal module rather than this presentation component.
        # Resolve by the canonical directory name instead of fragile parent-depth
        # arithmetic; this remains correct when the component loader changes depth.
        _runtime_source_file = Path(__file__).resolve()
        ifplayer_source_root = next(
            (ancestor for ancestor in _runtime_source_file.parents if ancestor.name == "ifplayer"),
            None,
        )
        if ifplayer_source_root is None:
            raise RuntimeError(
                f"[ifplayer] cannot resolve canonical IFPlayer source root from {_runtime_source_file}"
            )
        # Babylon itself is now owned by the IFPlayer host as one shared 9.26.1
        # runtime.  OWB must not carry a second local Babylon core.  The local
        # RPG-specific dependencies that remain source-owned are Havok and its
        # WASM payload.
        _repo_root = next((a for a in ifplayer_source_root.parents if (a / "CinterForgeWebApp").is_dir()), None)
        if _repo_root is None:
            raise RuntimeError(f"[ifplayer] cannot resolve repository root from {ifplayer_source_root}")
        _if_libs = _repo_root / "CinterForgeWebApp" / "static" / "Code" / "Libs"
        _required_source_files = (
            _if_libs / "Havok" / "HavokPhysics_umd.js",
            _if_libs / "Havok" / "HavokPhysics.wasm",
            ifplayer_source_root / "Media" / "agents" / "player.png",
        )
        _missing_source_files = [str(path) for path in _required_source_files if not path.is_file()]
        if _missing_source_files:
            raise RuntimeError(
                "[ifplayer] canonical source root is incomplete: "
                + ", ".join(_missing_source_files)
            )
        _legacy_babylon = ifplayer_source_root / "CIF" / "lib"
        if _legacy_babylon.exists():
            raise RuntimeError(
                f"[ifplayer] duplicate OWB library tree must be absent; static/Code/Libs is authoritative: {_legacy_babylon}"
            )
        print(
            f"[ifplayer] source root: {ifplayer_source_root} "
            f"shared_babylon=9.26.1 "
            f"havok_js={_required_source_files[0].is_file()} "
            f"havok_wasm={_required_source_files[1].is_file()} "
            f"ui={_required_source_files[2].is_file()}",
            flush=True,
        )

        class _TraversalControlHandler(BaseHTTPRequestHandler):
            # Purpose: Handle cors for _TraversalControlHandler.
            def _cors(self) -> None:
                """Handle cors for this stage of the Interactive Fiction pipeline."""
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")

            # Purpose: Handle do OPTIONS for _TraversalControlHandler.
            def do_OPTIONS(self) -> None:
                """Handle do OPTIONS for this stage of the Interactive Fiction pipeline."""
                self.send_response(204)
                self._cors()
                self.end_headers()

            # Purpose: Return JSON payloads for the live session console and vocabulary browser.
            def do_GET(self) -> None:
                """Handle do GET for this stage of the Interactive Fiction pipeline."""
                from urllib.parse import parse_qs, urlsplit
                parsed = urlsplit(self.path)
                if parsed.path == "/runtime-identity":
                    payload = {
                        "ok": True,
                        "code_signature": str(os.environ.get("CINTERFORGE_IF_CODE_SIGNATURE") or ""),
                        "pid": os.getpid(),
                    }
                    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(200); self._cors(); self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(body))); self.end_headers()
                    try: self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                if parsed.path == "/changes":
                    query = parse_qs(parsed.query)
                    try:
                        seen_live = int((query.get("live") or ["-1"])[0])
                    except Exception:
                        seen_live = -1
                    try:
                        seen_movement = int((query.get("movement") or ["-1"])[0])
                    except Exception:
                        seen_movement = -1
                    with live_change_condition:
                        # Negative revisions are a subscription prime: report the
                        # current counters without causing any presentation work.
                        if seen_live < 0 or seen_movement < 0:
                            current_live = int(live_change_revision.get("live") or 0)
                            current_movement = int(live_change_revision.get("movement") or 0)
                            live_changed = False
                            movement_changed = False
                        else:
                            deadline = time.monotonic() + 25.0
                            while not live_stop.is_set():
                                current_live = int(live_change_revision.get("live") or 0)
                                current_movement = int(live_change_revision.get("movement") or 0)
                                if current_live != seen_live or current_movement != seen_movement:
                                    break
                                remaining = deadline - time.monotonic()
                                if remaining <= 0:
                                    break
                                live_change_condition.wait(timeout=min(remaining, 1.0))
                            current_live = int(live_change_revision.get("live") or 0)
                            current_movement = int(live_change_revision.get("movement") or 0)
                            live_changed = current_live != seen_live
                            movement_changed = current_movement != seen_movement
                    payload = {
                        "ok": True,
                        "live_revision": current_live,
                        "movement_revision": current_movement,
                        "live_changed": live_changed,
                        "movement_changed": movement_changed,
                    }
                    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(200); self._cors(); self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(body))); self.end_headers()
                    try: self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                if parsed.path == "/rpg" or parsed.path.startswith("/rpg/"):
                    # Serve the CinterForge-owned Open World Builder code directly
                    # from IFPlayer. Managed asset payloads are intentionally not served here; all persistent
                    # asset retrieval resolves directly to the configured Cloudflare store.
                    from urllib.parse import unquote
                    import mimetypes
                    import re
                    rpg_root = ifplayer_source_root / "CIF"
                    rel_text = unquote(parsed.path.removeprefix("/rpg")).replace("\\", "/").lstrip("/") or "index.html"
                    rel = Path(rel_text)
                    if rel.is_absolute() or ".." in rel.parts or not rpg_root.is_dir():
                        print(f"[ifplayer-rpg] 404 path={parsed.path!r} root={str(rpg_root)!r} root_exists={rpg_root.is_dir()}", flush=True)
                        self.send_response(404); self._cors(); self.end_headers(); return
                    asset_path = rpg_root / rel
                    try:
                        asset_path.resolve().relative_to(rpg_root.resolve())
                    except Exception:
                        self.send_response(404); self._cors(); self.end_headers(); return
                    # Vendored Babylon bundles advertise optional source maps that are
                    # not shipped with Open World Builder. Browsers request them only for
                    # debugging; answer quietly instead of generating misleading 404 noise.
                    if rel.suffix.casefold() == ".map" and not asset_path.is_file():
                        self.send_response(204); self._cors(); self.send_header("Cache-Control", "no-store"); self.end_headers(); return
                    if not asset_path.is_file():
                        print(f"[ifplayer-rpg] 404 code={str(asset_path)!r} request={parsed.path!r}", flush=True)
                        self.send_response(404); self._cors(); self.end_headers(); return
                    body = asset_path.read_bytes()
                    rel_posix = rel.as_posix()
                    authored_rpg_roots = {"Asset", "Character", "Combat", "NPC", "Rendering"}
                    is_authored_rpg_module = (
                        asset_path.suffix.casefold() in {".js", ".mjs"}
                        and (rel_posix == "Play/CIFRPGRuntime.js" or rel.parts[0] in authored_rpg_roots)
                    )
                    if is_authored_rpg_module:
                        try:
                            text = body.decode("utf-8")
                            if "window.CINTERFORGE_RPG_BABYLON" not in text:
                                text = "const BABYLON = window.CINTERFORGE_RPG_BABYLON;\n" + text

                            text = text.replace('"renderCanvas"', '"ifplayer-rpg-canvas"').replace("'renderCanvas'", "'ifplayer-rpg-canvas'")
                            if rel_posix == "Character/damagePopup.js":
                                # Health/enemy modules import damagePopup.js by its canonical URL,
                                # while IFPlayer also imports its setSceneManager helper directly.
                                # Seed the module-local manager from the live OWB window manager so
                                # either import path has the same active scene during interaction.
                                manager_marker = "let sceneManager; // This will be initialized with the SceneManager instance"
                                if manager_marker not in text:
                                    raise RuntimeError("[ifplayer-rpg] required damagePopup scene-manager marker missing")
                                text = text.replace(
                                    manager_marker,
                                    "let sceneManager = window.SCENE_MANAGER || null; // CinterForge: use the live IFPlayer-owned OWB manager",
                                    1,
                                )


                            # Several vendored Babylon distributions reference optional
                            # source-map files that are not shipped with OWB. Do not advertise
                            # a map that does not exist; otherwise every RPG startup produces
                            # misleading 404 errors even when the executable library loaded.
                            if rel_posix.endswith((".js", ".mjs")):
                                text = re.sub(r"(?m)^\s*//[#@]\s*sourceMappingURL=[^\r\n]+\s*$", "", text)
                            body = text.encode("utf-8")
                        except UnicodeDecodeError:
                            pass
                    if rel_posix.endswith(".html"):
                        text = body.decode("utf-8")
                        if "<base " not in text.lower():
                            text = text.replace("<head>", '<head>\n<base href="/rpg/">', 1)
                        body = text.encode("utf-8")
                    content_type = mimetypes.guess_type(str(asset_path))[0] or "application/octet-stream"
                    if asset_path.suffix.casefold() in {".js", ".mjs"}: content_type = "text/javascript; charset=utf-8"
                    elif asset_path.suffix.casefold() == ".html": content_type = "text/html; charset=utf-8"
                    elif asset_path.suffix.casefold() == ".json": content_type = "application/json; charset=utf-8"
                    self.send_response(200); self._cors(); self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Type", content_type); self.send_header("Content-Length", str(len(body))); self.end_headers()
                    try: self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                if parsed.path.startswith("/thumbnail/"):
                    # Serve generated/staged card thumbnails from the current story
                    # tree without copying them into Runtime/Frobozz.  The browser selects
                    # the game runtime first, so this naturally reaches into that
                    # game's authoritative Thumbnails directory.
                    from urllib.parse import unquote
                    rel_text = unquote(parsed.path.removeprefix("/thumbnail/")).replace("\\", "/").lstrip("/")
                    rel = Path(rel_text)
                    if not rel_text or rel.is_absolute() or ".." in rel.parts:
                        self.send_response(404); self._cors(); self.end_headers(); return
                    asset_path = output_dir / "Thumbnails" / rel
                    try:
                        asset_path.resolve().relative_to((output_dir / "Thumbnails").resolve())
                    except Exception:
                        self.send_response(404); self._cors(); self.end_headers(); return
                    if not asset_path.is_file() or asset_path.suffix.casefold() != ".png":
                        self.send_response(404); self._cors(); self.end_headers(); return
                    body = asset_path.read_bytes()
                    self.send_response(200); self._cors()
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    try:
                        self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    return
                if parsed.path.startswith("/ui/"):
                    # Serve the staged viewer's dynamic/static runtime assets over
                    # loopback HTTP. The viewer itself is commonly opened from a
                    # file:// URL, where browsers prohibit fetch() of sibling
                    # JSON/SVG/glTF files. Keep a strict filename allow-list so
                    # this control endpoint cannot become a general file server.
                    asset_name = parsed.path.removeprefix("/ui/")
                    allowed_assets = {
                        "settings/ifplayer_settings.json",
                        "ifplayer_runtime.json",
                        "ifplayer_panels.json",
                        "ifplayer_live.json",
                        "current_movement.json",
                        "ifplayer.svg",
                        "world_svg.svg",
                        "world_gltf.gltf",
                        "unified_scene.json",
                        "frobozz_map.glb",
                        "frobozz_map.json",
                        "agent_player.png",
                        "agent_agatha.png",
                        "agent_holmes.png",
                        "agent_perot.png",
                        "agent_watson.png",
                        "data/viewer.json",
                    }
                    if asset_name not in allowed_assets:
                        self.send_response(404); self._cors(); self.end_headers(); return
                    if asset_name.startswith("agent_") and asset_name.endswith(".png"):
                        portrait_name = asset_name.removeprefix("agent_")
                        asset_path = ifplayer_source_root / "Media" / "agents" / portrait_name
                    elif asset_name == "unified_scene.json":
                        spatial = os.environ.get("CINTERFORGE_IF_UNIFIED_SCENE", "").strip()
                        asset_path = Path(spatial).expanduser() if spatial else Path()
                    elif asset_name == "data/viewer.json":
                        asset_path = output_dir / "SVG" / "data" / "viewer.json"
                    elif asset_name == "frobozz_map.glb":
                        merged = os.environ.get("CINTERFORGE_IF_FROBOZZ_MAP_GLTF", "").strip()
                        asset_path = Path(merged).expanduser() if merged else Path()
                    elif asset_name == "frobozz_map.json":
                        overrides = os.environ.get("CINTERFORGE_IF_FROBOZZ_MAP_JSON", "").strip()
                        asset_path = Path(overrides).expanduser() if overrides else Path()
                    elif asset_name == "world_gltf.gltf":
                        frozen_world = os.environ.get("CINTERFORGE_IF_FROZEN_WORLD_GLTF", "").strip()
                        asset_path = Path(frozen_world).expanduser() if frozen_world else Path()
                    elif asset_name == "world_svg.svg":
                        frozen_world = os.environ.get("CINTERFORGE_IF_FROZEN_WORLD_SVG", "").strip()
                        asset_path = Path(frozen_world).expanduser() if frozen_world else Path()
                    else:
                        asset_path = output_dir / "SVG" / asset_name
                    if not asset_path.is_file():
                        print(f"[ifplayer-ui] 404 asset={str(asset_path)!r} request={parsed.path!r} source_root={str(ifplayer_source_root)!r}", flush=True)
                        self.send_response(404); self._cors(); self.end_headers(); return
                    content_types = {
                        ".json": "application/json; charset=utf-8",
                        ".svg": "image/svg+xml; charset=utf-8",
                        ".gltf": "model/gltf+json; charset=utf-8",
                        ".glb": "model/gltf-binary",
                        ".png": "image/png",
                        ".csv": "text/csv; charset=utf-8",
                    }
                    body = asset_path.read_bytes()
                    self.send_response(200)
                    self._cors()
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Type", content_types.get(asset_path.suffix.casefold(), "application/octet-stream"))
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    try:
                        self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    return
                # Browser-native Z-machine runtime. The story bytes and Bocfel/Emglken
                # assets are served from the same IFPlayer origin so Play can execute
                # without a Python command round-trip once the WASM backend is selected.
                if parsed.path == "/player/program":
                    # Lead is browser-owned too.  The server publishes only the verified
                    # deterministic command program; it never executes a Z-machine turn.
                    try:
                        from cinter.ifserver.maintenance.solution_validation import baseline_program_from_verified_replay
                        commands = baseline_program_from_verified_replay(Path(verified_replay_path))
                        body = json.dumps({"ok": True, "commands": commands}, separators=(",", ":")).encode("utf-8")
                    except Exception as exc:
                        body = json.dumps({"ok": False, "error": str(exc)}, separators=(",", ":")).encode("utf-8")
                        self.send_response(500); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
                    self.send_response(200); self._cors(); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(body))); self.end_headers()
                    try: self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                if parsed.path == "/player/story":
                    story_path = Path(runtime).expanduser().resolve()
                    if not story_path.is_file():
                        self.send_response(404); self._cors(); self.end_headers(); return
                    body = story_path.read_bytes()
                    self.send_response(200); self._cors(); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/octet-stream"); self.send_header("X-CinterForge-ZMachine-Version", str(body[0] if body else 0)); self.send_header("Content-Length", str(len(body))); self.end_headers()
                    try: self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                if parsed.path.startswith("/bocfel/"):
                    from urllib.parse import unquote
                    import mimetypes as _mimetypes
                    from cinter.ifserver.maintenance.install.bocfel_wasm_install import bocfel_wasm_web_root
                    web_root = bocfel_wasm_web_root().resolve()
                    rel_text = unquote(parsed.path[len("/bocfel/"):]).replace("\\", "/").lstrip("/")
                    rel = Path(rel_text)
                    if not rel_text or rel.is_absolute() or ".." in rel.parts:
                        self.send_response(404); self._cors(); self.end_headers(); return
                    asset_path = (web_root / rel).resolve()
                    try: asset_path.relative_to(web_root)
                    except Exception:
                        self.send_response(404); self._cors(); self.end_headers(); return
                    if not asset_path.is_file():
                        self.send_response(404); self._cors(); self.end_headers(); return
                    body = asset_path.read_bytes()
                    # Browser source maps are debugger metadata, not runtime assets.
                    # The packaged Z-machine and other vendored modules may retain
                    # sourceMappingURL comments even though their .map files are not
                    # distributed. Strip only that trailing metadata while serving
                    # JavaScript so Safari never issues the predictable map requests.
                    if asset_path.suffix.casefold() in {".js", ".mjs"}:
                        try:
                            text = body.decode("utf-8")
                            text = re.sub(r"(?m)^\s*//[#@]\s*sourceMappingURL=[^\r\n]+\s*$", "", text)
                            body = text.encode("utf-8")
                        except UnicodeDecodeError:
                            pass
                    ctype = _mimetypes.guess_type(asset_path.name)[0] or "application/octet-stream"
                    if asset_path.suffix.casefold() in {".js", ".mjs"}: ctype = "text/javascript; charset=utf-8"
                    elif asset_path.suffix.casefold() == ".wasm": ctype = "application/wasm"
                    self.send_response(200); self._cors(); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body))); self.end_headers()
                    try: self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return

                # Serve the staged Code - OSS workbench from the same IFPlayer origin.
                # Code remains a maintainer-produced/consumer-installed web tool; runtime
                # never builds it here. Same-origin hosting lets the CinterForge extension
                # use /code/command and /player/* directly without a second service.
                if parsed.path == "/codeoss" or parsed.path == "/codeoss/":
                    from urllib.parse import urlencode
                    query = parse_qs(parsed.query)
                    folder = str((query.get("folder") or ["cinterforge:/"])[0] or "cinterforge:/")
                    location = "/codeoss/out/vs/code/browser/workbench/workbench.html?" + urlencode({"folder": folder})
                    self.send_response(302); self._cors(); self.send_header("Location", location); self.send_header("Cache-Control", "no-store"); self.end_headers(); return
                if parsed.path.startswith("/codeoss/"):
                    from urllib.parse import unquote
                    import html as _html
                    import json as _json
                    import mimetypes as _mimetypes
                    from cinter.ifserver.maintenance.install.codeoss_install import codeoss_web_root
                    web_root = codeoss_web_root().resolve()
                    rel_text = unquote(parsed.path[len("/codeoss/"):]).replace("\\", "/").lstrip("/")
                    rel = Path(rel_text)
                    if not rel_text or rel.is_absolute() or ".." in rel.parts:
                        self.send_response(404); self._cors(); self.end_headers(); return

                    # Session staging publishes a bundled extension.js. It MUST
                    # take precedence over the raw source extension: the latter
                    # dynamically evaluates modules and can fail under Code-OSS CSP.
                    session_codeoss_root = (output_dir / "codeoss").resolve()
                    session_asset = (session_codeoss_root / rel).resolve()
                    try:
                        session_asset.relative_to(session_codeoss_root)
                    except ValueError:
                        self.send_response(404); self._cors(); self.end_headers(); return
                    if session_asset.is_file():
                        asset_path = session_asset
                    else:
                        asset_path = (web_root / rel).resolve()
                        try:
                            asset_path.relative_to(web_root)
                        except ValueError:
                            self.send_response(404); self._cors(); self.end_headers(); return
                    if not asset_path.is_file():
                        print(f"[ifplayer code] 404 request={parsed.path!r} staged={str(asset_path)!r}", flush=True)
                        self.send_response(404); self._cors(); self.end_headers(); return

                    # The staged workbench contains the session-specific extension
                    # metadata. Packaged CodeOSS/Web supplies all other resources.
                    # Do not rewrite relative resource paths at request time.
                    if rel_text == "out/vs/code/browser/workbench/workbench.html":
                        body = asset_path.read_bytes()
                        if b"{{WORKBENCH_" in body or b"{{" in body:
                            raise RuntimeError("Code - OSS staged workbench is not a rendered consumer artifact")
                        print("[ifplayer code] serving session-staged Code-OSS workbench", flush=True)
                    else:
                        body = asset_path.read_bytes()
                    ctype = _mimetypes.guess_type(asset_path.name)[0] or "application/octet-stream"
                    if asset_path.suffix.casefold() in {".js", ".mjs"}: ctype = "text/javascript; charset=utf-8"
                    elif asset_path.suffix.casefold() == ".html": ctype = "text/html; charset=utf-8"
                    elif asset_path.suffix.casefold() == ".json": ctype = "application/json; charset=utf-8"
                    self.send_response(200); self._cors(); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body))); self.end_headers()
                    try: self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return

                # Serve the staged IFPlayer presentation from this same control
                # server.  The old standalone viewer server created a second
                # loopback origin, which made plain fetch("/Assets/...") resolve
                # against the wrong process.  One origin now owns presentation,
                # RPG modules, shared Assets, and control APIs.
                if parsed.path == "/" or parsed.path == "/ifplayer.html" or parsed.path.startswith("/SVG/") or parsed.path.startswith("/Thumbnails/") or parsed.path.startswith("/environment_textures/"):
                    from urllib.parse import unquote
                    import mimetypes as _mimetypes
                    configured_viewer_root = str(os.environ.get("CINTERFORGE_IF_VIEWER_ROOT") or "").strip()
                    viewer_root = Path(configured_viewer_root).expanduser().resolve() if configured_viewer_root else output_dir.resolve()
                    rel_text = "ifplayer.html" if parsed.path == "/" else unquote(parsed.path).replace("\\", "/").lstrip("/")
                    rel = Path(rel_text)
                    if not rel_text or rel.is_absolute() or ".." in rel.parts:
                        self.send_response(404); self._cors(); self.end_headers(); return
                    asset_path = (viewer_root / rel).resolve()
                    try:
                        asset_path.relative_to(viewer_root)
                    except Exception:
                        self.send_response(404); self._cors(); self.end_headers(); return
                    if not asset_path.is_file():
                        # Vendored browser modules may retain sourceMappingURL
                        # directives while their optional debugger maps are not part
                        # of the packaged runtime. A missing map is not a missing
                        # executable asset; suppress the browser's false-error 404.
                        if rel.suffix.casefold() == ".map":
                            self.send_response(204); self._cors(); self.send_header("Cache-Control", "no-store"); self.end_headers(); return
                        self.send_response(404); self._cors(); self.end_headers(); return
                    body = asset_path.read_bytes()
                    ctype = _mimetypes.guess_type(asset_path.name)[0] or "application/octet-stream"
                    if asset_path.suffix.casefold() in {".js", ".mjs"}: ctype = "text/javascript; charset=utf-8"
                    elif asset_path.suffix.casefold() == ".html": ctype = "text/html; charset=utf-8"
                    elif asset_path.suffix.casefold() == ".json": ctype = "application/json; charset=utf-8"
                    elif asset_path.suffix.casefold() == ".svg": ctype = "image/svg+xml; charset=utf-8"
                    elif asset_path.suffix.casefold() == ".gltf": ctype = "model/gltf+json; charset=utf-8"
                    elif asset_path.suffix.casefold() == ".glb": ctype = "model/gltf-binary"
                    self.send_response(200); self._cors(); self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body))); self.end_headers()
                    try: self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return

                if parsed.path == "/objaverse/search":
                    from cinter.ifserver.assets.objaverse import search as objaverse_search
                    query = parse_qs(parsed.query)
                    text = str((query.get("q") or [""])[0]).strip()
                    try:
                        limit = int((query.get("limit") or ["120"])[0])
                    except Exception:
                        limit = 120
                    try:
                        payload = objaverse_search(text, limit=limit)
                    except Exception as exc:
                        body = json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False).encode("utf-8")
                        self.send_response(503); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(body); return
                elif parsed.path == "/objaverse/status":
                    from cinter.ifserver.assets.objaverse import status as objaverse_status
                    query = parse_qs(parsed.query)
                    uid = str((query.get("uid") or [""])[0]).strip()
                    if not uid:
                        self.send_response(400); self._cors(); self.end_headers(); return
                    payload = objaverse_status(uid)
                elif parsed.path.startswith("/objaverse/model/"):
                    from urllib.parse import unquote
                    from cinter.ifserver.assets.objaverse import model_path as objaverse_model_path
                    uid = unquote(parsed.path.removeprefix("/objaverse/model/")).strip()
                    if uid.endswith(".glb"):
                        uid = uid[:-4]
                    model = objaverse_model_path(uid)
                    if model is None:
                        self.send_response(404); self._cors(); self.end_headers(); return
                    import shutil as _shutil
                    size = model.stat().st_size
                    self.send_response(200); self._cors(); self.send_header("Cache-Control", "private, max-age=3600")
                    self.send_header("Content-Type", "model/gltf-binary" if model.suffix.casefold() == ".glb" else "application/octet-stream")
                    self.send_header("Content-Length", str(size)); self.end_headers()
                    try:
                        with model.open("rb") as fh:
                            _shutil.copyfileobj(fh, self.wfile, length=1024 * 1024)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    return
                elif parsed.path.startswith("/objaverse/thumb/"):
                    from urllib.parse import unquote
                    from cinter.ifserver.assets.objaverse import thumbnail_path as objaverse_thumbnail_path
                    uid = unquote(parsed.path.removeprefix("/objaverse/thumb/")).strip()
                    try:
                        thumbnail = objaverse_thumbnail_path(uid)
                    except Exception as exc:
                        print(f"[ifplayer assets] objaverse-thumbnail-failed uid={uid!r} error={exc!r}", flush=True)
                        thumbnail = None
                    if thumbnail is None or not thumbnail.is_file():
                        self.send_response(404); self._cors(); self.end_headers(); return
                    import mimetypes as _mimetypes
                    body = thumbnail.read_bytes()
                    ctype = _mimetypes.guess_type(thumbnail.name)[0] or "image/jpeg"
                    self.send_response(200); self._cors(); self.send_header("Cache-Control", "private, max-age=86400"); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body))); self.end_headers()
                    try: self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                elif parsed.path == "/assets/search":
                    from cinter.ifserver.assets.asset_library import search_images, search_animations, search_3d
                    query = parse_qs(parsed.query)
                    kind = str((query.get("kind") or ["image"])[0]).strip().casefold()
                    text = str((query.get("q") or [""])[0]).strip()
                    try:
                        limit = int((query.get("limit") or ["120"])[0])
                    except Exception:
                        limit = 120
                    try:
                        payload = search_images(text, limit=limit) if kind == "image" else search_animations(text, limit=limit) if kind == "animation" else search_3d(text, limit=limit) if kind == "3d" else (_ for _ in ()).throw(ValueError(f"Unsupported asset kind: {kind}"))
                    except Exception as exc:
                        body = json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False).encode("utf-8")
                        self.send_response(503); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(body); return
                elif parsed.path == "/assets/preview/model":
                    from cinter.ifserver.assets.asset_library import preview_asset_path
                    query = parse_qs(parsed.query)
                    kind = str((query.get("kind") or [""])[0]).strip().casefold()
                    asset_id = str((query.get("id") or [""])[0]).strip()
                    if not kind or not asset_id:
                        self.send_response(400); self._cors(); self.end_headers(); return
                    try:
                        model = preview_asset_path(kind, asset_id)
                    except Exception as exc:
                        import sys as _sys
                        import traceback as _traceback
                        print(
                            f"[ifplayer assets] preview failed kind={kind!r} id={asset_id!r}: {exc}",
                            file=_sys.stderr,
                            flush=True,
                        )
                        _traceback.print_exc(file=_sys.stderr)
                        body = json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False).encode("utf-8")
                        self.send_response(503); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
                    import shutil as _shutil
                    size=model.stat().st_size
                    self.send_response(200); self._cors(); self.send_header("Cache-Control", "private, max-age=3600"); self.send_header("Content-Type", "model/gltf-binary"); self.send_header("Content-Length", str(size)); self.end_headers()
                    try:
                        with model.open("rb") as fh: _shutil.copyfileobj(fh,self.wfile,length=1024*1024)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                elif parsed.path.startswith("/assets/image/thumb/"):
                    from urllib.parse import unquote
                    from cinter.ifserver.assets.asset_library import image_thumbnail
                    sample_id = unquote(parsed.path.removeprefix("/assets/image/thumb/")).strip()
                    try:
                        thumbnail = image_thumbnail(sample_id)
                    except Exception:
                        self.send_response(404); self._cors(); self.end_headers(); return
                    body = thumbnail.read_bytes(); self.send_response(200); self._cors(); self.send_header("Cache-Control", "private, max-age=86400"); self.send_header("Content-Type", "image/jpeg"); self.send_header("Content-Length", str(len(body))); self.end_headers()
                    try: self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                elif parsed.path == "/assets/status":
                    from cinter.ifserver.assets.asset_library import download_status
                    query = parse_qs(parsed.query)
                    kind = str((query.get("kind") or [""])[0]).strip().casefold()
                    asset_id = str((query.get("id") or [""])[0]).strip()
                    if not kind or not asset_id:
                        self.send_response(400); self._cors(); self.end_headers(); return
                    payload = download_status(kind, asset_id)
                elif parsed.path == "/assets/saved":
                    from cinter.ifserver.assets.asset_management import list_saved
                    payload = list_saved()
                elif parsed.path == "/assets/assignments":
                    from cinter.ifserver.data.world_data import available_object_datasets
                    payload = {"ok":True,"games":available_object_datasets()}
                elif parsed.path in {"/assets/saved/runtime-animation", "/assets/saved/file"}:
                    from cinter.ifserver.assets.asset_management import request_asset_url
                    query = parse_qs(parsed.query)
                    relative_path = str((query.get("path") or [""])[0]).strip().replace("\\", "/")
                    if parsed.path.endswith("runtime-animation") and relative_path.casefold().endswith(".fbx"):
                        relative_path = relative_path[:-4] + ".preview.glb"
                    try:
                        location = request_asset_url(relative_path)
                    except Exception:
                        self.send_response(404); self._cors(); self.end_headers(); return
                    self.send_response(302); self._cors(); self.send_header("Location", location); self.send_header("Cache-Control", "no-store"); self.end_headers(); return
                elif parsed.path == "/player/saves":
                    payload = {"saves": _player_save_rows_public()}
                elif parsed.path == "/history":
                    query = parse_qs(parsed.query)
                    try:
                        after_id = int((query.get("after") or ["0"])[0])
                    except Exception:
                        after_id = 0
                    try:
                        limit = min(10000, max(1, int((query.get("limit") or ["2000"])[0])))
                    except Exception:
                        limit = 1000
                    payload = human_loop.snapshot(after_id=after_id, limit=limit)
                    # Each all-mode child owns one authoritative primary actor.
                    # Historical traversal events were recorded as Agatha before
                    # per-world primaries existed; remap only the presentation copy
                    # so Zork I/II/III sessions are attributed to Holmes/Perot/Watson.
                    if primary_play_agent != "Agatha":
                        for event in payload.get("events") or []:
                            if str(event.get("agent") or "") == "Agatha":
                                event["agent"] = primary_play_agent
                            if str(event.get("speaker") or "") == "Agatha":
                                event["speaker"] = primary_play_agent
                        for question in payload.get("pending_questions") or []:
                            if str(question.get("agent") or "") == "Agatha":
                                question["agent"] = primary_play_agent
                            if str(question.get("speaker") or "") == "Agatha":
                                question["speaker"] = primary_play_agent
                elif parsed.path == "/learnings":
                    payload = learning_store.snapshot()
                elif parsed.path == "/solutions":
                    with solution_lock:
                        payload = {"solutions": [dict(row) for row in story_solutions], "path": solution_path.name}
                elif parsed.path == "/world-data":
                    from cinter.ifserver.data.world_data import normalize_with_authored
                    payload = {"world_data": normalize_with_authored(graph, write_canonical=False)}
                elif parsed.path == "/vocabulary":
                    # Read the staged STORY data file on browser demand so the
                    # UI, Agatha, and future external editors share one source of
                    # truth.  Reloading also propagates any out-of-process edits
                    # into modules that imported named vocabulary globals.
                    load_vocabulary(vocabulary_path, propagate=True)
                    groups = vocabulary_groups()
                    payload = {
                        "groups": list(groups.values()),
                        "count": len(groups),
                        "path": str(vocabulary_path.name),
                    }
                else:
                    self.send_response(404); self._cors(); self.end_headers(); return
                body = json.dumps({"ok": True, **payload}, ensure_ascii=False).encode("utf-8")
                self.send_response(200); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(body)

            # Purpose: Parse the JSON request body used by Human-in-the-Loop control endpoints.
            def _json_body(self) -> dict[str, Any]:
                """Handle json body for this stage of the Interactive Fiction pipeline."""
                try:
                    length = max(0, int(self.headers.get("Content-Length") or 0))
                    raw = self.rfile.read(length) if length else b"{}"
                    value = json.loads(raw.decode("utf-8", errors="replace"))
                    return dict(value) if isinstance(value, dict) else {}
                except Exception:
                    return {}

            # Purpose: Handle do POST for _TraversalControlHandler.
            def do_POST(self) -> None:
                """Handle do POST for this stage of the Interactive Fiction pipeline."""
                path, _, query = self.path.partition("?")
                if path not in {"/run-mode", "/world-active", "/presentation-active", "/play/ack", "/pause", "/resume", "/generate_cards", "/player/session", "/player/new", "/player/transition-return", "/player/save", "/player/restore", "/player/delete", "/player/copy-agatha-save", "/agatha/save/delete", "/specialist/pause", "/specialist/resume", "/message", "/answer", "/vocabulary/add", "/learnings/retract", "/world/save", "/world/map-shell", "/world/local-camera", "/spatial/save", "/spatial/save-repo", "/assets/command", "/code/command", "/objaverse/start", "/assets/download", "/assets/saved/viewed", "/assets/saved/delete", "/assets/saved/default-animation", "/assets/saved/promote", "/assets/sync", "/assets/assignment", "/client-log", "/quit", "/operator-shutdown"}:
                    self.send_response(404)
                    self._cors()
                    self.end_headers()
                    return
                if path == "/client-log":
                    body = self._json_body()
                    level = str(body.get("level") or "info").strip().casefold()
                    message = str(body.get("message") or "").strip()
                    detail = body.get("detail")
                    if message:
                        suffix = ""
                        if detail not in (None, "", {}, []):
                            try:
                                suffix = " " + json.dumps(detail, ensure_ascii=False, sort_keys=True)
                            except Exception:
                                suffix = " " + repr(detail)
                        print(f"[ifplayer-rpg-client] {level} {message}{suffix}", flush=True)
                    encoded = b'{"ok":true}'
                    self.send_response(200); self._cors(); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers()
                    try: self.wfile.write(encoded)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                if path == "/code/command":
                    from cinter.ifserver.engine.code_bridge import CodeBridge
                    body = self._json_body()
                    configured_root = str(os.environ.get("CINTERFORGE_IF_CODE_ROOT") or "").strip()
                    if configured_root:
                        code_root = Path(configured_root).expanduser().resolve()
                    else:
                        # STORY payloads stage authoritative editable sources at the
                        # payload-level Sources directory, sibling to Stories. Find that
                        # root from the active story output rather than inventing a
                        # per-SVG shadow source tree.
                        code_root = None
                        for ancestor in (output_dir.resolve(), *output_dir.resolve().parents):
                            candidate = ancestor / "Sources"
                            if candidate.is_dir() and (ancestor / "Stories").is_dir():
                                code_root = candidate.resolve()
                                break
                        if code_root is None:
                            code_root = (output_dir / "Sources").resolve()
                    try:
                        def _compile_code_workspace(request: dict[str, Any]) -> dict[str, Any]:
                            import re as _re
                            from cinter.ifserver.maintenance.update_data import compile_inform7
                            requested = str(request.get("path") or "").strip()
                            source_hint = None
                            if requested:
                                candidate = (code_root / requested.replace("\\", "/").lstrip("/")).resolve()
                                if candidate == code_root or code_root in candidate.parents:
                                    source_hint = candidate if candidate.is_file() else None
                            story_key = str(graph.get("story_id") or "story").strip() or "story"
                            compile_dir = (output_dir / "CodeBuild" / story_key).resolve()
                            compile_dir.mkdir(parents=True, exist_ok=True)
                            artifact = compile_dir / f"{story_key}.zblorb"
                            try:
                                compiled = compile_inform7(code_root, source_hint, artifact)
                                return {
                                    "compiled": True,
                                    "artifact": str(compiled),
                                    "diagnostics": [],
                                }
                            except Exception as compile_error:
                                text = str(compile_error)
                                diagnostics = []
                                match = _re.search(r"(?P<path>[^\n:]+\.ni):(?P<line>\d+)(?::(?P<column>\d+))?[: ]+(?P<message>.+)", text)
                                if match:
                                    diag_path = match.group("path")
                                    try:
                                        diag_path = "/" + Path(diag_path).resolve().relative_to(code_root).as_posix()
                                    except Exception:
                                        diag_path = requested or "/Source/story.ni"
                                    diagnostics.append({
                                        "path": diag_path,
                                        "line": int(match.group("line")),
                                        "column": int(match.group("column") or 1),
                                        "message": match.group("message").strip(),
                                    })
                                else:
                                    diagnostics.append({
                                        "path": requested or "/Source/story.ni",
                                        "line": 1,
                                        "column": 1,
                                        "message": text,
                                    })
                                return {"compiled": False, "artifact": "", "diagnostics": diagnostics, "error": text}

                        bridge = CodeBridge(code_root, compile_callback=_compile_code_workspace)
                        payload = bridge.execute(body)
                        status = 200
                    except (FileNotFoundError, NotADirectoryError) as exc:
                        payload = {
                            "ok": False,
                            "error": str(exc),
                            "error_code": "not_found" if isinstance(exc, FileNotFoundError) else "not_directory",
                        }
                        # Missing optional workspace files are normal FileSystemProvider
                        # probes. Keep transport successful and let the provider map the
                        # typed bridge result to vscode.FileSystemError.
                        status = 200
                    except Exception as exc:
                        payload = {"ok": False, "error": str(exc)}
                        status = 400
                    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(status); self._cors(); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers()
                    try: self.wfile.write(encoded)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                if path == "/assets/command":
                    from cinter.ifserver.assets.asset_command import execute_asset_command
                    body = self._json_body()
                    try:
                        configured_asset_root = str(os.environ.get("CINTERFORGE_IF_PRESENTATION_ASSET_ROOT") or "").strip()
                        presentation_asset_root = (
                            Path(configured_asset_root).expanduser().resolve()
                            if configured_asset_root
                            else (output_dir / "SVG").resolve()
                        )
                        payload = execute_asset_command(body, presentation_dir=presentation_asset_root)
                        status = 200
                    except Exception as exc:
                        import traceback as _traceback
                        print(
                            f"[ifplayer assets command] failed operation={str(body.get('operation') or '')!r} error={exc!r}",
                            flush=True,
                        )
                        _traceback.print_exc()
                        payload = {"ok": False, "error": str(exc)}
                        status = 400
                    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(status); self._cors(); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers()
                    try: self.wfile.write(encoded)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                if path == "/objaverse/start":
                    from cinter.ifserver.assets.objaverse import start as objaverse_start
                    body = self._json_body()
                    uid = str(body.get("uid") or "").strip()
                    mode = str(body.get("mode") or "preview").strip().casefold()
                    query_text = str(body.get("q") or "").strip()
                    if not uid:
                        payload = {"ok": False, "error": "uid is required"}; status = 400
                    else:
                        try:
                            payload = {"ok": True, **objaverse_start(uid, query_text, permanent=(mode == "download"))}; status = 200
                        except Exception as exc:
                            payload = {"ok": False, "error": str(exc)}; status = 400
                    self.send_response(status); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return
                if path == "/assets/download":
                    from cinter.ifserver.assets.asset_library import start_download
                    body = self._json_body()
                    kind = str(body.get("kind") or "").strip().casefold()
                    asset_id = str(body.get("id") or "").strip()
                    query_text = str(body.get("q") or "").strip()
                    if not kind or not asset_id:
                        payload = {"ok": False, "error": "kind and id are required"}; status = 400
                    else:
                        try:
                            payload = {"ok": True, **start_download(kind, asset_id, query=query_text)}; status = 200
                        except Exception as exc:
                            payload = {"ok": False, "error": str(exc)}; status = 400
                    self.send_response(status); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return
                if path == "/assets/assignment":
                    body = self._json_body()
                    try:
                        from cinter.ifserver.data.world_data import set_object_asset
                        relative = str(body.get("asset_path") or "").strip().replace("\\","/")
                        if relative.startswith("Builds/InteractiveFiction/Assets/"):
                            relative = relative[len("Builds/InteractiveFiction/Assets/"):]
                        if relative.startswith("<builds>/InteractiveFiction/Assets/"):
                            relative = relative[len("<builds>/InteractiveFiction/Assets/"):]
                        stored = relative.lstrip("/") if relative else ""
                        record = set_object_asset(str(body.get("alias") or ""), str(body.get("object_id") or ""), stored)
                        payload={"ok":True,"record":record}; status=200
                    except Exception as exc:
                        payload={"ok":False,"error":str(exc)}; status=400
                    encoded=json.dumps(payload,ensure_ascii=False).encode("utf-8")
                    self.send_response(status); self._cors(); self.send_header("Cache-Control","no-store"); self.send_header("Content-Type","application/json; charset=utf-8"); self.send_header("Content-Length",str(len(encoded))); self.end_headers(); self.wfile.write(encoded); return
                if path in {"/assets/saved/viewed", "/assets/saved/delete", "/assets/saved/default-animation", "/assets/saved/promote", "/assets/sync"}:
                    payload={"ok":False,"error":"Legacy local Assets mutation/sync is retired; normal assets are Cloudflare-only"}; status=410
                    self.send_response(status); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return
                if path == "/play/ack":
                    body = self._json_body()
                    try:
                        sequence = max(0, int(body.get("sequence") or 0))
                    except Exception:
                        sequence = 0
                    with play_ui_condition:
                        play_ui_state["acknowledged"] = max(int(play_ui_state.get("acknowledged") or 0), sequence)
                        play_ui_condition.notify_all()
                    payload = {"ok": True, "sequence": int(play_ui_state.get("acknowledged") or 0)}
                    self.send_response(200); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return
                if path in {"/player/new", "/player/transition-return", "/player/save", "/player/restore", "/player/delete", "/player/copy-agatha-save"}:
                    body = self._json_body()
                    try:
                        if path in {"/player/new", "/player/transition-return"}:
                            state = _new_player_game() if path == "/player/new" else _restore_player_transition_return()
                            # New/transition restore are world-state publications,
                            # not merely save-slot mutations. Keep the primary
                            # Follow actor on the exact Player checkpoint so Graph
                            # and Map agree immediately in the event-driven UI.
                            with live_state_lock:
                                live_state["current_room"] = str(state.get("current_room") or "")
                                live_state["current_location"] = str(state.get("current_location") or "Game Start")
                                live_state["movement_events"] = []
                                current_node_now = str(live_state.get("current_node") or "")
                                current_room_now = str(live_state.get("current_room") or "")
                                current_location_now = str(live_state.get("current_location") or "Game Start")
                            session["movement_sequence"] = 0
                            session["last_command"] = str(state.get("last_command") or "")
                            session["last_response"] = str(state.get("last_response") or "")
                            _write_current_movement_js(output_dir, [])
                            _write_live_browser_state(
                                current_node_now, current_room_now, current_location_now,
                                _live_status_snapshot(current_location_now),
                            )
                            payload = {"ok": True, "player_session": state, "saves": _player_save_rows_public()}
                        elif path == "/player/save":
                            row = _create_player_manual_save(); payload = {"ok": True, "save": row, "saves": _player_save_rows_public()}
                        elif path == "/player/restore":
                            state = _restore_player_manual_save(str(body.get("id") or "")); payload = {"ok": True, "player_session": state, "saves": _player_save_rows_public()}
                        elif path == "/player/copy-agatha-save":
                            row = _copy_agatha_save_to_player(str(body.get("id") or "")); payload = {"ok": True, "save": row, "saves": _player_save_rows_public()}
                        else:
                            _delete_player_manual_save(str(body.get("id") or "")); payload = {"ok": True, "saves": _player_save_rows_public()}
                        status = 200
                    except Exception as exc:
                        payload = {"ok": False, "error": str(exc)}; status = 400
                    self.send_response(status); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return
                if path == "/agatha/save/delete":
                    body = self._json_body()
                    try:
                        _delete_agatha_game_save(str(body.get("id") or ""))
                        payload = {"ok": True, "deleted": str(body.get("id") or "")}
                        status = 200
                    except Exception as exc:
                        payload = {"ok": False, "error": str(exc)}
                        status = 400
                    self.send_response(status); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return
                if path == "/world/local-camera":
                    # Machine-local Build camera state. Keep this outside the Starter
                    # Pack so collaboration/publish never sees or transfers it.
                    try:
                        from cinter.ifserver.data.world_data import editable_dir, story_alias
                        alias = story_alias(str(graph.get("story_id") or ""), str(graph.get("title") or graph.get("story_title") or ""))
                        world_root = editable_dir(alias)
                        if world_root is None:
                            raise RuntimeError("editable world-data root is not configured")
                        # .../Builds/InteractiveFiction/<Pack>/Runtime/<Story>/WorldData
                        # -> .../Builds/InteractiveFiction/.local/ifplayer/build_camera
                        local_root = world_root.parents[3] / ".local" / "ifplayer" / "build_camera"
                        local_root.mkdir(parents=True, exist_ok=True)
                        safe_alias = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in alias) or "default"
                        camera_path = local_root / f"{safe_alias}.json"
                        body = self._json_body()
                        if body.get("load") is True:
                            view = None
                            if camera_path.is_file():
                                loaded = json.loads(camera_path.read_text(encoding="utf-8"))
                                if isinstance(loaded, dict):
                                    # Backward compatibility: the original endpoint persisted
                                    # the camera dictionary directly. New files persist the full
                                    # personal Build view (camera + cross-section).
                                    view = loaded if isinstance(loaded.get("camera"), dict) else {"camera": loaded}
                            payload = {"ok": True, "story_alias": alias, "view": view, "camera": (view or {}).get("camera")}
                        else:
                            view = body.get("view")
                            if not isinstance(view, dict):
                                camera = body.get("camera")
                                if isinstance(camera, dict): view = {"camera": camera}
                            if not isinstance(view, dict) or not isinstance(view.get("camera"), dict):
                                raise RuntimeError("local-camera save requires a Build view with camera dictionary")
                            tmp = camera_path.with_name(camera_path.name + ".tmp")
                            tmp.write_text(json.dumps(view, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                            tmp.replace(camera_path)
                            payload = {"ok": True, "story_alias": alias}
                        status = 200
                    except Exception as exc:
                        payload = {"ok": False, "error": str(exc)}; status = 500
                    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(status); self._cors(); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers()
                    try: self.wfile.write(encoded)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                if path == "/world/map-shell":
                    # Story-owned presentation state (currently Dracula castle alignment/section).
                    # This deliberately lives beside Rooms/Objects in the story's own
                    # Authoring/WorldData/<story> directory and never under a shared Frobozz runtime,
                    # which is the combined Frobozz world Kevin is editing.
                    try:
                        from cinter.ifserver.data.world_data import editable_dir, story_alias
                        alias = story_alias(str(graph.get("story_id") or ""), str(graph.get("title") or graph.get("story_title") or ""))
                        root = editable_dir(alias)
                        if root is None:
                            raise RuntimeError("editable world-data root is not configured")
                        root.mkdir(parents=True, exist_ok=True)
                        shell_path = root / "map_shell.json"
                        body = self._json_body()
                        if body.get("load") is True:
                            shell = None
                            if shell_path.is_file():
                                loaded = json.loads(shell_path.read_text(encoding="utf-8"))
                                if isinstance(loaded, dict): shell = loaded
                            print(f"[interactive_fiction] MAP SHELL LOADED alias={alias} path={shell_path} saved={shell is not None} state={shell!r}", flush=True)
                            payload = {"ok": True, "story_alias": alias, "path": str(shell_path), "map_shell": shell}
                        else:
                            shell = body.get("map_shell")
                            if not isinstance(shell, dict):
                                raise RuntimeError("map-shell save requires a map_shell dictionary")
                            tmp = shell_path.with_name(shell_path.name + ".tmp")
                            tmp.write_text(json.dumps(shell, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                            tmp.replace(shell_path)
                            print(f"[interactive_fiction] MAP SHELL SAVED alias={alias} path={shell_path} state={shell!r}", flush=True)
                            payload = {"ok": True, "story_alias": alias, "saved": str(shell_path), "map_shell": shell}
                        status = 200
                    except Exception as exc:
                        import traceback as _traceback
                        print(f"[interactive_fiction] MAP SHELL persistence failed error={exc!r}", flush=True); _traceback.print_exc()
                        payload = {"ok": False, "error": str(exc)}; status = 500
                    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(status); self._cors(); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers()
                    try: self.wfile.write(encoded)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                if path == "/world/save":
                    body = self._json_body()
                    world_data = body.get("world_data")
                    if not isinstance(world_data, dict):
                        payload = {"ok": False, "error": "world save requires a world_data dictionary"}
                        self.send_response(400); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return
                    try:
                        from cinter.ifserver.data.world_data import save_editable, story_alias
                        alias = story_alias(str(graph.get("story_id") or ""), str(graph.get("title") or graph.get("story_title") or ""))
                        written = save_editable(alias, world_data)
                        payload = {"ok": True, "story_alias": alias, "written": written}
                        status = 200
                        print(
                            f"[interactive_fiction] world data saved alias={alias} files={len(written)}",
                            flush=True,
                        )
                    except Exception as exc:
                        import traceback as _traceback
                        print(f"[interactive_fiction] world data save failed error={exc!r}", flush=True)
                        _traceback.print_exc()
                        payload = {"ok": False, "error": str(exc)}
                        status = 500
                    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(status); self._cors(); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers()
                    try: self.wfile.write(encoded)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                if path == "/presentation-active":
                    body = self._json_body()
                    active = bool(body.get("active"))
                    if active:
                        # Activation is a control-plane handshake.  Do not hold the
                        # HTTP request open while regenerating presentation files:
                        # on a slower machine that work can exceed the supervisor's
                        # request timeout and abort all-mode startup even though the
                        # child runtime is healthy.  The already-published startup
                        # state is sufficient for the unified viewer; subsequent
                        # interpreter changes publish presentation updates normally.
                        presentation_runtime_active.set()
                    else:
                        presentation_runtime_active.clear()
                    payload = {"ok": True, "presentation_active": presentation_runtime_active.is_set()}
                    self.send_response(200); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return
                if path == "/world-active":
                    body = self._json_body()
                    active = bool(body.get("active"))
                    # This is a supervisor control-plane handshake and therefore
                    # must never wait on gameplay locks or VM quiescence.  A slow
                    # worker can legitimately own run_mode_lock while startup is
                    # selecting the visible world; blocking here aborts all-mode
                    # startup even though the child is already healthy.
                    mode_now = str(run_mode_state.get("mode") or "idle")
                    operator_paused = bool(run_mode_state.get("paused", True))
                    if active:
                        world_runtime_active.set()
                        if not operator_paused:
                            if mode_now == "solve":
                                with vm_command_condition:
                                    traversal_pause_requested.clear()
                                    vm_command_condition.notify_all()
                            elif mode_now == "play":
                                play_pause_requested.clear()
                    else:
                        world_runtime_active.clear()
                        play_pause_requested.set()
                        with vm_command_condition:
                            traversal_pause_requested.set()
                            vm_command_condition.notify_all()
                        # Quiescence completes asynchronously. Do not hold the HTTP
                        # response open waiting for the gameplay thread to settle.
                    payload = {
                        "ok": True,
                        "world_active": world_runtime_active.is_set(),
                        "mode": mode_now,
                        "paused": operator_paused,
                    }
                    # /world-active is a control-plane handshake. Do not block
                    # the HTTP response on live-browser regeneration/status work:
                    # slower machines can otherwise time out here even though the
                    # child VM and control server are healthy. The normal heartbeat
                    # publishes the changed world ownership immediately afterward.
                    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(200); self._cors(); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers()
                    try: self.wfile.write(encoded)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                if path in {"/specialist/pause", "/specialist/resume"}:
                    body = self._json_body()
                    # Session specialist controls are persistent operator controls,
                    # not Solve-only controls. Allow them to set the specialist
                    # pause ledger in Player/idle presentation too; the next Solve
                    # run consumes the same authoritative paused_specialists set.
                    agent = str(body.get("agent") or "").strip().title()
                    if agent not in {"Perot", "Holmes", "Watson"}:
                        payload = {"ok": False, "error": "unknown specialist"}; status = 400
                    else:
                        with specialist_pause_lock:
                            if path == "/specialist/pause":
                                paused_specialists.add(agent)
                            else:
                                paused_specialists.discard(agent)
                            paused = sorted(paused_specialists)
                        with specialist_live_lock:
                            row = specialist_live.get(agent)
                            if row is not None:
                                row["status"] = "paused" if agent in paused else str(row.get("status") or "waiting")
                        payload = {"ok": True, "agent": agent, "paused_specialists": paused}; status = 200
                    self.send_response(status); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return
                if path == "/player/session":
                    payload = {"ok": True, "player_session": {
                        "last_command": str(session.get("last_command") or ""),
                        "last_response": str(session.get("last_response") or ""),
                        "current_room": str(live_state.get("current_room") or ""),
                        "current_location": str(live_state.get("current_location") or ""),
                    }}
                    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(200); self._cors(); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers()
                    try: self.wfile.write(encoded)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return

                if path == "/player/command":
                    body = self._json_body()
                    try:
                        result = _execute_player_command(str(body.get("command") or ""), transition_boundary=bool(body.get("transition_boundary")))
                        # Follow is Player-authoritative. Mirror the completed Player
                        # turn into the primary actor's live state immediately; this
                        # is game-state presentation, not a second parser execution,
                        # so one human command still consumes exactly one VM turn.
                        with live_state_lock:
                            mirror_node = str(live_state.get("current_node") or "")
                            previous_room = str(live_state.get("current_room") or "")
                            mirror_room = str(result.get("current_room") or previous_room)
                            mirror_location = str(result.get("current_location") or live_state.get("current_location") or "Unknown")
                            live_state["current_room"] = mirror_room
                            live_state["current_location"] = mirror_location
                            if mirror_room and previous_room and mirror_room != previous_room:
                                movement_sequence = int(session.get("movement_sequence") or 0) + 1
                                session["movement_sequence"] = movement_sequence
                                events = list(live_state.get("movement_events") or [])
                                events.append({
                                    "sequence": movement_sequence,
                                    "from_room": previous_room,
                                    "to_room": mirror_room,
                                    "command": str(result.get("last_command") or body.get("command") or ""),
                                    "kind": "direction" if _canonical_direction_from_action(str(result.get("last_command") or body.get("command") or "")) else "action",
                                    "updated_at": datetime.now(timezone.utc).isoformat(),
                                })
                                live_state["movement_events"] = events[-32:]
                        session["last_command"] = str(result.get("last_command") or "")
                        session["last_response"] = str(result.get("last_response") or "")
                        mirror_status = _live_status_snapshot(mirror_location)
                        _write_live_browser_state(mirror_node, mirror_room, mirror_location, mirror_status)
                        payload = {"ok": True, "player_session": result}; status = 200
                    except Exception as exc:
                        import traceback
                        print(
                            f"[interactive_fiction] Player command failed story={graph.get('story_id')} "
                            f"command={str(body.get('command') or '')!r} error={exc!r}",
                            flush=True,
                        )
                        traceback.print_exc()
                        payload = {"ok": False, "error": str(exc)}; status = 400
                    self.send_response(status); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return

                if path == "/message":
                    body = self._json_body()
                    target_agent = str(body.get("agent") or "Agatha").strip().title()
                    if target_agent not in {"Agatha", "Perot", "Holmes", "Watson"}:
                        target_agent = "Agatha"
                    text = " ".join(str(body.get("text") or "").split()).strip()
                    if not text:
                        self.send_response(400); self._cors(); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(json.dumps({"ok": False, "error": "message is empty"}).encode("utf-8")); return
                    # Console vocabulary command: /vocab add GROUP phrase
                    match = re.match(r"^/?vocab(?:ulary)?\s+add\s+([A-Za-z0-9_]+)\s+(.+)$", text, flags=re.I)
                    if match:
                        try:
                            result = add_vocabulary_term(match.group(1), match.group(2))
                            human_loop.append_event(speaker=target_agent, kind="vocabulary", text=f"Vocabulary {result['group']}: {result['term']}", agent=target_agent, result=result)
                            payload = {"ok": True, "kind": "vocabulary", "result": result}
                        except Exception as exc:
                            payload = {"ok": False, "error": str(exc)}
                    else:
                        pending = human_loop.snapshot(limit=1).get("pending_questions") or []
                        answer_key = text.casefold()
                        pending_agent = str((pending[0] if pending else {}).get("agent") or (pending[0] if pending else {}).get("speaker") or "Agatha")
                        if len(pending) == 1 and pending_agent == target_agent and answer_key in {str(row.get("key") or "").casefold() for row in (pending[0].get("choices") or [])}:
                            try:
                                answer_row = human_loop.answer_question(str(pending[0].get("question_id") or ""), answer_key)
                                payload = {"ok": True, "kind": "answer", "result": answer_row}
                            except Exception as exc:
                                payload = {"ok": False, "error": str(exc)}
                        else:
                            row = human_loop.submit_guidance(text, agent=target_agent)
                            payload = {"ok": True, "kind": "guidance", "result": row}
                    status = 200 if payload.get("ok") else 400
                    self.send_response(status); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return
                if path == "/answer":
                    body = self._json_body()
                    try:
                        row = human_loop.answer_question(str(body.get("question_id") or ""), str(body.get("answer") or ""))
                        payload = {"ok": True, "result": row}; status = 200
                    except Exception as exc:
                        payload = {"ok": False, "error": str(exc)}; status = 400
                    self.send_response(status); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return
                if path == "/learnings/retract":
                    body = self._json_body()
                    try:
                        result = learning_store.retract(str(body.get("learning_id") or ""), source="Human")
                        human_loop.append_event(speaker="Human", kind="learning", text=f"Retracted learning: {result.get('statement') or ''}", result=result)
                        payload = {"ok": True, "result": result}; status = 200
                    except Exception as exc:
                        payload = {"ok": False, "error": str(exc)}; status = 400
                    self.send_response(status); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return
                if path == "/vocabulary/add":
                    body = self._json_body()
                    try:
                        result = add_vocabulary_term(str(body.get("group") or ""), str(body.get("term") or ""))
                        human_loop.append_event(speaker="Human", kind="vocabulary", text=f"Add {result['term']} to {result['group']}", result=result)
                        payload = {"ok": True, "result": result}; status = 200
                    except Exception as exc:
                        payload = {"ok": False, "error": str(exc)}; status = 400
                    self.send_response(status); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return
                if path == "/spatial/save-repo":
                    body = self._json_body()
                    requested_shell = body.get("map_shell_transform")
                    print(f"[interactive_fiction] SAVE WORLD repo request received shell={requested_shell!r}", flush=True)
                    editable_text = str(os.environ.get("CINTERFORGE_IF_FROBOZZ_MAP_JSON") or "").strip()
                    repo_text = str(os.environ.get("CINTERFORGE_IF_FROBOZZ_MAP_REPO_JSON") or "").strip()
                    if not editable_text or not repo_text:
                        raise RuntimeError("Frobozz canonical WorldData map is not configured")
                    editable_path = Path(editable_text).expanduser().resolve()
                    repo_path = Path(repo_text).expanduser().resolve()
                    print(
                        f"[interactive_fiction] SAVE WORLD configured runtime_env={editable_text or '<missing>'} "
                        f"repo_env={repo_text or '<missing>'}",
                        flush=True,
                    )
                    print(
                        f"[interactive_fiction] SAVE WORLD copy source={editable_path} repo={repo_path}",
                        flush=True,
                    )
                    try:
                        import shutil
                        if not editable_path.is_file():
                            raise RuntimeError(f"Runtime spatial map does not exist: {editable_path}")
                        # Save World carries the live castle state in the SAME request
                        # that commits the canonical Frobozz WorldData map.  This removes the old
                        # autosave/repo-copy race entirely: the promoted file cannot
                        # be one transform behind the UI.
                        if requested_shell is not None:
                            if not isinstance(requested_shell, dict):
                                raise RuntimeError("map_shell_transform must be an object or null")
                            runtime_document = json.loads(editable_path.read_text(encoding="utf-8"))
                            runtime_document["map_shell_transform"] = requested_shell
                            runtime_tmp = editable_path.with_name(editable_path.name + ".tmp")
                            runtime_tmp.write_text(json.dumps(runtime_document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                            runtime_tmp.replace(editable_path)
                            print(f"[interactive_fiction] SAVE WORLD shell committed source={editable_path} shell={requested_shell!r}", flush=True)
                        if repo_path.name != "map.json":
                            raise RuntimeError(f"Repository spatial destination must be map.json: {repo_path}")
                        repo_path.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(editable_path, repo_path)
                        payload = {
                            "ok": True,
                            "repo_saved": str(repo_path),
                            "runtime_source": str(editable_path),
                        }
                        status = 200
                        print(
                            f"[interactive_fiction] SAVE WORLD repo map saved source={editable_path} repo={repo_path}",
                            flush=True,
                        )
                    except Exception as exc:
                        import traceback as _traceback
                        print(f"[interactive_fiction] SAVE WORLD repo map save failed source={editable_path} repo={repo_path} error={exc!r}", flush=True)
                        _traceback.print_exc()
                        payload = {"ok": False, "error": str(exc), "repo": str(repo_path), "source": str(editable_path)}
                        status = 500
                    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(status); self._cors(); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers()
                    try: self.wfile.write(encoded)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return
                if path == "/spatial/save":
                    body = self._json_body()
                    rooms = body.get("rooms")
                    groups = body.get("groups")
                    map_shell_transform = body.get("map_shell_transform")
                    promote_repo = body.get("promote_repo") is True
                    if not isinstance(rooms, dict) or not isinstance(groups, dict):
                        payload = {"ok": False, "error": "spatial save requires rooms and groups dictionaries"}
                        self.send_response(400); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return

                    editable_text = str(os.environ.get("CINTERFORGE_IF_FROBOZZ_MAP_JSON") or "").strip()
                    if not editable_text:
                        payload = {"ok": False, "error": "CINTERFORGE_IF_FROBOZZ_MAP_JSON is not configured"}
                        self.send_response(409); self._cors(); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8")); return

                    editable_path = Path(editable_text).expanduser().resolve()

                    def _spatial_saved_document(path_obj: Path) -> dict[str, Any]:
                        if not path_obj.is_file():
                            raise RuntimeError(f"Spatial map does not exist: {path_obj}")
                        document = json.loads(path_obj.read_text(encoding="utf-8"))
                        current_rooms = document.get("rooms")
                        if not isinstance(current_rooms, dict):
                            raise RuntimeError(f"Spatial map rooms are invalid: {path_obj}")
                        if set(current_rooms) != set(rooms):
                            missing = sorted(set(current_rooms) - set(rooms))[:10]
                            extra = sorted(set(rooms) - set(current_rooms))[:10]
                            raise RuntimeError(
                                f"Spatial save room identity mismatch for {path_obj}: missing={missing} extra={extra}"
                            )
                        # Rooms/groups are editor-owned presentation state.  Keep the
                        # destination document's connector/topology records intact.
                        document["rooms"] = rooms
                        document["groups"] = groups
                        # Map reference-shell alignment is editor-owned presentation
                        # state just like rooms/groups. Preserve it in the canonical Frobozz WorldData map
                        # so Save World promotes the exact authored castle alignment.
                        if map_shell_transform is None:
                            document.pop("map_shell_transform", None)
                        elif isinstance(map_shell_transform, dict):
                            document["map_shell_transform"] = map_shell_transform
                        else:
                            raise RuntimeError("map_shell_transform must be an object or null")
                        return document

                    def _atomic_write_json(path_obj: Path, document: dict[str, Any]) -> None:
                        tmp = path_obj.with_name(path_obj.name + ".tmp")
                        tmp.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                        tmp.replace(path_obj)

                    try:
                        editable_document = _spatial_saved_document(editable_path)
                        _atomic_write_json(editable_path, editable_document)
                        repo_saved = None
                        if promote_repo:
                            repo_text = str(os.environ.get("CINTERFORGE_IF_FROBOZZ_MAP_REPO_JSON") or "").strip()
                            if not repo_text:
                                raise RuntimeError("Frobozz canonical WorldData map is not configured")
                            repo_path = Path(repo_text).expanduser().resolve()
                            repo_document = _spatial_saved_document(repo_path)
                            _atomic_write_json(repo_path, repo_document)
                            repo_saved = str(repo_path)
                            print(
                                f"[interactive_fiction] SAVE WORLD ATOMIC COMMIT canonical={repo_path} "
                                f"shell={map_shell_transform!r}", flush=True,
                            )
                        payload = {
                            "ok": True,
                            "saved": str(editable_path),
                            "repo_saved": repo_saved,
                            "map_shell_transform": editable_document.get("map_shell_transform"),
                            "room_count": len(rooms),
                            "group_count": len(groups),
                        }
                        status = 200
                        print(
                            f"[interactive_fiction] spatial map saved rooms={len(rooms)} groups={len(groups)} "
                            f"editable={editable_path} promote_repo={promote_repo} shell={map_shell_transform!r}",
                            flush=True,
                        )
                    except Exception as exc:
                        import traceback as _traceback
                        print(f"[interactive_fiction] spatial map save failed error={exc!r}", flush=True)
                        _traceback.print_exc()
                        payload = {"ok": False, "error": str(exc)}
                        status = 500
                    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(status); self._cors(); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers()
                    try: self.wfile.write(encoded)
                    except (BrokenPipeError, ConnectionResetError): pass
                    return

                if path == "/generate_cards":
                    if not traversal_pause_requested.is_set():
                        self.send_response(409)
                        self._cors()
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(json.dumps({"ok": False, "error": "pause traversal before generating cards"}).encode("utf-8"))
                        return
                    dark = any(part.casefold() in {"theme=dark", "dark=1", "dark=true"} for part in query.split("&"))
                    try:
                        result = _generate_if_export_bundle(
                            output_dir, graph, dict(latest_card_payload), dark=dark
                        )
                    except Exception as exc:
                        self.send_response(500)
                        self._cors()
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(json.dumps({"ok": False, "error": str(exc)}).encode("utf-8"))
                        print(f"[interactive_fiction] card generation failed story={graph.get('story_id')} error={exc}", flush=True)
                        return
                    self.send_response(200)
                    self._cors()
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"ok": True, **result}).encode("utf-8"))
                    print(
                        f"[interactive_fiction] IF export generated from UI story={graph.get('story_id')} "
                        f"counts={result.get('counts')} root={result.get('root')}",
                        flush=True,
                    )
                    return
                if path in {"/run-mode", "/pause", "/resume"}:
                    body = self._json_body() if path == "/run-mode" else {}
                    if path == "/pause":
                        body = {"mode": str(run_mode_state.get("mode") or "solve"), "action": "pause"}
                    elif path == "/resume":
                        body = {"mode": "solve", "action": "start"}
                    try:
                        payload = _set_run_mode(str(body.get("mode") or ""), str(body.get("action") or "start"))
                    except Exception as exc:
                        self.send_response(409); self._cors(); self.send_header("Content-Type", "application/json"); self.end_headers()
                        self.wfile.write(json.dumps({"ok": False, "error": str(exc)}).encode("utf-8")); return
                    action = str(payload.get("state") or "")
                    self.send_response(200)
                    self._cors()
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"ok": True, "status": action, **(payload if isinstance(payload, dict) else {})}).encode("utf-8"))
                    print(
                        f"[interactive_fiction] traversal {action} from UI story={graph.get('story_id')}",
                        flush=True,
                    )
                    return

                self.send_response(500)
                self._cors()
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"ok": False, "error": f"Unhandled POST route: {path}"}).encode("utf-8"))
                print(f"[interactive_fiction] unhandled POST route path={path}", flush=True)

            # Purpose: Handle log message for _TraversalControlHandler.
            def log_message(self, fmt: str, *args: Any) -> None:
                """Handle log message for this stage of the Interactive Fiction pipeline."""
                return

        class _TraversalControlServer(ThreadingHTTPServer):
            # Asset commands share this control plane with /changes, bootstrap
            # state, and gameplay controls.  The stdlib backlog of 5 can refuse
            # short connection bursts before handler threads even get a chance
            # to respond.  A larger backlog keeps asset activity from starving
            # the live IFPlayer command/polling channel.
            request_queue_size = 128
            daemon_threads = True

        traversal_control_server = _TraversalControlServer(("127.0.0.1", 0), _TraversalControlHandler)
        _host, port = traversal_control_server.server_address[:2]
        traversal_control_port = int(port)
        # A file:// viewer may load sibling JavaScript even though browsers block
        # fetch() of sibling JSON/SVG/glTF. Publish only the ephemeral loopback
        # port; no absolute filesystem path or machine-specific story root crosses
        # the presentation boundary. CIFUIState.js constructs the loopback origin and
        # keeps every asset reference relative to the /ui/ namespace.
        # RPG/editor content assets are served directly from shared Builds/InteractiveFiction/Assets;
        # no private regression asset copies are staged beside the viewer.

        bootstrap_path = output_dir / "SVG" / "ifplayer_bootstrap.js"
        bootstrap_tmp = bootstrap_path.with_suffix(".js.tmp")
        from cinter.ifserver.data.world_data import story_alias as _presentation_story_alias
        _presentation_alias = _presentation_story_alias(
            str(graph.get("story_id") or ""),
            str(graph.get("title") or graph.get("story_title") or ""),
        )
        bootstrap_tmp.write_text(
            "window.CINTERFORGE_IF_MODE = 'single';\n"
            "window.CINTERFORGE_IF_CONTROL_PORTS = null;\n"
            "window.CINTERFORGE_IF_ACTIVE_GAME = " + json.dumps(_presentation_alias) + ";\n"
            "window.CINTERFORGE_IF_CINTER_GAME = " + json.dumps(_presentation_alias) + ";\n"
            "window.CINTERFORGE_IF_STORIES = " + json.dumps({_presentation_alias: {"title": str(graph.get("title") or graph.get("story_title") or _presentation_alias)}}) + ";\n"
            "window.CINTERFORGE_IF_PRIMARY_AGENTS = " + json.dumps({_presentation_alias: str(os.environ.get("CINTERFORGE_IF_PRIMARY_AGENT", "Agatha") or "Agatha")}) + ";\n"
            "window.CINTERFORGE_IF_CONTROL_PORT = " + json.dumps(traversal_control_port) + ";\n"
            "window.CINTERFORGE_IF_ASSETS_PUBLIC_BASE_URL = " + json.dumps(__import__("cinter.ifserver.assets.asset_management",fromlist=["public_asset_base_url"]).public_asset_base_url()) + ";\n",
            encoding="utf-8",
        )
        bootstrap_tmp.replace(bootstrap_path)
        traversal_control_thread = threading.Thread(
            target=traversal_control_server.serve_forever,
            name="interactive-fiction-ui-control",
            daemon=True,
        )
        traversal_control_thread.start()

        # Collaboration receive must not depend on opening the Asset Browser.
        # Start the server-side watcher whenever an IFPlayer presentation is live,
        # so a machine sitting in Build/World mode still polls and pulls remote
        # Assets/IFStarter revisions.  The watcher is idempotent and passive polls
        # are pull-only; publication still requires an explicit semantic dirty save.
        try:
            from cinter.ifserver.assets.collaboration_sync import start as _start_collaboration_sync
            _start_collaboration_sync()
        except Exception as exc:
            print(f"[collaboration] ERROR start automatic sync: {exc}", flush=True)

    # Purpose: Stop traversal control server.
    def _stop_traversal_control_server() -> None:
        """Handle stop traversal control server for this stage of the Interactive Fiction pipeline."""
        nonlocal traversal_control_server, traversal_control_thread
        server = traversal_control_server
        if server is None:
            return
        traversal_control_server = None
        try:
            server.shutdown()
            server.server_close()
        finally:
            if traversal_control_thread is not None and traversal_control_thread.is_alive():
                traversal_control_thread.join(timeout=1.0)
            traversal_control_thread = None

    # Purpose: Handle wait IF ui paused for this operation.
    def _wait_if_ui_paused() -> None:
        """Handle wait if ui paused for this stage of the Interactive Fiction pipeline."""
        if not traversal_pause_requested.is_set():
            return
        # Preserve the exact active/frontier state in memory. Heartbeat continues,
        # so the UI remains live and can issue Resume while absolutely no new VM
        # command is selected or launched by the authoritative scheduler.
        with vm_command_condition:
            while traversal_pause_requested.is_set() and not live_stop.is_set():
                vm_command_condition.wait(timeout=0.10)

    # Purpose: Resolve internal structural IDs for the human-facing agent driver UI.
    def _driver_target_label(value: Any) -> str:
        """Resolve internal structural IDs for the human-facing agent driver UI."""
        raw = str(value or "").strip()
        if not raw:
            return ""
        if raw.startswith("object:"):
            for node in graph.get("nodes", []) or []:
                if str(node.get("id") or "") == raw:
                    return str(node.get("name") or raw).strip() or raw
        return raw

    # Purpose: Handle specialist live rows for this operation.
    def _specialist_live_rows() -> list[dict[str, Any]]:
        if not solve_mode_enabled.is_set():
            return []
        # Publish each specialist's exact private VM inventory, not Agatha's
        # canonical/global capability union.  The private ifplayer is the
        # sole truth for what that specialist is actually carrying right now.
        """Handle specialist live rows for this stage of the Interactive Fiction pipeline."""
        with specialist_live_lock:
            rows: list[dict[str, Any]] = []
            for name, raw_row in specialist_live.items():
                row = dict(raw_row)
                slot = specialist_expedition_slots.get(name) or {}
                private_state = dict(slot.get("ifplayer") or {})
                inventory_names: list[str] = []
                for item_name in _inventory_names(private_state):
                    item_name = _normalized_object_name(item_name)
                    if item_name and all(not _name_matches(item_name, prior) for prior in inventory_names):
                        inventory_names.append(item_name)
                inventory_names.sort(key=str.casefold)
                exact_items = [
                    dict(item) for item in _known_inventory_display_items(graph, inventory_names)
                    if str(item.get("state") or "").casefold() == "current"
                ]
                previous_inventory = tuple(str(v) for v in (raw_row.get("_inventory_signature") or ()))
                current_inventory = tuple(inventory_names)
                if current_inventory != previous_inventory:
                    added = [name for name in current_inventory if name not in previous_inventory]
                    removed = [name for name in previous_inventory if name not in current_inventory]
                    raw_row["_inventory_signature"] = current_inventory
                    raw_row["inventory_revision"] = int(raw_row.get("inventory_revision") or 0) + 1
                    raw_row["inventory_delta"] = {"added": added, "removed": removed}
                row["inventory"] = inventory_names
                row["inventory_items"] = exact_items
                row["inventory_text"] = str(private_state.get("inventory_text") or row.get("inventory_text") or "")[-1200:]
                row["inventory_revision"] = int(raw_row.get("inventory_revision") or 0)
                row["inventory_delta"] = dict(raw_row.get("inventory_delta") or {})
                # Map rendering needs a structural anchor even when the solver's
                # route identity temporarily falls back to ``private-state:*``.
                # Keep this presentation-only coordinate separate from room_id so
                # visualization never changes specialist navigation semantics.
                row["map_room_id"] = str(
                    private_state.get("structural_room_id")
                    or slot.get("map_room_id")
                    or row.get("map_room_id")
                    or (row.get("room_id") if str(row.get("room_id") or "").startswith("object:") else "")
                    or ""
                ).strip()
                row["map_room_candidates"] = [
                    str(value) for value in (
                        private_state.get("structural_room_candidates")
                        or slot.get("structural_room_candidates")
                        or ()
                    ) if str(value).startswith("object:")
                ]
                row["map_position_uncertain"] = bool(
                    not row["map_room_id"] and len(row["map_room_candidates"]) > 1
                )

                # Every named explorer publishes the same tiny driver contract so
                # the UI can show what is currently governing its behavior without
                # exposing scheduler internals or an unbounded diagnostic dump.
                status_name = str(slot.get("status") or row.get("status") or "waiting").casefold().strip()
                if traversal_pause_requested.is_set() or _specialist_is_paused(str(row.get("name") or "")):
                    driver_state = "Paused"
                elif status_name in {"traveling", "moving", "routing"}:
                    driver_state = "Traveling"
                elif bool(slot.get("service_inflight")) or status_name in {"servicing", "service"}:
                    driver_state = "Servicing"
                elif status_name in {"waiting", "waiting_for_agatha_progress", "rejoined"}:
                    driver_state = "Waiting"
                else:
                    driver_state = status_name.replace("_", " ").title() or "Explore"
                target = str(slot.get("target") or row.get("target") or "").strip()
                target_label = _driver_target_label(target)
                worker_kind = str(slot.get("kind") or row.get("kind") or "exploration").strip()
                mission = target_label or (f"{worker_kind.title()} exploration" if worker_kind else "Explore")
                route = tuple(str(v).strip() for v in (slot.get("route") or ()) if str(v).strip())
                route_step = max(0, int(slot.get("route_step") or 0))
                if bool(slot.get("service_inflight")):
                    attempted = [str(v).strip() for v in (slot.get("service_attempted") or []) if str(v).strip()]
                    focus = attempted[-1] if attempted else "Local puzzle service"
                elif route and route_step < len(route):
                    focus = f"Next: {route[route_step]}"
                elif target:
                    focus = f"Target: {target_label}"
                else:
                    focus = "Awaiting useful mission"
                # The specialist planner may intentionally use ``private-state:<sig>``
                # as its exact room identity in repeated-title/maze geography.
                # That identity is correct for reasoning but has no corresponding
                # SVG/GLTF room node, so publishing it directly makes a deployed
                # specialist vanish from the map.  Preserve the exact planner
                # identity separately and choose a deterministic structural room
                # only as a *drawable anchor*.  This mirrors Agatha's own
                # last-drawable-room contract without collapsing private maze
                # states in the reasoning graph.
                runtime_room_id = str(
                    slot.get("current_room_id")
                    or row.get("room_id")
                    or private_state.get("structural_room_id")
                    or ""
                ).strip()
                runtime_room_name = str(
                    slot.get("current_room_name") or row.get("room_name") or ""
                ).strip()
                drawable_room_id = runtime_room_id if runtime_room_id.startswith("object:") else ""
                if not drawable_room_id and runtime_room_name:
                    wanted_name = _normalized_object_name(runtime_room_name).casefold()
                    room_roles = (graph.get("analysis") or {}).get("room_roles") or {}
                    candidates: list[tuple[int, str]] = []
                    for node in graph.get("nodes", []) or []:
                        if not isinstance(node, dict) or node.get("type") != "object":
                            continue
                        if str(node.get("semantic_role") or "") != "room":
                            continue
                        node_id = str(node.get("id") or "").strip()
                        if not node_id:
                            continue
                        printed = _normalized_object_name(
                            _structural_room_printed_name(node) or str(node.get("name") or "")
                        ).casefold()
                        if printed != wanted_name:
                            continue
                        role = room_roles.get(node_id) or {}
                        maze_rank = 0 if (
                            bool(role.get("maze_like"))
                            or str(role.get("role") or "").casefold() == "maze"
                        ) else 1
                        candidates.append((maze_rank, node_id))
                    if candidates:
                        candidates.sort(key=lambda item: (item[0], item[1]))
                        drawable_room_id = candidates[0][1]
                row["runtime_room_id"] = runtime_room_id
                row["runtime_room_name"] = runtime_room_name
                row["room_id"] = drawable_room_id
                row["room_name"] = runtime_room_name or _driver_target_label(drawable_room_id)
                specialist_location = runtime_room_name or _driver_target_label(drawable_room_id) or "Unknown"
                row["driver"] = {
                    "location": specialist_location,
                    "state": driver_state,
                    "mission": mission,
                    "focus": focus,
                }
                row["thumbnail"] = str(row.get("thumbnail") or "")
                rows.append(row)
            return rows

    # Purpose: Publish heartbeat data without rescanning the full graph each second.
    def _write_live_browser_state(current_node: str, current_room: str, current_location: str, status: dict[str, Any]) -> None:
        """Publish heartbeat data without rescanning the full graph each second."""
        wanted_node = str(current_node or "").strip()
        current_probe: dict[str, Any] | None = None
        current_sig = ""
        if wanted_node.startswith("state:"):
            current_sig = wanted_node.split(":", 1)[1]
            current_probe = state_by_sig.get(current_sig)
        elif wanted_node:
            for candidate_sig, candidate_probe in state_by_sig.items():
                if str(candidate_probe.get("id") or "") == wanted_node:
                    current_sig = str(candidate_sig)
                    current_probe = candidate_probe
                    break

        inventory_names: list[str] = []
        if current_probe is not None:
            for name in _inventory_names(current_probe):
                name = _normalized_object_name(name)
                if name and all(not _name_matches(name, prior) for prior in inventory_names):
                    inventory_names.append(name)
        inventory_names.sort(key=str.casefold)

        exact_room_id = str(current_room or "").strip()
        detail_key = (
            current_sig,
            exact_room_id,
            tuple(inventory_names),
            int(material_progress_generation),
            len(((graph.get("logistics") or {}).get("items") or {})),
            len(graph.get("puzzles") or []),
        )
        detail = live_detail_cache.get("value")
        if live_detail_cache.get("key") != detail_key or not isinstance(detail, dict):
            inventory_items = _known_inventory_display_items(graph, list(inventory_names))

            exact_observation: dict[str, Any] = {}
            if current_probe is not None:
                exact_observation = dict(
                    ((graph.get("logistics") or {}).get("state_object_observations") or {}).get(
                        _state_object_observation_key(current_probe), {}
                    ) or {}
                )

            room_contents = list(_presentation_room_visible_names(exact_observation))
            logistics_items = ((graph.get("logistics") or {}).get("items") or {})
            for rec in logistics_items.values():
                if not exact_room_id or str(rec.get("location_room_id") or "") != exact_room_id:
                    continue
                if str(rec.get("status") or "").casefold() in {"inventory", "contained", "cache", "consumed", "destroyed"}:
                    continue
                name = _normalized_object_name(str(rec.get("name") or ""))
                if name and all(not _name_matches(name, prior) for prior in room_contents):
                    room_contents.append(name)
            room_contents.sort(key=str.casefold)

            known_exits: list[str] = []
            if exact_room_id:
                room_name_by_id = {
                    str(node.get("id") or ""): str(node.get("matched_room_name") or node.get("name") or "")
                    for node in graph.get("nodes", [])
                    if node.get("type") == "object" and node.get("semantic_role") == "room"
                }
                for edge in graph.get("edges", []):
                    if edge.get("type") not in {"structural_exit", "structural_dynamic_exit"}:
                        continue
                    if str(edge.get("from") or "") != exact_room_id:
                        continue
                    direction = str(edge.get("action") or edge.get("label") or "").strip().upper()
                    target_id = str(edge.get("to") or "").strip()
                    target_name = room_name_by_id.get(target_id, "")
                    if edge.get("type") == "structural_dynamic_exit" and not edge.get("resolved") and not target_name:
                        target_name = "?"
                    label = f"{direction} \u2192 {target_name or '?'}" if direction else (target_name or "?")
                    if label not in known_exits:
                        known_exits.append(label)
            known_exits.sort(key=str.casefold)

            known_puzzles: list[str] = []
            current_name = str(current_location or "").strip()
            for puzzle in graph.get("puzzles", []) or []:
                if str(puzzle.get("status") or "").casefold().strip() == "solved":
                    continue
                puzzle_room_id = str(
                    puzzle.get("location_room_id")
                    or puzzle.get("source_room_id")
                    or puzzle.get("room_id")
                    or ""
                ).strip()
                puzzle_location = str(puzzle.get("location") or puzzle.get("room") or "").strip()
                if exact_room_id and puzzle_room_id:
                    if puzzle_room_id != exact_room_id:
                        continue
                elif current_name and puzzle_location.casefold() != current_name.casefold():
                    continue
                else:
                    continue
                name = str(puzzle.get("name") or puzzle.get("kind") or puzzle.get("action") or "Puzzle").strip()
                state = str(puzzle.get("status") or "").strip().upper()
                label = f"{name} [{state}]" if state else name
                if label not in known_puzzles:
                    known_puzzles.append(label)
            known_puzzles.sort(key=str.casefold)

            room_info = (((graph.get("analysis") or {}).get("room_roles") or {}).get(exact_room_id) or {})
            room_role = str(room_info.get("role") or "ordinary")
            room_flags: list[str] = []
            if bool(room_info.get("maze_like")) or room_role == "maze":
                room_flags.append("Maze")
            if bool(room_info.get("orphaned_flag")) or room_role == "orphaned":
                room_flags.append("Orphaned")
            if bool(room_info.get("portal_room")):
                room_flags.append("Portal")

            object_locations: dict[str, str] = {}
            object_states: dict[str, dict[str, Any]] = {}
            for key, rec in logistics_items.items():
                name = _normalized_object_name(str(rec.get("name") or key))
                object_id = str(rec.get("z_object_id") or "").strip()
                status_name = str(rec.get("status") or "found").casefold().strip()
                room_for_object = str(rec.get("location_room_id") or "").strip()
                state_payload = {
                    "name": name,
                    "status": status_name,
                    "location_room_id": room_for_object,
                }
                aliases = [str(key)]
                if name:
                    aliases.append(name)
                if object_id:
                    aliases.append(object_id)
                for alias in aliases:
                    if alias:
                        object_states[alias] = state_payload
                if room_for_object and status_name not in {"inventory", "contained", "consumed", "destroyed"}:
                    for alias in aliases:
                        if alias:
                            object_locations[alias] = room_for_object
            detail = {
                "inventory_items": inventory_items,
                "room_contents": room_contents,
                "known_exits": known_exits,
                "known_puzzles": known_puzzles,
                "current_room_role": room_role,
                "current_room_flags": room_flags,
                "object_locations": object_locations,
                "object_states": object_states,
            }
            live_detail_cache["key"] = detail_key
            live_detail_cache["value"] = detail

        # Resolve Player once for this publication. Deterministic Play colors the
        # graph from the actual Follow/Player visit history, not from the canonical
        # solver graph (which may already know the whole world from update-data).
        player_public = _player_public_state()

        # Live room presentation is a browser-side concern, not an SVG-write
        # concern.  Publish the complete compact room state on every heartbeat so
        # the existing Graphviz geometry can be recolored in place as traversal
        # evidence changes.  A structural re-layout still happens only at the
        # authoritative room-commit barrier; these fields mutate presentation only.
        current_material_generation = int(material_progress_generation)
        # Room colors are presentation-only and must track actual discovery, not
        # merely the solver's coarse material-progress generation. Deterministic
        # Play can visit many rooms without advancing that generation, which left
        # an otherwise healthy graph visually frozen. Recompute only when the
        # compact observed-room identity changes; Graphviz geometry is untouched.
        active_run_mode = str(run_mode_state.get("mode") or "idle").casefold()
        if active_run_mode == "play":
            found_room_ids = {
                str(room_id).strip()
                for room_id in (player_public.get("visited_rooms") or [])
                if str(room_id).strip()
            }
            if exact_room_id:
                found_room_ids.add(exact_room_id)
        else:
            found_room_ids = set(_observed_static_room_ids(graph))
        room_presentation_key = (
            active_run_mode,
            current_material_generation,
            tuple(sorted(found_room_ids)),
        )
        room_presentation = live_room_presentation_cache.get("value")
        if (
            live_room_presentation_cache.get("key") != room_presentation_key
            or not isinstance(room_presentation, dict)
        ):
            live_room_roles = classify_room_roles(graph, observed=found_room_ids)
            room_presentation = {}
            for room_node in graph.get("nodes", []):
                if room_node.get("type") != "object" or room_node.get("semantic_role") != "room":
                    continue
                room_id = str(room_node.get("id") or "").strip()
                if not room_id:
                    continue
                role_info = live_room_roles.get(room_id) or {"role": "ordinary"}
                role_name = str(role_info.get("role") or "ordinary")
                discovered = room_id in found_room_ids
                is_maze = bool(role_info.get("maze_like")) or role_name == "maze"
                is_orphaned = bool(role_info.get("orphaned_flag")) or role_name == "orphaned"
                is_portal = bool(role_info.get("portal_room"))
                if discovered and role_name == "edge":
                    map_state = "edge"
                elif discovered and role_name == "progression":
                    map_state = "frontier"
                elif discovered and role_name == "completed":
                    map_state = "completed"
                elif discovered:
                    map_state = "visited"
                else:
                    map_state = "unvisited"
                base_fill = ROOM_MAP_COLORS.get(map_state, ROOM_MAP_COLORS["unvisited"])
                fill = base_fill
                text_color = "#ffffff" if discovered else "#475569"
                if is_orphaned:
                    stroke = ROOM_MAP_COLORS["orphaned"]
                    stroke_width = "4.0"
                    dash = "8,5"
                elif is_portal:
                    stroke = ROOM_MAP_COLORS["portal"]
                    stroke_width = "4.2"
                    dash = ""
                elif is_maze:
                    stroke = ROOM_MAP_COLORS["maze"]
                    stroke_width = "3.2"
                    dash = "6,4"
                else:
                    stroke = base_fill if discovered else ROOM_MAP_COLORS["unvisited"]
                    stroke_width = "1.8"
                    dash = ""
                room_presentation[room_id] = {
                    "map_state": map_state, "role": role_name, "discovered": discovered,
                    "maze": is_maze, "orphaned": is_orphaned, "portal": is_portal,
                    "fill": fill, "stroke": stroke, "stroke_width": stroke_width,
                    "stroke_dasharray": dash, "text": text_color,
                }
            live_room_presentation_cache["material_generation"] = current_material_generation
            live_room_presentation_cache["key"] = room_presentation_key
            live_room_presentation_cache["value"] = room_presentation

        # Room cards are deliberately tiny and shared by all four agent panels.
        # Build their facts once per material generation rather than rescanning
        # nodes/edges/puzzles independently for every agent heartbeat.
        room_cards = live_room_card_cache.get("value")
        if (
            live_room_card_cache.get("room_presentation_key") != room_presentation_key
            or not isinstance(room_cards, dict)
        ):
            room_nodes_by_id = {
                str(node.get("id") or ""): node
                for node in graph.get("nodes", [])
                if node.get("type") == "object" and node.get("semantic_role") == "room"
            }
            # Human-facing title is the room's printed/descriptive game name,
            # never its structural/internal object label. Maze-family rooms are
            # intentionally all presented as "Maze"; their distinct identities
            # remain visible separately as canonical room IDs in the editor.
            room_name_by_id: dict[str, str] = {}
            for room_id, node in room_nodes_by_id.items():
                room_classes = {
                    str(value).casefold().strip()
                    for value in (node.get("classes") or [])
                    if str(value).strip()
                }
                printed_name = _structural_room_printed_name(node)
                internal_name = str(node.get("matched_room_name") or node.get("name") or "")
                room_name_by_id[room_id] = (
                    "Maze"
                    if room_classes & {"mazeroom", "diffmazeroom"}
                    else str(printed_name or internal_name or "")
                )
            # Preserve actual Z-machine room prose for the World Editor. State
            # observations are the player-visible game text, unlike structural
            # packed-string identity evidence which may be normalized/case-folded.
            # Keep the fullest observation seen for each structural room so a
            # terse status refresh cannot replace a useful LOOK/arrival description.
            room_game_text: dict[str, str] = {}

            def _room_description_from_observation(observation: str, printed_name: str) -> str:
                """Return the first descriptive paragraph following the printed room title.

                The structural packed-string decoder can expose only a prefix when an
                Inform description is assembled from multiple encoded fragments.  The
                runtime observation is the authoritative player-visible text, so prefer
                its complete room-description paragraph when it can be identified.
                """
                text = str(observation or "").replace("\r\n", "\n").replace("\r", "\n").strip()
                title = re.sub(r"\s+", " ", str(printed_name or "")).strip().casefold()
                if not text or not title:
                    return ""
                lines = text.split("\n")
                title_index = None
                for index, line in enumerate(lines):
                    normalized = re.sub(r"\s+", " ", line).strip().casefold()
                    if normalized == title:
                        title_index = index
                if title_index is None:
                    return ""
                paragraph: list[str] = []
                started = False
                for line in lines[title_index + 1:]:
                    stripped = line.strip()
                    if not stripped:
                        if started:
                            break
                        continue
                    # Do not fold a subsequent prompt/command marker into the room prose.
                    if stripped.startswith(">") and started:
                        break
                    paragraph.append(stripped)
                    started = True
                return re.sub(r"\s+", " ", " ".join(paragraph)).strip()
            for state_node in graph.get("nodes", []) or []:
                if state_node.get("type") != "state":
                    continue
                room_id = str(state_node.get("structural_room_id") or "").strip()
                observation = str(state_node.get("observation") or "").strip()
                if not room_id or not observation:
                    continue
                previous = room_game_text.get(room_id, "")
                if len(observation) > len(previous):
                    room_game_text[room_id] = observation
            exit_counts: dict[str, int] = {}
            for edge in graph.get("edges", []) or []:
                if edge.get("type") not in {"structural_exit", "structural_dynamic_exit"}:
                    continue
                source_room = str(edge.get("from") or "").strip()
                if source_room:
                    exit_counts[source_room] = int(exit_counts.get(source_room) or 0) + 1
            puzzle_counts: dict[str, int] = {}
            for puzzle in graph.get("puzzles", []) or []:
                if str(puzzle.get("status") or "").casefold().strip() == "solved":
                    continue
                puzzle_room = str(
                    puzzle.get("location_room_id")
                    or puzzle.get("source_room_id")
                    or puzzle.get("room_id")
                    or ""
                ).strip()
                if puzzle_room:
                    puzzle_counts[puzzle_room] = int(puzzle_counts.get(puzzle_room) or 0) + 1
            content_counts: dict[str, int] = {}
            for rec in (((graph.get("logistics") or {}).get("items") or {}).values()):
                room_id = str(rec.get("location_room_id") or "").strip()
                status_name = str(rec.get("status") or "found").casefold().strip()
                if not room_id or status_name in {"inventory", "contained", "cache", "consumed", "destroyed"}:
                    continue
                content_counts[room_id] = int(content_counts.get(room_id) or 0) + 1
            room_cards = {}
            for room_id, presentation in room_presentation.items():
                room_cards[room_id] = {
                    "room_id": room_id,
                    "name": room_name_by_id.get(room_id, "") or _driver_target_label(room_id) or "Unknown",
                    "contents": int(content_counts.get(room_id) or 0),
                    "exits": int(exit_counts.get(room_id) or 0),
                    "puzzles": int(puzzle_counts.get(room_id) or 0),
                    "map_state": str((presentation or {}).get("map_state") or "unvisited"),
                    "fill": str((presentation or {}).get("fill") or ROOM_MAP_COLORS.get("unvisited") or "#64748b"),
                    # Publish the authoritative per-story thumbnail reference.
                    # The browser routes this through the selected child runtime.
                    "thumbnail": (lambda path: (
                        "../Thumbnails/Rooms/" + path.name if path.is_file() else ""
                    ))(_thumbnail_room_path(
                        output_dir, room_id,
                        room_name_by_id.get(room_id, "") or _driver_target_label(room_id) or "Unknown"
                    )),
                    # Actual authored/player-visible room prose from the structural
                    # Z-machine object model.  This is identity evidence already
                    # used by navigation for same-name rooms, so expose the same
                    # authoritative text to the World Editor rather than inventing
                    # a browser-only summary.
                    "description": (
                        _room_description_from_observation(
                            room_game_text.get(room_id, ""),
                            room_name_by_id.get(room_id, ""),
                        )
                        or _structural_room_description_text(room_nodes_by_id.get(room_id) or {})
                    ),
                    "game_text": str(room_game_text.get(room_id) or ""),
                }
            live_room_card_cache["material_generation"] = current_material_generation
            live_room_card_cache["room_presentation_key"] = room_presentation_key
            live_room_card_cache["value"] = room_cards

        # Purpose: Handle agent room card for this operation.
        def _agent_room_card(room_id: str, room_name: str = "") -> dict[str, Any]:
            """Handle agent room card for this stage of the Interactive Fiction pipeline."""
            room_id = str(room_id or "").strip()
            card = dict((room_cards or {}).get(room_id) or {})
            card.setdefault("room_id", room_id)
            card["name"] = str(room_name or card.get("name") or _driver_target_label(room_id) or "Unknown")
            # Thumbnail generation may finish after the material cache was built.
            # Resolve the small path on demand so a late non-CCA asset becomes
            # visible without waiting for a topology/material revision.
            try:
                room_thumb = _thumbnail_room_path(output_dir, room_id, card["name"])
                card["thumbnail"] = "../Thumbnails/Rooms/" + room_thumb.name if room_thumb.is_file() else str(card.get("thumbnail") or "")
            except Exception:
                card["thumbnail"] = str(card.get("thumbnail") or "")
            card.setdefault("contents", 0)
            card.setdefault("exits", 0)
            card.setdefault("puzzles", 0)
            if room_id and room_id == exact_room_id:
                card["contents"] = len(detail.get("room_contents") or [])
                card["exits"] = len(detail.get("known_exits") or [])
                card["puzzles"] = len(detail.get("known_puzzles") or [])
            return card

        # Clue prose is intentionally absent from the heartbeat.  The solver
        # ingests it once into compact clue/puzzle model state; the UI receives
        # only model counts here.  This removes a repeated scan of up to hundreds
        # of clue records from the two-second presentation heartbeat.
        puzzle_model_counts = dict(
            (((graph.get("analysis") or {}).get("puzzle_model") or {}).get("counts") or {})
        )

        # Publish the authoritative world owner as a first-class session state.
        # The Session panel and Graph marker must consume the same room identity;
        # never reconstruct one from UI caches and the other from a different
        # specialist payload.  Durable HumanLoop rows are still fetched through
        # /history, while this compact seed guarantees a resumed legacy save has
        # an immediately visible current-room transcript even when no HumanLoop
        # JSONL existed when that checkpoint was created.
        # Session publication must survive paused/resumed worlds.  A resumed
        # checkpoint can legitimately have no last_response/startup_probe, while
        # its canonical current graph node still contains the exact observation
        # that put the actor in the room.  Use that durable node as the final
        # source rather than publishing an empty primary session.
        canonical_ifplayer = next((
            node for node in (graph.get("nodes") or [])
            if str(node.get("type") or "") == "state"
            and str(node.get("id") or "") == str(wanted_node or "")
        ), {})
        primary_observation = str(
            session.get("last_response")
            or ((session.get("startup_probe") or {}).get("response") if isinstance(session.get("startup_probe"), dict) else "")
            or ((current_probe or {}).get("raw_action_response") if isinstance(current_probe, dict) else "")
            or ((current_probe or {}).get("action_response") if isinstance(current_probe, dict) else "")
            or ((current_probe or {}).get("observation") if isinstance(current_probe, dict) else "")
            or canonical_ifplayer.get("observation")
            or ((current_probe or {}).get("raw_output") if isinstance(current_probe, dict) else "")
            or ""
        ).strip()
        primary_command = str(
            session.get("last_command")
            or ((session.get("startup_probe") or {}).get("command") if isinstance(session.get("startup_probe"), dict) else "")
            or ""
        ).strip()
        primary_seed_events: list[dict[str, Any]] = []
        if primary_observation:
            if primary_command:
                primary_seed_events = [
                    {"id": -2, "agent": primary_play_agent, "speaker": primary_play_agent, "kind": "command", "command": primary_command, "text": primary_command},
                    {"id": -1, "agent": primary_play_agent, "speaker": "Game", "kind": "response", "command": primary_command, "text": primary_observation, "response": primary_observation, "raw_interpreter": True},
                ]
            else:
                primary_seed_events = [
                    {"id": -1, "agent": primary_play_agent, "speaker": "Game", "kind": "response", "command": "", "text": primary_observation, "response": primary_observation, "raw_interpreter": True},
                ]
        primary_session = {
            "agent": primary_play_agent,
            "current_room": exact_room_id,
            "current_location": str(current_location or "Unknown"),
            "last_command": primary_command if primary_observation else str(session.get("last_command") or ""),
            "last_response": primary_observation,
            "events": primary_seed_events,
        }

        # Follow is the normal Player-authoritative state.  Keep the primary
        # agent's presentation/session exactly on the Player's durable VM state so
        # handing control back and forth never leaves two visible worlds drifting.
        # Solve remains a separate underlying authority and is intentionally not
        # folded into this UI-only Follow contract.
        follow_player = not (
            str(run_mode_state.get("mode") or "idle").casefold() in {"play", "solve"}
            and not bool(run_mode_state.get("paused", True))
        )
        if follow_player and str(player_public.get("current_room") or "").strip():
            primary_session = {
                "agent": primary_play_agent,
                "current_room": str(player_public.get("current_room") or ""),
                "current_location": str(player_public.get("current_location") or "Unknown"),
                "last_command": str(player_public.get("last_command") or ""),
                "last_response": str(player_public.get("last_response") or ""),
                "events": [dict(row) for row in (player_public.get("events") or [])],
                "mirroring": "player",
            }

        browser_payload = {
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "primary_agent": primary_play_agent,
            "primary_session": primary_session,
            # Keep these compatibility fields synchronized with primary_session.
            # all-mode startup and older viewer code must never infer readiness
            # from fields that the live publisher forgot to emit.
            "last_command": primary_session.get("last_command", ""),
            "last_response": primary_session.get("last_response", ""),
            "player_session": player_public,
            "current_node": wanted_node,
            "current_room": exact_room_id,
            "current_location": str(current_location or "Unknown"),
            "current_room_role": str(detail.get("current_room_role") or "ordinary"),
            "current_room_flags": list(detail.get("current_room_flags") or []),
            "inventory": inventory_names,
            "inventory_items": list(detail.get("inventory_items") or []),
            # Character inventory tabs consume exact live/private inventories.
            # Agatha's older Inventory panel intentionally included capabilities
            # carried by other saved canonical states; that diagnostic union made
            # pickup/drop activity look static.  Keep inventory_items above for
            # compatibility, but publish the exact four-character view separately.
            "character_inventories": (lambda rows: [
                {
                    "name":"Player","color":"#00a7ff","kind":"human",
                    "room_id":str(_player_public_state().get("current_room") or ""),
                    "room_card":_agent_room_card(str(_player_public_state().get("current_room") or ""),str(_player_public_state().get("current_location") or "Game Start")),
                    "inventory":list(_player_public_state().get("inventory") or []),
                    "inventory_items":list(_player_public_state().get("inventory_items") or []),
                    "inventory_revision":int(_player_public_state().get("commands_issued") or 0),"inventory_delta":{},
                    "thumbnail":"../Thumbnails/Agents/player.png",
                    "driver":{"location":str(_player_public_state().get("current_location") or "Game Start"),"state":"Playing",
                              "mission":f"Play {str(graph.get('story_title') or graph.get('story_id') or 'Interactive Fiction')}","focus":str(_player_public_state().get("last_command") or "Enter a command in Session")},
                },
                {
                    "name": primary_play_agent,
                    "color": {"Agatha":"#1677ff","Holmes":"#8b5cf6","Perot":"#ff8a00","Watson":"#16a34a"}.get(primary_play_agent, "#64748b"),
                    "kind": "authoritative",
                    "room_id": exact_room_id,
                    "room_card": _agent_room_card(exact_room_id, str(current_location or "Unknown")),
                    "inventory": list(inventory_names),
                    "inventory_revision": int(live_state.get("inventory_revision") or 0),
                    "inventory_delta": dict(live_state.get("inventory_delta") or {}),
                    "inventory_items": [
                        dict(item) for item in (detail.get("inventory_items") or [])
                        if str(item.get("state") or "").casefold() == "current"
                    ],
                    "thumbnail": "",
                    "driver": (lambda analysis: (lambda solve, nav: {
                        "location": str(current_location or "Unknown"),
                        "state": (
                            "Paused" if traversal_pause_requested.is_set() else
                            "Solve" if bool(solve.get("active")) else
                            "Traveling" if str(nav.get("target") or "").strip() else
                            "Servicing" if bool(detail.get("known_puzzles")) else
                            "Explore"
                        ),
                        "mission": (
                            str(solve.get("objective") or "").strip()
                            if bool(solve.get("active")) and str(solve.get("objective") or "").strip() else
                            f"{str(solve.get('verb') or '').upper()} \u2192 {str(solve.get('target') or '').strip()}"
                            if bool(solve.get("active")) and (solve.get("verb") or solve.get("target")) else
                            f"Reach {_driver_target_label(nav.get('target'))}"
                            if str(nav.get("target") or "").strip() else
                            str((detail.get("known_puzzles") or [""])[0]).strip()
                            if detail.get("known_puzzles") else
                            "Discover rooms, objects, and characters"
                        ),
                        "focus": (
                            f"Hypothesis {str(solve.get('hypothesis_id') or '')[:12]} \u00b7 {str(solve.get('room') or current_location or '').strip()}"
                            if bool(solve.get("active")) else
                            f"Next: {str(nav.get('action') or '').strip()}"
                            if str(nav.get("action") or "").strip() else
                            str(session.get("last_command") or "").strip() or "Choose next evidence-backed action"
                        ),
                    })(dict(analysis.get("solve_phase") or {}), dict(analysis.get("continuous_navigation") or {})))(graph.get("analysis") or {}),
                },
                *[
                    {
                        "name": str(row.get("name") or "Worker"),
                        "color": str(row.get("color") or "#64748b"),
                        "kind": str(row.get("kind") or "specialist"),
                        "room_id": str(row.get("room_id") or ""),
                        "room_card": _agent_room_card(
                            str(row.get("room_id") or ""),
                            str(row.get("room_name") or ((row.get("driver") or {}).get("location") or "")),
                        ),
                        "inventory": list(row.get("inventory") or []),
                        "inventory_items": list(row.get("inventory_items") or []),
                        "inventory_revision": int(row.get("inventory_revision") or 0),
                        "inventory_delta": dict(row.get("inventory_delta") or {}),
                        # The Agents pane consumes character_inventories, while
                        # map markers consume specialists. Preserve the exact live
                        # driver/portrait contract in both payloads so the UI cannot
                        # show a moving specialist as "Awaiting assignment".
                        "thumbnail": str(row.get("thumbnail") or ""),
                        "driver": dict(row.get("driver") or {}),
                    }
                    for row in rows
                ],
            ])(_specialist_live_rows()),
            "room_contents": list(detail.get("room_contents") or []),
            "known_exits": list(detail.get("known_exits") or []),
            "known_puzzles": list(detail.get("known_puzzles") or []),
            "object_locations": dict(detail.get("object_locations") or {}),
            "object_states": dict(detail.get("object_states") or {}),
            "inventory_revision": int(live_state.get("inventory_revision") or 0),
            "inventory_delta": dict(live_state.get("inventory_delta") or {}),
            "room_presentation": room_presentation,
            "room_cards": room_cards,
            "puzzle_model_counts": puzzle_model_counts,
            "movement_events": list(live_state.get("movement_events") or []),
            # The complete agent roster is permanent UI state.  Deployment and
            # run mode change activity/status only; they never remove Perot, Holmes,
            # or Watson from the browser payload.
            "specialists": [dict(row) for row in _specialist_live_rows()],
            "last_command": str(session.get("last_command") or ""),
            "startup_probe": dict(session.get("startup_probe") or {}),
            "last_response": _normalize_single_turn_response(
                str(session.get("last_response") or ""), current_room=str(current_location or "")
            ),
            "major_revision": int(major_view_revision),
            "topology_revision": int(topology_view_revision),
            "control_port": int(traversal_control_port),
            "paused": bool(run_mode_state.get("paused", True)) or not world_runtime_active.is_set(),
            "operator_paused": bool(run_mode_state.get("paused", True)),
            "world_active": world_runtime_active.is_set(),
            "run_mode": str(run_mode_state.get("mode") or "idle"),
            "solve_mode": str(run_mode_state.get("mode") or "idle") == "solve",
            "play_ui_sequence": int(play_ui_state.get("published") or 0),
            "paused_specialists": sorted(paused_specialists) if solve_mode_enabled.is_set() else [],
            "human_loop": {
                "pending_questions": len(human_loop.snapshot(limit=1).get("pending_questions") or []),
                "history_path": str(human_loop.history_path.name),
            },
            "status": status,
        }
        latest_card_payload.clear()
        latest_card_payload.update(browser_payload)
        _write_ifplayer_live_js(output_dir, browser_payload)
        _mark_live_change("live")

    # Purpose: Refresh heartbeat-owned surfaces without rewriting the graph SVG.
    def _write_live_svg_targets(
        current_node: str,
        current_room: str,
        *,
        status: dict[str, Any] | None,
    ) -> None:
        """Refresh heartbeat-owned surfaces without rewriting the graph SVG.

        Since v227 ``ifplayer.svg`` is the graph-only middle surface.  The
        player is an HTML overlay positioned from ``ifplayer.js`` and
        Status/Inventory are live HTML panels.  Reusing the old
        composite-dashboard marker patcher here both wasted I/O and, on resume,
        crashed because the graph-only SVG correctly contains no dynamic player
        comment section.  All live data is already written by
        ``_write_live_browser_state`` immediately before this call.
        """
        for target in live_player_svgs:
            if not target.is_file():
                raise RuntimeError(f"Live traversal SVG target is missing: {target}")
        return

    traversal_owner_thread_id = threading.get_ident()

    # Purpose: Keep speculative worker VMs completely outside authoritative UI state.
    def _assert_authoritative_traversal_writer(operation: str) -> None:
        """Keep speculative worker VMs completely outside authoritative UI state.

        Recovery/probe workers intentionally run independent dfrotz processes from
        immutable save files.  They may discover whether a save is restorable, but
        they are never allowed to publish a player position or movement event.
        Keeping this as a hard runtime invariant prevents a future parallel probe
        path from accidentally creating multiple player markers.
        """
        if threading.get_ident() != traversal_owner_thread_id:
            raise RuntimeError(
                f"interactive-fiction non-authoritative thread attempted {operation}; "
                "only the traversal scheduler may publish player state"
            )

    # Purpose: Set live player.
    def set_live_player(current_node: str, state: dict[str, Any] | None, *, write_now: bool = False) -> None:
        """Handle set live player for this stage of the Interactive Fiction pipeline."""
        if not render_frames:
            return
        _assert_authoritative_traversal_writer("player publication")
        if live_writer_errors:
            raise RuntimeError(f"live player/browser heartbeat failed: {live_writer_errors[0]}")
        current_room, current_location = _room_for_live_state(current_node, state)
        exact_inventory = tuple(sorted({
            _normalized_object_name(name) for name in _inventory_names(state or {})
            if _normalized_object_name(name)
        }, key=str.casefold))
        inventory_changed = False
        with live_state_lock:
            # Exact structural identity can be temporarily unresolved while a
            # newly-arrived runtime state is being reconciled/backfilled.  An
            # unresolved state is not evidence that the player left the last
            # confirmed room.  Preserve the last drawable structural position
            # until a newer exact room ID is available; otherwise the heartbeat
            # replaces the marker with an empty "unmapped" group and makes the
            # player indicator blink/disappear.
            # The public *semantic* state must always follow the canonical VM, even
            # while exact structural-room reconciliation is temporarily unresolved.
            # Preserve only the last confirmed drawable room anchor.  Previously we
            # also preserved current_node/current_location, which made the UI say
            # "Atop Stalactite" while Agatha was already issuing commands in "Maze".
            live_state["current_node"] = str(current_node or "")
            live_state["current_location"] = current_location
            if current_room:
                live_state["current_room"] = current_room
            elif not str(live_state.get("current_room") or "").strip():
                # Bootstrap before any exact structural position has ever been
                # established. There is deliberately no fabricated room anchor.
                live_state["current_room"] = ""
            current_node = str(live_state.get("current_node") or "")
            current_room = str(live_state.get("current_room") or "")
            previous_inventory = tuple(str(v) for v in (live_state.get("inventory_signature") or ()))
            if exact_inventory != previous_inventory:
                live_state["inventory_signature"] = exact_inventory
                live_state["inventory_revision"] = int(live_state.get("inventory_revision") or 0) + 1
                live_state["inventory_delta"] = {
                    "added": [name for name in exact_inventory if name not in previous_inventory],
                    "removed": [name for name in previous_inventory if name not in exact_inventory],
                }
                inventory_changed = True
        if write_now:
            # Interpreter completion is the presentation publication boundary.
            # Publish once here and wake the browser change subscription; there is
            # deliberately no periodic heartbeat that rewrites/reloads this state.
            with live_svg_write_lock:
                _write_live_svg_targets(str(current_node or ""), current_room, status=None)
            if live_browser_ready and presentation_runtime_active.is_set():
                current_location_now = str(live_state.get("current_location") or current_location or "Unknown")
                _write_live_browser_state(
                    str(current_node or ""), str(current_room or ""), current_location_now,
                    _live_status_snapshot(current_location_now),
                )

    # Purpose: Publish exact room changes as a bounded event queue for the viewer.
    def record_live_movement(source_state: dict[str, Any], target_state: dict[str, Any], action: str) -> None:
        """Publish exact room changes as a bounded event queue for the viewer.

        A one-second snapshot can skip intermediate location changes. Keeping the
        recent exact relocations lets Babylon animate every observed hop, whether
        it came from a compass move, crawl/climb/enter, or another action.
        """
        _assert_authoritative_traversal_writer("movement publication")
        if not render_frames:
            return
        source_room = _static_room_for_probe(graph, source_state)
        target_room = _static_room_for_probe(graph, target_state)
        source_id = str((source_room or {}).get("id") or "").strip()
        target_id = str((target_room or {}).get("id") or "").strip()
        # Exact structural IDs can be present on the runtime states before the
        # static-room helper has enough canonical evidence to resolve the object
        # record. Use the semantic identity as a supplemental exact source so
        # non-compass action moves are not dropped from the live movement feed.
        if not source_id:
            source_id = str(_semantic_room_identity_for_state(graph, source_state)[0] or "").strip()
        if not target_id:
            target_id = str(_semantic_room_identity_for_state(graph, target_state)[0] or "").strip()
        if not source_id or not target_id or source_id == target_id:
            return
        movement_sequence = int(session.get("movement_sequence") or 0) + 1
        session["movement_sequence"] = movement_sequence
        event = {
            "sequence": movement_sequence,
            "from_room": source_id,
            "to_room": target_id,
            "command": str(action or ""),
            "kind": "direction" if _canonical_direction_from_action(action) else "action",
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        session_moves = list(session.get("movement_events") or [])
        session_moves.append(event)
        session["movement_events"] = session_moves[-128:]
        # Do not touch the filesystem from the traversal path.  The one-second
        # live heartbeat publishes the bounded movement batch.  Capture remains
        # lossless here in memory, and the viewer already teleports to the newest
        # authoritative room if it falls behind the animation queue.
        with live_state_lock:
            events = list(live_state.get("movement_events") or [])
            events.append(event)
            live_state["movement_events"] = events[-32:]
            published_events = list(live_state["movement_events"])
        # Movement is already an interpreter-derived event. Publish it at the
        # exact transition instead of asking a timer to rediscover it later.
        if live_browser_ready and presentation_runtime_active.is_set():
            _write_current_movement_js(output_dir, published_events)
            live_movement_publish_cache["signature"] = tuple(
                (int(e.get("sequence") or 0), str(e.get("from_room") or ""), str(e.get("to_room") or ""))
                for e in published_events
            )
            _mark_live_change("movement")

    # Purpose: Handle live player heartbeat for this operation.
    def _live_player_heartbeat() -> None:
        """Handle live player heartbeat for this stage of the Interactive Fiction pipeline."""
        heartbeat_count = 0
        heartbeat_total_ms = 0.0
        heartbeat_max_ms = 0.0
        while not live_stop.wait(2.0):
            # An inactive all-mode world is a cold cached world.  Its interpreter
            # command lane is already paused by /world-active; do not keep paying
            # to regenerate JSON/SVG presentation artifacts every two seconds.
            # The unified shell retains the last complete state and wakes this
            # publisher again only when Cinter actually enters the world.
            if not presentation_runtime_active.is_set():
                continue
            started = time.monotonic()
            try:
                with live_state_lock:
                    current_node = str(live_state.get("current_node") or "")
                    current_room = str(live_state.get("current_room") or "")
                    current_location = str(live_state.get("current_location") or "Unknown")
                    movement_events = list(live_state.get("movement_events") or [])[-32:]
                status = _live_status_snapshot(current_location)
                _write_live_browser_state(current_node, current_room, current_location, status)
                movement_signature = tuple(
                    (int(e.get("sequence") or 0), str(e.get("from_room") or ""), str(e.get("to_room") or ""))
                    for e in movement_events
                )
                movement_path = _typed_media_path(output_dir / "current_movement", ".js")
                if live_movement_publish_cache.get("signature") != movement_signature or not movement_path.is_file():
                    _write_current_movement_js(output_dir, movement_events)
                    live_movement_publish_cache["signature"] = movement_signature
                with live_svg_write_lock:
                    _write_live_svg_targets(current_node, current_room, status=status)
                elapsed_ms = (time.monotonic() - started) * 1000.0
                heartbeat_count += 1
                heartbeat_total_ms += elapsed_ms
                heartbeat_max_ms = max(heartbeat_max_ms, elapsed_ms)
                # A sparse diagnostic makes UI starvation visible without adding
                # enough logging to become a new performance problem.
                if heartbeat_count % 15 == 0:
                    avg_ms = heartbeat_total_ms / max(1, heartbeat_count)
                    print(
                        f"[interactive_fiction] live ui heartbeat story={graph.get('story_id')} "
                        f"avg_ms={avg_ms:.1f} max_ms={heartbeat_max_ms:.1f} writes=2 cadence=2.0s",
                        flush=True,
                    )
                    heartbeat_count = 0
                    heartbeat_total_ms = 0.0
                    heartbeat_max_ms = 0.0
            except BaseException as exc:
                live_writer_errors.append(exc)
                print(
                    f"[interactive_fiction] live player/status heartbeat failed story={graph.get('story_id')} "
                    f"error={type(exc).__name__}: {exc}",
                    flush=True,
                )
                return

    live_thread: threading.Thread | None = None
    live_browser_ready = False
    if render_frames:
        current_node = str(session.get("current_node") or "")
        ifplayer = None
        if current_node.startswith("state:"):
            ifplayer = state_by_sig.get(current_node.split(":", 1)[1])
        set_live_player(current_node, ifplayer, write_now=True)
        # Deliberately do not create/start the old periodic UI heartbeat thread.
        # live_thread remains None so shutdown has nothing to join.

    sequence = max(
        [int(event.get("sequence", 0)) for event in session.get("events", []) if isinstance(event, dict)] or [0]
    ) + 1
    state_limit_reached = False
    game_completed = False
    traversal_started = time.monotonic()
    last_progress_attempts = 0
    last_progress_states = 1

    # Prefer the canonical found/unfound boundary whenever static topology gives
    # us one.  FAST mode is only for games/regions where the canonical graph
    # cannot yet identify an unexplored boundary; the stall threshold remains a
    # generic fallback that turns PATHFINDER on when runtime exploration stops
    # discovering rooms.
    # Stagnation is intentionally deterministic and directly reflected by the
    # visible Attempts counter.  A room/object discovery resets the same counter.
    # Directed guidance begins at 300 attempts; critical recovery begins at 600.
    # Do not inherit an older checkpoint's threshold, because that would make the
    # UI and recovery cadence depend on which revision created the checkpoint.
    planner_stall_attempts = 300
    critical_stagnation_attempts = 600
    critical_rebuild_interval = 600
    last_room_discovery_attempt = len(attempted_keys) if resumed and resume_kind == "native" else (
        int((session.get("resume") or {}).get("last_room_discovery_attempt", 0)) if resumed else 0
    )
    initial_observed_rooms = _observed_static_room_ids(graph)
    canonical_boundary_available = bool(_canonical_boundary_edges(graph, initial_observed_rooms))
    if resumed and resume_kind == "native":
        destination_planner_active = bool((session.get("resume") or {})["destination_planner_active"])
    else:
        destination_planner_active = canonical_boundary_available
    graph.setdefault("analysis", {})["destination_planner_active"] = destination_planner_active
    graph["analysis"]["traversal_mode"] = "pathfinder" if destination_planner_active else "fast"
    graph["analysis"]["pathfinder_stall_attempts"] = planner_stall_attempts

    graph["analysis"]["canonical_boundary_priority_active"] = canonical_boundary_available
    graph["analysis"].pop("room_stall_limit_attempts", None)
    graph["analysis"].pop("room_stall_limit_reached", None)

    # Purpose: Handle progress for this operation.
    def progress(reason: str, *, force: bool = False) -> None:
        """Handle progress for this stage of the Interactive Fiction pipeline."""
        nonlocal last_progress_attempts, last_progress_states
        attempts = len(attempted_keys)
        states = len(state_by_sig)
        if not force and attempts - last_progress_attempts < 100 and states - last_progress_states < 10:
            return
        # The live semantic view is intentionally bounded by the executable VM
        # working set, so after recovery compaction it can be much smaller than
        # the geography the crawl has actually discovered.  Progress reporting
        # must never make a resume look as if 108 known CCA rooms collapsed to
        # 11/13 merely because only 32 VM anchors remain executable.
        semantic_rooms = max(
            len(_semantic_room_ids_for_session(graph, session)),
            len(_observed_static_room_ids(graph)),
        )
        max_depth = max((len(state.get("path", [])) for state in state_by_sig.values()), default=0)
        elapsed = time.monotonic() - traversal_started
        attempts_since_room = max(0, attempts - last_room_discovery_attempt)
        print(
            f"[interactive_fiction] traversal progress story={graph.get('story_id')} "
            f"reason={reason} mode={'pathfinder' if destination_planner_active else 'fast'} "
            f"states={states} rooms={semantic_rooms} frontier={len(queue)} fallback={len(fallback_queue)} "
            f"attempts={attempts} since_room={attempts_since_room} max_depth={max_depth} elapsed={elapsed:.1f}s",
            flush=True,
        )
        last_progress_attempts = attempts
        last_progress_states = states

    # The persisted traversal continuation is intentionally human-like: one
    # authoritative save at the latest material achievement, with no rollback
    # save history. During this process invocation the full frontier may still
    # branch normally; only restart persistence is collapsed to the meaningful
    # continuation point. Old v3 checkpoints migrate by treating their current
    # player node as the first authoritative anchor.
    material_anchor_signature = ""
    if resumed:
        material_anchor_signature = str((session.get("resume") or {}).get("material_anchor_signature") or "")
        if material_anchor_signature not in state_by_sig:
            current_for_anchor = str(session.get("current_node") or "")
            material_anchor_signature = current_for_anchor.split(":", 1)[1] if current_for_anchor.startswith("state:") else ""
    if material_anchor_signature not in state_by_sig:
        material_anchor_signature = next(iter(queue), "") or next(iter(state_by_sig), "")
    # There is deliberately no rollback history.  The latest material-discovery
    # state is the sole restart point; exploration after it is disposable.
    material_anchor_history: deque[str] = deque(maxlen=0)

    # Human-style retry memory lives outside the VM save. Restoring the same
    # material checkpoint must not also restore amnesia about routes we already
    # tried from that checkpoint. Keys are deliberately traversal/controller
    # facts (source/action/target/short route prefix), not game-world mutations.
    # Material progress clears this memory because the world has genuinely
    # changed and previously poor routes may now be useful.
    pathfinder_retry_history: dict[str, int] = {}
    pathfinder_retry_nonce = 0
    if resumed:
        retry_blob = (session.get("resume") or {}).get("pathfinder_retry_history", []) or []
        for rec in retry_blob:
            if not isinstance(rec, dict):
                continue
            key = str(rec.get("key") or "").strip()
            count = max(0, int(rec.get("count") or 0))
            # v386 changes target retry facets from "every transit leg" to
            # "completed semantic goal with no material progress".  Older
            # checkpoints therefore contain target counts with incompatible
            # meaning; discard only those derived target facets while retaining
            # source/action and route-prefix aversion.
            if key and count > 0 and not key.startswith("target|"):
                pathfinder_retry_history[key] = count
        pathfinder_retry_nonce = max(0, int((session.get("resume") or {}).get("pathfinder_retry_nonce") or 0))

        # Runtime-proven success outranks retry aversion. A previous scheduler bug
        # treated every attempted movement as a failed movement and could persist
        # saturated retry counts against exits that are demonstrably executable.
        # Repair such controller-only debt generically on resume: if this exact
        # source/action has any committed transition, remove action penalties and
        # route-prefix penalties whose first leg is that proven action. World state
        # and puzzle evidence are untouched.
        proven_source_actions = {
            (str(source_id).removeprefix("state:"), str(action))
            for source_id, _target_id, action in transition_keys
        }
        repaired_retry_keys = []
        for retry_key in list(pathfinder_retry_history):
            parts = str(retry_key).split("|", 2)
            if len(parts) != 3 or parts[0] not in {"action", "route"}:
                continue
            source_sig_value, payload = parts[1], parts[2]
            first_action = payload.split("/", 1)[0]
            if (source_sig_value, first_action) in proven_source_actions:
                repaired_retry_keys.append(retry_key)
                pathfinder_retry_history.pop(retry_key, None)
        if repaired_retry_keys:
            graph.setdefault("analysis", {})["pathfinder_retry_proven_success_repairs"] = len(repaired_retry_keys)
            print(
                f"[interactive_fiction] repaired retry debt contradicted by proven transition "
                f"story={graph.get('story_id')} entries={len(repaired_retry_keys)}",
                flush=True,
            )

    # Purpose: Refresh the bounded native scheduler manifest without deriving views.
    def _refresh_resume_manifest() -> dict[str, Any]:
        """Refresh the bounded native scheduler manifest without deriving views.

        This is intentionally cheap enough for SIGINT and resume-compaction
        checkpoints.  The full human-readable session/event history remains an
        in-memory/full-checkpoint concern; restart correctness comes from this
        bounded executable manifest plus the VM saves.
        """
        checkpoint_attempt_count = len(attempted_keys)
        checkpoint_active_sig = str(active_state_sig or resume_pending_active_sig or "")
        checkpoint_active_fallback = bool(active_state_fallback if active_state_sig else resume_pending_active_fallback)

        # Persist a bounded executable recovery frontier, not merely one material
        # anchor.  A single-anchor checkpoint throws away the exact VM states that
        # own unexplored structural exits.  After an interrupt/restart that makes
        # PATHFINDER collapse back onto the material anchor and repeatedly service
        # the same local geography even though the canonical graph still knows the
        # wider world.  The visualization correctly exposes that failure as almost
        # every room reverting to Unvisited.
        #
        # Keep the material anchor first because it remains the authoritative
        # player continuation, then preserve the currently serviced state, both
        # scheduler queues, recent material anchors, and finally any other live
        # states up to the safety ceiling.  Queue order is preserved exactly.
        checkpoint_recovery: list[str] = []
        # Purpose: Handle checkpoint keep for this operation.
        def _checkpoint_keep(sig: str, *, canonical: bool = False) -> None:
            """Keep a state in the native recovery checkpoint.

            The canonical VM snapshot is mandatory execution state and therefore
            bypasses semantic room filtering.  Optional rollback/history anchors
            still exclude terminal-loss and raw Darkness states.
            """
            if len(checkpoint_recovery) >= MAX_RECOVERY_ANCHORS:
                return
            sig = str(sig or "")
            state = state_by_sig.get(sig)
            if not state or sig in checkpoint_recovery:
                return
            if canonical:
                checkpoint_recovery.append(sig)
                return
            if (
                str(state.get("terminal_status") or "") == "terminal_loss"
                or _room_label(str(state.get("observation") or "")).casefold() == "darkness"
            ):
                return
            checkpoint_recovery.append(sig)

        checkpoint_current_node = str(session.get("current_node") or "")
        checkpoint_primary_sig = str(material_anchor_signature or "")
        if checkpoint_primary_sig not in state_by_sig and checkpoint_current_node.startswith("state:"):
            checkpoint_primary_sig = checkpoint_current_node.split(":", 1)[1]
        if checkpoint_primary_sig not in state_by_sig:
            checkpoint_primary_sig = str(active_state_sig or resume_pending_active_sig or "")
        if checkpoint_primary_sig not in state_by_sig:
            checkpoint_primary_sig = next(iter(state_by_sig), "")
        # Canonical Agatha is the first recovery obligation.  Material/active
        # anchors are secondary recovery metadata and must never crowd the live
        # executable state out of the bounded native checkpoint.
        _checkpoint_keep(canonical_agatha_signature, canonical=True)
        _checkpoint_keep(checkpoint_primary_sig)
        _checkpoint_keep(active_state_sig)
        _checkpoint_keep(resume_pending_active_sig)
        for queued_sig in queue:
            _checkpoint_keep(queued_sig)
        for queued_sig in fallback_queue:
            _checkpoint_keep(queued_sig)
        for history_sig in reversed(material_anchor_history):
            _checkpoint_keep(history_sig)
        # Keep additional room/capability anchors when the live scheduler is
        # smaller than the checkpoint budget.  state_by_sig has already been
        # bounded by recovery compaction, so this does not resurrect unbounded
        # speculative history.
        for candidate_sig in state_by_sig:
            _checkpoint_keep(candidate_sig)

        checkpoint_recovery_set = set(checkpoint_recovery)
        if not checkpoint_recovery_set or not checkpoint_primary_sig:
            raise RuntimeError(f"no viable material-progress anchor remains for {graph.get('story_id')}")
        # Preserve two distinct concepts in the native checkpoint:
        #   * material_anchor_signature: durable worker-generation rollback base
        #   * active_state_signature/current_node: exact live VM location at SIGINT
        # Collapsing current_node onto checkpoint_primary_sig caused restart to
        # restore the last material anchor instead of where traversal actually was.
        current_sig = checkpoint_current_node.removeprefix("state:") if checkpoint_current_node.startswith("state:") else ""
        # During Solution replay, temporary historical frontier restores are
        # knowledge probes only.  A checkpoint must therefore resume from
        # Agatha's canonical committed node, never from whichever historical
        # snapshot happened to be under inspection when SIGINT/checkpoint fired.
        checkpoint_canonical_sig = str(canonical_agatha_signature or "")
        if checkpoint_canonical_sig not in checkpoint_recovery_set:
            checkpoint_canonical_sig = current_sig if current_sig in checkpoint_recovery_set else checkpoint_primary_sig
        checkpoint_active_sig = checkpoint_canonical_sig
        checkpoint_active_fallback = bool(active_state_fallback if checkpoint_active_sig == str(active_state_sig or "") else False)
        checkpoint_current_node = str(
            state_by_sig[checkpoint_active_sig].get("id") or f"state:{checkpoint_active_sig}"
        )
        graph["analysis"]["recovery_anchor_limit"] = MAX_RECOVERY_ANCHORS
        graph["analysis"]["recovery_anchor_count"] = len(checkpoint_recovery_set)
        session["checkpoint_format"] = TRAVERSAL_CHECKPOINT_FORMAT
        session["pipeline_revision"] = PIPELINE_REVISION
        session["resume"] = {
            "version": TRAVERSAL_RESUME_VERSION,
            "kind": TRAVERSAL_RESUME_KIND,
            "states": {
                str(sig): {
                    "id": str(state.get("id") or f"state:{sig}"),
                    "label": str(state.get("label") or ""),
                    "observation": str(state.get("observation") or ""),
                    "inventory_text": str(state.get("inventory_text") or ""),
                    "path": list(state.get("path") or []),
                    "snapshot": Path(str(state.get("snapshot") or f"{sig}.sav")).name,
                    "arrival_action": state.get("arrival_action"),
                    "structural_room_id": state.get("structural_room_id"),
                    # Magic Compass candidates are executable identity state.
                    # Dropping them at checkpoint boundaries re-seeds an
                    # ambiguous room from the full printed-name family on resume
                    # and loses all movement evidence gathered before the save.
                    "magic_compass_candidates": list(state.get("magic_compass_candidates") or []),
                    "magic_compass_token": str(state.get("magic_compass_token") or ""),
                    "terminal_status": state.get("terminal_status"),
                }
                for sig, state in state_by_sig.items()
                if sig in checkpoint_recovery_set
            },
            # Persist only live executable recovery states. Retired/cold saves
            # remain on disk as rollback material, but are not reactivated unless
            # later recovery logic deliberately promotes them.
            "inactive_states": {},
            "queue": [sig for sig in queue if sig in checkpoint_recovery_set],
            "fallback_queue": [sig for sig in fallback_queue if sig in checkpoint_recovery_set],
            # Attempt/transition history is durable traversal memory, not part of
            # the bounded executable VM-save pool.  Keeping the complete ledger
            # prevents a restored/cold state from forgetting actions already
            # tried merely because that state was absent from this checkpoint's
            # recovery anchors.
            "attempted_keys": [list(v) for v in sorted(attempted_keys)],
            "transition_keys": [list(v) for v in sorted(transition_keys)],
            "failed_actions": failed_actions,
            # A durable checkpoint is a fresh scheduler baseline.  All four
            # fields below are derived from the exact same authoritative ledger
            # so SIGINT can never write a checkpoint that fails its own native
            # resume validator on the next invocation. Lifetime crawl progress
            # remains in canonical analysis.
            "last_room_discovery_attempt": checkpoint_attempt_count,
            "attempt_count": checkpoint_attempt_count,
            "attempts_since_last_room": 0,
            "canonical_agatha_signature": checkpoint_canonical_sig,
            "material_anchor_signature": checkpoint_primary_sig,
            "material_anchor_history": [sig for sig in material_anchor_history if sig in checkpoint_recovery_set],
            # This memory intentionally survives restoring the VM checkpoint. It
            # is the equivalent of a player remembering, "I already tried that
            # route from this save." Keep only the hottest bounded entries.
            "pathfinder_retry_history": [
                {"key": key, "count": int(count)}
                for key, count in sorted(
                    pathfinder_retry_history.items(),
                    key=lambda item: (-int(item[1]), str(item[0])),
                )[:PATHFINDER_RETRY_MEMORY_MAX]
            ],
            "pathfinder_retry_nonce": int(pathfinder_retry_nonce),
            "max_depth": max((len(state_by_sig[sig].get("path", [])) for sig in checkpoint_recovery_set), default=0),
            "current_node": checkpoint_current_node,
            "active_state_signature": checkpoint_active_sig,
            "active_state_fallback": checkpoint_active_fallback,
            # Visualization continuity is durable presentation state.  Preserve
            # the last exact structural room that was actually drawable so a
            # restart cannot erase all player indicators merely because the
            # restored canonical VM is between structural-identity reconciliation
            # steps.  This field is never used as solver/pathfinding identity.
            "last_drawable_player_room_id": str(live_state.get("current_room") or ""),
            "destination_planner_active": bool(destination_planner_active),
            "planner_stall_attempts": int(planner_stall_attempts),
            # The active Pathfinding expedition is canonical mission state, not
            # disposable scheduler scratch.  If an interrupt occurs in the middle
            # of a multi-leg route, restart must continue the same target from
            # Agatha's exact restored VM state rather than dropping back into
            # generic geography selection and appearing to start the solve over.
            "pathfinder_expedition_kind": str(pathfinder_expedition_kind or ""),
            "pathfinder_expedition_target": str(pathfinder_expedition_target or ""),
            "pathfinder_expedition_route": [str(v) for v in pathfinder_expedition_route],
            "pathfinder_expedition_source_sig": str(pathfinder_expedition_source_sig or ""),
            "pathfinder_expedition_material_generation": int(pathfinder_expedition_material_generation),
            "pathfinder_expedition_expected_room": str(pathfinder_expedition_continuity.get("expected_room") or ""),
            # Scheduler state is part of the checkpoint just as much as the VM
            # saves are. Without it a restart preserves the expensive states but
            # replays the entire scheduling problem from scratch.
            "frontier_preferred_pops": int(frontier_preferred_pops),
            "frontier_age_service_interval": int(frontier_age_service_interval),
            "room_service_attempt_budget": int(room_service_attempt_budget),
            "material_progress_generation": int(material_progress_generation),
            "material_inventory_seen": sorted(material_inventory_seen),
            "material_capability_seen": sorted(material_capability_seen),
            "material_rooms_seen": sorted(material_rooms_seen),
            "semantic_forced_acquisition_attempts": [list(v) for v in sorted(semantic_forced_acquisition_attempts)],
            "room_service_attempts": [
                {"generation": int(generation), "service_key": str(service_key), "attempts": int(count)}
                for (generation, service_key), count in sorted(room_service_attempts.items())
            ],
            "durably_exhausted_service_keys": sorted(durably_exhausted_service_keys),
            "retired_state_signatures": sorted(sig for sig in retired_state_signatures if sig in checkpoint_recovery_set),
            "deferred_room_states": {},
            "serviced_room_key": str(serviced_room_key),
            "serviced_room_capability_key": str(serviced_room_capability_key),
            # This is a derived scheduler baseline, never exploration history.
            # Keep it bounded by the authoritative attempted-key count so a
            # closure repair cannot write a checkpoint that fails on next load.
            "serviced_room_attempt_start": min(
                checkpoint_attempt_count,
                max(0, int(serviced_room_attempt_start)),
            ),
        }
        return {
            "schema": session.get("schema", SCHEMA_SESSION),
            "mode": session.get("mode", "automated-traversal"),
            "story_id": graph.get("story_id"),
            "runtime_sha256": graph.get("runtime_sha256"),
            "generated_at": session.get("generated_at"),
            "current_node": checkpoint_current_node,
            "exploration_status": session.get("exploration_status", "running"),
            "checkpoint_format": TRAVERSAL_CHECKPOINT_FORMAT,
            "pipeline_revision": PIPELINE_REVISION,
            "resume": session["resume"],
        }

    # Purpose: Handle checkpoint for this operation.
    def checkpoint(reason: str, *, quick: bool = False) -> None:
        """Handle checkpoint for this stage of the Interactive Fiction pipeline."""
        nonlocal major_view_revision
        checkpoint_started = time.monotonic()
        checkpoint_phases: dict[str, float] = {}

        # Purpose: Handle checkpoint phase for this operation.
        def _checkpoint_phase(name: str, started: float) -> float:
            """Handle checkpoint phase for this stage of the Interactive Fiction pipeline."""
            now = time.monotonic()
            checkpoint_phases[name] = (now - started) * 1000.0
            return now

        phase_started = checkpoint_started
        existing_visuals_ready = all(path.is_file() for path in (
            _typed_media_path(output_dir / "ifplayer", ".svg"),
            _typed_media_path(output_dir / "ifplayer", ".html"),
            _typed_media_path(output_dir / "ifplayer", ".js"),
        ))
        if reason == "resume" and resumed and existing_visuals_ready:
            print(
                f"[interactive_fiction] resume checkpoint deferred story={graph.get('story_id')} "
                f"reason=existing-durable-checkpoint-and-visuals",
                flush=True,
            )
            return
        # Determine this before expensive semantic/dungeon derivation. v316's
        # no-change test happened after the expensive work, so it could not
        # remove the observed checkpoint stall.
        no_material_fixed_point = (
            reason in {"scheduler_fixed_point", "frontier_exhausted"}
            and existing_visuals_ready
            and int(material_progress_generation) == int(run_start_material_generation)
        )

        # Checkpoint the human-readable graph/session artifacts while traversal
        # is in progress. Frames are visual history; these files are the
        # inspectable current state and must not wait until traversal completes.
        graph["analysis"]["traversal_state_count"] = len(state_by_sig)
        graph["analysis"]["traversal_transition_count"] = len(transition_keys)
        graph["analysis"]["traversal_attempted_action_count"] = len(attempted_keys)
        graph["analysis"]["traversal_failed_action_memory_count"] = len(failed_actions)
        graph["analysis"]["destination_planner_active"] = destination_planner_active
        graph["analysis"]["traversal_mode"] = "pathfinder" if destination_planner_active else "fast"
        graph["analysis"]["attempts_since_last_room"] = max(0, len(attempted_keys) - last_room_discovery_attempt)
        checkpoint_status = "interrupted" if reason == "interrupt" else "running"
        graph["analysis"]["exploration_status"] = checkpoint_status
        session["exploration_status"] = checkpoint_status
        compact_checkpoint = _refresh_resume_manifest()

        # Executable VM/scheduler state is the most important durable artifact.
        # Persist it *before* semantic derivation, Graphviz, thumbnails, or any
        # other expensive presentation work.  If the process is interrupted in
        # those later phases, native resume must still restart from the exact
        # canonical state represented by this checkpoint rather than an older
        # fast manifest.
        _write_json_compact_atomic(fast_resume_path, compact_checkpoint)
        # Keep a second copy beside the VM snapshots.  The Graphs root contains
        # presentation artifacts that can be regenerated or briefly disappear
        # during staging; the native resume contract must survive that.  Startup
        # accepts this backup only when story/runtime identity matches exactly.
        native_resume_backup_path = snapshot_dir / "native_resume.json"
        _write_json_compact_atomic(native_resume_backup_path, compact_checkpoint)
        phase_started = _checkpoint_phase("resume_json", phase_started)

        if quick:
            # A quick checkpoint must preserve restart correctness, not rebuild
            # every semantic/dashboard artifact.  Interrupts persist the raw
            # graph as it already exists in memory; resume compaction only needs
            # the executable scheduler manifest because canonical_graph.json is
            # already durable from the prior run.
            if reason != "resume_recovery_compacted":
                _write_json_atomic(output_dir / "canonical_graph.json", graph)
                phase_started = _checkpoint_phase("canonical_json", phase_started)
            total_ms = (time.monotonic() - checkpoint_started) * 1000.0
            graph["analysis"]["last_checkpoint_ms"] = round(total_ms, 1)
            graph["analysis"]["last_checkpoint_phases_ms"] = {k: round(v, 1) for k, v in checkpoint_phases.items()}
            print(
                f"[interactive_fiction] graph checkpoint story={graph.get('story_id')} reason={reason} "
                f"canonical={output_dir / 'canonical_graph.json'} resume={fast_resume_path} "
                f"quick=True elapsed_ms={total_ms:.1f} phases={graph['analysis']['last_checkpoint_phases_ms']}",
                flush=True,
            )
            return

        # Focused/integration traversal runs may explicitly disable frame and
        # dashboard rendering.  Preserve durable scheduler/checkpoint state, but
        # do not pay the very large semantic/dashboard rebuild cost before the
        # scheduler has executed any gameplay work.  Production update-data uses
        # render_frames=True, so its existing visual cadence is unchanged.
        if not render_frames:
            total_ms = (time.monotonic() - checkpoint_started) * 1000.0
            graph["analysis"]["last_checkpoint_ms"] = round(total_ms, 1)
            graph["analysis"]["last_checkpoint_phases_ms"] = {k: round(v, 1) for k, v in checkpoint_phases.items()}
            print(
                f"[interactive_fiction] graph checkpoint story={graph.get('story_id')} reason={reason} "
                f"visual_refresh=disabled render_frames=False elapsed_ms={total_ms:.1f} "
                f"phases={graph['analysis']['last_checkpoint_phases_ms']}",
                flush=True,
            )
            return

        checkpoint_semantic_full = semantic_graph_view(graph)
        checkpoint_semantic_live = semantic_graph_view(graph, session=session, player_view=True)
        graph["semantic"] = checkpoint_semantic_full
        _refresh_first_class_locations(
            graph, session=session,
            semantic_full=checkpoint_semantic_full, semantic_live=checkpoint_semantic_live,
        )
        checkpoint_location_rows = list(graph.get("locations") or [])
        _refresh_first_class_puzzles(graph)
        graph["dungeon_map"] = derive_dungeon_map(graph)
        phase_started = _checkpoint_phase("derive", phase_started)
        _write_json_atomic(output_dir / "canonical_graph.json", graph)
        phase_started = _checkpoint_phase("canonical_json", phase_started)
        _write_json_atomic(output_dir / "automated_traversal.json", session)
        # Keep traversal_resume.json alongside the full session.  It is a compact
        # executable checkpoint, not disposable scratch state, and startup gives
        # it priority specifically so recovery can avoid parsing/rebuilding the
        # much larger presentation/session artifact.
        phase_started = _checkpoint_phase("session_json", phase_started)
        no_material_visual_change = no_material_fixed_point
        if no_material_visual_change:
            total_ms = (time.monotonic() - checkpoint_started) * 1000.0
            graph["analysis"]["last_checkpoint_ms"] = round(total_ms, 1)
            graph["analysis"]["last_checkpoint_phases_ms"] = {k: round(v, 1) for k, v in checkpoint_phases.items()}
            print(
                f"[interactive_fiction] graph checkpoint story={graph.get('story_id')} reason={reason} "
                f"visual_refresh=skipped-no-material-change elapsed_ms={total_ms:.1f} "
                f"phases={graph['analysis']['last_checkpoint_phases_ms']}",
                flush=True,
            )
            return
        current_ids = _semantic_room_ids_for_session(graph, session)
        command = str(session.get("last_command") or "")
        response = str(session.get("last_response") or "")
        with live_svg_write_lock:
            _write_state_dashboard_svg(
                graph, session, canonical_svg_base,
                _typed_media_path(output_dir / "automated_traversal", ".svg"),
                command=command, response=response,
                semantic_full=checkpoint_semantic_full,
                semantic_live=checkpoint_semantic_live,
                location_rows=checkpoint_location_rows,
            )
            _extract_graph_svg_from_dashboard(
                _typed_media_path(output_dir / "automated_traversal", ".svg"),
                _typed_media_path(output_dir / "ifplayer", ".svg"),
            )
            _publish_ifplayer_static_panels(graph, session, output_dir)
            _write_current_gltf(graph, output_dir)
        phase_started = _checkpoint_phase("dashboard_svg", phase_started)
        session["last_major_render_generation"] = int(material_progress_generation)
        major_view_revision += 1
        _write_ifplayer_html(output_dir, major_revision=major_view_revision, story_title=str(graph.get("title") or "Interactive Fiction"))
        phase_started = _checkpoint_phase("html", phase_started)
        total_ms = (time.monotonic() - checkpoint_started) * 1000.0
        graph["analysis"]["last_checkpoint_ms"] = round(total_ms, 1)
        graph["analysis"]["last_checkpoint_phases_ms"] = {k: round(v, 1) for k, v in checkpoint_phases.items()}
        print(
            f"[interactive_fiction] graph checkpoint story={graph.get('story_id')} reason={reason} "
            f"canonical={output_dir / 'canonical_graph.json'} session={output_dir / 'automated_traversal.json'} "
            f"elapsed_ms={total_ms:.1f} phases={graph['analysis']['last_checkpoint_phases_ms']}",
            flush=True,
        )

    # Restore the traversal scheduler before the first resume checkpoint. The
    # previous implementation checkpointed only VM states/queues and then reset
    # these controls, so Ctrl-C followed by restart replayed already-serviced
    # work and reported discovered rooms from zero.
    scheduler_resume = dict((session.get("resume") or {})) if resumed else {}
    frontier_preferred_pops = int(scheduler_resume.get("frontier_preferred_pops", 0))
    if resumed and resume_kind == "native":
        frontier_age_service_interval = int(scheduler_resume["frontier_age_service_interval"])
        if frontier_age_service_interval < 8:
            raise RuntimeError(
                f"native traversal checkpoint scheduler state is incomplete/corrupt for {graph.get('story_id')}: "
                f"frontier_age_service_interval={frontier_age_service_interval}"
            )
    else:
        frontier_age_service_interval = max(
            8,
            int(os.environ.get("CINTERFORGE_IF_FRONTIER_AGE_SERVICE_INTERVAL", "32")),
        )
    graph["analysis"]["frontier_age_service_interval"] = frontier_age_service_interval

    # Portal-side component scores depend only on which structural rooms have
    # been observed. Cache them across queue pops and invalidate only when that
    # observed-room set changes. This preserves the v250 "stay on the unresolved
    # side of a portal" behavior without rebuilding the entire room graph for
    # every state pop.
    portal_region_cache_observed: frozenset[str] | None = None
    portal_region_scores_cache: dict[str, int] = {}

    # Do not let a large family of state variants in one semantic room monopolize
    # traversal.  This is a scheduling budget, NOT a traversal stop condition:
    # when the budget is spent we service a different room and retain the current
    # room's states for a later revisit.  That preserves puzzle completeness while
    # preventing pathological loops such as thousands of TAKE/GET/state probes in
    # Hall of the Mountain King or In Hall of Mists.
    configured_room_service_budget = max(
        4, int(os.environ.get("CINTERFORGE_IF_ROOM_SERVICE_ATTEMPTS", "8"))
    )
    if resumed and resume_kind == "native":
        saved_room_service_budget = int(scheduler_resume.get("room_service_attempt_budget", configured_room_service_budget))
        if saved_room_service_budget < 1:
            raise RuntimeError(
                f"native traversal checkpoint scheduler state is incomplete/corrupt for {graph.get('story_id')}: "
                f"room_service_attempt_budget={saved_room_service_budget}"
            )
        # Scheduler tuning is not gameplay state.  Old checkpoints carried the
        # former 100-probe budget, which is exactly what allowed one room/capability
        # family to burn minutes before another boundary room got a turn.
        room_service_attempt_budget = min(saved_room_service_budget, configured_room_service_budget)
    else:
        room_service_attempt_budget = configured_room_service_budget
    graph["analysis"]["room_service_attempt_budget"] = room_service_attempt_budget
    serviced_room_key = str(scheduler_resume.get("serviced_room_key") or "")
    serviced_room_capability_key = str(scheduler_resume.get("serviced_room_capability_key") or "")
    if resumed and resume_kind == "native":
        # Resume geographic closure repair can remove stale directional attempt
        # keys after checkpoint validation.  The service baseline is only a
        # scheduler cursor, so it must never remain ahead of the authoritative
        # attempted-key count.
        serviced_room_attempt_start = min(
            len(attempted_keys),
            int(scheduler_resume["serviced_room_attempt_start"]),
        )
    else:
        serviced_room_attempt_start = min(len(attempted_keys), int(scheduler_resume.get("serviced_room_attempt_start", len(attempted_keys))))

    # VM states are intentionally more detailed than exploration progress.  A
    # TAKE/DROP/container permutation can create many signatures in one room
    # without teaching the crawler anything new.  Keep a monotonic material
    # progress generation and use it to suppress equivalent room revisits and
    # repeated visible-object acquisition work.  The generation advances only
    # when gameplay capability/topology genuinely expands.
    material_progress_generation = int(scheduler_resume.get("material_progress_generation", 0))
    run_start_material_generation = int(material_progress_generation)

    # Pathfinding mission state must exist before *any* checkpoint can run.
    # presentation.py defines checkpoint(), and frontier.py can call checkpoint("start")
    # before pathfinding.py executes.  Initializing these closure cells only in
    # pathfinding.py therefore made a fresh run crash while serializing its first
    # native checkpoint (the exact v584 failure: free variable
    # pathfinder_expedition_kind was still unbound).  Restore the persisted
    # mission here with the other scheduler state, before checkpoint is reachable.
    pathfinder_expedition_kind = str(scheduler_resume.get("pathfinder_expedition_kind") or "")
    pathfinder_expedition_target = str(scheduler_resume.get("pathfinder_expedition_target") or "")
    pathfinder_expedition_route: tuple[str, ...] = tuple(
        str(value) for value in (scheduler_resume.get("pathfinder_expedition_route") or [])
        if str(value).strip()
    )
    pathfinder_expedition_source_sig = str(scheduler_resume.get("pathfinder_expedition_source_sig") or "")
    pathfinder_expedition_material_generation = int(
        scheduler_resume.get("pathfinder_expedition_material_generation")
        if scheduler_resume.get("pathfinder_expedition_material_generation") is not None
        else material_progress_generation
    )
    pathfinder_expedition_continuity: dict[str, str] = {
        "expected_room": str(scheduler_resume.get("pathfinder_expedition_expected_room") or "")
    }

    # Once ordinary discovery stops producing material change, commit the
    # scheduler to one strong clue hypothesis instead of continuing broad room
    # service.  The commitment is intentionally bounded: material progress ends
    # it immediately, while a finite attempt budget rotates to the next viable
    # hypothesis so a persuasive-but-wrong clue cannot deadlock the crawl.
    solve_phase_stall_attempts = max(8, int(os.environ.get("CINTERFORGE_IF_SOLVE_PHASE_STALL_ATTEMPTS", "24")))
    solve_phase_attempt_budget = max(6, int(os.environ.get("CINTERFORGE_IF_SOLVE_PHASE_ATTEMPT_BUDGET", "24")))
    material_progress_attempt_start = len(attempted_keys)
    solve_phase_hypothesis_id = ""
    solve_phase_generation = -1
    solve_phase_attempt_start = len(attempted_keys)
    solve_phase_hypothesis_attempt_start = 0
    solve_phase_rotated_ids: set[str] = set()
    # Exact states that produced no executable command for a hypothesis in the
    # current material world are not viable solve-frontier candidates.  Without
    # this cache the objective executor could repeatedly select the same saved
    # state, print "solve executor no action", and starve Agatha while the
    # asynchronous specialists continued to move.
    solve_phase_no_action_states: set[tuple[int, str, str]] = set()
    # A solve owner is not allowed to remain selected while repeatedly producing
    # no executable VM command. Two no-action scheduler cycles are enough to
    # refresh exact semantics once and then rotate/replan generically.
    solve_phase_no_action_streak = 0
    solve_phase_no_action_limit = max(2, int(os.environ.get("CINTERFORGE_IF_SOLVE_NO_ACTION_LIMIT", "2")))
    graph.setdefault("analysis", {})["solve_phase_stall_attempts"] = solve_phase_stall_attempts
    graph["analysis"]["solve_phase_attempt_budget"] = solve_phase_attempt_budget
    graph["analysis"]["solve_phase"] = {
        "active": False,
        "reason": "scheduler_initialized",
        "generation": int(material_progress_generation),
        "attempts_since_material_progress": 0,
    }

    # `checkpoint()` serializes material room progress.  v326 invoked the new
    # destructive resume-compaction checkpoint before the older, later
    # material-room initialization block had executed, leaving this closure cell
    # unbound and raising NameError.  Native checkpoints already persist the
    # authoritative set, so initialize it here with the other material-progress
    # bookkeeping before any resume checkpoint can run.  Non-native/new crawls
    # fill the set from runnable states after `_frontier_room_key` is available.
    saved_material_rooms = {
        str(v) for v in scheduler_resume.get("material_rooms_seen", []) if str(v)
    }
    structural_room_ids_for_material_progress = {
        str(node.get("id") or "").strip()
        for node in graph.get("nodes", [])
        if node.get("type") == "object"
        and node.get("semantic_role") == "room"
        and str(node.get("id") or "").strip()
    }
    if structural_room_ids_for_material_progress:
        # Repair v578-and-earlier checkpoints that accidentally persisted
        # transient ``state:<signature>`` scheduler keys as discovered rooms.
        # Only exact structural room IDs are durable material geography.
        material_rooms_seen: set[str] = {
            key for key in saved_material_rooms
            if key.startswith("static:")
            and key.split(":", 1)[1] in structural_room_ids_for_material_progress
        }
    else:
        material_rooms_seen = set(saved_material_rooms)
    if resumed and resume_kind == "native":
        # Material room discovery is monotonic across the traversal lifetime.
        # Some v332/v333 checkpoints serialized only the bounded executable
        # recovery pool's room set (13 for CCA) even though canonical_graph.json
        # still contained 108 observed structural rooms.  Rehydrate the scheduler
        # metric from that durable canonical evidence before the destructive resume
        # checkpoint so progress/accounting cannot move backwards on restart.
        material_rooms_seen.update(
            f"static:{room_id}" for room_id in _observed_static_room_ids(graph) if room_id
        )
    saved_material_inventory = {
        _normalized_object_name(str(name))
        for name in scheduler_resume.get("material_inventory_seen", [])
        if _normalized_object_name(str(name))
    }
    if resumed and resume_kind == "native":
        material_inventory_seen: set[str] = saved_material_inventory
    else:
        material_inventory_seen = saved_material_inventory or {
            _normalized_object_name(name)
            for state in state_by_sig.values()
            for name in _inventory_names(state)
            if _normalized_object_name(name)
        }
    # Purpose: Fingerprint *functional* portable puzzle capability, not every carried noun.
'''
