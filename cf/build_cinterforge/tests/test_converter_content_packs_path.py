"""Contract for author-owned Converter Pack inputs in the shared Builds tree."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cf.io import CinterIO
from cf.ifserver.assets import asset_migration_path


class ConverterContentPackProjectTests(unittest.TestCase):
    def test_project_root_is_in_shared_assets_builds_not_source_or_tests(self):
        with tempfile.TemporaryDirectory() as workspace:
            builds = Path(workspace) / "Builds"
            with patch.object(CinterIO, "cinterforgeBuildsRootPath", return_value=builds):
                self.assertEqual(
                    CinterIO.cinterforgeContentPacksRootPath(),
                    builds / "Assets" / "ContentPacks",
                )
            self.assertFalse((builds / "Assets").exists(),
                             "A read-only path resolver must not create project directories")

    def test_csv_uses_only_the_authoritative_shared_project(self):
        with tempfile.TemporaryDirectory() as workspace:
            project = Path(workspace) / "Builds" / "Assets" / "ContentPacks"
            catalog = project / "assets" / "AssetMigration.csv"
            catalog.parent.mkdir(parents=True)
            catalog.write_text("Asset Name,Pack Name\nExample,Heroes of the Realm\n", encoding="utf-8")
            with patch.object(asset_migration_path, "cinterforgeContentPacksRootPath",
                              return_value=project):
                self.assertEqual(asset_migration_path.content_packs_root(), project)
                self.assertEqual(asset_migration_path.asset_migration_csv(), catalog)

    def test_missing_project_csv_fails_instead_of_reading_website_copy(self):
        with tempfile.TemporaryDirectory() as workspace:
            project = Path(workspace) / "Builds" / "Assets" / "ContentPacks"
            with patch.object(asset_migration_path, "cinterforgeContentPacksRootPath",
                              return_value=project):
                with self.assertRaisesRegex(FileNotFoundError, "Builds/Assets/ContentPacks"):
                    asset_migration_path.asset_migration_csv()
                self.assertFalse(project.exists())


if __name__ == "__main__":
    unittest.main()
