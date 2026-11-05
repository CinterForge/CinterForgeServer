"""Lagomorph authored-identity, RAG and publication preflight contracts."""
from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
ASSISTANT = ROOT / "CinterForgePlugins" / "Assistants" / "Lagomorph Assistant"
GENERATOR = ROOT / "CinterForgeServer" / "cinter" / "build_cinterforge" / "assets" / "generate_build_assets.py"
RAG = ROOT / "CinterForgePlugins" / "RAG" / "build_assistant_rags.py"


def test_authored_catalog_has_two_separate_games_and_one_assistant():
    assistant = json.loads((ASSISTANT / "Assistant.json").read_text())
    catalog = json.loads((ASSISTANT / "Games.json").read_text())
    assert assistant["assistant_id"] == "lagomorph"
    assert assistant["experiences"] == "Games.json"
    assert {g["id"] for g in catalog["games"]} == {"lagomorph-1", "lagomorph-2"}
    by_id = {g["id"]: g for g in catalog["games"]}
    assert by_id["lagomorph-1"]["runtime"] == "infinite-mac"
    assert by_id["lagomorph-2"]["runtime"] == "ifplayer"
    assert not any(g["publishable"] or g["available_on_web"] for g in catalog["games"])


def test_authored_templates_exist_and_are_unique():
    data = json.loads((ASSISTANT / "Templates.json").read_text())
    assert data["template_source"] == {"kind": "assistant_local", "root": "Artwork"}
    paths = []
    for t in data["templates"]:
        for filename in t["source_files"]:
            path = ASSISTANT / "Artwork" / t["source_root"] / filename
            assert path.is_file(), str(path)
            paths.append(path.name.casefold())
    assert len(paths) == len(set(paths))


def test_original_mac_source_excludes_apple_rom_and_boot_disk():
    archive = ASSISTANT / "Source" / "Lagomorph1" / "LagomorphGameSource.zip"
    with zipfile.ZipFile(archive) as files:
        names = files.namelist()
        assert "Lagomorph/._Lagomorph" in names  # Preserve critical resource fork.
        assert files.getinfo("Lagomorph/Lagomorph").file_size == 0
        assert all("PERFORMA.ROM" not in n and "System 7 HD" not in n for n in names)


def test_update_data_builds_both_games_knowledge_without_drive():
    result = subprocess.run([sys.executable, str(RAG), "--repo-root", str(ROOT),
                             "--assistant", "lagomorph"], capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    lag = next(item for item in report["built_missing"] if item["rag"] == "lagomorph")
    assert lag["record_count"] >= 9
    records = (Path(lag["output"]) / "records.jsonl").read_text(encoding="utf-8")
    assert '"source": "Knowledge/Lagomorph1"' in records
    assert '"source": "Knowledge/Lagomorph2"' in records
    assert str(ROOT) not in records  # Published RAG must not leak local paths.
    source_manifest = (Path(lag["output"]) / "sources.json").read_text(encoding="utf-8")
    assert json.loads(source_manifest)["source_catalog"] == "Editable/Sources - Sources.csv"
    assert str(ROOT) not in source_manifest


def test_update_assets_stages_unreleased_catalog_without_roms():
    result = subprocess.run([sys.executable, str(GENERATOR), "--repo-root", str(ROOT),
                             "--only-game-catalogs"], capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 0, result.stdout + result.stderr
    catalog_file = ROOT / "CinterForgeWebApp" / "static" / "Code" / "Workspaces" / "Collection" / "assistant_games.json"
    data = json.loads(catalog_file.read_text(encoding="utf-8"))
    assert len(data["games"]) == 2
    assert all(not g["available_on_web"] and "media_url" not in g for g in data["games"])
    assert "ROM" not in json.dumps(data).upper().replace("FROM", "")
