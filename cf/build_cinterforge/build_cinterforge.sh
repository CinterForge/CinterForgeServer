#!/usr/bin/env bash
set -euo pipefail

# Build CinterForge (macOS) from the Xcode project.
#
# Usage (repo root):
#   ./Cinter build [Debug|Release] [--open]
#
# Project:
#   CinterForgeSteam/CinterForge.xcodeproj
# Scheme:
#   CinterForge
#
# IMPORTANT:
# - We do NOT force -derivedDataPath so command-line builds match the Xcode UI's Derived Data location.
# - This avoids the "two different build directories" problem.

SERVER_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
WORKSPACE="$(dirname "$SERVER_ROOT")"
DESKTOP_ROOT="$WORKSPACE/CinterForgeSteam"
WEBAPP_ROOT="$WORKSPACE/CinterForgeWebApp"
PLUGINS_ROOT="$WORKSPACE/CinterForgePlugins"
BUILDS_ROOT="$WORKSPACE/Builds"
XCODEPROJ="$DESKTOP_ROOT/CinterForge.xcodeproj"
SCHEME="CinterForge"

CONFIG="Debug"
OPEN_IDE=0
GENERATE_BUILD_ASSETS=0

for arg in "$@"; do
  case "$arg" in
    Debug|debug) CONFIG="Debug" ;;
    Release|release) CONFIG="Release" ;;
    --open) OPEN_IDE=1 ;;
    --generate-assets|--generate-build-assets|--force-assets)
      echo "[build] WARNING: asset/card generation is app-owned now; ignoring $arg. Run the in-app Update DLC Artwork automation instead."
      ;;
    -h|--help|help)
      echo "Usage: ./Cinter build [Debug|Release] [--open]"
      exit 0
      ;;
  esac
done


ensure_generative_models_manifest() {
  local reason="$1"
  local runtime_manifest="${BUILDS_ROOT}/Templates/generative_models.json"
  local source_manifest="${WEBAPP_ROOT}/data/generative_models.json"
  local dlc_pipeline="${SERVER_ROOT}/cf/build_cinterforge/dlc/cinterforge_build_all_dlc.sh"

  echo "[build] Ensuring app model inventory (${reason})..."
  mkdir -p "$(dirname "$runtime_manifest")"

  if [[ -f "$source_manifest" ]]; then
    cp "$source_manifest" "$runtime_manifest"
    echo "[build] Staged model inventory: ${source_manifest} -> ${runtime_manifest}"
    return 0
  fi

  if [[ -f "$dlc_pipeline" ]]; then
    echo "[build] Source model inventory not found; generating via DLC manifest pipeline..."
    bash "$dlc_pipeline" --manifest-only || {
      echo "[build] WARNING: DLC/model manifest generation failed." >&2
    }
  else
    echo "[build] WARNING: DLC pipeline script not found: ${dlc_pipeline}" >&2
  fi

  if [[ ! -f "$runtime_manifest" ]]; then
    echo "[build] ERROR: missing runtime model inventory after build asset staging: ${runtime_manifest}" >&2
    echo "[build] Run ./Cinter setup or restore CinterForgeWebApp/data/generative_models.json, then rerun build." >&2
    exit 1
  fi

  echo "[build] Runtime model inventory ready: ${runtime_manifest}"
}


# Minecraft RAG is produced by update-data, not by an Xcode build.
# A Debug/Release build must not require Java, download content, or depend on
# an obsolete JPEG template while SVG templates are being adopted.
check_craftmaster_rag_inputs() {
  local rag_dir="${PLUGINS_ROOT}/Templates/CONV-CRFT/RAG"
  if [[ ! -d "$rag_dir" ]]; then
    echo "[build] CraftMaster RAG source not present; update-data owns generation."
    return 0
  fi
  echo "[build] CraftMaster RAG source present: $rag_dir"
}

echo "[build] Repo root: ${DESKTOP_ROOT}"
echo "[build] Project: ${XCODEPROJ}"
echo "[build] Config: ${CONFIG}"

if [[ ! -d "$XCODEPROJ" ]]; then
  echo "[build] ERROR: Xcode project not found: $XCODEPROJ" >&2
  exit 1
fi

# Ensure Xcode CLT exists
if ! xcode-select -p >/dev/null 2>&1; then
  echo "[build] Xcode Command Line Tools not found. Installing..."
  xcode-select --install || true
  echo "[build] Re-run after CLT install completes."
  exit 2
fi

if ! command -v xcodebuild >/dev/null 2>&1; then
  echo "[build] ERROR: xcodebuild not found. Install Xcode 16+ and re-run." >&2
  exit 1
fi

if [[ "$OPEN_IDE" -eq 1 ]]; then
  echo "[build] Opening Xcode project..."
  open "$XCODEPROJ"
  exit 0
fi

check_craftmaster_rag_inputs

echo "[build] Asset/card generation is handled by ./Cinter setup --update-assets."

ensure_generative_models_manifest "build"

LOG="${CINTERFORGE_ROOT:-$HOME/Library/Application Support/CinterForge}/Logs/CinterForgeServer/Xcode/build_CinterForge_${CONFIG}.log"
mkdir -p "$(dirname "$LOG")"

echo "[build] Building scheme '${SCHEME}'..."
echo "[build] (Configure signing in Xcode if prompted.)"

set -o pipefail
xcodebuild   -project "$XCODEPROJ"   -scheme "$SCHEME"   -configuration "$CONFIG"   build | tee "$LOG"

echo ""
echo "[build] Build complete."
echo "[build] Log: $LOG"

# The desktop ships the *same* verified CFOS Ubuntu Mac adapter as CinterForgeOS.
# CFOS is the source-of-truth for both the toolchain receipt and adapter bytes.
# Bundle before the integrity verifier, which must check the final signed app.
CFOS_ROOT="${WORKSPACE}/CinterForgeOS"
if [[ ! -f "${CFOS_ROOT}/CFOS" ]]; then
  echo "[build] ERROR: sibling CFOS checkout missing: ${CFOS_ROOT}/CFOS" >&2
  exit 1
fi
PRODUCT="${BUILDS_ROOT}/DerivedData/${CONFIG}/CinterForge.app"
python3 -u "${CFOS_ROOT}/build/linux/ubuntu_pipeline.py" bundle \
  --repo-root "${CFOS_ROOT}" --configuration Release \
  --product "${PRODUCT}"
# Verify the assembled product, not the source tree.
REPORT="${CINTERFORGE_ROOT:-$HOME/Library/Application Support/CinterForge}/Logs/CinterForgeServer/Xcode/build_integrity_macos_${CONFIG}.json"
# Preserve the verifier result while always packaging diagnostics, even on failure.
set +e
python3 "${SERVER_ROOT}/cf/build_cinterforge/orchestration/verify_staged_build.py" \
  --platform macos --configuration "$CONFIG" --product "$PRODUCT" --builds-root "$BUILDS_ROOT" --report "$REPORT"
verify_status=$?
python3 "${SERVER_ROOT}/cf/build_cinterforge/orchestration/archive_build_reports.py" \
  --platform macos --configuration "$CONFIG" --builds-root "$BUILDS_ROOT"
archive_status=$?
set -e
if [[ "$archive_status" -ne 0 ]]; then exit "$archive_status"; fi
exit "$verify_status"
