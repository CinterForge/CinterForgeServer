# =============================================================================
# CINTERFORGE IF TRAVERSAL COMPONENT
# Continuous pathfinder workers, executable-route gates, canonical motion scheduling.
# Loaded by engine/traversal.py into the shared engine namespace.
# =============================================================================

SOURCE = r'''    def _log_worker_lane(worker_kind: str, generation: int, material_generation: int, target_count: int, advice: dict[str, Any]) -> None:
        """Suppress per-lane planner chatter; meaningful worker motion is logged by specialists.

        Seven concurrent lane messages per planner refresh overwhelmed the terminal
        and obscured traversal progress.  The generation heartbeat above remains,
        while specialist deployment/route/material-progress logs still report real
        runtime activity immediately.
        """
        return

    pathfinder_worker_advice: dict[str, dict[str, Any]] = {}
    pathfinder_advice: dict[str, Any] = {
        "generation": 0, "material_generation": -1, "signature": "", "fallback": False,
        "geographic": False, "score": (),
    }
    pathfinder_snapshot_generation = 0

    # Purpose: Handle pathfinder retry facets for this operation.
    def _pathfinder_retry_facets(
        source_sig_value: str, action_value: str, kind_value: str,
        target_value: str, route_value: tuple[str, ...] | list[str],
    ) -> tuple[str, ...]:
        """Handle pathfinder retry facets for this stage of the Interactive Fiction pipeline."""
        source_sig_value = str(source_sig_value or "")
        action_value = str(action_value or "").strip()
        kind_value = str(kind_value or "").strip()
        target_value = str(target_value or "").strip()
        prefix = tuple(str(v or "").strip() for v in route_value if str(v or "").strip())[:PATHFINDER_RETRY_PREFIX_LENGTH]
        facets: list[str] = []
        if source_sig_value and action_value:
            facets.append(f"action|{source_sig_value}|{action_value}")
        if source_sig_value and kind_value and target_value:
            facets.append(f"target|{source_sig_value}|{kind_value}|{target_value}")
        if source_sig_value and prefix:
            facets.append(f"route|{source_sig_value}|{'/'.join(prefix)}")
        return tuple(facets)

    # Purpose: Handle pathfinder retry penalty from for this operation.
    def _pathfinder_retry_penalty_from(
        history: dict[str, int], source_sig_value: str, action_value: str,
        kind_value: str, target_value: str, route_value: tuple[str, ...] | list[str],
    ) -> int:
        """Handle pathfinder retry penalty from for this stage of the Interactive Fiction pipeline."""
        facets = _pathfinder_retry_facets(
            source_sig_value, action_value, kind_value, target_value, route_value
        )
        weights = (4, 2, 3)
        return sum(int(history.get(key, 0)) * weights[index] for index, key in enumerate(facets))

    # Purpose: Return whether this exact semantic proposition is exhausted for the current material world.
    def _pathfinder_target_exhausted(
        history: dict[str, int], source_sig_value: str, kind_value: str, target_value: str,
    ) -> bool:
        """Return whether this exact semantic proposition is exhausted for the current material world.

        Material progress clears retry history, so this is automatically reopened
        by inventory/world/location capability changes.  Until then, two fully
        completed no-progress expeditions are enough evidence to stop selecting
        the identical source/kind/target proposition and let another obligation
        win arbitration.
        """
        source_sig_value = str(source_sig_value or "")
        kind_value = str(kind_value or "")
        target_value = str(target_value or "")
        if not source_sig_value or not kind_value or not target_value:
            return False
        key = f"target|{source_sig_value}|{kind_value}|{target_value}"
        limit = max(1, int(os.environ.get("CINTERFORGE_IF_PATHFINDER_TARGET_NO_PROGRESS_LIMIT", "2")))
        return int(history.get(key, 0)) >= limit

    # Purpose: Handle pathfinder retry jitter for this operation.
    def _pathfinder_retry_jitter(
        nonce_value: int, source_sig_value: str, action_value: str, kind_value: str,
        target_value: str, route_value: tuple[str, ...] | list[str],
    ) -> int:
        # Deterministic per controller nonce: reproducible for debugging, but a
        # no-progress retry changes the tie-break instead of replaying lexical
        # ordering forever. This is intentionally tiny and never outranks class,
        # retry penalty, or route distance.
        """Handle pathfinder retry jitter for this stage of the Interactive Fiction pipeline."""
        payload = "|".join((
            str(int(nonce_value)), str(source_sig_value or ""), str(action_value or ""),
            str(kind_value or ""), str(target_value or ""),
            "/".join(str(v or "") for v in route_value),
        ))
        return int(hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8], 16)

    # Purpose: Record pathfinder retry.
    def _record_pathfinder_retry(
        source_sig_value: str, action_value: str, kind_value: str,
        target_value: str, route_value: tuple[str, ...] | list[str], *, outcome: str,
    ) -> None:
        """Handle record pathfinder retry for this stage of the Interactive Fiction pipeline."""
        nonlocal pathfinder_retry_nonce
        facets = _pathfinder_retry_facets(
            source_sig_value, action_value, kind_value, target_value, route_value
        )
        if not facets:
            return
        # A transit leg is not proof that the semantic target itself was a bad
        # goal.  Penalize exact action/route reuse on each committed leg, but
        # accumulate target debt only when an expedition actually completes
        # without material progress (or times out).  This distinction prevents
        # shared transport prefixes from prematurely poisoning every deeper goal.
        outcome_value = str(outcome or "")
        for key in facets:
            if key.startswith("target|") and outcome_value not in {"goal_no_progress", "timeout"}:
                continue
            pathfinder_retry_history[key] = min(255, int(pathfinder_retry_history.get(key, 0)) + 1)
        pathfinder_retry_nonce += 1
        if len(pathfinder_retry_history) > PATHFINDER_RETRY_MEMORY_MAX * 2:
            keep = sorted(
                pathfinder_retry_history.items(),
                key=lambda item: (-int(item[1]), str(item[0])),
            )[:PATHFINDER_RETRY_MEMORY_MAX]
            pathfinder_retry_history.clear()
            pathfinder_retry_history.update(keep)
        analysis = graph.setdefault("analysis", {})
        analysis["pathfinder_retry_memory_entries"] = len(pathfinder_retry_history)
        analysis["pathfinder_retry_nonce"] = int(pathfinder_retry_nonce)
        analysis["pathfinder_retry_last_outcome"] = str(outcome or "")

    # Purpose: Publish the latest executable frontier without blocking on planning.
    def _publish_pathfinder_snapshot() -> None:
        """Publish the latest executable frontier without blocking on planning."""
        nonlocal pathfinder_snapshot_generation
        candidates: list[tuple[str, bool, int, int, int, int]] = []
        seen: set[str] = set()
        ordered: list[tuple[str, bool]] = []
        if resume_pending_active_sig:
            ordered.append((str(resume_pending_active_sig), bool(resume_pending_active_fallback)))
        ordered.extend((str(value), False) for value in list(queue))
        ordered.extend((str(value), True) for value in list(fallback_queue))
        for candidate_sig, candidate_fallback in ordered:
            if not candidate_sig or candidate_sig in seen:
                continue
            seen.add(candidate_sig)
            state = state_by_sig.get(candidate_sig)
            if not state:
                continue
            unresolved = int(_state_unresolved_direction_work(candidate_sig))
            structural = int(_state_unvisited_structural_work(candidate_sig))
            depth = len(state.get("path", []))
            inventory_count = len(_inventory_names(state))
            # v352: publish the exact compiled geographic commands with the
            # immutable planner snapshot.  This lets the dedicated pathfinder
            # lane launch real VM probes instead of merely recommending a state
            # back to the foreground scheduler.
            geographic_actions = tuple(
                direction for direction in _unvisited_structural_direction_obligations(graph, state)
                if (str(state.get("id") or ""), direction) not in attempted_keys
            )
            candidates.append((
                candidate_sig, bool(candidate_fallback), unresolved, structural,
                int(depth), int(inventory_count), geographic_actions,
            ))
        # Do not advance the worker generation merely because the authoritative
        # loop republishes planner state.  A generation identifies an immutable
        # planning problem, not a polling tick.  The actual generation is advanced
        # below only when the planner-relevant payload changes.  Otherwise a fast
        # foreground loop can continuously make perfectly good specialist answers
        # stale before they are eligible for arbitration.
        # v355: the planner owns continuous navigation, including the lowest-priority
        # wandering behavior.  Publish an immutable proven-room graph plus the live
        # player room and target classes.  The worker can then produce a real next
        # movement command instead of merely ranking a saved recovery anchor.
        live_sig = _current_live_state_signature()
        live_state = state_by_sig.get(live_sig) if live_sig else None
        live_room = str((live_state or {}).get("structural_room_id") or "")
        if live_state and not live_room:
            static_live_room = _static_room_for_probe(graph, live_state)
            live_room = str((static_live_room or {}).get("id") or "")

        proven_adjacency_rows: list[tuple[str, str, str]] = []
        proven_adjacency_seen: set[tuple[str, str, str]] = set()
        # Workers may use the compiled structural map as a *planning hypothesis*
        # after proven navigation is dry.  The authoritative player still validates
        # every first step in the real VM, so this expands planning without turning
        # static structure into runtime truth.
        structural_adjacency_rows: list[tuple[str, str, str]] = []
        structural_adjacency_seen: set[tuple[str, str, str]] = set()

        # Purpose: Handle remember pathfinder adjacency for this operation.
        def _remember_pathfinder_adjacency(src: str, dst: str, command: str) -> None:
            """Handle remember pathfinder adjacency for this stage of the Interactive Fiction pipeline."""
            src = str(src or "").strip()
            dst = str(dst or "").strip()
            command = re.sub(r"\s+", " ", str(command or "")).strip()
            row = (src, dst, command)
            if not src or not dst or not command or row in proven_adjacency_seen:
                return
            proven_adjacency_seen.add(row)
            proven_adjacency_rows.append(row)

        # Purpose: Handle remember structural pathfinder adjacency for this operation.
        def _remember_structural_pathfinder_adjacency(src: str, dst: str, command: str) -> None:
            """Handle remember structural pathfinder adjacency for this stage of the Interactive Fiction pipeline."""
            src = str(src or "").strip()
            dst = str(dst or "").strip()
            command = re.sub(r"\s+", " ", str(command or "")).strip()
            row = (src, dst, command)
            if not src or not dst or not command or row in structural_adjacency_seen:
                return
            structural_adjacency_seen.add(row)
            structural_adjacency_rows.append(row)

        # Runtime-proven routes remain the strongest evidence because they record
        # movement we have actually reproduced in the interpreter.
        for rec in graph.get("analysis", {}).get("proven_room_routes", []) or []:
            _remember_pathfinder_adjacency(
                str(rec.get("from") or ""),
                str(rec.get("to") or ""),
                str(rec.get("command") or ""),
            )

        # Dry-frontier recalculation must not depend on an old save-state route
        # ledger.  The canonical graph already contains verified structural exits
        # learned during this run, so publish those confirmed edges to the same
        # in-memory pathfinder adjacency.  This gives semantic hydration a useful
        # connected map to characters/devices/object rooms without reviving any
        # historical VM snapshots or touching disk.
        for edge in graph.get("edges", []) or []:
            edge_type = str(edge.get("type") or "")
            if edge_type not in {"structural_exit", "structural_dynamic_exit"}:
                continue
            if edge_type == "structural_dynamic_exit" and not bool(edge.get("resolved")):
                continue
            if _structural_exit_status(graph, edge) != "verified":
                continue
            _remember_pathfinder_adjacency(
                str(edge.get("from") or ""),
                str(edge.get("to") or ""),
                str(edge.get("action") or ""),
            )

        # Build a broader structural routing graph for the specialized fallback
        # workers.  Runtime-unconfirmed edges stay excluded after their bounded
        # direct attempts, and unresolved dynamic exits are not routable.
        for edge in graph.get("edges", []) or []:
            edge_type = str(edge.get("type") or "")
            if edge_type not in {"structural_exit", "structural_dynamic_exit"}:
                continue
            if edge_type == "structural_dynamic_exit" and not bool(edge.get("resolved")):
                continue
            if _structural_exit_status(graph, edge) == "runtime_unconfirmed":
                continue
            destination_id = str(edge.get("to") or "").strip()
            if destination_id and is_guarded_orphan_room(graph, destination_id):
                continue
            _remember_structural_pathfinder_adjacency(
                str(edge.get("from") or ""), destination_id, str(edge.get("action") or "")
            )

        geographic_target_rooms: set[str] = set()
        for candidate_sig, _candidate_fallback, unresolved, structural, _depth, _inventory_count, _actions in candidates:
            if int(unresolved) + int(structural) <= 0:
                continue
            candidate_state = state_by_sig.get(str(candidate_sig))
            if not candidate_state:
                continue
            room_id = str(candidate_state.get("structural_room_id") or "")
            if not room_id:
                static_room = _static_room_for_probe(graph, candidate_state)
                room_id = str((static_room or {}).get("id") or "")
            if room_id:
                geographic_target_rooms.add(room_id)

        # The material-anchor controller must not depend on old VM snapshots to
        # tell it where useful work exists.  Reconstruct geographic destinations
        # directly from the canonical graph every time we publish planner state.
        # This is the human-play model: one current save, many remembered goals.
        observed_rooms = _observed_static_room_ids(graph)
        for edge in graph.get("edges", []) or []:
            edge_type = str(edge.get("type") or "")
            if edge_type not in {"structural_exit", "structural_dynamic_exit"}:
                continue
            source_room = str(edge.get("from") or "").strip()
            target_room = str(edge.get("to") or "").strip()
            if not source_room:
                continue
            if edge_type == "structural_dynamic_exit":
                if not edge.get("resolved"):
                    geographic_target_rooms.add(source_room)
                continue
            if (
                target_room
                and target_room not in observed_rooms
                and not is_guarded_orphan_room(graph, target_room)
                and _structural_exit_status(graph, edge) != "runtime_unconfirmed"
            ):
                geographic_target_rooms.add(source_room)

        # Lowest-priority pathfinder hydration targets.  These are not a second
        # movement controller: they are ordinary destinations injected into the
        # same planner only when productive geographic targets are dry.  Character
        # targets come first because inventory cycling/give/show interaction can
        # change world state; device/mechanism targets come second because switches,
        # doors, machines, vehicles and other manipulable fixtures can also unlock
        # new geography.
        hydration_character_rooms: set[str] = set()
        hydration_device_rooms: set[str] = set()
        hydration_object_rooms: set[str] = set()

        # Purpose: Add hydration room.
        def _add_hydration_room(role: str, room_id: str) -> None:
            """Handle add hydration room for this stage of the Interactive Fiction pipeline."""
            room_id = str(room_id or "").strip()
            if not room_id:
                return
            role = str(role or "").strip().casefold()
            if role == "character":
                hydration_character_rooms.add(room_id)
            elif role in {"device", "portal", "portal_candidate", "vehicle"}:
                hydration_device_rooms.add(room_id)
            else:
                hydration_object_rooms.add(room_id)

        if live_state:
            logistics = _ensure_logistics(graph, live_state)
            for rec in (logistics.get("items", {}) or {}).values():
                _add_hydration_room(
                    str(rec.get("semantic_role") or ""),
                    str(rec.get("last_observed_room_id") or rec.get("location_room_id") or ""),
                )
        found_object_keys = _found_object_ledger_keys(graph)
        for node in graph.get("nodes", []) or []:
            if node.get("type") != "object":
                continue
            role = str(node.get("semantic_role") or "").strip().casefold()
            tags = {str(v).strip().casefold() for v in node.get("semantic_tags", []) or []}
            room = _structural_room_ancestor(graph, node)
            room_id = str((room or {}).get("id") or "").strip()
            if not room_id:
                continue

            zid = str(node.get("z_object_id") or node.get("object_id") or "").strip()
            if zid:
                already_found = f"z:{zid}" in found_object_keys
            else:
                normalized_name = _normalized_object_name(str(node.get("name") or "")).casefold()
                already_found = bool(normalized_name and f"name:{normalized_name}" in found_object_keys)

            # Characters and mechanisms remain useful semantic destinations even
            # after first observation because interacting with them can change the
            # world. Ordinary objects only remain goals until discovery/acquisition
            # has satisfied their ledger entry.
            effective_role = "device" if "device" in tags and role != "character" else role
            if effective_role in {"character", "device", "portal", "portal_candidate", "vehicle"}:
                _add_hydration_room(effective_role, room_id)
            elif not already_found:
                hydration_object_rooms.add(room_id)

        live_geographic_actions = tuple(
            direction for direction in (_unvisited_structural_direction_obligations(graph, live_state) if live_state else [])
            if (str((live_state or {}).get("id") or ""), direction) not in attempted_keys
        )

        # Route planning is always rooted at canonical Agatha. Historical saves
        # remain knowledge/recovery/speculation infrastructure, but they are not
        # alternate geographic origins for the authoritative actor.  Letting a
        # worker choose a shorter historical source caused exactly the stale-route
        # loop the ownership refactor is meant to eliminate: advice was valid for
        # an old VM state, then rejected when canonical execution correctly refused
        # to leave Agatha's current save.  All accumulated graph/specialist edges
        # remain available below as *knowledge* while the route origin stays singular.
        navigation_sources: list[tuple[str, str, int, tuple[str, ...]]] = []
        if live_sig and live_state and live_room:
            navigation_sources.append((
                str(live_sig), str(live_room), len(live_state.get("path", []) or []),
                tuple(_inventory_names(live_state)),
            ))
        specialist_evidence_rows = _current_specialist_evidence()
        # Specialist route knowledge is persisted in Agatha's learning ledger as
        # well as held in the live expedition blackboard.  Rehydrate active route
        # learnings here so canonical validation debt survives a process restart;
        # otherwise a newly restarted Agatha could forget an entire area that the
        # specialists had already scouted in the previous process.
        live_specialist_keys = {
            (
                str(row.get("worker") or ""), str(row.get("kind") or ""),
                str(row.get("room_id") or ""),
                re.sub(r"\s+", " ", str(row.get("action") or "")).strip(),
                str(row.get("to_room") or ""),
            )
            for row in specialist_evidence_rows
        }
        for learning in learning_store.snapshot().get("learnings") or []:
            if bool(learning.get("deleted")) or str(learning.get("status") or "active") != "active":
                continue
            learning_kind = str(learning.get("kind") or "")
            if learning_kind not in {"specialist_runtime_edge", "specialist_service_success"}:
                continue
            context = dict(learning.get("context") or {})
            hydrated_row = {
                "worker": str(learning.get("source") or ""),
                "kind": learning_kind.removeprefix("specialist_"),
                "room_id": str(context.get("room_id") or ""),
                "action": re.sub(r"\s+", " ", str(context.get("action") or "")).strip(),
                "to_room": str(context.get("to_room") or ""),
                "prerequisites": dict(context.get("prerequisites") or {}),
                "count": int(learning.get("count") or 1),
                "last_seen": 0.0,
                "persisted_learning_id": str(learning.get("id") or ""),
            }
            hydrated_key = (
                hydrated_row["worker"], hydrated_row["kind"], hydrated_row["room_id"],
                hydrated_row["action"], hydrated_row["to_room"],
            )
            if hydrated_row["room_id"] and hydrated_row["action"] and hydrated_key not in live_specialist_keys:
                specialist_evidence_rows.append(hydrated_row)
                live_specialist_keys.add(hydrated_key)
        specialist_advisory_edges = tuple(
            (str(row.get("room_id") or ""), str(row.get("to_room") or ""), str(row.get("action") or ""))
            for row in specialist_evidence_rows
            if str(row.get("kind") or "") in {"runtime_edge", "service_success"}
            and str(row.get("room_id") or "") and str(row.get("to_room") or "") and str(row.get("action") or "")
        )
        # A specialist-discovered destination that Agatha has never personally
        # entered is not merely advisory semantic context: it is canonical
        # validation debt.  Publish those destinations separately so one dedicated
        # planner lane can outrank ordinary geography/hydration until Agatha has
        # replayed a route into the newly scouted territory herself.  The route may
        # use specialist runtime edges as hypotheses, but every VM command is still
        # executed and validated on Agatha's authoritative save stream.
        specialist_validation_targets = tuple(sorted({
            str(row.get("to_room") or "")
            for row in specialist_evidence_rows
            if str(row.get("kind") or "") == "runtime_edge"
            and str(row.get("room_id") or "")
            and str(row.get("to_room") or "")
            and str(row.get("action") or "")
            and str(row.get("to_room") or "") not in observed_rooms
            and not is_guarded_orphan_room(graph, str(row.get("to_room") or ""))
        }))
        specialist_evidence_rooms = tuple(sorted({
            str(row.get("room_id") or "")
            for row in specialist_evidence_rows
            if str(row.get("kind") or "") == "service_success" and str(row.get("room_id") or "")
        }))
        specialist_prerequisites_by_room: dict[str, set[str]] = {}
        for row in specialist_evidence_rows:
            room_key = str(row.get("room_id") or "")
            prereq_inventory = list((row.get("prerequisites") or {}).get("inventory") or ())
            if room_key and prereq_inventory:
                specialist_prerequisites_by_room.setdefault(room_key, set()).update(
                    _normalized_object_name(item) for item in prereq_inventory if _normalized_object_name(item)
                )
        snapshot_payload = {
            "material_generation": int(material_progress_generation),
            "material_anchor_signature": str(material_anchor_signature or live_sig or ""),
            "candidates": tuple(candidates),
            "structural_debt": int(_actionable_structural_debt_count()),
            "live_signature": str(live_sig or ""),
            "live_room": live_room,
            "live_geographic_actions": live_geographic_actions,
            "navigation_sources": tuple(navigation_sources),
            "proven_adjacency": tuple(proven_adjacency_rows),
            "structural_adjacency": tuple(structural_adjacency_rows),
            # Advisory only: specialists have demonstrated these transitions on
            # private VM states. Agatha may route toward/replay them, but they do
            # not become proven/canonical until her own runtime confirms them.
            "specialist_advisory_edges": specialist_advisory_edges,
            "specialist_validation_targets": specialist_validation_targets,
            "specialist_evidence_rooms": specialist_evidence_rooms,
            "specialist_prerequisites_by_room": tuple(
                (room_id, tuple(sorted(items)))
                for room_id, items in sorted(specialist_prerequisites_by_room.items())
            ),
            "geographic_target_rooms": tuple(sorted(geographic_target_rooms)),
            "hydration_character_rooms": tuple(sorted(hydration_character_rooms)),
            "hydration_device_rooms": tuple(sorted(hydration_device_rooms)),
            "hydration_object_rooms": tuple(sorted(hydration_object_rooms)),
            "suppressed_live_actions": tuple(
                sorted(
                    action for (suppressed_sig, action), until in list(pathfinder_transit_suppressed_until.items())
                    if suppressed_sig == str(live_sig or "") and float(until) > time.monotonic()
                )
            ),
            "retry_history": tuple(sorted((str(key), int(count)) for key, count in pathfinder_retry_history.items())),
            "retry_nonce": int(pathfinder_retry_nonce),
        }
        with pathfinder_lock:
            current_payload = {
                key: value for key, value in pathfinder_snapshot.items()
                if key != "generation"
            }
            if current_payload == snapshot_payload:
                # Identical planning problem: preserve both generation identity and
                # any specialist advice already published for it.  In particular,
                # `_schedule_pathfinder_continuous_motion()` may call this while no
                # worker has answered yet; invalidating the generation there created
                # the v372/v373 dry-spin where workers could never win the race.
                return
            pathfinder_snapshot_generation += 1
            snapshot = {
                "generation": int(pathfinder_snapshot_generation),
                **snapshot_payload,
            }
            pathfinder_snapshot.clear()
            pathfinder_snapshot.update(snapshot)
        _log_worker_generation(snapshot_payload)
        pathfinder_ready.clear()
        for worker_wake in pathfinder_worker_wakes.values():
            worker_wake.set()

    # Purpose: Plan one fallback family from the shared definitive restore snapshot.
    def _continuous_pathfinder_worker(worker_kind: str) -> None:
        """Plan one fallback family from the shared definitive restore snapshot.

        These workers never mutate traversal state and never touch checkpoint
        files.  They only publish advice tagged with both snapshot generation and
        material generation.  When material progress advances, every result from
        the old generation becomes stale immediately -- equivalent to tearing the
        old workers down and restarting their reasoning from the new definitive
        restore, without paying thread/process construction overhead.
        """
        last_generation = -1
        wake = pathfinder_worker_wakes[worker_kind]
        while not pathfinder_stop.is_set():
            wake.wait(0.05)
            wake.clear()
            if pathfinder_stop.is_set():
                break
            with pathfinder_lock:
                snapshot = dict(pathfinder_snapshot)
            generation = int(snapshot.get("generation") or 0)
            material_generation = int(snapshot.get("material_generation") or 0)
            if generation == last_generation:
                continue
            last_generation = generation

            rows = list(snapshot.get("candidates") or ())
            structural_debt = int(snapshot.get("structural_debt") or 0)
            live_sig = str(snapshot.get("live_signature") or "")
            live_room = str(snapshot.get("live_room") or "")
            live_geo = tuple(snapshot.get("live_geographic_actions") or ())
            suppressed_live_actions = {str(v) for v in snapshot.get("suppressed_live_actions") or ()}
            retry_history = {str(key): int(count) for key, count in snapshot.get("retry_history") or ()}
            retry_nonce = int(snapshot.get("retry_nonce") or 0)
            navigation_sources = [
                (str(source_sig), str(source_room), int(source_depth), tuple(str(v) for v in source_inventory))
                for source_sig, source_room, source_depth, source_inventory in snapshot.get("navigation_sources") or ()
                if str(source_sig) and str(source_room)
            ]
            if live_sig and live_room and not any(row[0] == live_sig for row in navigation_sources):
                navigation_sources.insert(0, (
                    live_sig, live_room, 0, tuple(_inventory_names(state_by_sig.get(live_sig) or {}))
                ))
            specialist_prerequisites_by_room = {
                str(room_id): {str(item) for item in items}
                for room_id, items in snapshot.get("specialist_prerequisites_by_room") or ()
            }

            adjacency: dict[str, list[tuple[str, str]]] = {}
            for src, dst, command in snapshot.get("proven_adjacency") or ():
                adjacency.setdefault(str(src), []).append((str(dst), str(command)))
            structural_adjacency: dict[str, list[tuple[str, str]]] = {
                key: list(value) for key, value in adjacency.items()
            }
            for src, dst, command in snapshot.get("structural_adjacency") or ():
                row = (str(dst), str(command))
                bucket = structural_adjacency.setdefault(str(src), [])
                if row not in bucket:
                    bucket.append(row)
            for src, dst, command in snapshot.get("specialist_advisory_edges") or ():
                row = (str(dst), str(command))
                bucket = structural_adjacency.setdefault(str(src), [])
                if row not in bucket:
                    bucket.append(row)

            advice: dict[str, Any] = {
                "generation": generation,
                "material_generation": material_generation,
                "worker_kind": worker_kind,
                "signature": "",
                "fallback": False,
                "geographic": False,
                "score": (),
                "live_signature": live_sig,
                "navigation_action": "",
                "navigation_route": (),
                "navigation_kind": "",
                "navigation_target": "",
                "local_service": False,
            }

            # Specialist validation is a first-class canonical debt lane.  Its
            # targets are rooms privately reached by a specialist but never entered
            # by Agatha.  It deliberately runs before ordinary geography so newly
            # scouted territory cannot sit indefinitely in the learning store.
            if worker_kind == "specialist_validation":
                ranked_validation: list[tuple[Any, ...]] = []
                for source_sig_value, source_room_value, source_depth, source_inventory in navigation_sources:
                    for target_value in snapshot.get("specialist_validation_targets") or ():
                        target = str(target_value)
                        if not target or target == source_room_value:
                            continue
                        kind_name = "hydrated_specialist_validation_target"
                        if _pathfinder_target_exhausted(
                            retry_history, source_sig_value, kind_name, target
                        ):
                            continue
                        # Prefer canonically proven routing, then allow the private
                        # specialist edges as hypotheses for the unknown final legs.
                        # Authoritative probe_action validates every command before
                        # canonical state changes, so no specialist save/state leaks.
                        route = bfs_actions(source_room_value, target, adjacency)
                        if not route:
                            route = bfs_actions(source_room_value, target, structural_adjacency)
                        if not route:
                            continue
                        action = str(route[0])
                        if source_sig_value == live_sig and action in suppressed_live_actions:
                            continue
                        penalty = _pathfinder_retry_penalty_from(
                            retry_history, source_sig_value, action, kind_name, target, route
                        )
                        live_rank = 0 if source_sig_value == live_sig else 1
                        jitter = _pathfinder_retry_jitter(
                            retry_nonce + pathfinder_worker_kinds.index(worker_kind) * 17,
                            source_sig_value, action, kind_name, target, route
                        )
                        ranked_validation.append((
                            penalty, len(route), live_rank, source_depth, jitter,
                            target, source_sig_value, list(route),
                        ))
                if ranked_validation:
                    ranked_validation.sort(key=lambda row: row[:-1])
                    target = str(ranked_validation[0][-3])
                    source_sig_value = str(ranked_validation[0][-2])
                    route = list(ranked_validation[0][-1])
                    advice.update({
                        "live_signature": source_sig_value,
                        "navigation_action": str(route[0]),
                        "navigation_route": tuple(route),
                        "navigation_kind": "hydrated_specialist_validation_target",
                        "navigation_target": target,
                    })

            # Geography worker also performs the old saved-frontier ranking and
            # geographic VM prefetch.  The semantic workers intentionally do not:
            # they are independent fallback hypotheses, not competing schedulers.
            elif worker_kind == "geography":
                best = None
                for row in rows:
                    candidate_sig, candidate_fallback, unresolved, structural, depth, inventory_count, geographic_actions = row
                    geographic = int(unresolved) + int(structural)
                    score = (
                        0 if geographic > 0 else (1 if structural_debt > 0 else 2),
                        1 if candidate_fallback else 0,
                        -int(geographic),
                        int(depth),
                        -int(inventory_count),
                        0,
                    )
                    if best is None or score < best[0]:
                        best = (score, row)
                if best is not None:
                    score, row = best
                    candidate_sig, candidate_fallback, unresolved, structural, _depth, _inventory_count, geographic_actions = row
                    advice.update({
                        "signature": str(candidate_sig),
                        "fallback": bool(candidate_fallback),
                        "geographic": bool(geographic_actions),
                        "actions": tuple(geographic_actions),
                        "score": tuple(score),
                    })
                    source_state = state_by_sig.get(str(candidate_sig))
                    if source_state and geographic_actions:
                        launched = 0
                        for geographic_action in geographic_actions[:GAMEPLAY_PROBE_PER_STATE_PREFETCH]:
                            if _submit_gameplay_probe(
                                source_state, str(candidate_sig), str(geographic_action), force_geographic=True
                            ) is not None:
                                launched += 1
                        if launched:
                            advice["launched"] = launched

                if live_sig and live_room and live_geo:
                    ranked_live_geo: list[tuple[int, int, str]] = []
                    for candidate_action in live_geo:
                        candidate_action = str(candidate_action)
                        if candidate_action in suppressed_live_actions:
                            continue
                        candidate_route = [candidate_action]
                        penalty = _pathfinder_retry_penalty_from(
                            retry_history, live_sig, candidate_action, "live_geography", live_room, candidate_route
                        )
                        jitter = _pathfinder_retry_jitter(
                            retry_nonce, live_sig, candidate_action, "live_geography", live_room, candidate_route
                        )
                        ranked_live_geo.append((penalty, jitter, candidate_action))
                    if ranked_live_geo:
                        ranked_live_geo.sort(key=lambda row: (row[0], row[1], row[2]))
                        _penalty, _jitter, action = ranked_live_geo[0]
                        # A one-step live geography obligation is not a mission
                        # *to the room Agatha already occupies*.  Encoding the
                        # current room as target leaves an empty route after the
                        # first leg and can re-arm forever (observed in Zork II
                        # at Shallow Ford).  When compiled/replay topology proves
                        # one destination for this action, record that destination;
                        # otherwise leave target empty and treat the command as a
                        # local frontier edge obligation.
                        live_destinations = {
                            str(dst) for dst, command in structural_adjacency.get(live_room, [])
                            if str(command).casefold().strip() == action.casefold().strip()
                        }
                        navigation_target = (
                            next(iter(live_destinations)) if len(live_destinations) == 1 else ""
                        )
                        advice.update({
                            "navigation_action": action,
                            "navigation_route": (action,),
                            "navigation_kind": "live_geography",
                            "navigation_target": navigation_target,
                        })
                elif navigation_sources:
                    ranked_routes: list[tuple[int, int, int, int, str, str, list[str]]] = []
                    for source_sig_value, source_room_value, source_depth, source_inventory in navigation_sources:
                        for target_value in snapshot.get("geographic_target_rooms") or ():
                            target = str(target_value)
                            if not target or target == source_room_value:
                                continue
                            if _pathfinder_target_exhausted(
                                retry_history, source_sig_value, "geographic_target", target
                            ):
                                continue
                            route = bfs_actions(source_room_value, target, adjacency)
                            if not route:
                                route = bfs_actions(source_room_value, target, structural_adjacency)
                            if not route:
                                continue
                            action = str(route[0])
                            if source_sig_value == live_sig and action in suppressed_live_actions:
                                continue
                            penalty = _pathfinder_retry_penalty_from(
                                retry_history, source_sig_value, action, "geographic_target", target, route
                            )
                            jitter = _pathfinder_retry_jitter(
                                retry_nonce, source_sig_value, action, "geographic_target", target, route
                            )
                            ranked_routes.append((
                                penalty, len(route), 0 if source_sig_value == live_sig else 1,
                                source_depth, jitter, target, source_sig_value, list(route),
                            ))
                    if ranked_routes:
                        ranked_routes.sort(key=lambda row: (row[0], row[1], row[2], row[3], row[4], row[5], row[6]))
                        _penalty, _distance, _live_rank, _depth, _jitter, target, source_sig_value, route = ranked_routes[0]
                        advice.update({
                            "live_signature": source_sig_value,
                            "navigation_action": str(route[0]),
                            "navigation_route": tuple(route),
                            "navigation_kind": "geographic_target",
                            "navigation_target": target,
                        })

            else:
                target_field = {
                    "unvisited_room": "geographic_target_rooms",
                    "character": "hydration_character_rooms",
                    "device": "hydration_device_rooms",
                    "object": "hydration_object_rooms",
                    # Capability looks for any room with unresolved semantic work,
                    # preferring object-bearing rooms because acquiring tools,
                    # vessels, food, keys, light sources, etc. changes what later
                    # puzzle/device workers can do.
                    "capability": "hydration_object_rooms",
                    # Local-puzzle is deliberately anchored: it never wanders.
                    "local_puzzle": "",
                }[worker_kind]

                if worker_kind == "local_puzzle":
                    local_interesting = any(
                        live_room and live_room in set(snapshot.get(field) or ())
                        for field in (
                            "hydration_character_rooms", "hydration_device_rooms",
                            "hydration_object_rooms", "geographic_target_rooms",
                        )
                    )
                    advice["local_service"] = bool(local_interesting)
                    if local_interesting:
                        advice["navigation_kind"] = "local_puzzle_service"
                        advice["navigation_target"] = live_room
                elif navigation_sources:
                    candidates_for_worker = list(dict.fromkeys([
                        *(str(v) for v in snapshot.get("specialist_evidence_rooms") or () if str(v)),
                        *(str(v) for v in snapshot.get(target_field) or () if str(v)),
                    ]))
                    ranked: list[tuple[Any, ...]] = []
                    for source_sig_value, source_room_value, source_depth, source_inventory in navigation_sources:
                        for target in candidates_for_worker:
                            kind_name = f"hydrated_{worker_kind}_target"
                            if _pathfinder_target_exhausted(
                                retry_history, source_sig_value, kind_name, target
                            ):
                                continue
                            if target == source_room_value:
                                if source_sig_value == live_sig:
                                    advice["local_service"] = True
                                continue
                            route = bfs_actions(source_room_value, target, adjacency)
                            if not route:
                                route = bfs_actions(source_room_value, target, structural_adjacency)
                            if not route:
                                continue
                            action = str(route[0])
                            if source_sig_value == live_sig and action in suppressed_live_actions:
                                continue
                            penalty = _pathfinder_retry_penalty_from(
                                retry_history, source_sig_value, action, kind_name, target, route
                            )
                            jitter = _pathfinder_retry_jitter(
                                retry_nonce + pathfinder_worker_kinds.index(worker_kind) * 17,
                                source_sig_value, action, kind_name, target, route
                            )
                            live_rank = 0 if source_sig_value == live_sig else 1
                            required_inventory = specialist_prerequisites_by_room.get(target, set())
                            source_inventory_norm = {_normalized_object_name(item) for item in source_inventory}
                            prerequisite_penalty = 0 if not required_inventory or required_inventory.issubset(source_inventory_norm) else 1
                            if worker_kind in {"character", "device"}:
                                rank = (prerequisite_penalty, penalty, len(route), live_rank, source_depth, jitter, target, source_sig_value, list(route))
                            else:
                                rank = (prerequisite_penalty, penalty, jitter, len(route), live_rank, source_depth, target, source_sig_value, list(route))
                            ranked.append(rank)
                    if ranked:
                        ranked.sort(key=lambda row: row[:-1])
                        target = str(ranked[0][-3])
                        source_sig_value = str(ranked[0][-2])
                        route = list(ranked[0][-1])
                        advice.update({
                            "live_signature": source_sig_value,
                            "navigation_action": str(route[0]),
                            "navigation_route": tuple(route),
                            "navigation_kind": f"hydrated_{worker_kind}_target",
                            "navigation_target": target,
                        })

            published = False
            with pathfinder_lock:
                # Do not let a worker that finished after material progress publish
                # into the new generation.  This is the worker tear-down barrier.
                current_generation = int(pathfinder_snapshot.get("generation") or 0)
                current_material_generation = int(pathfinder_snapshot.get("material_generation") or 0)
                if generation == current_generation and material_generation == current_material_generation:
                    pathfinder_worker_advice[worker_kind] = advice
                    published = True
            if published:
                target_count = {
                    "specialist_validation": len(snapshot.get("specialist_validation_targets") or ()),
                    "geography": len(snapshot.get("geographic_target_rooms") or ()),
                    "unvisited_room": len(snapshot.get("geographic_target_rooms") or ()),
                    "character": len(snapshot.get("hydration_character_rooms") or ()),
                    "device": len(snapshot.get("hydration_device_rooms") or ()),
                    "object": len(snapshot.get("hydration_object_rooms") or ()),
                    "capability": len(snapshot.get("hydration_object_rooms") or ()),
                    "local_puzzle": sum(
                        1 for field in (
                            "hydration_character_rooms", "hydration_device_rooms",
                            "hydration_object_rooms", "geographic_target_rooms",
                        ) if live_room and live_room in set(snapshot.get(field) or ())
                    ),
                }.get(worker_kind, 0)
                _log_worker_lane(worker_kind, generation, material_generation, target_count, advice)
            pathfinder_ready.set()

    pathfinder_threads = [
        threading.Thread(
            target=_continuous_pathfinder_worker,
            args=(worker_kind,),
            name=f"if-pathfinder-{worker_kind}",
            daemon=True,
        )
        for worker_kind in pathfinder_worker_kinds
    ]
    for pathfinder_thread in pathfinder_threads:
        pathfinder_thread.start()
    graph.setdefault("analysis", {})["continuous_pathfinder_threads"] = list(pathfinder_worker_kinds)
    print(
        f"[interactive_fiction] specialized pathfinder workers story={graph.get('story_id')} "
        f"workers={','.join(pathfinder_worker_kinds)} commit=single-authoritative-thread "
        "restore=single-material-anchor restart=on-material-progress",
        flush=True,
    )

    # Purpose: Wait briefly for the whole specialist team, not merely the first reply.
    def _wait_for_pathfinder_generation(timeout: float = 0.35) -> None:
        """Wait briefly for the whole specialist team, not merely the first reply.

        A dry generation used to wake on the geography worker's fast empty answer
        and immediately recycle the anchor before semantic workers could publish.
        The authoritative thread still never blocks for long: missing workers simply
        lose that arbitration round.
        """
        deadline = time.monotonic() + max(0.0, float(timeout))
        while time.monotonic() < deadline and not pathfinder_stop.is_set():
            with pathfinder_lock:
                snapshot_generation = int(pathfinder_snapshot.get("generation") or 0)
                material_generation = int(pathfinder_snapshot.get("material_generation") or 0)
                ready_kinds = {
                    str(kind) for kind, value in pathfinder_worker_advice.items()
                    if int(value.get("generation") or -1) == snapshot_generation
                    and int(value.get("material_generation") or -1) == material_generation
                }
            if all(kind in ready_kinds for kind in pathfinder_worker_kinds):
                return
            pathfinder_ready.wait(timeout=min(0.025, max(0.0, deadline - time.monotonic())))
            pathfinder_ready.clear()

    # Purpose: Return whether this advice can actually enter the authoritative VM lane.
    def _pathfinder_navigation_executable(advice: dict[str, Any]) -> bool:
        """Return whether this advice can actually enter the authoritative VM lane.

        v374 arbitrated *before* applying the exact execution gates used by
        `_schedule_pathfinder_continuous_motion`.  A geography worker could therefore
        win arbitration with a one-step command that had already been consumed; the
        scheduler rejected it, but no semantic runner-up was ever considered.  That
        converted nonzero semantic debt into the observed scheduled=False spin.
        """
        live_sig = str(advice.get("live_signature") or "")
        action = str(advice.get("navigation_action") or "").strip()
        if not live_sig or not action or live_sig not in state_by_sig:
            return False
        # Historical VM states are valuable planning evidence, but Agatha owns
        # exactly one canonical executable save.  Never allow worker advice from
        # an older branch to pass the execution gate merely because that save is
        # still retained in ``state_by_sig``.  Doing so can arm an expedition
        # whose expected structural room belongs to the historical branch; the
        # live canonical actor then rejects/rearms that same stale route forever.
        canonical_live_sig = _current_live_state_signature()
        if canonical_live_sig and live_sig != canonical_live_sig:
            return False
        until = float(pathfinder_transit_suppressed_until.get((live_sig, action)) or 0.0)
        if until > time.monotonic():
            return False
        source_state = state_by_sig.get(live_sig) or {}
        source_id_value = str(source_state.get("id") or "")
        if source_id_value and (source_id_value, action) in attempted_keys:
            route = tuple(str(v) for v in (advice.get("navigation_route") or ()))
            kind = str(advice.get("navigation_kind") or "")
            # Replaying an exhausted first step is valid only as transport toward
            # a deeper semantic goal.  A plain one-step geography retry is churn.
            if not (len(route) > 1 or kind.startswith("hydrated_")):
                return False
        return True

    # Purpose: Arbitrate fresh advice using the same gates as actual VM scheduling.
    def _current_pathfinder_advice() -> dict[str, Any]:
        """Arbitrate fresh advice using the same gates as actual VM scheduling."""
        with pathfinder_lock:
            snapshot_generation = int(pathfinder_snapshot.get("generation") or 0)
            material_generation = int(pathfinder_snapshot.get("material_generation") or 0)
            planner_snapshot = dict(pathfinder_snapshot)
            fresh = [
                dict(value) for value in pathfinder_worker_advice.values()
                if int(value.get("generation") or -1) == snapshot_generation
                and int(value.get("material_generation") or -1) == material_generation
            ]

        # An active deterministic Puzzle owns its objective, but geography owns
        # transportation while a reserved Device is remote or while Agatha must
        # return to the Puzzle boundary.  Specialists already use
        # _puzzle_navigation_target() for this handoff; canonical Agatha must use
        # the same bridge rather than hoping the generic Device worker happens to
        # choose the reserved prerequisite.  Build the route only from the current
        # canonical VM state and runtime-proven/structural geography.  Once an
        # expedition is installed, _schedule_pathfinder_continuous_motion() keeps
        # its remaining route ahead of this arbitration, so the Puzzle cannot
        # repeatedly reinstall the route it requested instead of executing it.
        canonical_live_sig = _current_live_state_signature()
        canonical_live_state = state_by_sig.get(canonical_live_sig) or {}
        puzzle_target, puzzle_reason, puzzle_device = _puzzle_navigation_target(
            puzzle_runtime, canonical_live_state
        )
        if canonical_live_sig and puzzle_target:
            source_room = _state_structural_room_id(canonical_live_sig)
            proven_adjacency: dict[str, list[tuple[str, str]]] = {}
            structural_adjacency: dict[str, list[tuple[str, str]]] = {}
            for src, dst, command in planner_snapshot.get("proven_adjacency") or ():
                row = (str(dst), str(command))
                proven_adjacency.setdefault(str(src), []).append(row)
                structural_adjacency.setdefault(str(src), []).append(row)
            for src, dst, command in planner_snapshot.get("structural_adjacency") or ():
                row = (str(dst), str(command))
                bucket = structural_adjacency.setdefault(str(src), [])
                if row not in bucket:
                    bucket.append(row)
            for src, dst, command in planner_snapshot.get("specialist_advisory_edges") or ():
                row = (str(dst), str(command))
                bucket = structural_adjacency.setdefault(str(src), [])
                if row not in bucket:
                    bucket.append(row)
            route = bfs_actions(source_room, puzzle_target, proven_adjacency) if source_room else []
            if not route and source_room:
                route = bfs_actions(source_room, puzzle_target, structural_adjacency)
            if route:
                puzzle_navigation = {
                    "generation": snapshot_generation,
                    "material_generation": material_generation,
                    "worker_kind": "puzzle_dependency",
                    "signature": canonical_live_sig,
                    "fallback": False,
                    "geographic": False,
                    "score": (),
                    "live_signature": canonical_live_sig,
                    "navigation_action": str(route[0]),
                    "navigation_route": tuple(str(v) for v in route),
                    "navigation_kind": str(puzzle_reason or "puzzle_dependency"),
                    "navigation_target": str(puzzle_target),
                    "puzzle_device": str(puzzle_device),
                    "local_service": False,
                }
                if _pathfinder_navigation_executable(puzzle_navigation):
                    graph.setdefault("analysis", {})["canonical_puzzle_dependency_routes"] = int(
                        graph.setdefault("analysis", {}).get("canonical_puzzle_dependency_routes") or 0
                    ) + 1
                    return puzzle_navigation
        if not fresh:
            return {
                "generation": snapshot_generation, "material_generation": material_generation,
                "signature": "", "fallback": False, "geographic": False,
                "navigation_action": "", "navigation_route": (),
                "navigation_kind": "", "navigation_target": "",
            }

        # Maze Help is additive only.  Detecting a maze must not change canonical
        # arbitration at all: Agatha keeps the exact same planner candidates,
        # objective, frontier policy, and executable movement she would have had
        # if no specialists existed.  Specialists consume a COPY of this mission
        # in parallel and may later add routing evidence; they never filter it.

        by_kind = {str(a.get("worker_kind") or ""): a for a in fresh}
        specialist_validation = by_kind.get("specialist_validation")
        if specialist_validation and _pathfinder_navigation_executable(specialist_validation):
            return specialist_validation
        geographic = by_kind.get("geography")
        if geographic and _pathfinder_navigation_executable(geographic):
            return geographic

        # Once direct geography is exhausted, semantic workers must be allowed to
        # race. Rotate class priority after each dry generation, but prefer an
        # executable navigation route over a local-service request so an exhausted
        # anchor-room budget cannot mask useful remote work.
        semantic_order = ["unvisited_room", "character", "device", "object", "capability", "local_puzzle"]
        if semantic_order:
            shift = int(pathfinder_retry_nonce) % len(semantic_order)
            semantic_order = semantic_order[shift:] + semantic_order[:shift]
        for kind in semantic_order:
            candidate = by_kind.get(kind)
            if candidate and _pathfinder_navigation_executable(candidate):
                return candidate
        for kind in semantic_order:
            candidate = by_kind.get(kind)
            if candidate and candidate.get("local_service"):
                return candidate

        # Preserve geography's saved-frontier recommendation for ordinary queue
        # ranking only after every executable specialist route has been considered.
        return geographic or fresh[0]

    # Purpose: Handle adopt pathfinder recommendation for this operation.
    def _adopt_pathfinder_recommendation() -> tuple[str, bool, dict[str, Any]] | None:
        # Preserve the arbitration metadata through adoption.  A local-service
        # specialist recommendation is an authoritative decision to spend this
        # turn solving/manipulating the selected room, not merely a queue-ranking
        # hint.  Dropping that metadata allowed the later structural geography
        # gate to rediscover (for example) Outside Grate -> down and overwrite
        # puzzle/device/object service on every new VM-state variant.
        """Handle adopt pathfinder recommendation for this stage of the Interactive Fiction pipeline."""
        advice = _current_pathfinder_advice()

        # v395: navigation advice names TWO scheduler concepts: ``signature`` is
        # the geography worker's best ordinary frontier row, while
        # ``live_signature`` is the exact saved VM state from which the selected
        # route must execute.  v394 adopted ``signature`` first and then threw
        # away navigation_action.  The generic structural-geography gate therefore
        # serviced Hall-of-the-Mountain-King west/south over and over while the
        # pathfinder simultaneously kept recommending a live route from another
        # state.  Navigation is an authoritative execution decision, so adopt its
        # exact source state before considering the ordinary frontier ranking.
        navigation_action = str(advice.get("navigation_action") or "").strip()
        navigation_route = tuple(str(v) for v in (advice.get("navigation_route") or ()))
        navigation_sig = str(advice.get("live_signature") or "")
        navigation_executable = bool(
            navigation_action
            and navigation_route
            and navigation_sig in state_by_sig
            and _pathfinder_navigation_executable(advice)
        )
        if navigation_executable:
            if resume_pending_active_sig and navigation_sig == resume_pending_active_sig:
                return navigation_sig, bool(resume_pending_active_fallback), dict(advice)
            if navigation_sig in queue:
                try:
                    queue.remove(navigation_sig)
                except ValueError:
                    pass
            if navigation_sig in fallback_queued or navigation_sig in fallback_queue:
                try:
                    fallback_queue.remove(navigation_sig)
                except ValueError:
                    pass
                fallback_queued.discard(navigation_sig)
            return navigation_sig, False, dict(advice)

        # Arbitration may intentionally fall back to a worker's ordinary frontier
        # recommendation even when its navigation proposal is not executable.
        # Strip that rejected navigation payload before returning the queue hint;
        # otherwise the later adoption block sees the historical live_signature
        # again and silently rearms the exact stale expedition we rejected here.
        if navigation_action or navigation_route or navigation_sig:
            advice = dict(advice)
            advice["live_signature"] = ""
            advice["navigation_action"] = ""
            advice["navigation_route"] = ()
            advice["navigation_kind"] = ""
            advice["navigation_target"] = ""

        recommended = str(advice.get("signature") or "")
        if not recommended or recommended not in state_by_sig:
            return None
        if resume_pending_active_sig and recommended == resume_pending_active_sig:
            return recommended, bool(resume_pending_active_fallback), dict(advice)
        if recommended in queue:
            try:
                queue.remove(recommended)
            except ValueError:
                return None
            return recommended, False, dict(advice)
        if recommended in fallback_queued or recommended in fallback_queue:
            try:
                fallback_queue.remove(recommended)
            except ValueError:
                return None
            fallback_queued.discard(recommended)
            return recommended, True, dict(advice)
        return None

    # v355: continuous motion is enforced by the pathfinder itself.  The watchdog
    # no longer invents character or blind-wander commands.  It asks the dedicated
    # planner for its current live-navigation command and commits that command on
    # the authoritative VM lane.
    continuous_motion_force_sig = ""
    continuous_motion_force_action = ""
    continuous_motion_force_kind = ""
    continuous_motion_force_target = ""
    continuous_motion_force_route: tuple[str, ...] = ()
    # A chosen multi-step navigation goal owns its remaining route until it
    # succeeds, fails, or materially diverges.  Re-arbitrating after every first
    # step was discarding route continuity and repeatedly restarting from common
    # anchors.
    # Native resume mission state is initialized in presentation.py before the
    # first checkpoint can execute.  Do not reinitialize it here: this stage is
    # deliberately later in the assembled traversal source and a second assignment
    # would both recreate the startup-order bug and risk overwriting mission state
    # that earlier resume-compaction logic has already normalized.
    if resumed and pathfinder_expedition_target:
        print(
            f"[interactive_fiction] pathfinder mission resumed story={graph.get('story_id')} "
            f"kind={pathfinder_expedition_kind!r} target={pathfinder_expedition_target!r} "
            f"route_len={len(pathfinder_expedition_route)} canonical={canonical_agatha_signature[:16]!r}",
            flush=True,
        )
    # Most recent authoritative canonical transition.  Maze delegation uses this
    # exact provenance to hand the newly-entered branch to specialists and resume
    # Agatha from its source without guessing a parent from labels/room IDs.
    last_canonical_transition_source_sig = ""
    last_canonical_transition_target_sig = ""
    last_canonical_transition_action = ""
    pathfinder_transit_commit_serial = 0
    # The no-idle watchdog follows canonical Agatha command completions, not
    # the internal attempted-key ledger.  Background/speculative bookkeeping can
    # legitimately grow attempted_keys without issuing a single player command;
    # treating that as activity allowed the UI to remain ``running`` for minutes
    # while Agatha was completely silent.
    continuous_motion_last_command_count = int(agatha_command_activity.get("completed") or 0)
    continuous_motion_last_transit_serial = pathfinder_transit_commit_serial
    continuous_motion_last_commit_at = time.monotonic()
    continuous_motion_stall_seconds = max(1.0, float(os.environ.get(
        "CINTERFORGE_IF_CONTINUOUS_MOTION_STALL_SECONDS", "2.0"
    )))
    # Specialists are emergency research helpers, not parallel default players.
    # A fast command loop is still a stall: deployment is keyed to *material*
    # progress, not merely to whether Agatha has been issuing parser commands.
    # Time catches a truly silent executor; the bounded command budget catches
    # busy loops such as repeatedly exhausting every exit in an indistinguishable
    # maze state.  Any genuine material progress retires the private expedition.
    specialist_on_demand_stall_seconds = max(3.0, float(os.environ.get(
        "CINTERFORGE_IF_SPECIALIST_ON_DEMAND_STALL_SECONDS", "10.0"
    )))
    specialist_on_demand_stall_attempts = max(4, int(os.environ.get(
        "CINTERFORGE_IF_SPECIALIST_ON_DEMAND_STALL_ATTEMPTS", "10"
    )))
    specialist_on_demand_last_attempt_count = len(attempted_keys)
    specialist_on_demand_progress_attempt_count = len(attempted_keys)
    specialist_on_demand_last_material_generation = int(material_progress_generation)
    specialist_on_demand_last_activity_at = time.monotonic()
    specialist_on_demand_active = False
    # Generic Help mission captured from Agatha's current pathfinder objective at
    # the moment a material-progress stall begins. Specialists may explore private
    # topology in different ways, but they remain aimed at this exact room target
    # until Agatha makes material progress and the expedition retires.
    specialist_help_target = ""
    specialist_help_kind = ""
    specialist_help_started_generation = -1
    # Why the current private expedition exists.  ``maze`` is proactive: the
    # room classifier has already told us parallel mapping is valuable, so we do
    # not wait for Agatha to demonstrate a stall first.  ``stall`` is the normal
    # emergency fallback everywhere else.
    specialist_on_demand_reason = ""
    # Maze help is a latched operating mode, not a one-room Puzzle lifecycle.
    # The first maze-like room captures Agatha's current canonical frontier
    # objective.  All specialists work toward that shared objective while also
    # extending private topology.  The latch is released only when the graph can
    # prove traversal through the maze toward that objective (or Agatha reaches
    # it), not merely because the current printed room stops being maze-like.
    specialist_maze_help_target = ""
    specialist_maze_help_kind = ""
    specialist_maze_help_entry_room = ""
    specialist_maze_help_entry_sig = ""
    specialist_maze_help_started_generation = -1
    # Preserve the objective Agatha owned immediately before entering maze-like
    # geography.  Maze detection happens only after the canonical VM observes the
    # destination, by which time a fresh planner generation may already describe
    # maze-local frontier work.  Keeping the last non-maze objective here lets the
    # private specialists inherit the objective that actually brought Agatha to
    # the boundary instead of accidentally inheriting a newly-created maze cell.
    specialist_maze_preentry_target = ""
    specialist_maze_preentry_kind = ""
    specialist_maze_preentry_sig = ""
    specialist_maze_delegated_boundary_actions: set[str] = set()
    pathfinder_transit_timeout_seconds = max(1.0, float(os.environ.get(
        "CINTERFORGE_IF_PATHFINDER_TRANSIT_TIMEOUT_SECONDS", "6.0"
    )))
    pathfinder_transit_quarantine_seconds = max(2.0, float(os.environ.get(
        "CINTERFORGE_IF_PATHFINDER_TRANSIT_QUARANTINE_SECONDS", "20.0"
    )))
    # Exact source snapshots are immutable. If a pathfinder transit probe hangs,
    # quarantining that exact source/action pair lets the planner choose another
    # route/target instead of inheriting the same unfinished Future forever.
    pathfinder_transit_suppressed_until: dict[tuple[str, str], float] = {}
    pathfinder_transit_successes = 0
    pathfinder_transit_timeouts = 0
    pathfinder_transit_last_stats_at = time.monotonic()
    # A planner recommendation is advisory until the authoritative lane actually
    # consumes its VM probe.  Keep a tiny arm history so a stale semantic route
    # cannot be re-announced hundreds of times while the same source/action is
    # merely being requeued or starved behind speculative work.  Any real transit
    # commit changes the serial and resets the streak automatically.
    pathfinder_navigation_arm_history: dict[str, tuple[int, int, float]] = {}
    pathfinder_navigation_stall_limit = max(2, int(os.environ.get(
        "CINTERFORGE_IF_PATHFINDER_NAVIGATION_STALL_LIMIT", "3"
    )))
    pathfinder_navigation_arm_cooldown_seconds = max(0.20, float(os.environ.get(
        "CINTERFORGE_IF_PATHFINDER_NAVIGATION_ARM_COOLDOWN_SECONDS", "0.75"
    )))

    def _specialist_discovery_is_material(kind: str, room_id: str, action: str, to_room: str) -> bool:
        """Return whether a private proof changes the canonical planner's actionable knowledge."""
        kind = str(kind or "").strip()
        room_id = str(room_id or "").strip()
        to_room = str(to_room or "").strip()
        action = re.sub(r"\s+", " ", str(action or "")).strip()
        if not room_id or not action:
            return False

        verb = action.split(" ", 1)[0].casefold()
        if kind == "service_success" and verb in {"look", "l", "inventory", "i", "take", "get", "drop"} and not to_room:
            return False

        if to_room:
            for rec in graph.get("analysis", {}).get("proven_room_routes", []) or []:
                if (str(rec.get("from") or "") == room_id
                        and str(rec.get("to") or "") == to_room
                        and re.sub(r"\s+", " ", str(rec.get("command") or "")).strip().casefold() == action.casefold()):
                    return False
            for edge in graph.get("edges", []) or []:
                if str(edge.get("from") or "") != room_id or str(edge.get("to") or "") != to_room:
                    continue
                if re.sub(r"\s+", " ", str(edge.get("action") or "")).strip().casefold() != action.casefold():
                    continue
                if str(edge.get("type") or "") in {"structural_exit", "structural_dynamic_exit"} and _structural_exit_status(graph, edge) == "verified":
                    return False
            return True

        return kind == "service_success"

    def _register_specialist_material_discovery(
        worker_name: str, *, kind: str, room_id: str, action: str, to_room: str,
        prerequisites: dict[str, Any],
    ) -> None:
        """Publish specialist knowledge without pretending the canonical VM changed.

        A specialist discovery is advisory evidence from a private save.  It should
        wake/reseed the canonical planner, but it must not advance
        ``material_progress_generation``: that counter is also the invalidation
        token for Agatha's in-flight VM probes and therefore represents actual
        canonical world-state changes.  Conflating private knowledge with material
        state made a scout report cancel Agatha's authoritative UNLOCK/DOWN command
        after the interpreter had already returned a successful result.
        """
        analysis = graph.setdefault("analysis", {})
        knowledge_generation = int(analysis.get("specialist_knowledge_generation") or 0) + 1
        analysis["specialist_knowledge_generation"] = knowledge_generation
        analysis["specialist_material_discoveries"] = int(
            analysis.get("specialist_material_discoveries") or 0
        ) + 1
        detail = {
            "specialist": str(worker_name or ""), "kind": str(kind or ""),
            "source": str(room_id or ""), "action": str(action or ""),
            "result": str(to_room or ""), "prerequisites": dict(prerequisites or {}),
            "knowledge_generation": knowledge_generation,
            "material_generation": int(material_progress_generation),
        }
        analysis["latest_specialist_material_discovery"] = detail
        specialist_material_replan_requested.set()
        print(
            f"[interactive_fiction] canonical knowledge changed story={graph.get('story_id')} "
            f"knowledge_generation={knowledge_generation} material_generation={material_progress_generation} "
            f"reason='specialist_material_discovery' specialist={worker_name!r} "
            f"room={room_id!r} action={action!r} to_room={to_room!r} "
            f"prerequisites={dict(prerequisites or {})!r} canonical_commit=False",
            flush=True,
        )

    # Purpose: Handle pathfinder transit suppressed for this operation.
    def _pathfinder_transit_suppressed(source_sig_value: str, action_value: str) -> bool:
        """Handle pathfinder transit suppressed for this stage of the Interactive Fiction pipeline."""
        key = (str(source_sig_value or ""), str(action_value or ""))
        until = float(pathfinder_transit_suppressed_until.get(key) or 0.0)
        if until <= 0.0:
            return False
        if time.monotonic() >= until:
            pathfinder_transit_suppressed_until.pop(key, None)
            return False
        return True

    # Purpose: Handle current live state signature for this operation.
    def _current_live_state_signature() -> str:
        """Return Agatha's one authoritative executable state signature.

        ``session.current_node`` is presentation/checkpoint metadata and other
        scheduler code may transiently touch it while servicing historical work.
        It is therefore never the authority for player ownership. The dedicated
        canonical signature below is advanced only by the serialized commit lane.
        """
        nonlocal canonical_agatha_signature
        if canonical_agatha_signature in state_by_sig:
            canonical_state = state_by_sig[canonical_agatha_signature]
            canonical_id = str(
                canonical_state.get("id") or f"state:{canonical_agatha_signature}"
            )
            if str(session.get("current_node") or "") != canonical_id:
                session["current_node"] = canonical_id
                if canonical_state.get("inventory_text"):
                    session["inventory"] = list(_inventory_names(canonical_state))
                graph.setdefault("analysis", {})["canonical_state_metadata_repairs"] = int(
                    graph.setdefault("analysis", {}).get("canonical_state_metadata_repairs") or 0
                ) + 1
            return str(canonical_agatha_signature)
        return ""

    # Purpose: Handle state structural room ID for this operation.
    def _state_structural_room_id(signature_value: str) -> str:
        """Handle state structural room id for this stage of the Interactive Fiction pipeline."""
        state_value = state_by_sig.get(str(signature_value or "")) or {}
        room_id = str(state_value.get("structural_room_id") or "").strip()
        if room_id:
            return room_id
        static_room = _static_room_for_probe(graph, state_value) if state_value else None
        return str((static_room or {}).get("id") or "").strip()

    # Purpose: Synchronously rebuild one canonical route when the async planner is dry.
    def _schedule_canonical_liveness_route(reason: str) -> bool:
        """Arm one executable Pathfinding route from Agatha's exact live VM state.

        This is the no-idle backstop for an empty executable frontier.  It does
        not restore historical saves and it does not invent a new mission.  It
        synchronously searches the same immutable proven/structural/specialist
        advisory graph already published to the worker pool, rooted only at the
        current canonical Agatha room.  The existing expedition target is tried
        first; remaining target families follow normal pathfinder priority.  The
        first parser command still passes through the normal canonical failure /
        Boss / Puzzle / VM ownership gates.
        """
        nonlocal continuous_motion_force_sig, continuous_motion_force_action
        nonlocal continuous_motion_force_kind, continuous_motion_force_target, continuous_motion_force_route
        nonlocal pathfinder_expedition_kind, pathfinder_expedition_target, pathfinder_expedition_route
        nonlocal pathfinder_expedition_source_sig, pathfinder_expedition_material_generation

        live_sig = _current_live_state_signature()
        live_state = state_by_sig.get(live_sig) if live_sig else None
        live_room = _state_structural_room_id(live_sig) if live_sig else ""
        if not live_sig or not live_state or not live_room:
            return False
        with pathfinder_lock:
            snapshot = dict(pathfinder_snapshot)

        proven: dict[str, list[tuple[str, str]]] = {}
        structural: dict[str, list[tuple[str, str]]] = {}
        for src, dst, command in snapshot.get("proven_adjacency") or ():
            row = (str(dst), str(command))
            proven.setdefault(str(src), []).append(row)
            structural.setdefault(str(src), []).append(row)
        for src, dst, command in snapshot.get("structural_adjacency") or ():
            row = (str(dst), str(command))
            bucket = structural.setdefault(str(src), [])
            if row not in bucket:
                bucket.append(row)
        for src, dst, command in snapshot.get("specialist_advisory_edges") or ():
            row = (str(dst), str(command))
            bucket = structural.setdefault(str(src), [])
            if row not in bucket:
                bucket.append(row)

        targets: list[tuple[int, str, str]] = []
        seen_targets: set[tuple[str, str]] = set()
        current_mission = str(pathfinder_expedition_target or "").strip()
        current_kind = str(pathfinder_expedition_kind or "canonical_mission").strip()
        if current_mission and current_mission != live_room:
            targets.append((-1, current_kind, current_mission))
            seen_targets.add((current_kind, current_mission))
        target_families = (
            (0, "hydrated_specialist_validation_target", "specialist_validation_targets"),
            (1, "geographic_target", "geographic_target_rooms"),
            (2, "hydrated_character", "hydration_character_rooms"),
            (3, "hydrated_device", "hydration_device_rooms"),
            (4, "hydrated_object", "hydration_object_rooms"),
        )
        for priority, kind, field in target_families:
            for raw_target in snapshot.get(field) or ():
                target = str(raw_target).strip()
                key = (kind, target)
                if not target or target == live_room or key in seen_targets:
                    continue
                seen_targets.add(key)
                targets.append((priority, kind, target))

        ranked: list[tuple[int, int, str, str, tuple[str, ...]]] = []
        for priority, kind, target in targets:
            route = bfs_actions(live_room, target, proven)
            if not route:
                route = bfs_actions(live_room, target, structural)
            if not route:
                continue
            route_tuple = tuple(str(value).strip() for value in route if str(value).strip())
            if not route_tuple:
                continue
            action = route_tuple[0]
            if _failed_action_is_repeat(failed_actions, live_state, action, stable_only=False):
                continue
            if _pathfinder_transit_suppressed(live_sig, action):
                continue
            ranked.append((int(priority), len(route_tuple), kind, target, route_tuple))

        # If no remote target is routable, exact unseen structural geography in
        # the live room is still real canonical debt.  Use one unretired first leg
        # rather than waiting for another worker generation to rediscover it.
        if not ranked:
            source_id = str(live_state.get("id") or f"state:{live_sig}")
            obligations = [
                str(direction).strip()
                for direction in _unvisited_structural_direction_obligations(graph, live_state)
                if str(direction).strip()
                and not _failed_action_is_repeat(
                    failed_actions, live_state, str(direction).strip(), stable_only=False
                )
            ]
            obligations.sort(key=lambda action: ((source_id, action) in attempted_keys, action))
            if obligations:
                action = obligations[0]
                ranked.append((5, 1, "canonical_liveness_geography", "", (action,)))

        if not ranked:
            return False
        ranked.sort(key=lambda row: (row[0], row[1], row[2], row[3], row[4]))
        _priority, kind, target, route_tuple = ranked[0][0], ranked[0][2], ranked[0][3], ranked[0][4]
        action = str(route_tuple[0])

        pathfinder_expedition_kind = str(kind)
        pathfinder_expedition_target = str(target)
        pathfinder_expedition_route = tuple(route_tuple)
        pathfinder_expedition_source_sig = str(live_sig)
        pathfinder_expedition_material_generation = int(material_progress_generation)
        pathfinder_expedition_continuity["expected_room"] = str(live_room)
        continuous_motion_force_sig = str(live_sig)
        continuous_motion_force_action = action
        continuous_motion_force_kind = str(kind)
        continuous_motion_force_target = str(target)
        continuous_motion_force_route = tuple(route_tuple)
        try:
            queue.remove(live_sig)
        except ValueError:
            pass
        queue.appendleft(live_sig)
        graph.setdefault("analysis", {})["canonical_liveness_routes_armed"] = int(
            graph.setdefault("analysis", {}).get("canonical_liveness_routes_armed") or 0
        ) + 1
        print(
            f"[interactive_fiction] canonical liveness route armed "
            f"story={graph.get('story_id')} live={live_sig[:16]} room={live_room!r} "
            f"kind={kind!r} target={target!r} action={action!r} "
            f"route_len={len(route_tuple)} reason={reason!r}",
            flush=True,
        )
        return True

    # Purpose: Schedule pathfinder continuous motion.
    def _schedule_pathfinder_continuous_motion() -> bool:
        """Handle schedule pathfinder continuous motion for this stage of the Interactive Fiction pipeline."""
        nonlocal continuous_motion_force_sig, continuous_motion_force_action, continuous_motion_force_kind, continuous_motion_force_target, continuous_motion_force_route
        nonlocal pathfinder_expedition_kind, pathfinder_expedition_target, pathfinder_expedition_route, pathfinder_expedition_source_sig, pathfinder_expedition_material_generation
        actual_live_sig = _current_live_state_signature()
        actual_live_room = _state_structural_room_id(actual_live_sig)
        expected_expedition_room = str(pathfinder_expedition_continuity.get("expected_room") or "")
        if (
            pathfinder_expedition_route
            and actual_live_room
            and expected_expedition_room
            and actual_live_room != expected_expedition_room
        ):
            # The remaining route belongs to another structural room.  Reject it
            # before VM submission, but do not invalidate a route merely because
            # inventory/world semantics changed while Agatha stayed in that room.
            stale_action = str(pathfinder_expedition_route[0]).strip()
            print(
                f"[interactive_fiction] pathfinder stale expedition discarded "
                f"story={graph.get('story_id')} expected_room={expected_expedition_room!r} "
                f"actual_room={actual_live_room!r} action={stale_action!r}",
                flush=True,
            )
            graph.setdefault("analysis", {})["pathfinder_stale_expeditions_discarded"] = int(
                graph.setdefault("analysis", {}).get("pathfinder_stale_expeditions_discarded") or 0
            ) + 1
            # Structural continuity invalidates this route instance, not the
            # mission. Preserve kind/target and replan from Agatha's actual room.
            pathfinder_expedition_route = ()
            pathfinder_expedition_source_sig = ""
            pathfinder_expedition_continuity["expected_room"] = ""
            _publish_pathfinder_snapshot()

        if pathfinder_expedition_route and actual_live_sig and actual_live_sig in state_by_sig:
            # Continue the exact route selected for this expedition from the state
            # produced by its previous validated command.
            live_sig = actual_live_sig
            action = str(pathfinder_expedition_route[0]).strip()
            advice = {
                "live_signature": live_sig,
                "navigation_action": action,
                "navigation_route": pathfinder_expedition_route,
                "navigation_kind": pathfinder_expedition_kind,
                "navigation_target": pathfinder_expedition_target,
            }
        else:
            advice = _current_pathfinder_advice()
            live_sig = str(advice.get("live_signature") or "")
            action = str(advice.get("navigation_action") or "").strip()
            proposed_route = tuple(str(v) for v in (advice.get("navigation_route") or ()))
            # Continuous motion is an execution decision, not a save-state search.
            # Worker snapshots may legitimately rank historical states as sources of
            # knowledge, but Agatha may only execute from her actual canonical live
            # VM state.  Accepting an old signature here creates a self-rearming
            # stale expedition: every command is discarded because expected_room
            # belongs to the historical state while actual_room belongs to Agatha.
            if live_sig and actual_live_sig and live_sig != actual_live_sig:
                graph.setdefault("analysis", {})["pathfinder_historical_execution_advice_rejected"] = int(
                    graph.setdefault("analysis", {}).get("pathfinder_historical_execution_advice_rejected") or 0
                ) + 1
                _log_repeated_diagnostic(
                    ("pathfinder_historical_execution_advice_rejected", live_sig, actual_live_sig),
                    f"[interactive_fiction] pathfinder historical execution advice rejected "
                    f"story={graph.get('story_id')} advised={live_sig[:16]} live={actual_live_sig[:16]} "
                    f"action={action!r}",
                    min_interval_s=10.0,
                )
                _publish_pathfinder_snapshot()
                return False
            if live_sig and action and proposed_route:
                pathfinder_expedition_kind = str(advice.get("navigation_kind") or "")
                pathfinder_expedition_target = str(advice.get("navigation_target") or "")
                pathfinder_expedition_route = proposed_route
                pathfinder_expedition_source_sig = live_sig
                pathfinder_expedition_material_generation = int(material_progress_generation)
                pathfinder_expedition_continuity["expected_room"] = _state_structural_room_id(live_sig)
        if not live_sig or not action or live_sig not in state_by_sig:
            # Wake immediately after publishing a fresh snapshot.  The main loop
            # keeps processing other work; the next watchdog boundary will adopt
            # the resulting route.
            _publish_pathfinder_snapshot()
            return False
        source_state = state_by_sig.get(live_sig)
        source_id_value = str((source_state or {}).get("id") or "")
        if (str(live_sig), str(action).strip().casefold()) in canonical_exact_movement_retired_keys:
            graph.setdefault("analysis", {})["canonical_retired_movement_scheduler_rejections"] = int(
                graph.setdefault("analysis", {}).get("canonical_retired_movement_scheduler_rejections") or 0
            ) + 1
            pathfinder_expedition_route = ()
            pathfinder_expedition_source_sig = ""
            pathfinder_expedition_continuity["expected_room"] = ""
            _publish_pathfinder_snapshot()
            return False
        if _pathfinder_transit_suppressed(live_sig, action):
            if pathfinder_expedition_route:
                # Quarantine applies to this route leg only. Keep mission intent
                # so another route can be selected when the scheduler republishes.
                pathfinder_expedition_route = ()
                pathfinder_expedition_source_sig = ""
            _publish_pathfinder_snapshot()
            return False
        # Canonical replay suppression must be based on proven failure, never
        # mere attempt history. attempted_keys includes successful transitions,
        # and revisiting a previously traversed exit from the same canonical state
        # is legitimate (for example, returning to fetch a prerequisite). The
        # shared failure classifier is the single authority for exact semantic /
        # structural / inventory no-progress evidence; probe_action() enforces the
        # same invariant again at the final VM boundary.
        route = tuple(str(v) for v in (advice.get("navigation_route") or ()))
        kind = str(advice.get("navigation_kind") or "")
        if source_state and _failed_action_is_repeat(
            failed_actions, source_state, action, stable_only=False
        ):
            graph.setdefault("analysis", {})["canonical_failed_movement_replays_rejected"] = int(
                graph.setdefault("analysis", {}).get("canonical_failed_movement_replays_rejected") or 0
            ) + 1
            pathfinder_expedition_route = ()
            pathfinder_expedition_source_sig = ""
            pathfinder_expedition_continuity["expected_room"] = ""
            _publish_pathfinder_snapshot()
            return False
        scheduled_kind = str(advice.get("navigation_kind") or "")
        scheduled_target = str(advice.get("navigation_target") or "")
        scheduled_route = tuple(str(v) for v in (advice.get("navigation_route") or ()))
        arm_key = "|".join((live_sig, scheduled_kind, scheduled_target, action, "/".join(scheduled_route)))
        prior_count, prior_commit_serial, prior_armed_at = pathfinder_navigation_arm_history.get(
            arm_key, (0, -1, 0.0)
        )
        now_armed = time.monotonic()
        if prior_commit_serial == int(pathfinder_transit_commit_serial):
            if now_armed - float(prior_armed_at) < pathfinder_navigation_arm_cooldown_seconds:
                return False
            arm_count = int(prior_count) + 1
        else:
            arm_count = 1
        pathfinder_navigation_arm_history[arm_key] = (
            arm_count, int(pathfinder_transit_commit_serial), now_armed
        )
        if arm_count >= pathfinder_navigation_stall_limit:
            # The exact recommendation has been armed repeatedly without ANY
            # authoritative transit commit in between.  Treat that as execution
            # starvation/no-progress evidence, quarantine the first leg, and let
            # arbitration choose another semantic/geographic obligation.  Material
            # progress clears retry history, so a newly useful route reopens.
            pathfinder_transit_suppressed_until[(live_sig, action)] = (
                now_armed + pathfinder_transit_quarantine_seconds
            )
            _record_pathfinder_retry(
                live_sig, action, scheduled_kind, scheduled_target,
                scheduled_route or (action,), outcome="goal_no_progress",
            )
            graph.setdefault("analysis", {})["pathfinder_navigation_stall_quarantines"] = int(
                graph.setdefault("analysis", {}).get("pathfinder_navigation_stall_quarantines") or 0
            ) + 1
            print(
                f"[interactive_fiction] pathfinder navigation stalled; quarantined "
                f"story={graph.get('story_id')} source={live_sig[:16]} kind={scheduled_kind!r} "
                f"target={scheduled_target!r} action={action!r} arms={arm_count} "
                f"quarantine_s={pathfinder_transit_quarantine_seconds:.1f}",
                flush=True,
            )
            pathfinder_navigation_arm_history.pop(arm_key, None)
            # Execution starvation quarantines this route instance; it does not
            # prove the gameplay objective obsolete. Preserve mission intent.
            pathfinder_expedition_route = ()
            pathfinder_expedition_source_sig = ""
            _publish_pathfinder_snapshot()
            return False
        continuous_motion_force_sig = live_sig
        continuous_motion_force_action = action
        continuous_motion_force_kind = scheduled_kind
        continuous_motion_force_target = scheduled_target
        continuous_motion_force_route = scheduled_route
        if live_sig in queue:
            try:
                queue.remove(live_sig)
            except ValueError:
                pass
        queue.appendleft(live_sig)
        graph.setdefault("analysis", {})["continuous_navigation"] = {
            "kind": str(advice.get("navigation_kind") or ""),
            "target": str(advice.get("navigation_target") or ""),
            "route": list(advice.get("navigation_route") or ()),
            "action": action,
        }
        print(
            f"[interactive_fiction] pathfinder continuous navigation story={graph.get('story_id')} "
            f"kind={advice.get('navigation_kind')!r} target={advice.get('navigation_target')!r} "
            f"action={action!r} route_len={len(advice.get('navigation_route') or ())}",
            flush=True,
        )
        return True

    # Purpose: Keep Perot, Holmes, and Watson alive on independent private VM streams.
'''
