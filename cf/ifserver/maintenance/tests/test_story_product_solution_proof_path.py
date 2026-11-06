from pathlib import Path


def test_story_product_stager_reads_project_owned_solution_validation() -> None:
    server_root = Path(__file__).resolve().parents[2]
    producer = (server_root.parents[1] / "build_cinterforge" / "interactiveFiction" / "stage_if_story_products.py").read_text(encoding="utf-8")
    expected = "replay=repo/'Builds'/'InteractiveFiction'/'Projects'/sid/'Validation'/'Solution'/'verified_replay.jsonl'"
    assert expected in producer
    assert "'InteractiveFiction'/'SolutionValidation'/sid" not in producer
