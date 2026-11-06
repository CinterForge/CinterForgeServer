#!/usr/bin/env python3
# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Owns Agatha's durable, human-auditable learning ledger for one Interactive
# Fiction STORY solve. Learnings from Agatha, the human operator, and specialist
# agents (Perot, Holmes, Watson) are centralized here so they survive restart and
# can be inspected or corrected from the generated viewer.
#
# IMPORTANT ARCHITECTURE RULE:
# Learnings are never physically erased. A UI "X" creates a durable retraction
# so incorrect, obsolete, or rejected ideas remain historical evidence.
# =============================================================================
"""Durable provenance-aware learning ledger for Interactive Fiction."""

from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import threading
import time
from typing import Any

# Purpose: Return a stable UTC timestamp for learning and audit records.
def _utc_now() -> str:
    """Handle utc now for this stage of the Interactive Fiction pipeline."""
    return datetime.now(timezone.utc).isoformat()

# Purpose: Build a deterministic identity for a learning when the caller has no domain ID.
def _stable_key(source: str, kind: str, statement: str, context: dict[str, Any] | None = None) -> str:
    """Handle stable key for this stage of the Interactive Fiction pipeline."""
    material = json.dumps([str(source), str(kind), " ".join(str(statement or "").split()), dict(context or {})],
                          ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]

