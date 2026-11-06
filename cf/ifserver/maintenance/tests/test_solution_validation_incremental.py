from pathlib import Path

from cinter.ifserver.maintenance import solution_validation as sv


def _target() -> sv.SolutionTarget:
    return sv.SolutionTarget(
        alias="sample",
        story_id="STORY-Sample",
        title="Sample",
        source_url="unused",
        expected_commands=1,
        expected_score=1,
        random_seed=1,
    )


def test_legacy_partial_fingerprint_is_replayed_once(monkeypatch, tmp_path: Path) -> None:
    target = _target()
    output_root = tmp_path / "Builds" / "InteractiveFiction" / "SolutionValidation"
    proof_root = output_root / target.story_id
    proof_root.mkdir(parents=True)
    for name in ("solution.commands", "solution.transcript.txt", "verified_replay.jsonl"):
        (proof_root / name).write_text("proof\n", encoding="utf-8")

    current = {
        "runtime_sha256": "runtime-same",
        "solution_source_sha256": "solution-same",
        "fingerprint_sha256": "new-simple-fingerprint",
    }
    # This represents a proof produced by the previous over-broad cache key:
    # runtime and solution are identical, but the combined fingerprint differs
    # because generated graph/verifier inputs were included then.
    metadata = {
        "validated": True,
        "validation_fingerprint": {
            "runtime_sha256": "runtime-same",
            "solution_source_sha256": "solution-same",
            "canonical_graph_sha256": "old-generated-graph",
            "validation_contract_sha256": "old-verifier-code",
            "fingerprint_sha256": "old-over-broad-fingerprint",
        },
    }
    (proof_root / "solution.json").write_text(__import__("json").dumps(metadata), encoding="utf-8")
    monkeypatch.setattr(sv, "_validation_fingerprint", lambda repo_root, candidate: current)

    cached, returned, source = sv._cached_validation(tmp_path, output_root, target)
    assert cached is None
    assert returned == current
    assert source is None


def test_cached_proof_is_dirty_when_runtime_or_solution_changes(monkeypatch, tmp_path: Path) -> None:
    target = _target()
    output_root = tmp_path / "Builds" / "InteractiveFiction" / "SolutionValidation"
    proof_root = output_root / target.story_id
    proof_root.mkdir(parents=True)
    for name in ("solution.commands", "solution.transcript.txt", "verified_replay.jsonl"):
        (proof_root / name).write_text("proof\n", encoding="utf-8")
    metadata = {
        "validated": True,
        "validation_fingerprint": {
            "runtime_sha256": "old-runtime",
            "solution_source_sha256": "same-solution",
            "fingerprint_sha256": "anything",
        },
    }
    (proof_root / "solution.json").write_text(__import__("json").dumps(metadata), encoding="utf-8")
    monkeypatch.setattr(sv, "_validation_fingerprint", lambda repo_root, candidate: {
        "runtime_sha256": "new-runtime",
        "solution_source_sha256": "same-solution",
        "fingerprint_sha256": "new",
    })
    cached, _, source = sv._cached_validation(tmp_path, output_root, target)
    assert cached is None
    assert source is None


def test_winning_score_recognizes_zork2_would_be_wording() -> None:
    output = "Your score would be 400 (total of 400 points), in 423 moves."
    assert sv._winning_score_seen(output, 400)
    assert not sv._winning_score_seen(output, 399)


def test_winning_score_recognizes_zork3_potential_wording() -> None:
    output = "Your potential is 7 of a possible 7, in 274 moves."
    assert sv._winning_score_seen(output, 7)
    assert not sv._winning_score_seen(output, 6)


