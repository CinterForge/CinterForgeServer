from pathlib import Path
import json

from cinter.ifserver.maintenance.install import bocfel_wasm_install as install


def test_stage_web_copies_only_runtime_and_attribution(tmp_path: Path):
    source = tmp_path / "Source"
    public = source / "public"
    public.mkdir(parents=True)
    for name in ("asyncglk.js", "bocfel.js", "bocfel.wasm"):
        (public / name).write_bytes((name + "\n").encode())
    (public / "CloakOfDarkness.z8").write_bytes(b"story must not ship")
    (source / "LICENSE").write_text("Apache-2.0\n")
    (source / "NOTICE").write_text("Eidolon attribution\n")
    web = tmp_path / "Web"
    install._stage_web(source, web)
    assert sorted(p.name for p in web.iterdir()) == ["LICENSE", "NOTICE", "asyncglk.js", "bocfel.js", "bocfel.wasm"]
    assert not (web / "CloakOfDarkness.z8").exists()


def test_installed_requires_all_runtime_files(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("CINTERFORGE_STORAGE_ROOT", raising=False)
    web = tmp_path / "Builds" / "InteractiveFiction" / "Bocfel" / "Web"
    web.mkdir(parents=True)
    for name in ("asyncglk.js", "bocfel.js", "bocfel.wasm"):
        (web / name).write_bytes(b"x")
    assert install.bocfel_wasm_is_installed(tmp_path)
    (web / "bocfel.wasm").unlink()
    assert not install.bocfel_wasm_is_installed(tmp_path)
