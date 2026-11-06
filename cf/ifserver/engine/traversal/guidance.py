# =============================================================================
# CINTERFORGE IF TRAVERSAL COMPONENT
# Human guidance and validated specialist canonical promotion.
# Loaded by engine/traversal.py into the shared engine namespace.
# =============================================================================

SOURCE = r'''    def _consume_human_guidance() -> None:
        """Handle consume human guidance for this stage of the Interactive Fiction pipeline."""
        nonlocal human_preferred_hypothesis_id
        rows = human_loop.consume_guidance()
        if not rows:
            return
        analysis = graph.setdefault("analysis", {})
        journal = analysis.setdefault("human_guidance", [])
        hypotheses = ((analysis.get("clue_hypotheses") or {}).get("records") or {})
        for row in rows:
            journal.append(dict(row))
            if len(journal) > 250:
                del journal[:-250]
            if str(row.get("directive") or "") != "question_answer":
                continue
            context = dict(row.get("context") or {})
            kind = str(context.get("kind") or "")
            value = row.get("value")
            answer = str(row.get("answer") or "").casefold()
            if kind == "solve_hypothesis":
                hypothesis_id = str(context.get("hypothesis_id") or "")
                if answer in {"yes", "y"} and hypothesis_id:
                    solve_phase_rotated_ids.discard(hypothesis_id)
                    human_preferred_hypothesis_id = hypothesis_id
                elif answer in {"no", "n"} and hypothesis_id:
                    solve_phase_rotated_ids.add(hypothesis_id)
                    if human_preferred_hypothesis_id == hypothesis_id:
                        human_preferred_hypothesis_id = ""
            elif kind == "hypothesis_choice":
                chosen = str(value or "")
                if chosen and chosen in hypotheses:
                    solve_phase_rotated_ids.discard(chosen)
                    human_preferred_hypothesis_id = chosen
            elif kind == "specialist_service":
                specialist_name = str(context.get("specialist") or row.get("agent") or "")
                room_id = str(context.get("room_id") or "")
                priorities = analysis.setdefault("specialist_human_priority_rooms", {})
                if answer in {"yes", "y"} and specialist_name and room_id:
                    priorities[specialist_name] = room_id
                elif answer in {"no", "n"} and specialist_name:
                    priorities.pop(specialist_name, None)
        analysis["human_preferred_hypothesis_id"] = human_preferred_hypothesis_id

    def _maybe_promote_validated_specialist_branch() -> bool:
        """Adopt a materially superior specialist timeline after exact Agatha replay.

        Specialists never donate their private Quetzal save directly.  A candidate
        branch must descend from a still-runnable Agatha checkpoint, must be
        materially ahead of Agatha, and every state-changing command in the branch
        is replayed through fresh authoritative VM saves.  Only after the final
        replay matches the specialist's room, inventory, semantic signature, and
        non-regressed score is the replayed timeline integrated into canonical
        state and made Agatha's new material anchor.
        """
        nonlocal sequence, material_anchor_signature, specialist_expedition_key
        nonlocal canonical_agatha_signature
        nonlocal pathfinder_retry_nonce, pathfinder_expedition_kind, pathfinder_expedition_target
        nonlocal specialist_help_target, specialist_help_kind, specialist_help_started_generation
        nonlocal pathfinder_expedition_route, pathfinder_expedition_source_sig
        nonlocal pathfinder_expedition_material_generation

        current_node = str(session.get("current_node") or "")
        current_sig = current_node.split("state:", 1)[1] if current_node.startswith("state:") else current_node
        ifplayer = state_by_sig.get(current_sig) or {}
        current_snapshot = Path(str(ifplayer.get("snapshot") or "")) if ifplayer else None
        if not current_sig or not ifplayer or current_snapshot is None or not current_snapshot.is_file():
            return False

        observed_rooms = set(_observed_static_room_ids(graph))
        current_inventory = {
            _normalized_object_name(name).casefold()
            for name in _inventory_object_phrases(str(ifplayer.get("inventory_text") or ""))
            if _normalized_object_name(name)
        }
        candidates: list[tuple[int, str, dict[str, Any], list[str], list[str], Path]] = []
        promotion_pins: list[Path] = []
        # Pin each candidate's exact private save while holding the same lock used
        # to advance/retire specialist snapshots.  The previous implementation
        # copied only slot metadata, then later opened slot.private_snapshot after
        # callbacks were free to rejoin Agatha and delete that file.  That is the
        # FileNotFoundError seen in the field log.  A promotion owns this private
        # copy until validation finishes; specialists may continue independently.
        pinned_rows: list[tuple[str, dict[str, Any], Path]] = []
        with specialist_live_lock:
            for name, raw_slot in specialist_expedition_slots.items():
                slot = dict(raw_slot)
                if not slot.get("deployed") or slot.get("step_inflight") or slot.get("service_inflight"):
                    continue
                actions = [str(action).strip() for action in (slot.get("branch_actions") or ()) if str(action).strip()]
                if slot.get("branch_actions_overflow") or not actions or len(actions) > 256:
                    continue
                fork_sig = str(slot.get("fork_agatha_signature") or "")
                specialist_signature_for_backoff = str(
                    (slot.get("ifplayer") or {}).get("signature") or ""
                )
                promotion_backoff_key = hashlib.sha256(
                    (
                        current_sig + "\0" + str(int(material_progress_generation)) + "\0"
                        + fork_sig + "\0" + specialist_signature_for_backoff + "\0"
                        + "\n".join(actions)
                    ).encode("utf-8")
                ).hexdigest()
                # Once this exact private branch has been proven stale against
                # Agatha's exact canonical VM, do not pin/copy/reconsider that
                # same sibling on every scheduler pass. Graph evidence remains
                # useful. If the scout moves, extends the branch, Agatha moves,
                # or material progress changes, the key changes automatically and
                # the new candidate is eligible immediately.
                if str(slot.get("promotion_rejected_branch_key") or "") == promotion_backoff_key:
                    graph.setdefault("analysis", {})["stale_specialist_promotions_backed_off"] = int(
                        graph.setdefault("analysis", {}).get("stale_specialist_promotions_backed_off") or 0
                    ) + 1
                    continue
                fork_state = state_by_sig.get(fork_sig)
                fork_snapshot = Path(str((fork_state or {}).get("snapshot") or slot.get("fork_snapshot") or ""))
                specialist_state = dict(slot.get("ifplayer") or {})
                specialist_snapshot = Path(str(specialist_state.get("snapshot") or slot.get("private_snapshot") or ""))
                if not fork_sig or fork_state is None or not fork_snapshot.is_file() or not specialist_snapshot.is_file():
                    continue
                pin_token = hashlib.sha256(
                    f"{name}|{fork_sig}|{specialist_snapshot}|{time.time_ns()}".encode("utf-8")
                ).hexdigest()[:20]
                pinned = snapshot_dir / f".specialist-promotion-pin-{pin_token}.sav"
                try:
                    shutil.copy2(specialist_snapshot, pinned)
                except OSError as exc:
                    pinned.unlink(missing_ok=True)
                    graph.setdefault("analysis", {})["specialist_branch_promotion_pin_misses"] = int(
                        graph.setdefault("analysis", {}).get("specialist_branch_promotion_pin_misses") or 0
                    ) + 1
                    print(
                        f"[interactive_fiction] specialist promotion candidate skipped "
                        f"story={graph.get('story_id')} specialist={name} reason='snapshot_retired_before_pin' "
                        f"snapshot={str(specialist_snapshot)!r} error={exc!r} canonical_commit=False",
                        flush=True,
                    )
                    continue
                promotion_pins.append(pinned)
                pinned_rows.append((name, slot, pinned))

        consumed_promotion_keys = set(
            str(value) for value in (
                graph.setdefault("analysis", {}).get("consumed_specialist_branch_promotions") or ()
            ) if str(value)
        )
        for name, slot, pinned_specialist_snapshot in pinned_rows:
            actions = [str(action).strip() for action in (slot.get("branch_actions") or ()) if str(action).strip()]
            fork_sig = str(slot.get("fork_agatha_signature") or "")
            # Promotion is a canonical timeline commit, not an evidence merge.
            # A specialist branch is replayable onto Agatha only while its fork
            # is still Agatha's exact current canonical save.  Once Agatha has
            # advanced (by her own command or another promotion), this branch is
            # a stale sibling: its map/semantic evidence remains useful, but
            # replaying it would roll inventory, Puzzle/Boss runtime context, and
            # VM hidden state backward.  The expedition-generation invalidation
            # normally retires such siblings; this commit-time guard closes the
            # race for already-pinned candidates.
            if fork_sig != current_sig:
                graph.setdefault("analysis", {})["stale_specialist_promotions_rejected"] = int(
                    graph.setdefault("analysis", {}).get("stale_specialist_promotions_rejected") or 0
                ) + 1
                # Persist the rejection onto the live slot, not merely this
                # pinned metadata copy.  The branch continues scouting and its
                # discoveries remain in the shared graph, but promotion of this
                # stale sibling is quiesced until canonical/material state moves.
                rejected_specialist_signature = str(
                    (slot.get("ifplayer") or {}).get("signature") or ""
                )
                rejected_branch_key = hashlib.sha256(
                    (
                        current_sig + "\0" + str(int(material_progress_generation)) + "\0"
                        + fork_sig + "\0" + rejected_specialist_signature + "\0"
                        + "\n".join(actions)
                    ).encode("utf-8")
                ).hexdigest()
                with specialist_live_lock:
                    live_slot = specialist_expedition_slots.get(name)
                    if live_slot is not None:
                        live_slot["promotion_rejected_branch_key"] = rejected_branch_key
                continue
            specialist_state = dict(slot.get("ifplayer") or {})
            specialist_signature = str(specialist_state.get("signature") or "")
            promotion_key = hashlib.sha256(
                (name + "\0" + fork_sig + "\0" + specialist_signature + "\0" + "\n".join(actions)).encode("utf-8")
            ).hexdigest()
            if promotion_key in consumed_promotion_keys:
                continue
            slot["promotion_key"] = promotion_key
            fork_state = state_by_sig.get(fork_sig)
            specialist_state = dict(slot.get("ifplayer") or {})
            visited = [str(room) for room in (slot.get("visited_rooms") or ()) if str(room)]
            unseen = sorted({room for room in visited if room not in observed_rooms})
            service_successes = list(slot.get("service_successes") or ())
            candidate_inventory = {
                _normalized_object_name(item).casefold()
                for item in _inventory_object_phrases(str(specialist_state.get("inventory_text") or ""))
                if _normalized_object_name(item)
            }
            gained = candidate_inventory - current_inventory
            lost = current_inventory - candidate_inventory
            current_light_score = _probe_light_capability_score(graph, ifplayer)
            candidate_light_score = _probe_light_capability_score(graph, specialist_state)

            # Do not spend VM time validating mere motion.  Promotion is reserved
            # for a branch that is clearly ahead: substantial unseen territory, a
            # solved local semantic step plus new territory, or a useful inventory
            # gain.  Score is checked authoritatively below before commitment.
            preliminary = bool(
                len(unseen) >= 3
                or (len(unseen) >= 1 and service_successes)
                or (len(gained) >= 2 and not lost)
            )
            if not preliminary:
                continue
            quality = (
                len(unseen) * 20 + len(service_successes) * 8 + len(gained) * 6 - len(lost) * 12
                + (candidate_light_score - current_light_score) * (30 if _portable_light_still_needed(graph) else 4)
            )
            candidates.append((quality, name, slot, actions, unseen, pinned_specialist_snapshot))

        if not candidates:
            for pinned in promotion_pins:
                pinned.unlink(missing_ok=True)
            return False
        candidates.sort(key=lambda row: (-row[0], row[1]))

        for quality, name, slot, actions, unseen, pinned_specialist_snapshot in candidates:
            fork_sig = str(slot.get("fork_agatha_signature") or "")
            fork_state = state_by_sig.get(fork_sig) or {}
            fork_snapshot = Path(str(fork_state.get("snapshot") or slot.get("fork_snapshot") or ""))
            specialist_state = dict(slot.get("ifplayer") or {})
            specialist_room = str(slot.get("current_room_id") or specialist_state.get("structural_room_id") or "")
            specialist_signature = str(specialist_state.get("signature") or "")
            specialist_inventory = {
                _normalized_object_name(item).casefold()
                for item in _inventory_object_phrases(str(specialist_state.get("inventory_text") or ""))
                if _normalized_object_name(item)
            }

            # Score is branch-local, so compare the two exact saves.  Maximum score
            # is persistent story metadata and is learned from either response.
            current_score_output = _run_vm_command_when_unpaused(
                _run_commands, runtime, ["score"], restore_snapshot=current_snapshot
            )
            try:
                candidate_score_output = _run_vm_command_when_unpaused(
                    _run_commands, runtime, ["score"], restore_snapshot=pinned_specialist_snapshot
                )
            except Exception as exc:
                graph.setdefault("analysis", {})["specialist_branch_promotion_candidate_read_failures"] = int(
                    graph.setdefault("analysis", {}).get("specialist_branch_promotion_candidate_read_failures") or 0
                ) + 1
                print(
                    f"[interactive_fiction] specialist promotion candidate skipped "
                    f"story={graph.get('story_id')} specialist={name} reason='pinned_snapshot_unreadable' "
                    f"snapshot={str(pinned_specialist_snapshot)!r} error={exc!r} canonical_commit=False",
                    flush=True,
                )
                continue
            current_score_probe = {"raw_action_response": current_score_output}
            candidate_score_probe = {"raw_action_response": candidate_score_output}
            current_score = _probe_score(current_score_probe)
            candidate_score = _probe_score(candidate_score_probe)
            disclosed_max = _probe_score_max(candidate_score_probe) or _probe_score_max(current_score_probe)
            if disclosed_max is not None:
                scoring = graph.setdefault("analysis", {}).setdefault("scoring", {})
                scoring["maximum_score"] = int(disclosed_max)
                scoring["completion_objective"] = f"score:{int(disclosed_max)}/{int(disclosed_max)}"
            if current_score is not None and candidate_score is not None and candidate_score < current_score:
                continue

            # Once the world has proved a light-gated region, preserve the
            # capability rather than a story noun. A flashlight, torch, lantern,
            # candle, or other usable carried light all satisfy the same rule.
            if _portable_light_still_needed(graph):
                current_light_score = _probe_light_capability_score(graph, ifplayer)
                candidate_light_score = _probe_light_capability_score(graph, specialist_state)
                if current_light_score >= 2 and candidate_light_score < 2:
                    continue

            # A branch that throws away current portable capabilities needs a much
            # stronger reason than exploration alone.  This prevents a scout that
            # is geographically ahead but strategically damaged from replacing a
            # healthier Agatha timeline.
            lost_inventory = current_inventory - specialist_inventory
            score_gain = (candidate_score - current_score) if candidate_score is not None and current_score is not None else 0
            if lost_inventory and score_gain <= 0 and len(unseen) < 5:
                continue

            replay_rows: list[tuple[str, Path, dict[str, Any], str, str]] = []
            restore_snapshot = fork_snapshot
            source_semantic = hashlib.sha256(
                _semantic_state_signature_basis(
                    str(fork_state.get("observation") or ""),
                    str(fork_state.get("inventory_text") or ""),
                ).encode("utf-8")
            ).hexdigest()[:16]
            replay_failed = False
            for step_index, action in enumerate(actions, start=1):
                token = hashlib.sha256(f"{name}|{fork_sig}|{step_index}|{action}|{time.time_ns()}".encode("utf-8")).hexdigest()[:20]
                replay_save = snapshot_dir / f".agatha-specialist-promotion-{token}.sav"
                try:
                    probe = _run_vm_command_when_unpaused(
                        _probe_snapshot, runtime, snapshot_dir=snapshot_dir, restore_snapshot=restore_snapshot,
                        save_snapshot=replay_save, action=action, source_signature=source_semantic,
                        source_semantic_signature=source_semantic, eager_snapshot=True,
                        speculative_only=False,
                    )
                except Exception:
                    replay_failed = True
                    break
                if not bool(probe.get("snapshot_saved")) or not replay_save.is_file() or probe.get("terminal_status"):
                    replay_failed = True
                    break
                room_info = _static_room_for_probe(graph, probe) or {}
                room_id = str(room_info.get("id") or probe.get("structural_room_id") or "")
                raw_signature = str(probe.get("signature") or "")
                if not raw_signature:
                    replay_failed = True
                    break
                replay_rows.append((action, replay_save, dict(probe), room_id, raw_signature))
                restore_snapshot = replay_save
                source_semantic = raw_signature

            if replay_failed or not replay_rows:
                for _action, path, _probe, _room, _raw in replay_rows:
                    path.unlink(missing_ok=True)
                continue

            final_action, final_temp, final_probe, final_room, final_raw_signature = replay_rows[-1]
            replay_inventory = {
                _normalized_object_name(item).casefold()
                for item in _inventory_object_phrases(str(final_probe.get("inventory_text") or ""))
                if _normalized_object_name(item)
            }
            try:
                replay_score_output = _run_vm_command_when_unpaused(
                    _run_commands, runtime, ["score"], restore_snapshot=final_temp
                )
                replay_score = _probe_score({"raw_action_response": replay_score_output})
            except Exception:
                replay_score = None
                replay_failed = True
            if (
                replay_failed
                or final_raw_signature != specialist_signature
                or final_room != specialist_room
                or replay_inventory != specialist_inventory
                or (candidate_score is not None and replay_score is not None and replay_score != candidate_score)
            ):
                for _action, path, _probe, _room, _raw in replay_rows:
                    path.unlink(missing_ok=True)
                graph.setdefault("analysis", {})["specialist_branch_promotion_replay_rejections"] = int(
                    graph.setdefault("analysis", {}).get("specialist_branch_promotion_replay_rejections") or 0
                ) + 1
                continue

            # Integrate only after the entire branch has matched.  Each replayed
            # command becomes an ordinary canonical transition/state, so the graph
            # records exactly what Agatha validated instead of a synthetic jump.
            previous_sig = fork_sig
            previous_state = state_by_sig.get(previous_sig) or fork_state
            previous_id = str(previous_state.get("id") or f"state:{previous_sig}")
            fork_path = list(fork_state.get("path") or [])
            integrated_path = list(fork_path)
            final_canonical_sig = previous_sig
            final_canonical_state = previous_state
            for action, temp_path, probe, room_id, raw_signature in replay_rows:
                canonical_sig = _structuralized_state_signature(raw_signature, room_id) if room_id else raw_signature
                canonical_id = f"state:{canonical_sig}"
                target_snapshot = snapshot_dir / f"{canonical_sig}.sav"
                os.replace(temp_path, target_snapshot)
                _extend_snapshot_transcript(
                    Path(str(previous_state.get("snapshot") or fork_snapshot)), target_snapshot,
                    command=action,
                    response=str(probe.get("raw_action_response") or probe.get("action_response") or probe.get("observation") or ""),
                    agent="Agatha",
                )
                integrated_path.append(action)
                state = {
                    **probe,
                    "signature": canonical_sig,
                    "id": canonical_id,
                    "path": list(integrated_path),
                    "snapshot": str(target_snapshot),
                    "structural_room_id": room_id,
                    "arrival_action": _canonical_direction_from_action(action),
                }
                state_by_sig[canonical_sig] = state
                if not any(str(node.get("id") or "") == canonical_id for node in graph.get("nodes", [])):
                    graph["nodes"].append({
                        "id": canonical_id, "type": "state",
                        "name": str(probe.get("label") or _room_label(str(probe.get("observation") or ""))),
                        "observation": str(probe.get("observation") or ""),
                        "inventory": str(probe.get("inventory_text") or ""),
                        "path": list(integrated_path), "structural_room_id": room_id,
                        "terminal_status": probe.get("terminal_status"),
                    })
                edge_key = (previous_id, canonical_id, action)
                if edge_key not in transition_keys:
                    transition_keys.add(edge_key)
                    graph["edges"].append({
                        "from": previous_id, "to": canonical_id, "type": "transition",
                        "action": action, "response": str(probe.get("action_response") or "")[:1000],
                    })
                if canonical_id not in session.setdefault("visited_nodes", []):
                    session["visited_nodes"].append(canonical_id)
                if canonical_id not in session.setdefault("discovered_nodes", []):
                    session["discovered_nodes"].append(canonical_id)
                _record_exact_state_objects(graph, state)
                _update_item_ledger(graph, state)
                _record_semantic_memory_evidence(graph, state, action, "", include_observation=True)
                previous_sig = canonical_sig
                previous_id = canonical_id
                previous_state = state
                final_canonical_sig = canonical_sig
                final_canonical_state = state

            session["current_node"] = str(final_canonical_state.get("id") or f"state:{final_canonical_sig}")
            session["inventory"] = list(_inventory_names(final_canonical_state))
            session.setdefault("events", []).append({
                "sequence": sequence, "type": "specialist_branch_promoted",
                "specialist": name, "fork_state": f"state:{fork_sig}",
                "target_state": str(session["current_node"]), "commands": list(actions),
                "new_rooms": list(unseen), "quality": int(quality),
                "score_before": current_score, "score_after": candidate_score,
                "canonical_commit": True,
            })
            sequence += 1
            graph.setdefault("analysis", {})["specialist_branch_promotions"] = int(
                graph.setdefault("analysis", {}).get("specialist_branch_promotions") or 0
            ) + 1
            graph["analysis"]["latest_specialist_branch_promotion"] = {
                "specialist": name, "fork_signature": fork_sig,
                "target_signature": final_canonical_sig, "commands": list(actions),
                "new_rooms": list(unseen), "score_before": current_score,
                "score_after": candidate_score,
            }
            promotion_key = str(slot.get("promotion_key") or "")
            if promotion_key:
                consumed = [
                    str(value) for value in (
                        graph["analysis"].get("consumed_specialist_branch_promotions") or ()
                    ) if str(value)
                ]
                if promotion_key not in consumed:
                    consumed.append(promotion_key)
                graph["analysis"]["consumed_specialist_branch_promotions"] = consumed[-512:]
            # A validated promotion changes Agatha's *execution* timeline, not only
            # presentation/material metadata.  Advance the dedicated canonical VM
            # token before publishing the promoted player or invalidating sibling
            # specialist branches.  Leaving this token on the fork state lets later
            # cleanup/reseed code treat the promoted save as historical while the
            # authoritative lane still restores the stale fork snapshot.
            canonical_agatha_signature = str(final_canonical_sig)
            graph.setdefault("analysis", {})["canonical_agatha_signature"] = canonical_agatha_signature
            set_live_player(str(session["current_node"]), final_canonical_state, write_now=True)
            if final_canonical_sig not in queue:
                queue.appendleft(final_canonical_sig)

            # Promotion changes Agatha's actual timeline.  Every specialist branch
            # from the previous Agatha timeline is now historical, so invalidate
            # the expedition generation.  In-flight callbacks see their captured
            # expedition key become stale and cannot integrate; the next scheduler
            # pass forks a fresh Perot/Holmes/Watson roster from promoted Agatha.
            with specialist_live_lock:
                specialist_expedition_key = None
                # The promoted expedition belongs to the old Agatha timeline.
                # Remove its live rows immediately so the same private branch cannot
                # be offered and replayed again on the next scheduler turn.  Any
                # in-flight callback carries the old expedition key and is already
                # rejected by the generation guard.
                specialist_expedition_slots.clear()
                specialist_live.clear()

            _register_material_progress(
                "specialist_branch_promoted",
                f"{name}:{fork_sig[:12]}->{final_canonical_sig[:12]}:{len(actions)} commands",
            )
            material_anchor_signature = final_canonical_sig
            graph.setdefault("analysis", {})["material_anchor_signature"] = final_canonical_sig
            pathfinder_retry_nonce += 1
            pathfinder_expedition_kind = ""
            pathfinder_expedition_target = ""
            pathfinder_expedition_route = ()
            pathfinder_expedition_source_sig = ""
            pathfinder_expedition_material_generation = int(material_progress_generation)
            for pinned in promotion_pins:
                pinned.unlink(missing_ok=True)
            print(
                f"[interactive_fiction] Agatha promoted validated specialist branch "
                f"story={graph.get('story_id')} specialist={name} fork={fork_sig[:16]} "
                f"target={final_canonical_sig[:16]} commands={len(actions)} "
                f"new_rooms={len(unseen)} score_before={current_score} score_after={candidate_score} "
                f"canonical_commit=True",
                flush=True,
            )
            return True
        for pinned in promotion_pins:
            pinned.unlink(missing_ok=True)
        return False

    while (
        resume_pending_active_sig
        or queue
        or fallback_queue
        or deferred_room_state_keys
        or inactive_recovery_states
        or _actionable_structural_debt_count() > 0
        or bool(_current_pathfinder_advice().get("navigation_action"))
        or bool(_pending_solve_execution()[1])
    ) and not game_completed and not interrupt_stop_requested.is_set() and not operator_quit_requested.is_set():
        _wait_if_ui_paused()
        if interrupt_stop_requested.is_set() or operator_quit_requested.is_set():
            break
        _consume_human_guidance()

        # A specialist that has materially outrun a stalled Agatha is useful only
        # if the authoritative lane actually consumes the promotion candidate.
        # The validator existed previously but was never called, leaving Agatha
        # trapped in her tiny canonical world while scouts kept discovering rooms.
        if _maybe_promote_validated_specialist_branch():
            _publish_pathfinder_snapshot()
            continue

        # Specialist callbacks may publish knowledge from worker threads, but only
        # the authoritative scheduler lane may mutate Agatha's active plan. Consume
        # the signal here at a safe scheduling boundary; never load/copy a specialist
        # save and never change the canonical material anchor.
        if specialist_material_replan_requested.is_set():
            specialist_material_replan_requested.clear()
            discovery = dict(graph.setdefault("analysis", {}).get("latest_specialist_material_discovery") or {})
            pathfinder_retry_nonce += 1
            pathfinder_expedition_kind = ""
            pathfinder_expedition_target = ""
            pathfinder_expedition_route = ()
            pathfinder_expedition_source_sig = ""
            pathfinder_expedition_material_generation = int(material_progress_generation)
            pathfinder_expedition_continuity["expected_room"] = ""
            graph.setdefault("analysis", {})["specialist_material_replans"] = int(
                graph.setdefault("analysis", {}).get("specialist_material_replans") or 0
            ) + 1
            print(
                f"[interactive_fiction] canonical replan story={graph.get('story_id')} "
                f"reason='specialist_material_discovery' generation={material_progress_generation} "
                f"discovery={discovery!r} canonical_commit=False",
                flush=True,
            )
            _publish_pathfinder_snapshot()

        # Surface authoritative scheduler work even before a VM command has
        # been chosen.  This is presentation telemetry only: it never influences
        # ordering or solve policy.  It lets the operator distinguish a live
        # planning pass from an actually idle/dead Agatha lane.
        if not agatha_command_inflight:
            agatha_command_activity["phase"] = "planning"
            agatha_command_activity["current_action"] = ""
            agatha_command_activity["planning_cycles"] = int(
                agatha_command_activity.get("planning_cycles") or 0
            ) + 1

        solve_execution_lock_sig, solve_execution_lock_action = _pending_solve_execution()
        solve_execution_lock = bool(solve_execution_lock_sig and solve_execution_lock_action)
        if solve_execution_lock:
            solve_state = graph.setdefault("analysis", {}).setdefault("solve_phase", {})
            lock_key = f"{solve_execution_lock_sig}|{solve_execution_lock_action}"
            if str(solve_state.get("pending_scheduler_key") or "") == lock_key:
                solve_state["pending_scheduler_seen"] = int(
                    solve_state.get("pending_scheduler_seen") or 0
                ) + 1
            else:
                solve_state["pending_scheduler_key"] = lock_key
                solve_state["pending_scheduler_seen"] = 1
            if int(solve_state.get("pending_scheduler_seen") or 0) > 2:
                raise RuntimeError(
                    "interactive-fiction solve executor stalled before VM submission: "
                    f"state={solve_execution_lock_sig!r} "
                    f"action={solve_execution_lock_action!r} "
                    f"seen={int(solve_state.get('pending_scheduler_seen') or 0)}"
                )
        # A loaded Solution is not itself a lock. Own the lane only when the
        # *current canonical Agatha state* has a concrete runnable Solution
        # route/action. This is the safety valve for partial Solutions: when no
        # step is currently runnable, normal solver/pathfinder/specialists resume.
        solution_live_sig = _current_live_state_signature()
        solution_live_state = state_by_sig.get(solution_live_sig) if solution_live_sig else None
        solution_live_rows = (
            _story_solution_action_rows(solution_live_state)
            if story_solutions and solution_live_state else []
        )
        if solution_live_rows:
            solution_execution_owned.set()
            # A concrete Solution route/action supersedes any asynchronous
            # continuous-navigation proposition that was armed on an earlier
            # scheduler turn.  Cancel only execution state; planner knowledge and
            # retry evidence remain intact.  If this Solution work later becomes
            # unrunnable, the ownership gate clears and normal pathfinding can arm
            # fresh work immediately.
            continuous_motion_force_sig = ""
            continuous_motion_force_action = ""
            continuous_motion_force_kind = ""
            continuous_motion_force_target = ""
            continuous_motion_force_route = ()
            pathfinder_expedition_kind = ""
            pathfinder_expedition_target = ""
            pathfinder_expedition_route = ()
            pathfinder_expedition_source_sig = ""
            pathfinder_expedition_continuity["expected_room"] = ""
        else:
            solution_execution_owned.clear()

        # Specialists are generic stall-recovery helpers only. Navigation regions
        # such as compiler-tagged mazes do not change Agatha's behavior, objective,
        # pathfinder, or specialist lifecycle. The Magic Compass Device protects
        # structural room identity/topology at the graph-memory boundary; ordinary
        # room-ID pathfinding continues unchanged through that space.
        now_specialist = time.monotonic()
        current_specialist_attempt_count = len(attempted_keys)
        current_specialist_material_generation = int(material_progress_generation)
        specialist_anchor_sig = str(_current_live_state_signature() or "")
        specialist_anchor_state = state_by_sig.get(specialist_anchor_sig) if specialist_anchor_sig else None
        specialist_anchor_room = str(
            (specialist_anchor_state or {}).get("structural_room_id") or ""
        ).strip()

        if current_specialist_material_generation != specialist_on_demand_last_material_generation:
            specialist_on_demand_last_material_generation = current_specialist_material_generation
            specialist_on_demand_progress_attempt_count = current_specialist_attempt_count
            specialist_on_demand_last_attempt_count = current_specialist_attempt_count
            specialist_on_demand_last_activity_at = now_specialist
            # Generic stall expeditions retire as soon as Agatha makes genuine
            # material progress. Navigation geography never owns specialist state.
            if specialist_on_demand_active:
                with specialist_live_lock:
                    specialist_expedition_key = None
                    specialist_expedition_slots.clear()
                    for row in specialist_live.values():
                        row["deployed"] = False
                        row["kind"] = "waiting"
                        row["status"] = "waiting_for_agatha_progress"
                        row["target"] = ""
                        row["mission_target"] = ""
                        row["route_step"] = 0
                        row["route_len"] = 0
                        row["route_complete"] = True
                specialist_on_demand_active = False
                specialist_on_demand_reason = ""
                specialist_help_target = ""
                specialist_help_kind = ""
                specialist_help_started_generation = -1
                graph.setdefault("analysis", {})["specialist_on_demand_retires"] = int(
                    graph.setdefault("analysis", {}).get("specialist_on_demand_retires") or 0
                ) + 1
        elif current_specialist_attempt_count != specialist_on_demand_last_attempt_count:
            # Keep the timestamp of the most recent command for diagnostics, but
            # deliberately DO NOT reset the material-progress stall window.
            specialist_on_demand_last_attempt_count = current_specialist_attempt_count

        attempts_without_material_progress = max(
            0, current_specialist_attempt_count - specialist_on_demand_progress_attempt_count
        )
        seconds_without_material_progress = max(
            0.0, now_specialist - specialist_on_demand_last_activity_at
        )
        specialist_stalled = bool(
            not solve_execution_lock
            and not solution_execution_owned.is_set()
            and specialist_anchor_state is not None
            and (
                attempts_without_material_progress >= specialist_on_demand_stall_attempts
                or seconds_without_material_progress >= specialist_on_demand_stall_seconds
            )
        )
        # Specialists are additive help only.  Keep an explicit runtime switch so
        # Agatha's baseline pathfinder can be acceptance-tested in isolation.
        # Disabling specialists must not alter mission selection, pathfinding,
        # frontier recovery, Puzzle ownership, or canonical VM execution.
        specialist_execution_enabled = str(
            os.environ.get("CINTERFORGE_IF_SPECIALISTS", "1")
        ).strip().casefold() not in {"0", "false", "no", "off"}

        # Capture Agatha's actual navigation objective, never a made-up "help"
        # target. Prefer the installed canonical expedition because it is the
        # decision Agatha is already executing. If no route is installed, use the
        # current forced-motion objective or fresh pathfinder advice for the live
        # canonical state. This read does not change Agatha's behavior; it only
        # gives private specialists the same destination.
        current_help_target = str(pathfinder_expedition_target or "").strip()
        current_help_kind = str(pathfinder_expedition_kind or "").strip()
        if not current_help_target:
            current_help_target = str(continuous_motion_force_target or "").strip()
            current_help_kind = str(continuous_motion_force_kind or "").strip()
        if specialist_stalled and not current_help_target:
            help_advice = _current_pathfinder_advice()
            if str(help_advice.get("live_signature") or "") == specialist_anchor_sig:
                current_help_target = str(help_advice.get("navigation_target") or "").strip()
                current_help_kind = str(help_advice.get("navigation_kind") or "").strip()

        # A stalled explorer can have a perfectly real canonical mission -- reach
        # undiscovered structural geography -- while having no executable route
        # to any target yet.  That is precisely when private navigation scouts
        # are useful.  Do not require Agatha to already know the route before Help
        # may deploy.  Reuse the canonical pathfinder snapshot's own ordered
        # geographic debt and give every specialist the SAME target.  This does
        # not retarget/pause Agatha; it merely names one existing exploration debt
        # item for parallel route discovery.
        if specialist_stalled and not current_help_target:
            with pathfinder_lock:
                stalled_snapshot = dict(pathfinder_snapshot)
            if str(stalled_snapshot.get("live_signature") or "") == specialist_anchor_sig:
                for candidate_target in stalled_snapshot.get("geographic_target_rooms") or ():
                    candidate_target = str(candidate_target or "").strip()
                    if candidate_target and candidate_target != specialist_anchor_room:
                        current_help_target = candidate_target
                        current_help_kind = "undiscovered_geography"
                        graph.setdefault("analysis", {})["specialist_stall_target_from_geographic_debt"] = int(
                            graph.setdefault("analysis", {}).get("specialist_stall_target_from_geographic_debt") or 0
                        ) + 1
                        break

        specialist_should_deploy = bool(
            specialist_execution_enabled
            and not solve_execution_lock
            and not solution_execution_owned.is_set()
            and specialist_anchor_state is not None
            and specialist_stalled
            and current_help_target
        )
        specialist_deploy_reason = "stall"
        graph.setdefault("analysis", {})["specialist_on_demand_stall"] = {
            "attempts_without_material_progress": int(attempts_without_material_progress),
            "attempt_threshold": int(specialist_on_demand_stall_attempts),
            "seconds_without_material_progress": round(float(seconds_without_material_progress), 3),
            "seconds_threshold": float(specialist_on_demand_stall_seconds),
            "material_generation": int(current_specialist_material_generation),
            "reason": specialist_deploy_reason if specialist_should_deploy else "",
            "active": bool(specialist_on_demand_active),
            "execution_enabled": bool(specialist_execution_enabled),
            "mission_target": str(specialist_help_target or current_help_target or ""),
            "mission_kind": str(specialist_help_kind or current_help_kind or ""),
            "target_available": bool(current_help_target or specialist_help_target),
        }
        if specialist_should_deploy:
            if not specialist_on_demand_active:
                specialist_on_demand_active = True
                specialist_on_demand_reason = "stall"
                specialist_help_target = str(current_help_target or "").strip()
                specialist_help_kind = str(current_help_kind or "").strip() or "geography"
                specialist_help_started_generation = int(material_progress_generation)
                graph.setdefault("analysis", {})["specialist_on_demand_deployments"] = int(
                    graph.setdefault("analysis", {}).get("specialist_on_demand_deployments") or 0
                ) + 1
                print(
                    f"[interactive_fiction] specialists deployed on demand "
                    f"story={graph.get('story_id')} state={specialist_anchor_sig[:16]} "
                    f"reason='stall' room={specialist_anchor_room!r} "
                    f"mission_target={specialist_help_target!r} mission_kind={specialist_help_kind!r} "
                    f"stalled_attempts={attempts_without_material_progress} "
                    f"stalled_seconds={seconds_without_material_progress:.1f}",
                    flush=True,
                )
            _ensure_specialist_expedition(specialist_anchor_sig, specialist_anchor_state)

        # Specialists are scouts, never alternate owners of Agatha's VM. Their
        # private branches publish graph/runtime evidence only. Even an exactly
        # replayable specialist future must be reached later by the serialized
        # canonical Agatha executor from her current save; direct branch promotion
        # would bypass the one-command/one-state ownership invariant and can roll
        # inventory/world state backward.
        graph.setdefault("analysis", {})["specialist_direct_branch_promotion_enabled"] = False

        # A durable solve command is already the decision.  Do not spend this
        # scheduler turn generating more planner/specialist work before it runs.
        if not solve_execution_lock:
            _publish_pathfinder_snapshot()

        # Hard no-idle watchdog.  Queue length is not evidence of gameplay: v353
        # demonstrated that hundreds of queued/deferred states can churn through
        # filtering and async-pending yields while the attempted-action counter
        # remains completely unchanged.  If no command has actually committed for
        # the watchdog interval, ask the pathfinder to hydrate/re-evaluate its LIVE
        # destination set and move that live state to the authoritative lane.  The
        # watchdog never invents movement commands of its own.
        # Only an actual canonical Agatha completion (or a committed canonical
        # transit) proves that the player lane is alive.  attempted_keys also
        # includes planner/speculative bookkeeping, so using its size here can
        # mask a dead canonical lane indefinitely while internal work churns.
        current_command_count = int(agatha_command_activity.get("completed") or 0)
        current_transit_serial = int(pathfinder_transit_commit_serial)
        now_motion = time.monotonic()
        if solve_execution_lock:
            continuous_motion_last_command_count = current_command_count
            continuous_motion_last_transit_serial = current_transit_serial
            continuous_motion_last_commit_at = now_motion
        elif (
            current_command_count != continuous_motion_last_command_count
            or current_transit_serial != continuous_motion_last_transit_serial
        ):
            continuous_motion_last_command_count = current_command_count
            continuous_motion_last_transit_serial = current_transit_serial
            continuous_motion_last_commit_at = now_motion
        elif (
            not solution_execution_owned.is_set()
            and not agatha_command_inflight
            and now_motion - continuous_motion_last_commit_at >= continuous_motion_stall_seconds
        ):
            scheduled_motion = _schedule_pathfinder_continuous_motion()
            if scheduled_motion:
                graph.setdefault("analysis", {})["continuous_motion_watchdog_fires"] = int(
                    graph.setdefault("analysis", {}).get("continuous_motion_watchdog_fires") or 0
                ) + 1
                continuous_motion_last_commit_at = now_motion
            else:
                # A silent canonical lane with no planner command is a scheduler
                # recovery event, not permission to spin historical/frontier
                # bookkeeping.  Rehydrate the one canonical material anchor so
                # Puzzle/Device ownership and ordinary geography are arbitrated
                # again from Agatha's exact live VM state.
                graph.setdefault("analysis", {})["continuous_motion_watchdog_reseeds"] = int(
                    graph.setdefault("analysis", {}).get("continuous_motion_watchdog_reseeds") or 0
                ) + 1
                if _reseed_from_material_anchor_goals("continuous_motion_watchdog"):
                    continuous_motion_last_commit_at = now_motion
                    continue
                # Avoid a hot retry loop if there is genuinely no actionable debt.
                continuous_motion_last_commit_at = now_motion

        # A dry executable frontier is not a reason to search/promote another
        # saved VM snapshot.  The canonical graph already remembers the gameplay
        # debt; the current material anchor is the execution root.  Rehydrate that
        # root directly with characters, devices, and rooms containing undiscovered
        # objects.  `_reseed_from_material_anchor_goals` also discards parked
        # scheduler entries so they cannot pull execution back into historical
        # state-search behavior.
        if (
            not solve_execution_lock
            and not solution_execution_owned.is_set()
            and not resume_pending_active_sig
            and not continuous_motion_force_sig
            and not queue
            and not fallback_queue
            and deferred_room_state_keys
        ):
            remaining_debt = _actionable_structural_debt_count()
            if remaining_debt > 0 and _reseed_from_material_anchor_goals(
                "dry_path_semantic_hydration"
            ):
                continue
            if remaining_debt <= 0:
                break

        # The queues can also drain with no deferred entries at all (for example
        # after resume compaction).  Canonical geography is still authoritative:
        # rebuild it before the code below attempts to pop a queue.
        if (
            not solve_execution_lock
            and not solution_execution_owned.is_set()
            and not resume_pending_active_sig
            and not continuous_motion_force_sig
            and not queue
            and not fallback_queue
        ):
            remaining_debt = _actionable_structural_debt_count()
            if remaining_debt > 0:
                if _reseed_from_material_anchor_goals("empty_frontier_gameplay_debt"):
                    continue
                # A False return does not necessarily mean recovery failed.  The
                # reseed helper deliberately returns False when the pathfinder did
                # not arm an immediate transit but it DID queue Agatha's exact
                # live state for an ordinary Puzzle/Device/frontier service pass.
                # In that case, fall through and service the newly queued live
                # state in this scheduler pass.  Only fail loudly when recovery
                # produced neither a pathfinder command nor executable queue work.
                if not queue and not fallback_queue:
                    checkpoint("material_anchor_recovery_required", quick=True)
                    raise RuntimeError(
                        f"interactive-fiction material checkpoint is unavailable "
                        f"with {remaining_debt} actionable structural obligations "
                        f"remaining for {graph.get('story_id')}"
                    )
            # If recovery queued Agatha's exact live state, ordinary canonical
            # Puzzle/Device/frontier service owns this same scheduler pass.  Do
            # not run the terminal dry-planner path below: that path is only for
            # a genuinely empty executable frontier.  Previously the code
            # correctly queued the live state but then immediately published one
            # more planner request and fell through to ``break`` before the queued
            # Puzzle handoff could execute.  This stranded any parent Puzzle route
            # when a second local Puzzle appeared at its boundary (for example a
            # required-Device return route meeting a lock).
            if queue or fallback_queue:
                pass
            else:
                # No scheduled frontier work remains, but pathfinding still owns
                # continuous motion. Publish the freshest live graph and give the
                # dedicated planner one short handoff window to return its next route.
                # This is not a new fallback policy: the worker itself chooses among
                # geography, characters, and ordinary wander targets.
                _publish_pathfinder_snapshot()
                pathfinder_ready.wait(timeout=0.10)
                if _schedule_pathfinder_continuous_motion():
                    continue

                break

        forced_motion_pick = False
        forced_motion_action = ""
        forced_motion_kind = ""
        forced_motion_target = ""
        forced_motion_route: tuple[str, ...] = ()
        adopted_planner_advice: dict[str, Any] = {}
        inflight_resume_sig = ""
        inflight_resume_action = ""
        if agatha_command_inflight:
            # Only a command issued from the current canonical Agatha state may
            # own the parser across scheduler passes.  Legacy traversal can still
            # have completed/retained work associated with historical states;
            # those results are knowledge only and must never restore an old save
            # or become Agatha's authoritative successor.
            canonical_inflight_sig = _current_live_state_signature()
            for inflight_source_id, inflight_action_value in tuple(agatha_command_inflight):
                candidate_inflight_sig = (
                    str(inflight_source_id).split(":", 1)[1]
                    if str(inflight_source_id).startswith("state:") else ""
                )
                if (
                    candidate_inflight_sig
                    and candidate_inflight_sig == canonical_inflight_sig
                    and candidate_inflight_sig in state_by_sig
                ):
                    inflight_resume_sig = candidate_inflight_sig
                    inflight_resume_action = str(inflight_action_value)
                    break
        solve_phase_preemptive_pick = False
        solution_preemptive_pick = False

        # The objective executor owns scheduling ahead of asynchronous pathfinder
        # advice and watchdog continuous-motion replays.  Previously those two
        # sources were consumed first, so a permanently-fed planner queue could
        # keep a correctly selected puzzle hypothesis at attempts_on_plan == 0
        # forever.  Ask the solve executor first on every turn; it returns a
        # state only when an executable committed/strong hypothesis exists.
        combined_solve_frontier = deque(queue)
        combined_solve_frontier.extend(
            candidate_sig for candidate_sig in fallback_queue
            if candidate_sig not in combined_solve_frontier
        )

        # In solved-execution mode the human-readable Solution is an oracle, not
        # a decorative candidate source.  Any live frontier state that can execute
        # an unfinished Solution step preempts ordinary exploration/pathfinding.
        # This keeps canonical execution on the known plan while still using the
        # normal VM, save, routing, and validation machinery.
        solution_preemptive_sig = solution_live_sig if solution_execution_owned.is_set() else None

        preemptive_solve_sig = (
            _pop_solve_phase_frontier(combined_solve_frontier)
            if combined_solve_frontier and not solve_execution_lock else None
        )

        # Boss/Puzzle ownership is a property of Agatha's one canonical VM state,
        # not of whichever historical frontier snapshot happens to win ordinary
        # exploration arbitration.  Decide that ownership before selecting a
        # frontier state.  A reactive Boss outranks a deterministic Puzzle; a
        # Puzzle with a local parser command outranks clue solving/pathfinding; a
        # Puzzle whose next step is remote Device transportation delegates only
        # that transportation to the canonical pathfinder route.  Historical
        # saves remain useful evidence, but may never steal an owned canonical
        # turn.
        canonical_runtime_sig = str(_current_live_state_signature() or "")
        canonical_runtime_state = state_by_sig.get(canonical_runtime_sig) if canonical_runtime_sig else None
        runtime_boss_preempt = False
        runtime_puzzle_preempt = False
        runtime_puzzle_navigation: dict[str, Any] = {}
        if canonical_runtime_state is not None and not solution_execution_owned.is_set():
            runtime_boss_actions, _runtime_boss_repeats, _runtime_boss_owners = _boss_runtime_actions(
                canonical_runtime_state
            )
            runtime_boss_preempt = bool(runtime_boss_actions)
            if not runtime_boss_preempt and _active_puzzle_ids():
                runtime_puzzle_actions, _runtime_puzzle_owners = _puzzle_runtime_actions(
                    canonical_runtime_state
                )
                runtime_puzzle_preempt = bool(runtime_puzzle_actions)
                if not runtime_puzzle_preempt:
                    candidate_runtime_navigation = _current_pathfinder_advice()
                    if str(candidate_runtime_navigation.get("worker_kind") or "") == "puzzle_dependency":
                        runtime_puzzle_navigation = dict(candidate_runtime_navigation)

        # Planner advice is only populated by the ordinary planner-adoption
        # branch below. Runtime Boss/Puzzle ownership, persistent transit, and
        # resume preemption deliberately bypass that branch, so keep the local
        # initialized for the common post-arbitration dispatch.
        planner_pick = None

        if inflight_resume_sig and inflight_resume_action:
            # Once a command has been issued, it owns the parser until its VM
            # result is consumed. New Boss/Puzzle/Pathfinding objectives may be
            # discovered meanwhile, but they become the next turn rather than
            # preempting an already-running interpreter command.
            sig = inflight_resume_sig
            fallback_mode = False
            solve_phase_preemptive_pick = False
            solution_preemptive_pick = False
            continuous_motion_force_sig = ""
            continuous_motion_force_action = ""
            continuous_motion_force_kind = ""
            continuous_motion_force_target = ""
            continuous_motion_force_route = ()
            try:
                queue.remove(sig)
            except ValueError:
                pass
        elif runtime_boss_preempt or runtime_puzzle_preempt:
            sig = canonical_runtime_sig
            fallback_mode = False
            solve_phase_preemptive_pick = False
            solution_preemptive_pick = False
            continuous_motion_force_sig = ""
            continuous_motion_force_action = ""
            continuous_motion_force_kind = ""
            continuous_motion_force_target = ""
            continuous_motion_force_route = ()
            try:
                queue.remove(sig)
            except ValueError:
                pass
            if sig in fallback_queued:
                fallback_queued.discard(sig)
                try:
                    fallback_queue.remove(sig)
                except ValueError:
                    pass
            graph.setdefault("analysis", {})[
                "canonical_runtime_owner_preemptions"
            ] = int(
                graph.setdefault("analysis", {}).get("canonical_runtime_owner_preemptions") or 0
            ) + 1
        elif runtime_puzzle_navigation:
            # Puzzle owns the objective; Pathfinding owns this transportation
            # command. Make that ownership executable immediately instead of
            # passing it back through the legacy planner-advice arbitration path.
            # This is the canonical Puzzle -> Device / boundary bridge.
            sig = canonical_runtime_sig
            fallback_mode = False
            solve_phase_preemptive_pick = False
            solution_preemptive_pick = False
            forced_motion_pick = True
            forced_motion_action = str(runtime_puzzle_navigation.get("navigation_action") or "").strip()
            forced_motion_kind = str(runtime_puzzle_navigation.get("navigation_kind") or "")
            forced_motion_target = str(runtime_puzzle_navigation.get("navigation_target") or "")
            forced_motion_route = tuple(
                str(v) for v in (runtime_puzzle_navigation.get("navigation_route") or ())
            )
            adopted_planner_advice = {}
            pathfinder_expedition_kind = forced_motion_kind
            pathfinder_expedition_target = forced_motion_target
            pathfinder_expedition_route = forced_motion_route
            pathfinder_expedition_source_sig = str(sig)
            pathfinder_expedition_material_generation = int(material_progress_generation)
            pathfinder_expedition_continuity["expected_room"] = _state_structural_room_id(str(sig))
            # A watchdog force for the same objective is redundant once direct
            # ownership has consumed the route. Clear it so it cannot re-arm the
            # first leg before this command commits.
            continuous_motion_force_sig = ""
            continuous_motion_force_action = ""
            continuous_motion_force_kind = ""
            continuous_motion_force_target = ""
            continuous_motion_force_route = ()
            try:
                queue.remove(sig)
            except ValueError:
                pass
            if sig in fallback_queued:
                fallback_queued.discard(sig)
                try:
                    fallback_queue.remove(sig)
                except ValueError:
                    pass
            graph.setdefault("analysis", {})[
                "canonical_puzzle_navigation_preemptions"
            ] = int(
                graph.setdefault("analysis", {}).get("canonical_puzzle_navigation_preemptions") or 0
            ) + 1
            print(
                f"[interactive_fiction] canonical Puzzle transit owns turn "
                f"story={graph.get('story_id')} state={str(sig)[:16]} "
                f"kind={forced_motion_kind!r} target={forced_motion_target!r} "
                f"action={forced_motion_action!r} route_len={len(forced_motion_route)}",
                flush=True,
            )
        elif solve_execution_lock:
            sig = solve_execution_lock_sig
            fallback_mode = False
            solve_phase_preemptive_pick = False
            continuous_motion_force_sig = ""
            continuous_motion_force_action = ""
            continuous_motion_force_kind = ""
            continuous_motion_force_target = ""
            continuous_motion_force_route = ()
            try:
                queue.remove(sig)
            except ValueError:
                pass
            if sig in fallback_queued:
                fallback_queued.discard(sig)
                try:
                    fallback_queue.remove(sig)
                except ValueError:
                    pass
            graph.setdefault("analysis", {})["solve_phase_execution_locks"] = int(
                graph.setdefault("analysis", {}).get("solve_phase_execution_locks") or 0
            ) + 1
        elif solution_preemptive_sig is not None:
            sig = solution_preemptive_sig
            solution_preemptive_pick = True
            solve_phase_preemptive_pick = False
            fallback_mode = False
            continuous_motion_force_sig = ""
            continuous_motion_force_action = ""
            continuous_motion_force_kind = ""
            continuous_motion_force_target = ""
            continuous_motion_force_route = ()
            try:
                queue.remove(sig)
            except ValueError:
                try:
                    fallback_queue.remove(sig)
                except ValueError:
                    pass
                fallback_queued.discard(sig)
            graph.setdefault("analysis", {})["story_solution_scheduler_preemptions"] = int(
                graph.setdefault("analysis", {}).get("story_solution_scheduler_preemptions") or 0
            ) + 1
        elif continuous_motion_force_sig and continuous_motion_force_sig in state_by_sig:
            # An installed route is persistent execution intent, not another
            # frontier suggestion. Once Pathfinding owns transportation, ordinary
            # clue/solve/exploration scoring may not interrupt it between legs.
            # Boss and local Puzzle ownership have already been checked above;
            # consume the canonical transit command before legacy solve-frontier
            # arbitration can select a historical save and erase that command.
            sig = continuous_motion_force_sig
            continuous_motion_force_sig = ""
            forced_motion_action = continuous_motion_force_action
            continuous_motion_force_action = ""
            forced_motion_kind = continuous_motion_force_kind
            continuous_motion_force_kind = ""
            forced_motion_target = continuous_motion_force_target
            continuous_motion_force_target = ""
            forced_motion_route = tuple(continuous_motion_force_route)
            continuous_motion_force_route = ()
            forced_motion_pick = True
            fallback_mode = False
            if sig in queue:
                try:
                    queue.remove(sig)
                except ValueError:
                    pass
            if sig in fallback_queued:
                fallback_queued.discard(sig)
                try:
                    fallback_queue.remove(sig)
                except ValueError:
                    pass
            planner_pick = None
            graph.setdefault("analysis", {})["persistent_transit_preemptions"] = int(
                graph.setdefault("analysis", {}).get("persistent_transit_preemptions") or 0
            ) + 1
            print(
                f"[interactive_fiction] persistent Pathfinding transit owns turn "
                f"story={graph.get('story_id')} state={str(sig)[:16]} "
                f"kind={forced_motion_kind!r} target={forced_motion_target!r} "
                f"action={forced_motion_action!r} route_len={len(forced_motion_route)}",
                flush=True,
            )
        elif preemptive_solve_sig is not None:
            sig = preemptive_solve_sig
            solve_phase_preemptive_pick = True
            fallback_mode = False
            continuous_motion_force_sig = ""
            continuous_motion_force_action = ""
            continuous_motion_force_kind = ""
            continuous_motion_force_target = ""
            continuous_motion_force_route = ()
            try:
                queue.remove(sig)
            except ValueError:
                try:
                    fallback_queue.remove(sig)
                except ValueError:
                    pass
                fallback_queued.discard(sig)
            frontier_preferred_pops += 1
            graph.setdefault("analysis", {})["solve_phase_priority_pops"] = int(
                graph.setdefault("analysis", {}).get("solve_phase_priority_pops") or 0
            ) + 1
            graph.setdefault("analysis", {})["solve_phase_scheduler_preemptions"] = int(
                graph.setdefault("analysis", {}).get("solve_phase_scheduler_preemptions") or 0
            ) + 1
        else:
            planner_pick = None if (solve_phase_preemptive_pick or solution_preemptive_pick) else _adopt_pathfinder_recommendation()
        if solve_execution_lock:
            planner_pick = None
        elif solution_preemptive_pick:
            planner_pick = None
        elif solve_phase_preemptive_pick:
            planner_pick = None
        elif forced_motion_pick:
            pass
        elif planner_pick is not None:
            sig, fallback_mode, adopted_planner_advice = planner_pick
            if resume_pending_active_sig and sig == resume_pending_active_sig:
                resume_pending_active_sig = ""
                resume_pending_active_fallback = False
            graph.setdefault("analysis", {})["pathfinder_thread_adoptions"] = int(
                graph.setdefault("analysis", {}).get("pathfinder_thread_adoptions") or 0
            ) + 1
        elif resume_pending_active_sig and not solve_execution_lock:
            sig = resume_pending_active_sig
            fallback_mode = resume_pending_active_fallback
            resume_pending_active_sig = ""
            resume_pending_active_fallback = False
            # The human-style checkpoint deliberately persists the material
            # anchor as both the definitive active continuation and the sole
            # primary frontier entry. Consuming the active slot must therefore
            # consume its queued copy too. Leaving both scheduled the same VM
            # state twice; if recovery validation retired the first copy, the
            # stale second copy later reached state_by_sig[sig] and crashed.
            try:
                queue.remove(sig)
            except ValueError:
                pass
            if sig in fallback_queued:
                fallback_queued.discard(sig)
                try:
                    fallback_queue.remove(sig)
                except ValueError:
                    pass
        elif not solution_preemptive_pick and not solve_phase_preemptive_pick and not solve_execution_lock:
            # The solve frontier was already evaluated above on this scheduler
            # turn.  Do not repeat the same O(hypotheses \u00d7 frontier) scoring pass
            # merely because no pathfinder recommendation was adopted.  Fall
            # through to ordinary frontier service immediately.
            fallback_mode = not queue
            if fallback_mode:
                # Fallback debt is still real work, but it must not bypass portal
                # commitment and drag Agatha back into solved surface churn. Use
                # the same geographic pop ranking as the primary frontier.
                sig = _pop_preferred_frontier(fallback_queue)
                fallback_queued.discard(sig)
            else:
                sig = _pop_preferred_frontier(queue)
        # Canonical execution invariant: queues/frontiers are knowledge and recovery
        # infrastructure, never alternate Agatha actors.  Older traversal revisions
        # could arrive here with a historical saved-state signature selected by
        # frontier arbitration.  That let discovery knowledge silently replace the
        # live interpreter timeline and is incompatible with Puzzle/Device/Boss
        # ownership.  Collapse every ordinary scheduler pick back onto Agatha's one
        # canonical executable signature before choosing a parser command.
        canonical_turn_sig = _current_live_state_signature()
        if canonical_turn_sig and str(sig) != canonical_turn_sig:
            graph.setdefault("analysis", {})["historical_scheduler_picks_demoted"] = int(
                graph.setdefault("analysis", {}).get("historical_scheduler_picks_demoted") or 0
            ) + 1
            _log_repeated_diagnostic(
                ("historical_scheduler_pick_demoted", str(sig), canonical_turn_sig),
                f"[interactive_fiction] historical scheduler pick demoted "
                f"story={graph.get('story_id')} selected={str(sig)[:16]} "
                f"canonical={canonical_turn_sig[:16]}",
                min_interval_s=5.0,
            )
            sig = canonical_turn_sig
            fallback_mode = False
            adopted_planner_advice = {}
            forced_motion_pick = False
            forced_motion_action = ""
            forced_motion_kind = ""
            forced_motion_target = ""
            forced_motion_route = ()

            # A solve-frontier choice is tied to the VM state on which it was
            # ranked.  If canonical ownership demotes that historical state, do
            # not drag its parser command onto Agatha's unrelated live room.  The
            # hypothesis remains learned evidence and can be selected again when
            # Agatha is actually at its boundary (or when its normal route plan is
            # executable), but this scheduler turn must be re-arbitrated locally.
            if solve_phase_preemptive_pick:
                solve_state_now = graph.setdefault("analysis", {}).setdefault("solve_phase", {})
                hypothesis_id_now = str(
                    solve_state_now.get("hypothesis_id") or solve_phase_hypothesis_id or ""
                ).strip()
                hypothesis_now = (
                    (((graph.get("analysis") or {}).get("clue_hypotheses") or {}).get("records") or {}).get(hypothesis_id_now)
                    or {}
                )
                hypothesis_room = str(hypothesis_now.get("room_id") or "").strip()
                canonical_room = _state_structural_room_id(canonical_turn_sig)
                if hypothesis_room and canonical_room != hypothesis_room:
                    solve_phase_preemptive_pick = False
                    solve_state_now["selected_state_signature"] = str(canonical_turn_sig)
                    solve_state_now["next_action"] = ""
                    solve_state_now["handoff"] = "historical_pick_demoted_replan"
                    graph.setdefault("analysis", {})["solve_historical_action_demotions"] = int(
                        graph.setdefault("analysis", {}).get("solve_historical_action_demotions") or 0
                    ) + 1
                    print(
                        f"[interactive_fiction] historical solve action discarded "
                        f"story={graph.get('story_id')} hypothesis={hypothesis_id_now!r} "
                        f"hypothesis_room={hypothesis_room!r} canonical_room={canonical_room!r} "
                        f"canonical={canonical_turn_sig[:16]!r}",
                        flush=True,
                    )

        # A planner navigation recommendation must reach probe_action() exactly
        # as selected.  In v394 normal advice adoption retained only the chosen
        # state; ``navigation_action`` was discarded, so the later generic
        # structural-direction gate replaced it.  Treat adopted navigation the
        # same way as watchdog-forced continuous motion and establish expedition
        # ownership here so multi-leg routes continue from each validated arrival.
        adopted_navigation_action = ""
        if not forced_motion_pick and adopted_planner_advice:
            adopted_navigation_sig = str(adopted_planner_advice.get("live_signature") or "")
            adopted_navigation_route = tuple(
                str(v) for v in (adopted_planner_advice.get("navigation_route") or ())
            )
            candidate_navigation_action = str(
                adopted_planner_advice.get("navigation_action") or ""
            ).strip()
            if (
                candidate_navigation_action
                and adopted_navigation_route
                and adopted_navigation_sig == str(sig)
            ):
                adopted_navigation_action = candidate_navigation_action
                forced_motion_kind = str(adopted_planner_advice.get("navigation_kind") or "")
                forced_motion_target = str(adopted_planner_advice.get("navigation_target") or "")
                forced_motion_route = adopted_navigation_route
                pathfinder_expedition_kind = forced_motion_kind
                pathfinder_expedition_target = forced_motion_target
                pathfinder_expedition_route = adopted_navigation_route
                pathfinder_expedition_source_sig = str(sig)
                pathfinder_expedition_material_generation = int(material_progress_generation)
                pathfinder_expedition_continuity["expected_room"] = _state_structural_room_id(str(sig))

        character_prime_action = (
            inflight_resume_action
            if inflight_resume_action
            else (
                solve_execution_lock_action
                if solve_execution_lock
                else (forced_motion_action if forced_motion_pick else adopted_navigation_action)
            )
        )

        if solve_phase_preemptive_pick and sig in state_by_sig:
            # The scheduler selected this state because it had an *untried action
            # for one exact hypothesis*.  Execute against that same owner.  A
            # broad semantic regeneration here can choose a different local clue
            # and make a state that was viable during ranking appear actionless.
            solve_state = graph.setdefault("analysis", {}).setdefault("solve_phase", {})
            selected_hypothesis_id = str(
                solve_state.get("hypothesis_id") or solve_phase_hypothesis_id or ""
            ).strip()
            solve_actions, solve_plans = _clue_hypothesis_actions(
                graph,
                state_by_sig[sig],
                committed_hypothesis_id=selected_hypothesis_id,
            )
            # Keep the objective executor on one exact VM branch for as long as
            # that branch still has untried semantic work.  A no-change command
            # is real evidence, but it must not evict the source save and make
            # the next solve turn jump to an unrelated historical snapshot.
            # Filter commands already consumed from this exact state before
            # choosing the next action; this lets the same branch advance from
            # e.g. a failed direct clue command into its acquisition/route
            # prerequisite instead of oscillating across old saves.
            solve_actions = [
                str(candidate).strip() for candidate in solve_actions
                if str(candidate).strip()
                and (str((state_by_sig[sig] or {}).get("id") or f"state:{sig}"), str(candidate).strip()) not in attempted_keys
            ]
            if solve_actions:
                solve_phase_no_action_streak = 0
                character_prime_action = str(solve_actions[0])
                solve_state = graph.setdefault("analysis", {}).setdefault("solve_phase", {})
                solve_state["selected_state_signature"] = str(sig)

                # A clue plan may need to *route* a capability-bearing saved VM
                # state to the hypothesis room before any semantic puzzle command
                # is possible.  Route steps are navigation, not hypothesis tests.
                # Earlier builds put the first route direction under the semantic
                # solve lock; every intermediate NORTH/EAST/etc. then looked like
                # a puzzle action, forcing expensive hypothesis rescoring and
                # single-step VM handoffs across the whole route.  Hand the full
                # proven route to the pathfinder lane instead.  The hypothesis
                # remains the objective owner, but its action budget is untouched
                # until the target room can execute an actual semantic command.
                route_plan = next((
                    plan for plan in solve_plans
                    if str(plan.get("hypothesis_id") or "") == selected_hypothesis_id
                    and str(plan.get("prerequisite") or "") == "route_capability_to_clue_target"
                    and list(plan.get("route") or [])
                    and str((plan.get("route") or [""])[0]).strip() == character_prime_action
                ), None)
                if route_plan is not None:
                    route = tuple(str(step).strip() for step in route_plan.get("route") or [] if str(step).strip())
                    forced_motion_pick = True
                    forced_motion_action = character_prime_action
                    forced_motion_kind = "clue_hypothesis_route"
                    forced_motion_target = str(route_plan.get("target_room_id") or "")
                    forced_motion_route = route
                    pathfinder_expedition_kind = forced_motion_kind
                    pathfinder_expedition_target = forced_motion_target
                    pathfinder_expedition_route = route
                    pathfinder_expedition_source_sig = str(sig)
                    pathfinder_expedition_material_generation = int(material_progress_generation)
                    pathfinder_expedition_continuity["expected_room"] = _state_structural_room_id(str(sig))
                    solve_state["next_action"] = ""
                    solve_state["handoff"] = "routing_to_hypothesis_target"
                    solve_state["route"] = list(route)
                    solve_state["route_target_room_id"] = forced_motion_target
                    solve_execution_lock_sig = ""
                    solve_execution_lock_action = ""
                    solve_execution_lock = False
                    adopted_navigation_action = ""
                    print(
                        f"[interactive_fiction] solve executor route handoff story={graph.get('story_id')} "
                        f"hypothesis={selected_hypothesis_id!r} state={str(sig)[:16]!r} "
                        f"target={forced_motion_target!r} route_len={len(route)} action={character_prime_action!r}",
                        flush=True,
                    )
                else:
                    solve_state["next_action"] = character_prime_action
                    solve_state["handoff"] = "probe_action_pending"

                    # Same-turn lock: this is now an authoritative semantic
                    # command, not navigation advice. Without this assignment the
                    # remainder of the current iteration sees character_prime_action
                    # but solve_execution_lock=False and can quarantine a valid
                    # non-movement action as pathfinder no-progress.
                    solve_execution_lock_sig = str(sig)
                    solve_execution_lock_action = character_prime_action
                    solve_execution_lock = True
                    forced_motion_pick = False
                    forced_motion_action = ""
                    adopted_navigation_action = ""
                    continuous_motion_force_sig = ""
                    continuous_motion_force_action = ""
                    continuous_motion_force_kind = ""
                    continuous_motion_force_target = ""
                    continuous_motion_force_route = ()
                    print(
                        f"[interactive_fiction] solve executor handoff+lock story={graph.get('story_id')} "
                        f"hypothesis={str(solve_state.get('hypothesis_id') or '')!r} "
                        f"state={str(sig)[:16]!r} room={str((state_by_sig[sig] or {}).get('structural_room_id') or '')!r} "
                        f"action={character_prime_action!r}",
                        flush=True,
                    )
            else:
                solve_state = graph.setdefault("analysis", {}).setdefault("solve_phase", {})
                no_action_hypothesis_id = str(solve_state.get("hypothesis_id") or solve_phase_hypothesis_id or "")
                if no_action_hypothesis_id:
                    solve_phase_no_action_states.add((
                        int(material_progress_generation), no_action_hypothesis_id, str(sig)
                    ))
                    solve_state["no_action_state_count"] = sum(
                        1 for generation, hypothesis_id, _state_sig in solve_phase_no_action_states
                        if generation == int(material_progress_generation)
                        and hypothesis_id == no_action_hypothesis_id
                    )
                solve_phase_no_action_streak += 1
                solve_state["no_action_streak"] = int(solve_phase_no_action_streak)
                solve_state["selected_state_signature"] = str(sig)
                solve_state["next_action"] = ""
                solve_state["handoff"] = "no_generated_action"
                if solve_phase_no_action_streak >= solve_phase_no_action_limit:
                    stale_owner = str(solve_state.get("hypothesis_id") or solve_phase_hypothesis_id or "")
                    if stale_owner:
                        hyp_row = (((graph.get("analysis") or {}).get("clue_hypotheses") or {}).get("records") or {}).get(stale_owner) or {}
                        label = str(solve_state.get("objective") or hyp_row.get("evidence") or hyp_row.get("target") or stale_owner)
                        human_loop.ask_question(
                            f"I cannot find an executable next action for {label}. Should I keep prioritizing this hypothesis?",
                            choices=[
                                {"key": "yes", "label": "Yes \u2014 keep working it", "value": stale_owner},
                                {"key": "no", "label": "No \u2014 deprioritize it", "value": stale_owner},
                            ],
                            context={"kind": "solve_hypothesis", "hypothesis_id": stale_owner},
                            dedupe_key=f"solve-no-action:{stale_owner}",
                        )
                    if stale_owner:
                        solve_phase_rotated_ids.add(stale_owner)
                    solve_phase_hypothesis_id = ""
                    solve_phase_generation = -1
                    solve_phase_no_action_streak = 0
                    solve_state["active"] = False
                    solve_state["reason"] = "bounded_no_action_replan"
                    solve_state["handoff"] = "released_after_no_action"
                    solve_state["hypothesis_id"] = ""
                    print(
                        f"[interactive_fiction] solve executor released idle owner "
                        f"story={graph.get('story_id')} hypothesis={stale_owner!r} "
                        f"state={str(sig)[:16]!r} limit={solve_phase_no_action_limit}",
                        flush=True,
                    )
                print(
                    f"[interactive_fiction] solve executor no action story={graph.get('story_id')} "
                    f"hypothesis={str(solve_state.get('hypothesis_id') or '')!r} "
                    f"state={str(sig)[:16]!r} room={str((state_by_sig[sig] or {}).get('structural_room_id') or '')!r}",
                    flush=True,
                )

        # A carried animate object plus a visible animate actor is a high-value
        # local puzzle opportunity and must get one real VM command before the
        # structural geography gate sends Agatha away again.  This is generic IF
        # semantics (creature-on-creature interaction), not a story-specific
        # snake/bird rule.  It fixes the pathological loop where a newly acquired
        # creature changed capability state, but Hall-of-the-Mountain-King-style
        # boundary movement kept winning every scheduler turn before DROP/RELEASE
        # could ever reach the interpreter.
        solve_phase_for_prime = dict((graph.get("analysis") or {}).get("solve_phase") or {})
        current_prime_room = _static_room_for_probe(graph, state_by_sig.get(sig) or {}) or {}
        current_prime_room_id = str(current_prime_room.get("id") or (state_by_sig.get(sig) or {}).get("structural_room_id") or "").strip()
        hypothesis_records_for_prime = (
            ((graph.get("analysis") or {}).get("clue_hypotheses") or {}).get("records") or {}
        )
        local_hypothesis_for_prime = any(
            isinstance(rec, dict)
            and str(rec.get("status") or "") in {"active", "progressing"}
            and str(rec.get("room_id") or "").strip() == current_prime_room_id
            for rec in hypothesis_records_for_prime.values()
        )
        if (
            not character_prime_action
            and not bool(solve_phase_for_prime.get("active"))
            and not local_hypothesis_for_prime
        ):
            prime_probe = state_by_sig.get(sig) or {}
            visible_actors_now = [
                obj for obj in _visible_structural_objects(graph, prime_probe)
                if (
                    str(obj.get("semantic_role") or "").casefold() == "character"
                    or "character" in {str(tag).casefold() for tag in (obj.get("semantic_tags") or [])}
                    or is_character_text(str(obj.get("name") or ""))
                )
                and str(obj.get("character_kind") or "").casefold() != "environmental_actor"
            ] if sig in state_by_sig else []

            # Exact containment is stronger than the object's primary compiler
            # role.  A parser may expose a captured creature as an ordinary
            # inventory object while simultaneously saying that it is inside a
            # carried cage/container.  Preserve that constructed capability and
            # prime RELEASE/FREE/OPEN/DROP before broad SHOW/GIVE/USE pairings.
            contained_animates_now = _exact_state_contained_actors(graph, prime_probe) if sig in state_by_sig else []
            carried_animates_now = [child for child, _parent in contained_animates_now]
            for name in (_inventory_names(prime_probe) if sig in state_by_sig else []):
                normalized = _normalized_object_name(name)
                if (
                    normalized
                    and _object_role_for_name(graph, normalized) == "character"
                    and not any(_name_matches(normalized, existing) for existing in carried_animates_now)
                ):
                    carried_animates_now.append(normalized)

            if visible_actors_now and carried_animates_now:
                contained_priority = _contained_animate_blocker_actions(graph, prime_probe)
                semantic_focused, semantic_fallback = _candidate_action_tiers(graph, prime_probe)
                animate_names = tuple(carried_animates_now)
                release_heads = ("release ", "free ", "open ", "drop ")
                preferred_heads = TRANSFER_COMMAND_PREFIXES
                ordered_candidates = (
                    [cmd for cmd in contained_priority if str(cmd).casefold().startswith(release_heads)]
                    + [cmd for cmd in contained_priority if not str(cmd).casefold().startswith(release_heads)]
                    + semantic_focused
                    + semantic_fallback
                )
                seen_prime_candidates: set[str] = set()
                for candidate in ordered_candidates:
                    candidate = str(candidate or "").strip()
                    folded = candidate.casefold()
                    if not candidate or folded in seen_prime_candidates:
                        continue
                    seen_prime_candidates.add(folded)
                    if not folded.startswith(preferred_heads + ("open ",)):
                        continue
                    if not any(name and name.casefold() in folded for name in animate_names):
                        # OPEN targets the containing capability, not the child.
                        if not any(parent and parent.casefold() in folded for _child, parent in contained_animates_now):
                            continue
                    source_id_for_prime = str(prime_probe.get("id") or "")
                    if source_id_for_prime and (source_id_for_prime, candidate) not in attempted_keys:
                        character_prime_action = candidate
                        graph.setdefault("analysis", {})["animate_puzzle_prime_actions"] = int(
                            graph.setdefault("analysis", {}).get("animate_puzzle_prime_actions") or 0
                        ) + 1
                        print(
                            f"[interactive_fiction] local animate puzzle gate story={graph.get('story_id')} "
                            f"room={_room_label(str(prime_probe.get('observation') or ''))!r} "
                            f"contained={contained_animates_now!r} action={character_prime_action!r}",
                            flush=True,
                        )
                        break

        # A specialist may intentionally choose local semantic service without a
        # navigation command.  Carry that arbitration decision into execution so
        # the generic structural-direction gate cannot replace it with an owed
        # movement command.  Room-service budgets still apply below, so this does
        # not create unbounded local churn; it simply gives the chosen specialist
        # one real VM turn before geography is reconsidered.
        specialist_local_service_turn = bool(
            adopted_planner_advice.get("local_service")
            and str(adopted_planner_advice.get("signature") or "") == str(sig)
            and int(adopted_planner_advice.get("material_generation") or -1) == int(material_progress_generation)
        )

        # Queue/advisory recommendations are asynchronous bookkeeping. A state
        # may have been retired after the recommendation was produced. Such a
        # stale scheduler token is not executable work and must never be allowed
        # to index state_by_sig. The authoritative material anchor remains
        # protected by the normal "no anchors remain" failure below.
        if sig not in state_by_sig:
            fallback_queued.discard(sig)
            graph.setdefault("analysis", {})["stale_scheduler_tokens_discarded"] = int(
                graph.setdefault("analysis", {}).get("stale_scheduler_tokens_discarded") or 0
            ) + 1
            continue

        # Historical saves are planning/recovery evidence, never alternate Agatha
        # execution branches.  The solver has one authoritative VM successor.
        # Earlier discovery-mode scheduling could pop an old frontier save, probe
        # a command from it, learn a new room, but leave canonical ownership on a
        # different state.  The newly learned historical state then remained at
        # the front of the queue and was warmed forever because none of its probe
        # results were eligible to become Agatha's canonical successor.  Keep the
        # knowledge, but return parser execution to the exact live canonical save.
        canonical_execution_sig = _current_live_state_signature()
        if (
            canonical_execution_sig
            and str(sig) != str(canonical_execution_sig)
            and canonical_execution_sig in state_by_sig
            and not solve_execution_lock
            and not solution_preemptive_pick
            and not solve_phase_preemptive_pick
        ):
            graph.setdefault("analysis", {})["historical_frontier_execution_skips"] = int(
                graph.setdefault("analysis", {}).get("historical_frontier_execution_skips") or 0
            ) + 1
            if canonical_execution_sig not in queue:
                queue.appendleft(canonical_execution_sig)
            _publish_pathfinder_snapshot()
            continue

        boss_turn_actions: tuple[str, ...] = ()
        boss_repeat_actions: set[str] = set()
        boss_turn_owners: tuple[str, ...] = ()
        boss_prime_action = ""
        puzzle_turn_actions: tuple[str, ...] = ()
        puzzle_turn_owners: tuple[str, ...] = ()
        puzzle_prime_action = ""
        if str(sig) == str(_current_live_state_signature() or ""):
            boss_turn_actions, boss_repeat_actions, boss_turn_owners = _boss_runtime_actions(state_by_sig[sig])
            boss_prime_action = str(boss_turn_actions[0]) if boss_turn_actions else ""
            if not boss_prime_action:
                puzzle_turn_actions, puzzle_turn_owners = _puzzle_runtime_actions(state_by_sig[sig])
                puzzle_prime_action = str(puzzle_turn_actions[0]) if puzzle_turn_actions else ""

        # A live room-local clue instruction is executable semantic work and must
        # not depend on the solve-frontier scheduler having selected a historical
        # hypothesis state first.  The canonical VM can arrive at a clue room via
        # ordinary Pathfinding after the clue was learned (or after resume), in
        # which case the preemptive solve picker may have no new state to pop even
        # though an active local instruction is directly actionable.  Recover that
        # ownership here, below Boss/Puzzle arbitration but above ordinary frontier
        # retirement/exhaustion.  This is deliberately generic: the action still
        # has to come from an active clue hypothesis extracted from game text and
        # be accepted by the parser vocabulary.
        if (
            not character_prime_action
            and not boss_prime_action
            and not puzzle_prime_action
            and sig in state_by_sig
        ):
            local_probe = state_by_sig[sig] or {}
            local_room = _static_room_for_probe(graph, local_probe) or {}
            local_room_id = str(
                local_probe.get("structural_room_id") or local_room.get("id") or ""
            ).strip()
            local_records = (
                ((graph.get("analysis") or {}).get("clue_hypotheses") or {}).get("records") or {}
            )
            local_candidates = sorted(
                (
                    rec for rec in local_records.values()
                    if isinstance(rec, dict)
                    and str(rec.get("status") or "") in {"active", "progressing"}
                    and str(rec.get("room_id") or "").strip() == local_room_id
                ),
                key=lambda rec: (-int(rec.get("score") or 0), str(rec.get("id") or "")),
            )
            for local_hypothesis in local_candidates:
                local_hypothesis_id = str(local_hypothesis.get("id") or "").strip()
                if not local_hypothesis_id:
                    continue
                local_actions, _local_plans = _clue_hypothesis_actions(
                    graph,
                    local_probe,
                    committed_hypothesis_id=local_hypothesis_id,
                )
                local_source_id = str(local_probe.get("id") or f"state:{sig}")
                local_action = next((
                    str(candidate).strip() for candidate in local_actions
                    if str(candidate).strip()
                    and (local_source_id, str(candidate).strip()) not in attempted_keys
                ), "")
                if not local_action:
                    continue
                character_prime_action = local_action
                graph.setdefault("analysis", {})["local_clue_canonical_handoffs"] = int(
                    graph.setdefault("analysis", {}).get("local_clue_canonical_handoffs") or 0
                ) + 1
                graph.setdefault("analysis", {})["local_clue_turn"] = {
                    "hypothesis_id": local_hypothesis_id,
                    "room_id": local_room_id,
                    "state": str(sig),
                    "action": local_action,
                }
                print(
                    f"[interactive_fiction] local clue canonical handoff story={graph.get('story_id')} "
                    f"hypothesis={local_hypothesis_id!r} state={str(sig)[:16]!r} "
                    f"room={local_room_id!r} action={local_action!r}",
                    flush=True,
                )
                break

        if (not character_prime_action and not boss_prime_action and not puzzle_prime_action
                and not (material_goal_frontier_force_sig and sig == material_goal_frontier_force_sig)
                and sig in retired_state_signatures
                and _state_unresolved_direction_work(sig) <= 0
                and _state_unvisited_structural_work(sig) <= 0):
            continue

        # v348: reject globally exhausted semantic opportunities before paying
        # the cost of RESTORE validation or room-service bookkeeping.  Save-state
        # hashes are recovery transport, not new exploration opportunities.
        # Exact unresolved geography is the only reason an exhausted room +
        # capability bucket may bypass this filter.
        if sig in state_by_sig:
            pre_room_key = _frontier_room_key(sig)
            pre_capability_key = _room_service_capability_key(state_by_sig[sig], pre_room_key)
            pre_service_key = f"{pre_room_key}|{pre_capability_key}"
            if (not character_prime_action
                    and not boss_prime_action
                    and not puzzle_prime_action
                    and not (material_goal_frontier_force_sig and sig == material_goal_frontier_force_sig)
                    and pre_service_key in durably_exhausted_service_keys
                    and _state_unresolved_direction_work(sig) <= 0
                    and _state_unvisited_structural_work(sig) <= 0):
                parked_key = (sig, bool(fallback_mode))
                if parked_key not in deferred_room_state_keys:
                    deferred_room_states.setdefault(pre_room_key, []).append(parked_key)
                    deferred_room_state_keys.add(parked_key)
                    graph.setdefault("analysis", {})["global_exhaustion_prevalidation_skips"] = int(
                        graph.setdefault("analysis", {}).get("global_exhaustion_prevalidation_skips") or 0
                    ) + 1
                continue

        if (
            not solve_execution_lock
            and resumed
            and resume_kind == "native"
            and RECOVERY_HOT_PATH_VALIDATION
        ):
            recovery_validation = _validate_recovery_anchor(sig)
            if recovery_validation is None:
                # Debug/forensic validation is already running in a worker. Never
                # wait for it: rotate this state and keep executing other anchors.
                if fallback_mode:
                    if sig not in fallback_queued:
                        fallback_queue.append(sig)
                        fallback_queued.add(sig)
                elif sig not in queue:
                    queue.append(sig)
                graph.setdefault("analysis", {})["recovery_probe_scheduler_yields"] = int(
                    graph.setdefault("analysis", {}).get("recovery_probe_scheduler_yields") or 0
                ) + 1
                continue
            if not recovery_validation:
                # The material checkpoint is never retired by opportunistic
                # recovery validation.  If validation says it is stale, keep the
                # live scheduler state and let the ordinary VM command path prove
                # usability; historical/optional anchors may still be retired.
                if sig == material_anchor_signature:
                    graph.setdefault("analysis", {})["material_anchor_validation_failures_ignored"] = int(
                        graph.setdefault("analysis", {}).get("material_anchor_validation_failures_ignored") or 0
                    ) + 1
                    validated_recovery_signatures.add(sig)
                else:
                    state_by_sig.pop(sig, None)
                    deferred_room_state_keys = {entry for entry in deferred_room_state_keys if entry[0] != sig}
                    for room_key in list(deferred_room_states):
                        kept = [entry for entry in deferred_room_states[room_key] if entry[0] != sig]
                        if kept:
                            deferred_room_states[room_key] = kept
                        else:
                            deferred_room_states.pop(room_key, None)
                    if not state_by_sig:
                        raise RuntimeError(f"no restorable recovery anchors remain for {graph.get('story_id')}")
                    continue
        source = state_by_sig[sig]
        source_id = source["id"]
        path = list(source["path"])

        # v352 hard pathfinder gate.  Exact unseen structural geography is
        # determined immediately after selecting/restoring the state, before
        # acquisition semantics, puzzle churn, or the broad candidate grammar
        # are constructed.  The v351 ordering made pathfinding wait behind all
        # of that side work even though the planner itself lived on a thread.
        # A continuous-motion recommendation is an already-arbitrated worker
        # decision.  Do not let the generic unseen-geography execution gate
        # overwrite it after the scheduler has selected the definitive anchor.
        # v374+ could choose a semantic worker route (for example, leave Outside
        # Grate toward an object/device target), queue that exact first command,
        # then rediscover ``down`` here and replace the worker command before it
        # reached probe_action().  The result was the observed loop of worker
        # generations plus repeated ``pathfinder execution gate ... ['down']``.
        # Ordinary states still get the hard geography gate; an explicitly forced
        # worker transit gets one authoritative VM attempt first.
        # The canonical executor is the only authority allowed to choose an
        # Agatha command.  When the live Solution has runnable work, this turn is
        # owned by exactly one Solution route/action; generic geography may still
        # be computed elsewhere as knowledge, but it must not prefetch or submit
        # competing Agatha VM work on this turn.
        solution_turn_rows = _story_solution_action_rows(source) if solution_preemptive_pick else []
        solution_turn_action = str(solution_turn_rows[0].get("action") or "") if solution_turn_rows else ""

        # Reactive Bosses temporarily outrank the deterministic Solution spine.
        # A Solution describes the normally-correct next transformation, while a
        # Boss represents observed runtime state in which that command may be
        # unsafe, blocked, or simply no longer sufficient (combat, theft, random
        # motion, etc.).  Keep Solution ownership of the canonical lane so
        # pathfinder/specialists cannot compete, but let the active Boss choose
        # this VM command.  As soon as the Boss resolves, the Solution frontier
        # is recomputed from the resulting live state and resumes normally.
        if boss_prime_action and solution_turn_action:
            graph.setdefault("analysis", {})["boss_solution_preemptions"] = int(
                graph.setdefault("analysis", {}).get("boss_solution_preemptions") or 0
            ) + 1
            session["events"].append({
                "sequence": sequence,
                "type": "boss_preempted_solution",
                "node": str(source_id),
                "state": str(sig),
                "bosses": list(boss_turn_owners),
                "boss_action": str(boss_prime_action),
                "deferred_solution_action": str(solution_turn_action),
            })
            sequence += 1
            solution_turn_rows = []
            solution_turn_action = ""

        if solution_preemptive_pick and not solution_turn_action and not boss_prime_action:
            # The ownership predicate was evaluated immediately before state
            # selection. If material knowledge changed while selecting the turn,
            # relinquish ownership cleanly and let the next scheduler pass decide
            # again rather than falling through into generic execution from a
            # supposedly Solution-owned turn.
            solution_execution_owned.clear()
            if sig not in queue:
                queue.appendleft(sig)
            continue

        # Bosses are reactive parser owners. They were evaluated as soon as the
        # canonical live state was selected so retired/deferred frontier filters
        # cannot hide an active mechanic. Publish that arbitration here before
        # ordinary geography is allowed to compete.
        if boss_prime_action:
            graph.setdefault("analysis", {})["boss_turn"] = {
                "owners": list(boss_turn_owners),
                "actions": list(boss_turn_actions),
                "repeatable_actions": sorted(boss_repeat_actions),
                "state": str(sig),
            }
        else:
            graph.setdefault("analysis", {}).pop("boss_turn", None)

        # This gate only discovers speculative unseen geography.  Once the
        # ownership scheduler has selected an exact Pathfinding route leg, that
        # command is authoritative rather than speculative and must proceed
        # directly to parser execution.  Warming the same/competing direction
        # here recreates the legacy frontier scheduler and can starve the owned
        # transit forever.
        authoritative_pathfinding_turn = bool(
            forced_motion_pick or adopted_navigation_action or character_prime_action
        )
        pathfinder_geographic_actions = [] if (
            boss_prime_action
            or authoritative_pathfinding_turn
            or specialist_local_service_turn
            or solution_turn_action
        ) else [
            direction for direction in _unvisited_structural_direction_obligations(graph, source)
            if (source_id, direction) not in attempted_keys
            and not _failed_action_is_repeat(failed_actions, source, direction, stable_only=False)
        ]
        if pathfinder_geographic_actions:
            warmed_geographic = 0
            for geographic_action in pathfinder_geographic_actions[:GAMEPLAY_PROBE_PER_STATE_PREFETCH]:
                if _submit_gameplay_probe(
                    source, str(sig), geographic_action, force_geographic=True
                ) is not None:
                    warmed_geographic += 1
            graph.setdefault("analysis", {})["pathfinder_execution_gate_hits"] = int(
                graph.setdefault("analysis", {}).get("pathfinder_execution_gate_hits") or 0
            ) + 1
            print(
                f"[interactive_fiction] pathfinder execution gate story={graph.get('story_id')} "
                f"room={_room_label(str(source.get('observation') or ''))!r} "
                f"state={sig[:16]} actions={pathfinder_geographic_actions} warmed={warmed_geographic}",
                flush=True,
            )

        # Bound consecutive work in one semantic room without dropping any work.
        # If another room is available, put this state back and rotate immediately
        # once the current room has consumed its action budget.  The retained state
        # will be revisited after progress elsewhere changes inventory/constraints.
        source_room_key = _frontier_room_key(sig)
        source_room_capability_key = _room_service_capability_key(source, source_room_key)
        if (
            source_room_key != serviced_room_key
            or source_room_capability_key != serviced_room_capability_key
        ):
            _commit_current_room_service()
            serviced_room_key = source_room_key
            serviced_room_capability_key = source_room_capability_key
            serviced_room_attempt_start = len(attempted_keys)
        source_service_key = f"{source_room_key}|{source_room_capability_key}"
        source_unresolved_directions = _state_unresolved_direction_work(sig)
        source_unvisited_structural = _state_unvisited_structural_work(sig)
        # A pathfinder transit command is already an authoritative decision to
        # move the live VM. Room-service exhaustion only throttles semantic work
        # *within* a room; it must never park the live state before that transit
        # reaches probe_action(). v356 violated this separation, so the watchdog
        # repeatedly logged the same route step without committing an attempt.
        material_goal_frontier_turn = bool(material_goal_frontier_force_sig and sig == material_goal_frontier_force_sig)
        if material_goal_frontier_turn:
            material_goal_frontier_force_sig = ""
        # A pending asynchronous VM probe is already real work owned by this
        # exact state.  Do not park the state for room-service exhaustion before
        # that result can be consumed; doing so drops the only queued owner of
        # the future and can turn a successful TAKE/OPEN/etc. into a false fixed
        # point.
        source_has_pending_gameplay_probe = any(
            key[0] == source_id for key in gameplay_probe_jobs
        )
        if (not material_goal_frontier_turn
                and not forced_motion_pick
                and not solution_turn_action
                and not character_prime_action
                and not boss_prime_action
                and not source_has_pending_gameplay_probe
                and _current_room_service_attempts(source_room_key, source_room_capability_key) >= room_service_attempt_budget
                and source_unresolved_directions <= 0
                and source_unvisited_structural <= 0):
            durably_exhausted_service_keys.add(source_service_key)
            alternate_sig = _pop_different_room(queue, source_room_key)
            alternate_fallback = False
            if alternate_sig is None:
                alternate_sig = _pop_different_room(fallback_queue, source_room_key)
                alternate_fallback = alternate_sig is not None
                if alternate_fallback:
                    fallback_queued.discard(alternate_sig)

            # The cap applies even when there is no immediately serviceable
            # alternate room. v80 only parked the exhausted state when an
            # alternate existed; once every other room had also consumed its
            # budget, the current room fell through and could run tens of
            # thousands of state-variant probes. Always park the exhausted
            # state. The outer loop will drain/park other exhausted states and
            # only genuine material progress can release them.
            _commit_current_room_service()
            deferred_key = (sig, fallback_mode)
            if deferred_key not in deferred_room_state_keys:
                deferred_room_state_keys.add(deferred_key)
                deferred_room_states.setdefault(source_room_key, []).append(deferred_key)
            graph["analysis"]["room_service_deferred_states"] = len(deferred_room_state_keys)
            session["events"].append({
                "sequence": sequence,
                "type": "room_service_yield",
                "room": _room_label(str(source.get("observation") or "")),
                "room_key": source_room_key,
                "attempts": _current_room_service_attempts(source_room_key, source_room_capability_key),
                "capability_bucket": source_room_capability_key,
                "budget": room_service_attempt_budget,
                "generation": material_progress_generation,
                "alternate_available": alternate_sig is not None,
            })
            sequence += 1
            print(
                f"[interactive_fiction] room service yield story={graph.get('story_id')} "
                f"room={_room_label(str(source.get('observation') or ''))} "
                f"attempts={_current_room_service_attempts(source_room_key, source_room_capability_key)} "
                f"capability={source_room_capability_key} "
                f"budget={room_service_attempt_budget} generation={material_progress_generation} "
                f"alternate={bool(alternate_sig)}",
                flush=True,
            )

            if alternate_sig is None:
                # There is no useful work to perform from this exhausted room
                # in the current material generation. Do not fall through into
                # probing it anyway. Continue so the scheduler can park any
                # remaining exhausted frontier states; if nothing remains, this
                # generation is semantically exhausted rather than spinning.
                serviced_room_key = ""
                serviced_room_capability_key = ""
                serviced_room_attempt_start = len(attempted_keys)
                continue

            sig = alternate_sig
            fallback_mode = alternate_fallback
            source = state_by_sig[sig]
            source_id = source["id"]
            path = list(source["path"])
            source_room_key = _frontier_room_key(sig)
            source_room_capability_key = _room_service_capability_key(source, source_room_key)
            serviced_room_key = source_room_key
            serviced_room_capability_key = source_room_capability_key
            serviced_room_attempt_start = len(attempted_keys)

        # Automated traversal branches by restoring saved frontier snapshots.
        # That restore is an internal search operation, not new exploration
        # progress.  Do not move the live blue marker back to the restored source
        # state here: in dense branch regions (especially repeated-title mazes)
        # the scheduler can restore the same source many times between heartbeat
        # writes, visually pinning the marker there and hiding real movement.
        # The marker advances only after an executed game command actually lands
        # on a target state (see the successful-transition path below).
        #
        # ``session.current_node`` still tracks the VM state being executed for
        # checkpoint correctness; visualization intentionally tracks the last
        # observed arrival instead of snapshot-management churn.
        # A restored frontier snapshot is an internal search source, not Agatha's
        # canonical position.  In Solution replay, keep the live player pinned to
        # the last actually committed state; historical snapshots may contribute
        # graph knowledge but cannot move Agatha backward merely because the
        # scheduler services them.  Normal discovery mode preserves the legacy
        # branch-execution behavior.
        canonical_live_sig_before_probe = _current_live_state_signature()
        canonical_source_commit = bool(
            canonical_live_sig_before_probe
            and sig == canonical_live_sig_before_probe
        )
        if canonical_source_commit:
            session["current_node"] = source_id
        if source_id not in session.get("visited_nodes", []):
            session.setdefault("visited_nodes", []).append(source_id)
        if canonical_source_commit and source.get("inventory_text"):
            session["inventory"] = list(_inventory_names(source))
        active_state_sig = sig
        active_state_fallback = fallback_mode

        attempts_since_room = max(0, len(attempted_keys) - last_room_discovery_attempt)
        analysis_now = graph.setdefault("analysis", {})
        previous_stagnation_level = str(analysis_now.get("stagnation_level") or "normal")
        if attempts_since_room >= critical_stagnation_attempts:
            stagnation_level = "critical"
        elif attempts_since_room >= planner_stall_attempts:
            stagnation_level = "directed"
        else:
            stagnation_level = "normal"
        analysis_now["stagnation_level"] = stagnation_level
        analysis_now["directed_stagnation_threshold"] = planner_stall_attempts
        analysis_now["critical_stagnation_threshold"] = critical_stagnation_attempts
        analysis_now["critical_rebuild_interval"] = critical_rebuild_interval
        if stagnation_level != previous_stagnation_level:
            session["events"].append({
                "sequence": sequence,
                "type": "stagnation_level_changed",
                "from": previous_stagnation_level,
                "to": stagnation_level,
                "attempts_since_last_room": attempts_since_room,
            })
            sequence += 1
            print(
                f"[interactive_fiction] stagnation story={graph.get('story_id')} "
                f"level={stagnation_level} since_room={attempts_since_room} "
                f"critical_threshold={critical_stagnation_attempts}",
                flush=True,
            )
        if stagnation_level == "critical":
            # Recovery cadence is keyed to the *progress epoch* and the visible
            # Attempts value, never to the absolute size of attempted_keys.
            #
            # The old absolute-attempt comparison could deadlock after resume
            # repair removed stale attempted keys: the persisted rebuild attempt
            # could then be numerically ahead of the repaired attempt count, so
            # another rebuild would not become due for a very long time.
            #
            # Buckets make the contract exact and restart-safe:
            #   600..1199 -> bucket 1
            #   1200..1799 -> bucket 2
            #   1800..2399 -> bucket 3
            # etc.  A new room/object changes last_room_discovery_attempt and
            # therefore starts a new recovery epoch.
            absolute_attempt = len(attempted_keys)
            recovery_bucket = attempts_since_room // critical_rebuild_interval
            recovery_epoch = int(last_room_discovery_attempt)
            # Epoch 0 is a valid first progress epoch.  Do not use ``or -1``
            # here: zero is falsy and would be converted back to -1 on every
            # scheduler pass, making the same critical bucket rebuild forever.
            saved_epoch = analysis_now.get("critical_rebuild_epoch")
            saved_bucket = analysis_now.get("critical_rebuild_bucket")
            completed_epoch = -1 if saved_epoch is None else int(saved_epoch)
            completed_bucket = 0 if saved_bucket is None else int(saved_bucket)
            rebuild_due = (
                recovery_bucket >= 1
                and (
                    completed_epoch != recovery_epoch
                    or completed_bucket < recovery_bucket
                )
            )
            if rebuild_due:
                _rebuild_authoritative_undiscovered_frontier("critical")
                analysis_now["authoritative_frontier_rebuild_attempt"] = absolute_attempt
                analysis_now["authoritative_frontier_rebuild_attempts_since_progress"] = attempts_since_room
                analysis_now["critical_rebuild_epoch"] = recovery_epoch
                analysis_now["critical_rebuild_bucket"] = recovery_bucket

                # Keep geographic promotion synchronized to the same recovery
                # event; it has no independent hidden timer.
                _promote_geographic_closure_states()
                analysis_now["critical_geographic_rebalance_attempt"] = absolute_attempt
        observed_for_planner = _observed_static_room_ids(graph)
        canonical_boundary_available = bool(_canonical_boundary_edges(graph, observed_for_planner))
        analysis_now["canonical_boundary_priority_active"] = canonical_boundary_available
        should_pathfind = canonical_boundary_available or attempts_since_room >= planner_stall_attempts
        if should_pathfind != destination_planner_active:
            destination_planner_active = should_pathfind
            graph.setdefault("analysis", {})["destination_planner_active"] = destination_planner_active
            graph["analysis"]["traversal_mode"] = "pathfinder" if destination_planner_active else "fast"
            graph["analysis"]["attempts_since_last_room"] = attempts_since_room
            if not destination_planner_active:
                graph["analysis"]["current_exploration_destination"] = None
            session["events"].append({
                "sequence": sequence,
                "type": "traversal_mode_changed",
                "mode": "pathfinder" if destination_planner_active else "fast",
                "attempts_since_last_room": attempts_since_room,
                "threshold": planner_stall_attempts,
            })
            sequence += 1
            print(
                f"[interactive_fiction] traversal mode story={graph.get('story_id')} "
                f"mode={'pathfinder' if destination_planner_active else 'fast'} "
                f"since_room={attempts_since_room} threshold={planner_stall_attempts}",
                flush=True,
            )

        # During directed/critical stagnation, canonical found/unfound boundary
        # work outranks unrelated room service.  This is deliberately decided at
        # the scheduler/execution boundary rather than only by candidate ordering:
        # forced acquisition is otherwise executed before movement and can consume
        # seconds of VM restore/probe work in a room that is not the active map
        # frontier.  Park such a state until material progress if another queued
        # state is physically on the canonical boundary.
        geographic_boundary_sources: set[str] = set()
        source_structural_room_id = str(source.get("structural_room_id") or "").strip()
        if not source_structural_room_id:
            source_static_room = _static_room_for_probe(graph, source)
            source_structural_room_id = str((source_static_room or {}).get("id") or "").strip()
        if stagnation_level in {"directed", "critical"}:
            observed_for_geographic_priority = _observed_static_room_ids(graph)
            geographic_boundary_sources = {
                str(edge.get("from") or "").strip()
                for edge in _canonical_boundary_edges(graph, observed_for_geographic_priority)
                if str(edge.get("from") or "").strip()
            }

        source_is_geographic_boundary = bool(
            source_structural_room_id
            and source_structural_room_id in geographic_boundary_sources
        )

        # Purpose: Handle queued boundary state exists for this operation.
'''
