from pathlib import Path


def test_checked_in_runtime_never_uses_source_story_as_generated_graph_output():
    root = Path(__file__).resolve().parents[3]
    host = (root / "Server/engine/ifplayer.py").read_text(encoding="utf-8")
    assert '"Intermediates" / "GeneratedGraphs" / story_id' in host
    assert 'Using matched staged Product runtime+graph' in host
    assert 'staged_sha == expected_sha' in host
    assert 'Ignoring staged graph and using generated workspace' in host
    checked_in_branch = host.split('if len(project_runtime_candidates) == 1:', 1)[1].split(
        'if len(project_runtime_candidates) > 1:', 1
    )[0]
    assert 'graph_dir = story_payload' not in checked_in_branch
    assert 'checked_in_project / "Story"' not in checked_in_branch
