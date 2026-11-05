from pathlib import Path
import json, subprocess, sys, tempfile, unittest

HERE = Path(__file__).resolve().parent
VALIDATOR = HERE / "orchestration/validate_work_state.py"

class WorkStateTests(unittest.TestCase):
    def _base(self):
        return {
            "schema": "cinterforge.work-state.v1",
            "workflow": {
                "required_preflight": "./Cinter setup --preflight",
                "changed_files_archive_required": True,
                "complete_checkpoint_required": True,
                "truth_rule": "evidence required",
            },
            "craftmaster": {
                "shipping_bds_embedded": False,
                "acceptance": [
                    "launch real bedrock server through the CinterForge controller",
                    "receive a valid RakNet unconnected pong from inside the Linux guest/environment",
                    "send list over the server console and verify its response",
                    "send stop over the server console",
                    "require process exit code 0",
                ],
            },
            "checkpoint": {"exclude_generated_builds": True},
        }

    def test_valid_contract_passes(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); (root/"WORK_STATE.json").write_text(json.dumps(self._base()))
            cp=subprocess.run([sys.executable,str(VALIDATOR),"--cinter-root",str(root)],capture_output=True,text=True)
            self.assertEqual(cp.returncode,0,cp.stderr)

    def test_missing_acceptance_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); data=self._base(); data["craftmaster"]["acceptance"].pop()
            (root/"WORK_STATE.json").write_text(json.dumps(data))
            cp=subprocess.run([sys.executable,str(VALIDATOR),"--cinter-root",str(root)],capture_output=True,text=True)
            self.assertNotEqual(cp.returncode,0)
            self.assertIn("craftmaster.acceptance missing",cp.stderr)

if __name__ == "__main__": unittest.main()