class LearningStore:
    """Thread-safe JSON-backed ledger of attributed solver learnings."""

    # Purpose: Load or initialize the learning ledger for one STORY output directory.
    def __init__(self, output_dir: Path, *, story_id: str = "") -> None:
        """Handle init for this stage of the Interactive Fiction pipeline."""
        self.output_dir = Path(output_dir)
        self.story_id = str(story_id or "")
        self.path = self.output_dir / "agatha_learnings.json"
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {"version": 1, "story_id": self.story_id, "learnings": [], "audit": []}
        self._load()

    # Purpose: Restore all active, rejected, and retracted learnings from disk.
    def _load(self) -> None:
        """Handle load for this stage of the Interactive Fiction pipeline."""
        if not self.path.is_file():
            return
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        if isinstance(value, dict):
            self._data["version"] = int(value.get("version") or 1)
            self._data["story_id"] = str(value.get("story_id") or self.story_id)
            self._data["learnings"] = list(value.get("learnings") or [])
            self._data["audit"] = list(value.get("audit") or [])

    # Purpose: Atomically persist the complete learning ledger.
    def _save(self) -> None:
        """Handle save for this stage of the Interactive Fiction pipeline."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        # Multiple LearningStore instances can publish concurrently (Agatha and
        # specialist/material-learning lanes). A fixed .tmp basename lets one
        # writer rename another writer's staging file. Use a unique sibling and
        # atomic replace so every publisher owns its own temporary path.
        temp = self.path.with_name(
            f".{self.path.name}.{threading.get_ident()}.{time.time_ns()}.tmp"
        )
        temp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(self.path)

    # Purpose: Add or reinforce one attributed learning while preserving provenance.
    def learn(self, *, source: str, statement: str, kind: str = "observation", status: str = "active",
              context: dict[str, Any] | None = None, learning_key: str = "", evidence: Any = None) -> dict[str, Any]:
        """Handle learn for this stage of the Interactive Fiction pipeline."""
        source = str(source or "Agatha").strip() or "Agatha"
        statement = " ".join(str(statement or "").split()).strip()
        kind = str(kind or "observation").strip() or "observation"
        if not statement:
            raise ValueError("learning statement is empty")
        key = str(learning_key or "").strip() or _stable_key(source, kind, statement, context)
        now = _utc_now()
        with self._lock:
            rows = self._data["learnings"]
            row = next((item for item in rows if str(item.get("key") or "") == key), None)
            if row is None:
                row = {"id": f"learning-{len(rows)+1}", "key": key, "source": source, "kind": kind,
                       "statement": statement, "status": str(status or "active"), "context": dict(context or {}),
                       "first_seen": now, "last_seen": now, "count": 1, "deleted": False}
                if evidence is not None:
                    row["evidence"] = evidence
                rows.append(row)
                action = "learned"
            else:
                row["last_seen"] = now
                row["count"] = int(row.get("count") or 0) + 1
                row["statement"] = statement
                row["context"] = dict(context or row.get("context") or {})
                if evidence is not None:
                    row["evidence"] = evidence
                action = "reinforced"
            self._data["audit"].append({"timestamp": now, "action": action, "learning_id": row["id"], "source": source})
            self._save()
            return dict(row)


    # Purpose: Revise the human-facing wording/metadata for an existing learning without changing its evidence count.
    def revise(self, learning_id: str, *, statement: str | None = None, why: str | None = None, category: str | None = None) -> dict[str, Any]:
        """Handle revise for this stage of the Interactive Fiction pipeline."""
        lid = str(learning_id or "").strip()
        with self._lock:
            row = next((item for item in self._data["learnings"] if str(item.get("id") or "") == lid), None)
            if row is None:
                raise KeyError(f"unknown learning: {lid}")
            changed = False
            if statement is not None and str(statement).strip() and str(row.get("statement") or "") != str(statement).strip():
                row["statement"] = str(statement).strip(); changed = True
            if why is not None and str(row.get("why") or "") != str(why).strip():
                row["why"] = str(why).strip(); changed = True
            if category is not None and str(row.get("category") or "") != str(category).strip():
                row["category"] = str(category).strip(); changed = True
            if changed:
                self._data["audit"].append({"timestamp": _utc_now(), "action": "reworded", "learning_id": lid, "source": "System"})
                self._save()
            return dict(row)

    # Purpose: Change a learning's disposition without deleting its historical existence.
    def set_status(self, learning_id: str, status: str, *, source: str = "Human", reason: str = "") -> dict[str, Any]:
        """Handle set status for this stage of the Interactive Fiction pipeline."""
        lid = str(learning_id or "").strip()
        with self._lock:
            row = next((item for item in self._data["learnings"] if str(item.get("id") or "") == lid), None)
            if row is None:
                raise KeyError(f"unknown learning: {lid}")
            old = str(row.get("status") or "active")
            row["status"] = str(status or "active")
            row["last_seen"] = _utc_now()
            self._data["audit"].append({"timestamp": _utc_now(), "action": "status", "learning_id": lid,
                                        "source": str(source or "Human"), "from": old, "to": row["status"],
                                        "reason": str(reason or "")})
            self._save()
            return dict(row)

    # Purpose: Retract a learning while retaining its durable tombstone and audit event.
    def retract(self, learning_id: str, *, source: str = "Human", reason: str = "deleted in UI") -> dict[str, Any]:
        """Handle retract for this stage of the Interactive Fiction pipeline."""
        lid = str(learning_id or "").strip()
        with self._lock:
            row = next((item for item in self._data["learnings"] if str(item.get("id") or "") == lid), None)
            if row is None:
                raise KeyError(f"unknown learning: {lid}")
            row["deleted"] = True
            row["status"] = "retracted"
            row["retracted_at"] = _utc_now()
            row["retracted_by"] = str(source or "Human")
            self._data["audit"].append({"timestamp": _utc_now(), "action": "retracted", "learning_id": lid,
                                        "source": str(source or "Human"), "reason": str(reason or "")})
            self._save()
            return dict(row)

    # Purpose: Return all learnings and provenance metadata for the browser.
    def snapshot(self) -> dict[str, Any]:
        """Handle snapshot for this stage of the Interactive Fiction pipeline."""
        with self._lock:
            rows = [dict(row) for row in self._data["learnings"]]
            discovered = {str(row.get("source") or "Unknown") for row in rows}
            preferred = ["Human", "Agatha", "Perot", "Holmes", "Watson"]
            sources = preferred + sorted(discovered.difference(preferred), key=str.casefold)
            return {"path": str(self.path.name), "story_id": self.story_id, "learnings": rows, "sources": sources,
                    "active_count": sum(1 for row in rows if not row.get("deleted") and str(row.get("status") or "") == "active"),
                    "total_count": len(rows)}
