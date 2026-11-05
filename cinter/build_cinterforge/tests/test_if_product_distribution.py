#!/usr/bin/env python3
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cinter.build_cinterforge.interactiveFiction import if_starter_resource_sync as resources
from cinter.build_cinterforge.orchestration import product_asset_sync as product
class InteractiveFictionDistributionTests(unittest.TestCase):
    def test_update_assets_does_not_pull_published_if_product(self) -> None:
        build_dir = Path(__file__).resolve().parent
        shell = (build_dir / "setup_cinterforge.sh").read_text(encoding="utf-8")
        powershell = (build_dir / "setup_cinterforge.ps1").read_text(encoding="utf-8")
        self.assertIn(
            'if [[ "$UPDATE_DATA" != "1" && "$UPDATE_ASSETS" != "1" && -f "$resource_sync" && -z "$explicit_archive" ]]; then',
            shell,
        )
        self.assertIn(
            'and -not $UpdateData -and -not $UpdateAssets) {',
            powershell,
        )

    def test_update_data_builds_before_strict_starter_pack_validation(self) -> None:
        build_dir = Path(__file__).resolve().parent
        shell = (build_dir / "setup_cinterforge.sh").read_text(encoding="utf-8")
        flow_start = shell.index("retrieve_published_asset_inputs_for_update\n", shell.index("ensure_ifplayer_asset_indexes"))
        flow_end = shell.index("build_assistant_catalog", flow_start)
        flow = shell[flow_start:flow_end]
        self.assertNotIn("ensure_interactive_fiction_product_content 0", flow)
        self.assertLess(flow.index("update_cinterforge_data"), flow.index("ensure_interactive_fiction_product_content 1"))

    def test_fresh_incremental_install_carries_product_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "starter"
            publish = root / "publish"
            fresh = root / "fresh"
            (source / "Stories" / "STORY-Test").mkdir(parents=True)
            (source / "Graphs" / "STORY-Test").mkdir(parents=True)
            (source / "Runtime" / "STORY-Test").mkdir(parents=True)
            (source / "product_manifest.json").write_text(
                json.dumps({"schema": "cinterforge.if.starter-pack.v1", "stories": {"STORY-Test": {}}}),
                encoding="utf-8",
            )
            (source / "Stories" / "STORY-Test" / "test.z3").write_bytes(b"\x03fixture")
            (source / "Graphs" / "STORY-Test" / "canonical_graph.json").write_text("{}\n", encoding="utf-8")
            (source / "Runtime" / "STORY-Test" / "verified_replay.jsonl").write_text("{}\n", encoding="utf-8")

            manifest = resources.build(source, publish)
            published_paths = {row["path"] for row in manifest["resources"]}
            self.assertIn("product_manifest.json", published_paths)

            result = resources.install(fresh, str(publish / resources.MANIFEST), None)
            self.assertTrue((fresh / "product_manifest.json").is_file())
            self.assertTrue((fresh / "Stories" / "STORY-Test" / "test.z3").is_file())
            self.assertEqual(result["conflicts"], [])

    def test_full_product_publish_refreshes_bootstrap_and_incremental_surfaces(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            script = root / "CinterForgeServer" / "cinter" / "build_cinterforge" / "interactiveFiction/publish_interactive_fiction.py"
            script.parent.mkdir(parents=True)
            script.write_text("# fixture\n", encoding="utf-8")
            config = root / "config.json"
            config.write_text("{}\n", encoding="utf-8")
            calls: list[list[str]] = []
            with patch.object(product, "_run", side_effect=lambda args, env=None: calls.append(args) or 0):
                product.publish_interactive_fiction_product(root, config, no_publish=False, env={})
            self.assertEqual(len(calls), 1)
            self.assertIn("--bootstrap-starter", calls[0])


if __name__ == "__main__":
    unittest.main()
