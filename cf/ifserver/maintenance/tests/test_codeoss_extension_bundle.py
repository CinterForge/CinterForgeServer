"""The published Code-OSS web extension must be one self-contained worker entry."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


WEB_EXTENSION = (
    Path(__file__).resolve().parents[5]
    / 'CinterForgeWebApp/static/Code/IFPlayer/Authoring/codeoss_extension'
)


class ExtensionBundleTests(unittest.TestCase):
    def test_staged_extension_has_single_browser_entry(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / 'cinterforge-if'
            shutil.copytree(WEB_EXTENSION, destination)
            from cinter.ifserver.maintenance.extension_bundle import build_extension_bundle
            bundle = build_extension_bundle(destination)
            manifest = json.loads((destination / 'package.json').read_text())
            source = bundle.read_text()

            self.assertEqual(manifest['browser'], './extension.bundle.js')
            self.assertTrue((destination / manifest['browser']).is_file())
            self.assertNotIn('new Function(', source)
            self.assertNotIn('await loadClassicScripts(context)', source)
            self.assertIn('[cinterforge-if] extension activation started', source)
            self.assertIn('CinterForgeFileSystemProvider', source)
            self.assertIn('WorkspaceSearch', source)
            if shutil.which('node'):
                subprocess.run(['node', '--check', str(bundle)], check=True, capture_output=True)


if __name__ == '__main__':
    unittest.main()
