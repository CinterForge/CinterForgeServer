#!/usr/bin/env python3
# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Implements the asynchronous Human-in-the-Loop sessions used by Agatha and her
# specialists while an Interactive Fiction solve is running. It owns durable per-agent transcripts,
# non-blocking single-slot questions, human answers/guidance, and queued direct suggestions.
#
# IMPORTANT ARCHITECTURE RULE:
#     Human input is advisory and asynchronous.  Agatha must never block waiting
#     for an answer.  Guidance is recorded durably, consumed by the authoritative
#     traversal loop when available, and preserved in the session transcript.
# =============================================================================

"""Asynchronous Human-in-the-Loop state for Interactive Fiction traversal.

The generated IF viewer is a static artifact served from the story output tree,
but traversal already exposes a process-local HTTP control endpoint.  This class
provides the thread-safe state behind that endpoint while keeping browser/UI code
out of the solver.

The transcript is append-only JSONL so a long session remains inspectable without
forcing the canonical graph or checkpoint to carry every line of conversation.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import json
from pathlib import Path
import threading
from typing import Any


# Purpose: Return a timezone-aware timestamp suitable for durable HITL events.
def _utc_now() -> str:
    """Handle utc now for this stage of the Interactive Fiction pipeline."""
    return datetime.now(timezone.utc).isoformat()


class HumanLoopSession:
    """Thread-safe append-only Human/Agatha/specialist interaction session."""

    # Purpose: Initialize a Human-in-the-Loop session rooted in one STORY output directory.
    def __init__(self, output_dir: Path, *, story_id: str = "", max_memory_events: int = 0, learning_store: Any = None) -> None:
        """Handle init for this stage of the Interactive Fiction pipeline."""
        self.output_dir = Path(output_dir)
        self.story_id = str(story_id or "")
        self.history_path = self.output_dir / "agatha_session_history.jsonl"
        self.sessions_dir = self.output_dir / "Sessions"
        self.agent_history_paths = {
            name: self.sessions_dir / f"{name}.jsonl"
            for name in ("Agatha", "Perot", "Holmes", "Watson")
        }
        self.guidance_path = self.output_dir / "agatha_human_guidance.json"
        self.learning_store = learning_store
        # Session history is intentionally not truncated in memory.  The human
        # operator asked for the complete solve transcript, including the early
        # commands after a long unattended run.  The JSONL file remains the
        # durable source; keeping the parsed rows also makes incremental browser
        # reads cheap instead of rescanning the file on every UI heartbeat.
        self.max_memory_events = max(0, int(max_memory_events))
        self._lock = threading.RLock()
        self._events: list[dict[str, Any]] = []
        self._pending_guidance: deque[dict[str, Any]] = deque()
        self._questions: dict[str, dict[str, Any]] = {}
        # Human questions are a single-slot mailbox, not a queue.  The operator
        # may be away for a long time, so Agatha must never accumulate a backlog
        # of unanswered questions.  Transcript history may contain old questions,
        # but at most one question ID is active/pending at any moment.
        self._pending_question_id = ""
        self._next_event_id = 1
        self._next_question_id = 1
        self._game_response_turn_ids: set[str] = set()
        self._load_existing_history()
        self._ensure_agent_session_files()

    # Purpose: Restore the complete transcript and single pending-question state after traversal resume or process restart.
    def _load_existing_history(self) -> None:
        """Handle load existing history for this stage of the Interactive Fiction pipeline."""
        if not self.history_path.is_file():
            return
        try:
            handle = self.history_path.open("r", encoding="utf-8", errors="replace")
        except OSError:
            return
        history_changed = False
        # Older session rows linked a Game response to its command only through
        # turn_id.  Keep a small in-order map while loading so response and
        # evaluation rows become self-contained and remain understandable when a
        # single JSONL entry is viewed in isolation.
        turn_commands: dict[str, str] = {}
        with handle:
            for raw in handle:
                try:
                    row = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(row, dict):
                    continue
                # v559 incorrectly labeled Agatha's synthetic no-change/VM
                # evaluations as Game output. Migrate those durable legacy rows
                # once so historical Session data follows the same four-voice
                # contract as new data. Genuine interpreter rows created by v560+
                # carry raw_interpreter=True and are never rewritten.
                if (
                    str(row.get("speaker") or "") == "Game"
                    and str(row.get("kind") or "") == "response"
                    and not bool(row.get("raw_interpreter"))
                ):
                    legacy_text = str(row.get("text") or "").strip()
                    if legacy_text == "No visible state change":
                        row["speaker"] = "Agatha"
                        row["kind"] = "evaluation"
                        row["text"] = "I observed no semantic state change."
                        row["migrated_from_legacy_game_label"] = True
                        history_changed = True
                    elif legacy_text.startswith(("VM timeout", "VM probe error:", "Cancelled: material world state changed")):
                        row["speaker"] = "Agatha"
                        row["kind"] = "evaluation"
                        row["migrated_from_legacy_game_label"] = True
                        history_changed = True
                if not str(row.get("agent") or "").strip():
                    speaker_name = str(row.get("speaker") or "")
                    row["agent"] = speaker_name if speaker_name in {"Agatha", "Perot", "Holmes", "Watson"} else "Agatha"
                    history_changed = True
                stable_turn = str(row.get("turn_id") or "")
                if str(row.get("kind") or "") == "command":
                    command_text = str(row.get("command") or row.get("text") or "").strip()
                    if command_text and row.get("command") != command_text:
                        row["command"] = command_text
                        history_changed = True
                    if stable_turn and command_text:
                        turn_commands[stable_turn] = command_text
                elif str(row.get("kind") or "") in {"response", "evaluation"}:
                    command_text = str(row.get("command") or turn_commands.get(stable_turn) or "").strip()
                    if command_text and row.get("command") != command_text:
                        row["command"] = command_text
                        history_changed = True
                self._events.append(row)
                if str(row.get("kind") or "") == "response" and str(row.get("turn_id") or ""):
                    self._game_response_turn_ids.add(str(row.get("turn_id")))
                self._next_event_id = max(self._next_event_id, int(row.get("id") or 0) + 1)
                if str(row.get("kind") or "") == "question":
                    qid = str(row.get("question_id") or "")
                    if qid:
                        self._questions[qid] = dict(row)
                        # If history contains multiple unanswered questions from an
                        # older build, keep only the newest one active.  Earlier rows
                        # remain visible in the transcript but are not queued for the
                        # operator.
                        self._pending_question_id = qid
                        try:
                            self._next_question_id = max(self._next_question_id, int(qid.split("-")[-1]) + 1)
                        except Exception:
                            pass
                elif str(row.get("kind") or "") == "answer":
                    qid = str(row.get("question_id") or "")
                    if qid and qid in self._questions:
                        self._questions[qid]["answered"] = True
                        self._questions[qid]["answer"] = row.get("answer")
                        if self._pending_question_id == qid:
                            self._pending_question_id = ""
        if history_changed:
            temp = self.history_path.with_suffix(".jsonl.tmp")
            with temp.open("w", encoding="utf-8") as migrated:
                for row in self._events:
                    migrated.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            temp.replace(self.history_path)
        return

    # Purpose: Ensure each named explorer has its own durable transcript file in addition to the aggregate history.
    def _ensure_agent_session_files(self) -> None:
        """Handle ensure agent session files for this stage of the Interactive Fiction pipeline."""
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        by_agent = {name: [] for name in self.agent_history_paths}
        for row in self._events:
            agent = str(row.get("agent") or "Agatha")
            if agent in by_agent:
                by_agent[agent].append(row)
        for agent, path in self.agent_history_paths.items():
            temp = path.with_suffix(".jsonl.tmp")
            with temp.open("w", encoding="utf-8") as handle:
                for row in by_agent[agent]:
                    handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            temp.replace(path)

    # Purpose: Append one durable transcript event and return the normalized stored row.
    def append_event(self, *, speaker: str, kind: str, text: str, **fields: Any) -> dict[str, Any]:
        """Handle append event for this stage of the Interactive Fiction pipeline."""
        clean_text = str(text or "").strip()
        with self._lock:
            row: dict[str, Any] = {
                "id": int(self._next_event_id),
                "timestamp": _utc_now(),
                "story_id": self.story_id,
                "speaker": str(speaker or "System"),
                "kind": str(kind or "note"),
                "text": clean_text,
            }
            self._next_event_id += 1
            for key, value in fields.items():
                if value is not None:
                    row[str(key)] = value
            self.output_dir.mkdir(parents=True, exist_ok=True)
            serialized = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
            with self.history_path.open("a", encoding="utf-8") as handle:
                handle.write(serialized)
            agent_name = str(row.get("agent") or "")
            agent_path = self.agent_history_paths.get(agent_name)
            if agent_path is not None:
                self.sessions_dir.mkdir(parents=True, exist_ok=True)
                with agent_path.open("a", encoding="utf-8") as handle:
                    handle.write(serialized)
            self._events.append(row)
            return dict(row)

    # Purpose: Record one agent command before it is submitted to a VM and assign a durable turn identity.
    def command_started(self, state: str, command: str, *, agent: str = "Agatha") -> dict[str, Any]:
        """Handle command started for this stage of the Interactive Fiction pipeline."""
        agent_name = str(agent or "Agatha")
        with self._lock:
            turn_id = f"{agent_name.casefold()}-{self._next_event_id}"
            return self.append_event(
                speaker=agent_name, kind="command", text=str(command or ""), agent=agent_name,
                command=str(command or ""), state=str(state or ""), status="trying", turn_id=turn_id,
            )

    # Purpose: Publish raw interpreter output exactly once for one command turn, even if semantic integration happens later.
    def command_game_response(
        self, state: str, command: str, game_response: str, *, agent: str = "Agatha", turn_id: str = ""
    ) -> dict[str, Any] | None:
        """Handle command game response for this stage of the Interactive Fiction pipeline."""
        agent_name = str(agent or "Agatha")
        raw_game = str(game_response or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        if not raw_game:
            return None
        with self._lock:
            stable_turn = str(turn_id or "")
            if stable_turn and stable_turn in self._game_response_turn_ids:
                return None
            row = self.append_event(
                speaker="Game", kind="response", text=raw_game, agent=agent_name,
                command=str(command or ""), state=str(state or ""), status="complete", raw_interpreter=True,
                turn_id=stable_turn or None,
            )
            if stable_turn:
                self._game_response_turn_ids.add(stable_turn)
            return row

    # Purpose: Record the agent's semantic interpretation separately from raw Game output.
    def command_evaluation(
        self, state: str, command: str, evaluation: str, *, agent: str = "Agatha", turn_id: str = ""
    ) -> dict[str, Any]:
        """Handle command evaluation for this stage of the Interactive Fiction pipeline."""
        agent_name = str(agent or "Agatha")
        thought = " ".join(str(evaluation or "").split()).strip()
        return self.append_event(
            speaker=agent_name, kind="evaluation",
            text=thought or "I received no interpreter text and observed no semantic state change.",
            agent=agent_name, command=str(command or ""), state=str(state or ""), status="complete",
            turn_id=str(turn_id or "") or None,
        )

    # Purpose: Finish one command turn by publishing any not-yet-shown raw Game response and then the agent evaluation.
    def command_completed(
        self, state: str, command: str, game_response: str, evaluation: str,
        *, agent: str = "Agatha", turn_id: str = ""
    ) -> dict[str, Any]:
        """Handle command completed for this stage of the Interactive Fiction pipeline."""
        self.command_game_response(
            state, command, game_response, agent=agent, turn_id=turn_id
        )
        return self.command_evaluation(
            state, command, evaluation, agent=agent, turn_id=turn_id
        )

    # Purpose: Record a human console message and queue it for asynchronous solver integration.
    def submit_guidance(self, text: str, *, directive: str = "guidance", payload: dict[str, Any] | None = None, agent: str = "Agatha") -> dict[str, Any]:
        """Handle submit guidance for this stage of the Interactive Fiction pipeline."""
        agent_name = str(agent or "Agatha")
        row = self.append_event(speaker="Human", kind="guidance", text=text, agent=agent_name, directive=directive, payload=dict(payload or {}))
        if self.learning_store is not None:
            self.learning_store.learn(source="Human", kind="guidance", statement=str(text or ""),
                                      context={"directive": str(directive or "guidance"), "event_id": row.get("id"), "agent": agent_name})
        with self._lock:
            self._pending_guidance.append(dict(row))
        return row

    # Purpose: Return and remove all human guidance that has not yet been consumed by traversal.
    def consume_guidance(self) -> list[dict[str, Any]]:
        """Handle consume guidance for this stage of the Interactive Fiction pipeline."""
        with self._lock:
            rows = list(self._pending_guidance)
            self._pending_guidance.clear()
            return rows

    # Purpose: Publish a non-blocking yes/no or multiple-choice question for the human operator.
    def ask_question(
        self,
        text: str,
        *,
        choices: list[dict[str, Any]] | tuple[dict[str, Any], ...],
        context: dict[str, Any] | None = None,
        dedupe_key: str = "",
        agent: str = "Agatha",
    ) -> dict[str, Any]:
        """Handle ask question for this stage of the Interactive Fiction pipeline."""
        agent_name = str(agent or "Agatha")
        normalized_choices = [
            {"key": str(row.get("key") or "").strip().lower(), "label": str(row.get("label") or "").strip(), "value": row.get("value")}
            for row in choices if isinstance(row, dict) and str(row.get("key") or "").strip()
        ]
        if not normalized_choices:
            raise ValueError("Human question requires at least one choice")
        with self._lock:
            # Single-slot mailbox: if the human already has an unanswered
            # question, keep that question visible and let Agatha continue solving
            # without publishing another one.  The new question is intentionally
            # dropped rather than queued; a later scheduler pass may ask it again
            # after the current slot is answered.
            if self._pending_question_id:
                current = self._questions.get(self._pending_question_id) or {}
                if current and not bool(current.get("answered")):
                    return dict(current)
                self._pending_question_id = ""
            qid = f"q-{self._next_question_id}"
            self._next_question_id += 1
            row = self.append_event(
                speaker=agent_name, kind="question", text=text, agent=agent_name, question_id=qid,
                choices=normalized_choices, context=dict(context or {}), dedupe_key=str(dedupe_key or ""), answered=False,
            )
            self._questions[qid] = dict(row)
            self._pending_question_id = qid
            if self.learning_store is not None:
                learned = self.learning_store.learn(
                    source=agent_name, kind="question", status="proposed", statement=str(text or ""),
                    learning_key=f"question:{qid}", context={"question_id": qid, **dict(context or {})},
                    evidence={"choices": normalized_choices},
                )
                self._questions[qid]["learning_id"] = learned.get("id")
            return dict(row)

    # Purpose: Record a human answer and queue its semantic context for immediate traversal integration.
    def answer_question(self, question_id: str, answer: str) -> dict[str, Any]:
        """Handle answer question for this stage of the Interactive Fiction pipeline."""
        qid = str(question_id or "").strip()
        key = str(answer or "").strip().lower()
        with self._lock:
            question = self._questions.get(qid)
            if not question:
                raise KeyError(f"unknown human-loop question: {qid}")
            if qid != self._pending_question_id or bool(question.get("answered")):
                raise KeyError(f"human-loop question is no longer pending: {qid}")
            choices = list(question.get("choices") or [])
            selected = next((row for row in choices if str(row.get("key") or "").lower() == key), None)
            if selected is None:
                raise ValueError(f"invalid answer {answer!r} for {qid}")
            question["answered"] = True
            question["answer"] = key
            question["answered_at"] = _utc_now()
            if self._pending_question_id == qid:
                self._pending_question_id = ""
            question_agent = str(question.get("agent") or question.get("speaker") or "Agatha")
            row = self.append_event(
                speaker="Human", kind="answer", text=str(selected.get("label") or key), agent=question_agent,
                question_id=qid, answer=key, value=selected.get("value"), context=dict(question.get("context") or {}),
            )
            if self.learning_store is not None:
                question_learning_id = str((self._questions.get(qid) or {}).get("learning_id") or "")
                if not question_learning_id:
                    restored = self.learning_store.learn(
                        source=question_agent, kind="question", status="proposed",
                        statement=str(question.get("text") or ""), learning_key=f"question:{qid}",
                        context={"question_id": qid, **dict(question.get("context") or {})},
                        evidence={"choices": list(question.get("choices") or [])},
                    )
                    question_learning_id = str(restored.get("id") or "")
                if question_learning_id:
                    self.learning_store.set_status(
                        question_learning_id, "confirmed" if key in {"yes", "y", "true"} else "rejected",
                        source="Human", reason=str(selected.get("label") or key),
                    )
                self.learning_store.learn(
                    source="Human", kind="answer",
                    status="active" if key in {"yes", "y", "true"} else "rejected",
                    statement=f"{str(question.get('text') or '')} \u2192 {str(selected.get('label') or key)}",
                    learning_key=f"answer:{qid}:{key}",
                    context={"question_id": qid, **dict(question.get("context") or {})},
                )
            guidance = dict(row)
            guidance["directive"] = "question_answer"
            self._pending_guidance.append(guidance)
            return dict(row)

    # Purpose: Return a JSON-serializable snapshot for the Session UI without mutating solver state.
    def snapshot(self, *, after_id: int = 0, limit: int = 1000) -> dict[str, Any]:
        """Handle snapshot for this stage of the Interactive Fiction pipeline."""
        with self._lock:
            rows = [dict(row) for row in self._events if int(row.get("id") or 0) > int(after_id or 0)]
            if limit > 0:
                rows = rows[:int(limit)]
            pending = []
            if self._pending_question_id:
                current = self._questions.get(self._pending_question_id)
                if current and not bool(current.get("answered")):
                    pending = [dict(current)]
                else:
                    self._pending_question_id = ""
            return {
                "events": rows,
                "pending_questions": pending,
                "agents": ["Agatha", "Perot", "Holmes", "Watson"],
                # last_event_id is the cursor the browser should request after
                # next.  latest_event_id tells it whether more historical rows
                # remain to be paged without skipping them.
                "last_event_id": int(rows[-1].get("id") or 0) if rows else int(after_id or 0),
                "latest_event_id": int(self._events[-1].get("id") or 0) if self._events else 0,
            }
