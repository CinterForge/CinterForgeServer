#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
import argparse, json, sys
from pathlib import Path

SCHEMA = "cinterforge.work-state.v1"
REQUIRED_ACCEPTANCE = {
    "launch real bedrock server through the CinterForge controller",
    "receive a valid RakNet unconnected pong from inside the Linux guest/environment",
    "send list over the server console and verify its response",
    "send stop over the server console",
    "require process exit code 0",
}

def validate(cinter_root: Path) -> list[str]:
    errors: list[str] = []
    path = cinter_root / "WORK_STATE.json"
    if not path.is_file():
        return [f"missing required work-state contract: {path}"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"invalid WORK_STATE.json: {exc}"]
    if data.get("schema") != SCHEMA:
        errors.append(f"schema must be {SCHEMA!r}")
    workflow = data.get("workflow") or {}
    if workflow.get("required_preflight") != "./Cinter setup --preflight":
        errors.append("required_preflight must be './Cinter setup --preflight'")
    for key in ("changed_files_archive_required", "complete_checkpoint_required"):
        if workflow.get(key) is not True:
            errors.append(f"workflow.{key} must be true")
    if not workflow.get("truth_rule"):
        errors.append("workflow.truth_rule is required")
    craft = data.get("craftmaster") or {}
    if craft.get("shipping_bds_embedded") is not False:
        errors.append("craftmaster.shipping_bds_embedded must be false")
    acceptance = set(craft.get("acceptance") or [])
    missing = sorted(REQUIRED_ACCEPTANCE - acceptance)
    if missing:
        errors.append("craftmaster.acceptance missing: " + "; ".join(missing))
    checkpoint = data.get("checkpoint") or {}
    if checkpoint.get("exclude_generated_builds") is not True:
        errors.append("checkpoint.exclude_generated_builds must be true")
    return errors

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cinter-root", type=Path, required=True)
    args = ap.parse_args()
    errors = validate(args.cinter_root.resolve())
    if errors:
        for error in errors:
            print(f"[work-state] ERROR: {error}", file=sys.stderr)
        return 1
    print(f"[work-state] PASS {args.cinter_root.resolve() / 'WORK_STATE.json'}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