def test_complete_dependency_fingerprint_is_reused(monkeypatch, tmp_path: Path) -> None:
    target = _target()
    output_root = tmp_path / "Builds" / "InteractiveFiction" / "SolutionValidation"
    proof_root = output_root / target.story_id
    proof_root.mkdir(parents=True)
    for name in ("solution.commands", "solution.transcript.txt", "verified_replay.jsonl"):
        (proof_root / name).write_text("proof\n", encoding="utf-8")
    current = {
        "runtime_sha256": "runtime",
        "solution_source_sha256": "solution",
        "target_contract_sha256": "target",
        "validation_contract_sha256": "contract",
        "bocfel_runtime_sha256": "bocfel",
        "fingerprint_sha256": "complete",
    }
    metadata = {"validated": True, "validation_fingerprint": dict(current)}
    (proof_root / "solution.json").write_text(__import__("json").dumps(metadata), encoding="utf-8")
    monkeypatch.setattr(sv, "_validation_fingerprint", lambda repo_root, candidate: current)
    cached, returned, source = sv._cached_validation(tmp_path, output_root, target)
    assert cached == metadata
    assert returned == current


def test_persistent_cache_survives_validation_output_removal(monkeypatch, tmp_path: Path) -> None:
    target = _target()
    output_root = tmp_path / "Builds" / "InteractiveFiction" / "SolutionValidation"
    source = tmp_path / "passing-proof"
    source.mkdir()
    for name in ("solution.commands", "solution.transcript.txt", "verified_replay.jsonl"):
        (source / name).write_text("proof\n", encoding="utf-8")
    current = {"fingerprint_sha256": "stable"}
    metadata = {"validated": True, "validation_fingerprint": dict(current)}
    (source / "solution.json").write_text(__import__("json").dumps(metadata), encoding="utf-8")
    monkeypatch.setattr(sv, "_validation_fingerprint", lambda repo_root, candidate: current)

    sv._store_replay_cache(tmp_path, target.story_id, source)
    # Simulate a later story failing and the publish/staging tree disappearing.
    __import__("shutil").rmtree(output_root, ignore_errors=True)

    cached, returned, cached_source = sv._cached_validation(tmp_path, output_root, target)
    assert cached == metadata
    assert returned == current
    assert cached_source == sv._replay_cache_root(tmp_path) / target.story_id


def test_focused_target_preserves_other_published_solution_proofs(monkeypatch, tmp_path: Path) -> None:
    target_a = sv.SolutionTarget(alias="a", story_id="STORY-A", title="A", source_url="unused", expected_commands=1, expected_score=1, random_seed=1)
    target_b = sv.SolutionTarget(alias="b", story_id="STORY-B", title="B", source_url="unused", expected_commands=1, expected_score=1, random_seed=1)
    output_root = tmp_path / "Builds" / "InteractiveFiction" / "SolutionValidation"
    preserved = output_root / target_b.story_id
    preserved.mkdir(parents=True)
    (preserved / "verified_replay.jsonl").write_text("preserve-me\n", encoding="utf-8")
    (output_root / "validation_report.json").write_text("{}\n", encoding="utf-8")

    monkeypatch.setattr(sv, "TARGETS", (target_a, target_b))
    monkeypatch.setattr(sv, "_cached_validation", lambda *args, **kwargs: (None, {"fingerprint_sha256": "x"}, None))
    monkeypatch.setattr(sv, "_store_replay_cache", lambda *args, **kwargs: None)

    def fake_verify(repo_root, target, staging, *, calibrate_seeds=False):
        root = staging / target.story_id
        root.mkdir(parents=True, exist_ok=True)
        for name in ("solution.commands", "solution.transcript.txt", "verified_replay.jsonl"):
            (root / name).write_text("new-proof\n", encoding="utf-8")
        (root / "solution.json").write_text('{"validated":true}\n', encoding="utf-8")
        return {"story_id": target.story_id, "validated": True}

    monkeypatch.setattr(sv, "_verify_target", fake_verify)
    assert sv.main(["--repo-root", str(tmp_path), "--target", "a", "--force"]) == 0
    assert (output_root / target_a.story_id / "verified_replay.jsonl").read_text(encoding="utf-8") == "new-proof\n"
    assert (output_root / target_b.story_id / "verified_replay.jsonl").read_text(encoding="utf-8") == "preserve-me\n"
