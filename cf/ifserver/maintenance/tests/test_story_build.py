from pathlib import Path
from cinter.ifserver.maintenance import story_build




def test_story_build_clears_runtime_immutable_graph_guard():
    source = (Path(__file__).parents[2] / "maintenance" / "story_build.py").read_text(encoding="utf-8")
    clear = "os.environ.pop('CINTERFORGE_IF_IMMUTABLE_GRAPH_ROOT', None)"
    build = "update_data.build(repo,workbook,force=False,target_alias=alias,explicit_rebuild=True)"
    assert clear in source
    assert source.index(clear) < source.index(build)



def test_story_build_reads_replay_transcript_from_project_validation_artifacts():
    source = (Path(__file__).parents[2] / "maintenance" / "story_build.py").read_text(encoding="utf-8")
    assert "project_root_for_story_id(spec.story_id) / 'Validation' / 'Artifacts'" in source
    assert "Builds/InteractiveFiction/SolutionValidationArtifacts" not in source
