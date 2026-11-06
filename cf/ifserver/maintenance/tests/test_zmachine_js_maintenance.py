from pathlib import Path

from cinter.ifserver.maintenance import update_data


ROOT = Path(__file__).resolve().parents[3]




def test_javascript_backend_validates_browser_runtime_without_node(monkeypatch):
    story = ROOT / "Story" / "STORY-Adventure-In-Humongous-Cave" / "Story" / "HugeCave.z8"
    monkeypatch.setenv("CINTERFORGE_IF_ZMACHINE_BACKEND", "javascript")
    monkeypatch.setattr(update_data, "_find_executable", lambda *_args, **_kwargs: None)
    report = update_data.smoke_test_zmachine(story)
    assert report["tester"] == "zmachine-js-browser"
    assert report["status"] == "validated-browser-runtime"
    assert report["structural"]["checksum_ok"] is True
    assert any(path.endswith("CinterZMachineRuntime.js") for path in report["runtime_files"])


def test_both_backend_runs_bocfel_and_javascript(monkeypatch):
    calls = []

    def fake(path, backend):
        calls.append(backend)
        return {"status": "passed", "tester": backend}

    monkeypatch.setattr(update_data, "_smoke_test_zmachine_backend", fake)
    monkeypatch.setenv("CINTERFORGE_IF_ZMACHINE_BACKEND", "both")
    report = update_data.smoke_test_zmachine(Path("fixture.z8"))
    assert calls == ["bocfel", "javascript"]
    assert set(report["backends"]) == {"bocfel", "javascript"}
