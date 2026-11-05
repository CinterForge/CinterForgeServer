#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from pathlib import Path

from cinter.build_cinterforge.orchestration import product_asset_sync as product
def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_rag_archive(path: Path, assistant_id: str, *, manifest_assistant_id: str | None) -> None:
    files = {
        f"{assistant_id}/manifest.json": json.dumps(
            {
                "schema": "cinterforge.assistant-rag.v1",
                **({"assistant_id": manifest_assistant_id} if manifest_assistant_id is not None else {}),
            },
            sort_keys=True,
        ).encode("utf-8"),
        f"{assistant_id}/records.jsonl": b'{"id":"fixture"}\n',
        f"{assistant_id}/sources.json": b'[]\n',
    }
    distribution = {
        "schema": "cinterforge.assistant-rag-distribution.v3",
        "root": "Builds/RAG/<assistant_id>",
        "protected": [],
        "excluded_templates": [],
        "files": [
            {"path": name, "bytes": len(data), "sha256": _sha256(data)}
            for name, data in files.items()
        ],
        "file_count": len(files),
        "total_bytes": sum(len(data) for data in files.values()),
    }
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(product.RAG_MANIFEST_NAME, json.dumps(distribution))
        for name, data in files.items():
            zf.writestr(name, data)


class ProductAssetSyncRagInstallTests(unittest.TestCase):
    def test_clean_machine_installs_published_agatha_without_local_assistant_project(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            archive = root / "CinterForgeTemplateRAG.zip"
            _write_rag_archive(archive, "agatha", manifest_assistant_id="agatha")

            with patch.object(product, "_assistant_project_details", return_value=[]), \
                 patch.object(product, "_optional_external_assistant_ids", return_value=set()), \
                 patch.object(product, "_declared_template_assistant_ids", return_value=set()):
                product._install_template_rag_archive(root, archive)

            installed = root / "Builds" / "RAG" / "agatha"
            self.assertTrue((installed / "manifest.json").is_file())
            self.assertTrue((installed / "records.jsonl").is_file())
            self.assertTrue((installed / "sources.json").is_file())

    def test_verified_published_owner_installs_without_local_owner_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            archive = root / "CinterForgeTemplateRAG.zip"
            _write_rag_archive(archive, "agatha", manifest_assistant_id=None)

            with patch.object(product, "_assistant_project_details", return_value=[]), \
                 patch.object(product, "_optional_external_assistant_ids", return_value=set()), \
                 patch.object(product, "_declared_template_assistant_ids", return_value=set()), \
                 patch.object(product, "_declared_rag_assistant_ids", return_value=set()):
                product._install_template_rag_archive(root, archive)

            installed = root / "Builds" / "RAG" / "agatha"
            self.assertTrue((installed / "manifest.json").is_file())
            self.assertTrue((installed / "records.jsonl").is_file())
            self.assertTrue((installed / "sources.json").is_file())



if __name__ == "__main__":
    unittest.main()
