#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../../.." && pwd -P)"
PREFIX="ThirdParty/OpenRPGTools/3D-Action-RPG-JavaScript"
REMOTE="openrpgtools"
URL="${CINTERFORGE_OPENRPGTOOLS_URL:-https://github.com/hdevx/3D-Action-RPG-JavaScript.git}"
BRANCH="${CINTERFORGE_OPENRPGTOOLS_BRANCH:-main}"
ACTION="${1:-status}"

ensure_remote() {
  local current="$(git -C "$REPO_ROOT" remote get-url "$REMOTE" 2>/dev/null || true)"
  if [[ -z "$current" ]]; then git -C "$REPO_ROOT" remote add "$REMOTE" "$URL"
  elif [[ "$current" != "$URL" ]]; then git -C "$REPO_ROOT" remote set-url "$REMOTE" "$URL"; fi
}

ensure_remote
case "$ACTION" in
  status)
    git -C "$REPO_ROOT" status --short -- "$PREFIX"
    git -C "$REPO_ROOT" log -1 --oneline -- "$PREFIX" || true
    ;;
  pull)
    git -C "$REPO_ROOT" fetch "$REMOTE" "$BRANCH"
    git -C "$REPO_ROOT" subtree pull --prefix="$PREFIX" "$REMOTE" "$BRANCH" --squash -m "Update OpenRPGTools 3D Action RPG subtree"
    ;;
  split)
    OUT_BRANCH="${2:-openrpgtools-contribution}"
    git -C "$REPO_ROOT" branch -D "$OUT_BRANCH" >/dev/null 2>&1 || true
    git -C "$REPO_ROOT" subtree split --prefix="$PREFIX" -b "$OUT_BRANCH"
    echo "[openrpgtools] Contribution branch ready: $OUT_BRANCH"
    ;;
  *)
    echo "Usage: $0 [status|pull|split [branch]]" >&2
    exit 2
    ;;
esac
