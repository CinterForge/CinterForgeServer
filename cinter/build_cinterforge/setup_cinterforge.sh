#!/usr/bin/env bash
set -euo pipefail

# Setup is a consumer/download path. Never allow setup or tester machines to publish local artifacts.
export CINTERFORGE_SETUP_DISABLE_UPLOADS=1
unset CINTERFORGE_CLOUDFLARE_UPLOADS_ALLOWED || true

# Maintainer setup must be unattended once invoked through Cinter. Homebrew's
# installer honors NONINTERACTIVE, while brew itself honors the cleanup/env
# controls below. Password prompts required by macOS itself (for example sudo)
# cannot be suppressed safely and remain the only allowed interactive prompt.
export NONINTERACTIVE=1
export CI=1
export HOMEBREW_NO_INSTALL_CLEANUP=1
export HOMEBREW_NO_ENV_HINTS=1

# CinterForge developer bootstrap (macOS/Linux).
#
# This script lives under:
#   CinterForgeServer/cinter/build_cinterforge/setup_cinterforge.sh
#
# It bootstraps the standalone CinterForge repo only.  Product-only work such as
# registry publishing, USD/USDZ Cloudflare sync, and internal content staging is
# intentionally owned by the parent Cinter wrapper.
#
# The virtual environment is stored outside source at Builds/cinterenv.
# Positional arguments are not interpreted as alternate venv names.

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../../.." && pwd -P)"
SERVER_DIR="${REPO_ROOT}/CinterForgeServer"
# Public Steam Pack staging; requires no Steam credentials for local preparation.
PACK_STAGER="${SCRIPT_DIR}/orchestration/stage_steam_packs.py"
# Generated outputs live beside Cinter, never inside the CinterForge source tree.
BUILDS_ROOT="$(cd -- "${REPO_ROOT}/.." && pwd -P)/Builds"
VENV_NAME="cinterenv"
# Virtual environments are ABI/platform-specific.  The repository is shared
# between the native host and the canonical Linux guest, so Linux must never
# mistake the host's Builds/cinterenv directory for a usable Linux venv.
if [[ "$(uname -s)" == "Linux" ]]; then
  VENV_DIR="${CINTERFORGE_VENV_DIR:-${BUILDS_ROOT}/Linux/${VENV_NAME}}"
else
  VENV_DIR="${CINTERFORGE_VENV_DIR:-${BUILDS_ROOT}/${VENV_NAME}}"
fi
LEGACY_VENV_DIR="${SERVER_DIR}/${VENV_NAME}"
PYTHON_VERSION="${CINTERFORGE_PYTHON_VERSION:-3.11.0}"

SKIP_MODELS=0
REPAIR_ONLY=0
PREFLIGHT_ONLY=0
LINUX_CUDA=0
RUNTIME_ONLY=0
USE_SYSTEM_PYTHON=0
SKIP_HUGO=0
GENERATE_BUILD_ASSETS=0
GENERATE_DLCS=0
LINUX_UPDATE_DATA=0
UPDATE_DATA=0
UPDATE_REGISTRY=0
UPDATE_RAGS=0
UPDATE_CINTER=0
UPDATE_ASSETS=0
REPACK_ALL_ASSETS=0
AUTO_ASSET_REFRESH=0
ASSET_DIRTY_CHECK=0
FORCE_ASSET_REFRESH=0
ASSET_INPUT_STATE_FILE="${BUILDS_ROOT}/Intermediates/Dirty/Assets/current_inputs.json"
ASSET_APPLIED_STATE_FILE="${BUILDS_ROOT}/Intermediates/Dirty/Assets/applied_inputs.json"
RAG_DIRTY_SELECTION_FILE=""
ASSET_DIRTY_SELECTION_FILE=""
UPDATE_IMAGE_SIGNATURES=0
UPDATE_CARD_IMAGES=0
BLOCKBENCH_OVERRIDE=0
CODEOSS_OVERRIDE=0
ZMACHINE_BACKEND="javascript"
EXPECT_ZMACHINE_BACKEND=0
BUILD_RPG=0
UPLOAD_PACKS=0
SKIP_PACK_SYNC=0
PUSH_ASSETS=0
PULL_ASSETS=0
TEMPLATE_ASSETS_ADDED=0
TEMPLATE_ASSETS_UPDATED=0
TEMPLATE_ASSETS_SKIPPED=0
BUILDS_REPORT_PATH="${BUILDS_ROOT}/BUILDS_REPORT.txt"

repair_builds_preflight() {
  # Builds contains independent product/tool trees owned by different producers.
  # Setup must never infer that one existing tree is a legacy alias of another
  # and move/delete generated or maintainer content automatically.
  mkdir -p "${BUILDS_ROOT}"
  echo "[repair] Builds layout: automatic relocation disabled; preserving legacy and canonical producer-owned trees in place."
}

generate_builds_report() {
  python3 "${SCRIPT_DIR}/orchestration/builds_inventory.py" --repo-root "${REPO_ROOT}"
}

# Every setup/update mode begins by repairing the existing generated layout.
# Builds inventory is intentionally NOT an EXIT trap: routine setup/update modes
# must not recursively scan the entire Builds tree. Preflight requests it explicitly.
repair_builds_preflight

for arg in "$@"; do
  if [[ "$EXPECT_ZMACHINE_BACKEND" == "1" ]]; then
    case "$arg" in
      bocfel|javascript|both) ZMACHINE_BACKEND="$arg" ;;
      *)
        echo "[setup] ERROR: --zmachine-backend must be one of: bocfel, javascript, both (got: $arg)" >&2
        exit 2
        ;;
    esac
    EXPECT_ZMACHINE_BACKEND=0
    continue
  fi
  case "$arg" in
    repair|--repair|--repair-only)
      REPAIR_ONLY=1
      ;;
    preflight|--preflight)
      PREFLIGHT_ONLY=1
      ;;
    --linux-cuda|--cuda)
      LINUX_CUDA=1
      ;;
    --runtime-only)
      RUNTIME_ONLY=1
      ;;
    --skip-model-sync|--skip-models)
      SKIP_MODELS=1
      ;;
    --skip-hugo|--skip-site)
      SKIP_HUGO=1
      ;;
    --update-assets|--update_assets)
      UPDATE_ASSETS=1
      GENERATE_BUILD_ASSETS=1
      ASSET_DIRTY_CHECK=1
      ;;
    --repack-all-assets)
      REPACK_ALL_ASSETS=1
      UPDATE_ASSETS=1
      GENERATE_BUILD_ASSETS=1
      ASSET_DIRTY_CHECK=1
      ;;
    --generate-assets|--generate-build-assets)
      GENERATE_BUILD_ASSETS=1
      ;;
    --force-assets)
      GENERATE_BUILD_ASSETS=1
      FORCE_ASSET_REFRESH=1
      ;;
    --generate-dlcs|--generate-dlc|--update-dlcs|--update-dlc|--update_dlcs|--update_dlc)
      GENERATE_DLCS=1
      ;;
    --linux)
      LINUX_UPDATE_DATA=1
      ;;
    --update-data|--update_data)
      # Composite maintainer command: refresh Registry + DLC/model inputs, then
      # rebuild only assets whose watched inputs changed.
      UPDATE_DATA=1
      UPDATE_REGISTRY=1
      UPDATE_RAGS=1
      GENERATE_BUILD_ASSETS=1
      ASSET_DIRTY_CHECK=1
      ;;
    --update-registry|--update_registry|registry|--registry)
      UPDATE_REGISTRY=1
      ;;
    --update-rags|--update_rags|--update-rag|--update_rag)
      UPDATE_RAGS=1
      ;;
    --update-cinter|--update_cinter)
      UPDATE_CINTER=1
      UPDATE_RAGS=1
      GENERATE_BUILD_ASSETS=1
      ;;
    --update-image-signatures|--update_image_signatures)
      UPDATE_IMAGE_SIGNATURES=1
      ;;
    --update-card-images|--update_card_images)
      UPDATE_CARD_IMAGES=1
      UPDATE_IMAGE_SIGNATURES=1
      ;;
    --blockbench-override|--skip-blockbench)
      BLOCKBENCH_OVERRIDE=1
      ;;
    --codeoss-override|--skip-codeoss)
      CODEOSS_OVERRIDE=1
      ;;
    --zmachine-backend)
      EXPECT_ZMACHINE_BACKEND=1
      ;;
    --zmachine-backend=*)
      ZMACHINE_BACKEND="${arg#*=}"
      case "$ZMACHINE_BACKEND" in
        bocfel|javascript|both) ;;
        *) echo "[setup] ERROR: --zmachine-backend must be one of: bocfel, javascript, both (got: $ZMACHINE_BACKEND)" >&2; exit 2 ;;
      esac
      ;;
    --build-rpg|--update-rpg)
      BUILD_RPG=1
      ;;
    --upload-packs|--publish-packs)
      UPLOAD_PACKS=1
      ;;
    --skip-pack-sync|--skip-packs-download)
      SKIP_PACK_SYNC=1
      ;;
    --push-assets)
      PUSH_ASSETS=1
      ;;
    --pull-assets)
      PULL_ASSETS=1
      ;;
    no-publish|--no-publish|--force-registry|--skip-registry)
      # Cinter-only product flags.  They may arrive here from older wrappers or
      # manual commands, but they must never change the venv name.
      ;;
    setup)
      # Harmless when this script is invoked through ./Cinter setup.
      ;;
    *)
      echo "[setup] ERROR: unsupported setup argument: $arg" >&2
      echo "[setup] Refusing to continue because an unknown flag could accidentally run plain setup." >&2
      exit 2
      ;;
  esac
done
if [[ "$EXPECT_ZMACHINE_BACKEND" == "1" ]]; then
  echo "[setup] ERROR: --zmachine-backend requires one of: bocfel, javascript, both" >&2
  exit 2
fi

if [[ "$PUSH_ASSETS" == "1" && "$PULL_ASSETS" == "1" ]]; then
  echo "[setup] ERROR: --push-assets and --pull-assets are mutually exclusive" >&2
  exit 2
fi

if [[ "$PUSH_ASSETS" == "1" || "$PULL_ASSETS" == "1" ]]; then
  CONFIG_PATH="${CINTERFORGE_CONFIG_JSON:-}"
  if [[ -z "$CONFIG_PATH" ]]; then
    if [[ -f "${HOME}/dev/config.json" ]]; then
      CONFIG_PATH="${HOME}/dev/config.json"
    elif [[ -f "${HOME}/cfdev/config.json" ]]; then
      CONFIG_PATH="${HOME}/cfdev/config.json"
    fi
  fi
  if [[ -z "$CONFIG_PATH" || ! -f "$CONFIG_PATH" ]]; then
    echo "[setup] ERROR: product config not found; set CINTERFORGE_CONFIG_JSON or install ~/dev/config.json / ~/cfdev/config.json" >&2
    exit 2
  fi

  if [[ "$PUSH_ASSETS" == "1" ]]; then
    # Push is the one explicit setup-family operation allowed to publish. The
    # local Assets tree is a working set/cache: publish new/changed files but
    # never infer a remote deletion from a locally absent asset.
    unset CINTERFORGE_SETUP_DISABLE_UPLOADS || true
    export CINTERFORGE_CLOUDFLARE_UPLOADS_ALLOWED=1
    echo "[setup] Push Assets: local working set -> Cloudflare (add/update only; remote-only assets preserved)."
    exec python3 "${SCRIPT_DIR}/orchestration/product_asset_sync.py" publish-assets --repo-root "${REPO_ROOT}" --config "$CONFIG_PATH" --allow-upload
  fi

  # Pull is the inverse explicit operation: fully stage the Cloudflare snapshot
  # first, then replace the local Assets tree. It never uploads.
  echo "[setup] Pull Assets: Cloudflare -> local Builds/InteractiveFiction/Assets (Cloudflare authoritative)."
  exec python3 "${SCRIPT_DIR}/assets/shared_asset_sync.py" pull --repo-root "${REPO_ROOT}" --config "$CONFIG_PATH"
fi

if [[ "$PREFLIGHT_ONLY" == "1" ]]; then
  generate_builds_report
  trap - EXIT
  python3 "${SCRIPT_DIR}/orchestration/preflight_handoff.py" --repo-root "${REPO_ROOT}" --report-already-generated
  echo "[setup] Preflight complete. Upload ${BUILDS_ROOT}/CinterForgePreflight.zip for sandbox testing."
  exit 0
fi

if [[ "$REPAIR_ONLY" == "1" ]]; then
  echo "[repair] Repair-only mode complete."
  exit 0
fi


if [[ "${CINTERFORGE_GENERATE_BUILD_ASSETS:-}" =~ ^(1|true|TRUE|yes|YES|on|ON)$ ]]; then
  GENERATE_BUILD_ASSETS=1
fi
if [[ "${CINTERFORGE_GENERATE_DLCS:-}" =~ ^(1|true|TRUE|yes|YES|on|ON)$ ]]; then
  GENERATE_DLCS=1
fi

# Maintenance stages are intentionally separate:
#   --update-registry refreshes Registry data and stops.
#   --update-dlcs refreshes DLC/model data and stops.
#   --update-assets consumes local Registry/DLC/RAG/template inputs, rebuilds dirty
#     templates/Packs, and stages the final Packs locally without Cloudflare.
#   --update-data prepares local producer outputs; publishing is separate.
if [[ "$UPDATE_DATA" == "1" ]]; then
  # --update-data produces local inputs only. Cloudflare uploads belong exclusively
  # to an explicit publish operation, never a maintenance/build operation.
  AUTO_ASSET_REFRESH=1
  echo "[setup] Full data maintenance: Registry + DLC inputs + dirty asset rebuild."
elif [[ "$UPDATE_REGISTRY" == "1" && "$GENERATE_BUILD_ASSETS" != "1" ]]; then
  echo "[setup] Registry-only mode will update Registry data and stop."
elif [[ "$GENERATE_DLCS" == "1" && "$GENERATE_BUILD_ASSETS" != "1" ]]; then
  echo "[setup] DLC-only mode will update DLC/model data and stop."
elif [[ "$GENERATE_BUILD_ASSETS" == "1" ]]; then
  echo "[setup] Asset-only mode will rebuild only templates/Packs with changed watched inputs."
fi

echo "[setup] Repo root: ${REPO_ROOT}"
echo "[setup] Server dir: ${SERVER_DIR}"
echo "[setup] Venv name: ${VENV_NAME}"
echo "[setup] Required Python version: ${PYTHON_VERSION}"


ensure_openrpgtools_subtree() {
  local subtree_prefix="ThirdParty/OpenRPGTools/3D-Action-RPG-JavaScript"
  local subtree_dir="${REPO_ROOT}/${subtree_prefix}"
  local upstream_url="${CINTERFORGE_OPENRPGTOOLS_URL:-https://github.com/hdevx/3D-Action-RPG-JavaScript.git}"
  local upstream_branch="${CINTERFORGE_OPENRPGTOOLS_BRANCH:-main}"
  local remote_name="openrpgtools"

  # A complete vendored subtree is already usable and requires no Git metadata.
  # Git is required only when setup must fetch/materialize a missing subtree.
  if [[ -f "$subtree_dir/index.html" && -d "$subtree_dir/src" ]]; then
    echo "[setup] OpenRPGTools subtree ready: $subtree_prefix"
    return 0
  fi
  if [[ -e "$subtree_dir" ]]; then
    echo "[setup] ERROR: OpenRPGTools target exists but is incomplete: $subtree_dir" >&2
    exit 1
  fi

  command -v git >/dev/null 2>&1 || { echo "[setup] ERROR: Git is required to prepare OpenRPGTools." >&2; exit 1; }
  git -C "$REPO_ROOT" rev-parse --show-toplevel >/dev/null 2>&1 || {
    echo "[setup] ERROR: OpenRPGTools subtree setup requires a Git checkout when the subtree is absent: $REPO_ROOT" >&2
    exit 1
  }

  local existing_url=""
  existing_url="$(git -C "$REPO_ROOT" remote get-url "$remote_name" 2>/dev/null || true)"
  if [[ -z "$existing_url" ]]; then
    git -C "$REPO_ROOT" remote add "$remote_name" "$upstream_url"
    echo "[setup] OpenRPGTools upstream remote added: $remote_name -> $upstream_url"
  elif [[ "$existing_url" != "$upstream_url" ]]; then
    git -C "$REPO_ROOT" remote set-url "$remote_name" "$upstream_url"
    echo "[setup] OpenRPGTools upstream remote updated: $remote_name -> $upstream_url"
  fi

  # Setup must be safe to run from a patched/dirty developer checkout.  A real
  # `git subtree add` creates a commit and refuses dirty tracked files, which made
  # first-run setup unable to materialize the RPG exactly when a developer had
  # just applied the CinterForge patch.  Materialize the upstream tree as normal
  # files here; once committed with CinterForge, git-subtree pull/split works on
  # the prefix without any nested repository or .gitmodules state.
  echo "[setup] Materializing OpenRPGTools source tree (subtree files, no submodule)."
  git -C "$REPO_ROOT" fetch "$remote_name" "$upstream_branch"
  local archive_path="${BUILDS_ROOT}/InteractiveFiction/MaintainerTools/OpenRPGTools/openrpgtools.tar"
  mkdir -p "$(dirname "$archive_path")" "$subtree_dir"
  git -C "$REPO_ROOT" archive --format=tar --output="$archive_path" FETCH_HEAD
  tar -xf "$archive_path" -C "$subtree_dir"
  rm -f "$archive_path"
  [[ -f "$subtree_dir/index.html" && -d "$subtree_dir/src" ]] || {
    echo "[setup] ERROR: OpenRPGTools source materialization did not produce the expected project." >&2
    exit 1
  }
  echo "[setup] OpenRPGTools subtree installed: $subtree_prefix"
}

if [[ "$BUILD_RPG" == "1" ]]; then
  echo "[setup] RPG maintenance explicitly enabled (--build-rpg)."
  ensure_openrpgtools_subtree
else
  echo "[setup] RPG maintenance skipped (default); preserving existing RPG source/assets. Use --build-rpg to enable it."
fi

ensure_fbx2gltf_runtime() {
  local tool_dir="${BUILDS_ROOT}/InteractiveFiction/MaintainerTools/FBX2glTF"
  local tool="${tool_dir}/FBX2glTF"
  local version="v0.9.7"
  local asset=""
  case "$(uname -s)" in
    Darwin) asset="FBX2glTF-darwin-x64" ;;
    Linux) asset="FBX2glTF-linux-x64" ;;
    *) return 0 ;;
  esac
  if [[ -x "$tool" ]] && "$tool" --version >/dev/null 2>&1; then
    echo "[setup] FBX2glTF runtime ready: $tool"
    return 0
  fi
  command -v curl >/dev/null 2>&1 || { echo "[setup] ERROR: curl is required to prepare FBX2glTF." >&2; exit 1; }
  mkdir -p "$tool_dir"
  echo "[setup] Installing FBX2glTF ${version} for Mixamo preview/RPG animation assets."
  curl -fL --retry 3 --retry-delay 2 -o "${tool}.part" \
    "https://github.com/facebookincubator/FBX2glTF/releases/download/${version}/${asset}"
  mv "${tool}.part" "$tool"
  chmod +x "$tool"
  if ! "$tool" --version >/dev/null 2>&1; then
    echo "[setup] ERROR: FBX2glTF was downloaded but cannot execute on this machine: $tool" >&2
    echo "[setup] On Apple Silicon the upstream v0.9.7 binary is x86_64 and requires macOS Rosetta." >&2
    exit 1
  fi
  echo "[setup] FBX2glTF runtime ready: $tool"
}

if [[ "$LINUX_UPDATE_DATA" == "1" ]]; then
  echo "[setup] Linux update-data acceptance slice: skipping FBX2glTF bootstrap."
else
  ensure_fbx2gltf_runtime
fi

# Keep all generated native build products outside the source directories.
mkdir -p "${BUILDS_ROOT}"
LEGACY_DERIVED_DATA="${REPO_ROOT}/../CinterSteam/DerivedData"
TARGET_DERIVED_DATA="${BUILDS_ROOT}/DerivedData"
LEGACY_WIN64="${REPO_ROOT}/../CinterSteam/win64"
TARGET_WIN64="${BUILDS_ROOT}/win64"
if [[ -d "$LEGACY_DERIVED_DATA" && ! -e "$TARGET_DERIVED_DATA" ]]; then
  echo "[setup] Moving legacy Xcode DerivedData: $LEGACY_DERIVED_DATA -> $TARGET_DERIVED_DATA"
  mv "$LEGACY_DERIVED_DATA" "$TARGET_DERIVED_DATA"
fi
if [[ -d "$LEGACY_WIN64" && ! -e "$TARGET_WIN64" ]]; then
  echo "[setup] Moving legacy Windows output: $LEGACY_WIN64 -> $TARGET_WIN64"
  mv "$LEGACY_WIN64" "$TARGET_WIN64"
fi

if [[ ! -d "$VENV_DIR" && -d "$LEGACY_VENV_DIR" ]]; then
  mkdir -p "${BUILDS_ROOT}"
  echo "[setup] Moving legacy venv out of source: ${LEGACY_VENV_DIR} -> ${VENV_DIR}"
  mv "$LEGACY_VENV_DIR" "$VENV_DIR"
fi

command_exists() { command -v "$1" >/dev/null 2>&1; }

linux_install_packages() {
  # Keep Linux setup as unattended as the distro permits.  CinterForge only
  # asks the native package manager for named runtime/build dependencies; it
  # never adds third-party repositories or downloads arbitrary binaries.
  # Prefer sudo for normal developer accounts, but run the package manager
  # directly when setup itself is already root (CI/container images).
  if [[ "$(uname -s)" != "Linux" ]]; then
    echo "[setup] ERROR: linux_install_packages called on non-Linux host." >&2
    return 1
  fi

  local -a elevate=()
  if [[ "$(id -u)" -ne 0 ]]; then
    if ! command_exists sudo; then
      echo "[setup] ERROR: Linux package installation requires root or sudo." >&2
      return 1
    fi
    elevate=(sudo)
  fi

  if command_exists apt-get; then
    echo "[setup] Installing Linux packages with apt: $*"
    "${elevate[@]}" env DEBIAN_FRONTEND=noninteractive apt-get update
    "${elevate[@]}" env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "$@"
    return 0
  fi
  if command_exists dnf; then
    echo "[setup] Installing Linux packages with dnf: $*"
    "${elevate[@]}" dnf install -y "$@"
    return 0
  fi
  if command_exists yum; then
    echo "[setup] Installing Linux packages with yum: $*"
    "${elevate[@]}" yum install -y "$@"
    return 0
  fi
  if command_exists pacman; then
    echo "[setup] Installing Linux packages with pacman: $*"
    "${elevate[@]}" pacman -Sy --noconfirm --needed "$@"
    return 0
  fi
  if command_exists zypper; then
    echo "[setup] Installing Linux packages with zypper: $*"
    "${elevate[@]}" zypper --non-interactive install "$@"
    return 0
  fi

  if command_exists apk; then
    echo "[setup] Installing Linux packages with apk: $*"
    "${elevate[@]}" apk add --no-cache "$@"
    return 0
  fi

  echo "[setup] ERROR: Unsupported Linux package manager; install these packages manually: $*" >&2
  return 1
}

brew_install_unattended() {
  # Homebrew's NONINTERACTIVE/CI mode is the authoritative unattended path.
  # Do not pipe `yes` into brew: modern formula installs do not require it and
  # the pipe floods setup logs with stray `y` lines.
  #
  # A machine can also be in Homebrew's benign-but-blocking state where the
  # exact dependency being poured is already linked from another keg.  Brew
  # reports that as, for example:
  #   Error: Cannot link fontconfig
  #   Another version is already linked: .../Cellar/fontconfig/<version>
  # That should not make Cinter setup fail.  Capture the failed install output,
  # repair only the formula Brew explicitly named, and retry the requested
  # install once.  We deliberately do not use --overwrite: unlink/link keeps
  # Homebrew authoritative over its own symlinks and leaves unrelated formulae
  # untouched.
  local install_log
  install_log="$(mktemp -t cinterforge-brew-install.XXXXXX)"
  if env HOMEBREW_NO_INSTALL_CLEANUP=1 HOMEBREW_NO_ENV_HINTS=1 NONINTERACTIVE=1 CI=1 brew install "$@" 2>&1 | tee "$install_log"; then
    rm -f "$install_log"
    return 0
  fi

  local link_formula
  link_formula="$(sed -n 's/^Error: Cannot link \([^[:space:]]\+\).*$/\1/p' "$install_log" | tail -n 1)"
  if [[ -n "$link_formula" ]] && grep -Fq "Another version is already linked:" "$install_log"; then
    echo "[setup] Repairing Homebrew linked-keg conflict for ${link_formula} and retrying install..."
    brew unlink "$link_formula" >/dev/null 2>&1 || true
    if ! brew link "$link_formula"; then
      echo "[setup] ERROR: Homebrew could not relink ${link_formula}; refusing to force/overwrite links." >&2
      rm -f "$install_log"
      return 1
    fi
    rm -f "$install_log"
    env HOMEBREW_NO_INSTALL_CLEANUP=1 HOMEBREW_NO_ENV_HINTS=1 NONINTERACTIVE=1 CI=1 brew install "$@"
    return $?
  fi

  rm -f "$install_log"
  return 1
}

prepare_homebrew_for_unattended_setup() {
  if ! command_exists brew; then
    return 0
  fi

  # Homebrew 6+ requires explicit trust for third-party taps before formulae
  # from them may be loaded. Dart is already used elsewhere in the maintainer
  # toolchain on some developer machines; when that tap is present, trust the
  # specific formula up front so unrelated brew installs/cleanup do not stop
  # Cinter setup midway through with an interactive remediation request.
  if brew tap 2>/dev/null | grep -Fxq "dart-lang/dart"; then
    echo "[setup] Trusting existing Homebrew Dart formula for unattended setup..."
    brew trust --formula dart-lang/dart/dart >/dev/null
  fi
}

if [[ ! -d "$SERVER_DIR" ]]; then
  echo "[setup] ERROR: CinterForgeServer not found: $SERVER_DIR" >&2
  exit 1
fi

# The Linux --update-data profile is a portable maintainer acceptance path for
# IFPlayer's browser tooling. It deliberately avoids unrelated native/product
# bootstraps (pyenv, FBX2glTF, Registry, RAG, DLC, artwork) so CI/sandboxes can
# prove Code - OSS + the browser bridge with only Python, Git, Node acquisition,
# and Chromium. The normal macOS/Windows product update-data path is unchanged.
if [[ "$UPDATE_DATA" == "1" && "$LINUX_UPDATE_DATA" == "1" ]]; then
  command_exists python3 || { echo "[setup] ERROR: Linux update-data acceptance requires python3." >&2; exit 1; }
  export PYTHONPATH="${SERVER_DIR}${PYTHONPATH:+:${PYTHONPATH}}"
  export CINTERFORGE_UPDATE_DATA_PIPELINE=1
  linux_pipeline="${SCRIPT_DIR}/orchestration/update_data_pipeline.py"
  linux_args=(--repo-root "$REPO_ROOT" --skip-acquisition --skip-registry --skip-rags --linux)
  if [[ "$BLOCKBENCH_OVERRIDE" == "1" ]]; then
    linux_args+=(--blockbench-override)
  fi
  if [[ "$CODEOSS_OVERRIDE" == "1" ]]; then
    linux_args+=(--codeoss-override)
  fi
  echo "[setup] Running portable Linux IFPlayer --update-data acceptance."
  python3 -u "$linux_pipeline" "${linux_args[@]}"
  echo "[setup] Linux update-data acceptance completed."
  exit 0
fi

# Install Homebrew only on macOS when it is missing.  Linux contributors are
# expected to install pyenv/python using their distro tooling.
if [[ "$(uname -s)" == "Darwin" ]] && ! command_exists brew; then
  echo "[setup] Homebrew not found. Installing non-interactively..."
  NONINTERACTIVE=1 /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
fi

if [[ -x "/opt/homebrew/bin/brew" ]]; then
  eval "$(/opt/homebrew/bin/brew shellenv)"
elif [[ -x "/usr/local/bin/brew" ]]; then
  eval "$(/usr/local/bin/brew shellenv)"
fi

prepare_homebrew_for_unattended_setup

# Docker CLI plugins are not always discovered automatically when Homebrew
# installs them. Provision buildx only when Docker is present and buildx is
# actually unavailable; never reinstall an already working plugin.
if [[ "$(uname -s)" == "Darwin" ]] && command_exists docker; then
  if ! docker buildx version >/dev/null 2>&1; then
    if ! brew list --versions docker-buildx >/dev/null 2>&1 || \
       [[ -z "$(brew list --versions docker-buildx 2>/dev/null)" ]]; then
      echo "[setup] Installing missing Docker buildx CLI plugin..."
      brew_install_unattended docker-buildx
    else
      echo "[setup] Docker buildx is installed; configuring Docker CLI discovery..."
    fi
    buildx_plugin="$(brew --prefix docker-buildx)/lib/docker/cli-plugins/docker-buildx"
    if [[ ! -x "$buildx_plugin" ]]; then
      echo "[setup] ERROR: Homebrew docker-buildx plugin missing: $buildx_plugin" >&2
      exit 1
    fi
    mkdir -p "$HOME/.docker/cli-plugins"
    plugin_link="$HOME/.docker/cli-plugins/docker-buildx"
    if [[ -e "$plugin_link" && ! -L "$plugin_link" ]]; then
      echo "[setup] ERROR: Existing Docker buildx plugin is not a symlink: $plugin_link" >&2
      exit 1
    fi
    if [[ -L "$plugin_link" ]]; then
      current_plugin="$(readlink "$plugin_link")"
      if [[ "$current_plugin" != "$buildx_plugin" ]]; then
        echo "[setup] ERROR: Existing Docker buildx symlink points elsewhere: $current_plugin" >&2
        exit 1
      fi
    else
      ln -s "$buildx_plugin" "$plugin_link"
    fi
    docker buildx version || { echo "[setup] ERROR: Docker buildx is still unavailable" >&2; exit 1; }
  else
    echo "[setup] Docker buildx already available; skipping Homebrew installation."
  fi
fi

if [[ "$RUNTIME_ONLY" == "1" ]]; then
  USE_SYSTEM_PYTHON=1
  if ! command_exists python3; then
    [[ "$(uname -s)" == "Linux" ]] || { echo "[setup] ERROR: runtime-only setup requires python3." >&2; exit 1; }
    linux_install_packages python3 python3-venv
  fi
  echo "[setup] Runtime-only profile: using system Python $(python3 --version 2>&1)."
fi

if [[ "$USE_SYSTEM_PYTHON" != "1" ]] && ! command_exists pyenv; then
  if command_exists brew; then
    echo "[setup] Installing pyenv via brew..."
    brew update >/dev/null
    brew_install_unattended pyenv
  elif [[ "$(uname -s)" == "Linux" ]]; then
    # A clean canonical Linux guest is part of the supported setup path.  It
    # must bootstrap its own exact Python toolchain rather than requiring a
    # human to preinstall pyenv.  Install the normal CPython build prerequisites
    # with the distro package manager, then install upstream pyenv in $HOME.
    echo "[setup] Installing pyenv + CPython build prerequisites on Linux..."
    if command_exists apt-get; then
      linux_install_packages git make build-essential curl ca-certificates \
        libssl-dev zlib1g-dev libbz2-dev libreadline-dev libsqlite3-dev \
        libncursesw5-dev xz-utils tk-dev libxml2-dev libxmlsec1-dev \
        libffi-dev liblzma-dev
    elif command_exists dnf; then
      linux_install_packages git make gcc patch zlib-devel bzip2 bzip2-devel \
        readline-devel sqlite sqlite-devel openssl-devel tk-devel libffi-devel \
        xz-devel libuuid-devel
    elif command_exists yum; then
      linux_install_packages git make gcc patch zlib-devel bzip2 bzip2-devel \
        readline-devel sqlite sqlite-devel openssl-devel tk-devel libffi-devel \
        xz-devel libuuid-devel
    elif command_exists pacman; then
      linux_install_packages git base-devel openssl zlib xz tk libffi
    elif command_exists zypper; then
      linux_install_packages git make gcc zlib-devel libbz2-devel readline-devel \
        sqlite3-devel libopenssl-devel tk-devel libffi-devel xz-devel
    elif command_exists apk; then
      linux_install_packages git build-base bash openssl-dev zlib-dev bzip2-dev \
        readline-dev sqlite-dev xz-dev tk-dev libffi-dev
    else
      echo "[setup] ERROR: unsupported Linux package manager for pyenv bootstrap." >&2
      exit 1
    fi
    export PYENV_ROOT="${HOME}/.pyenv"
    if [[ ! -x "${PYENV_ROOT}/bin/pyenv" ]]; then
      git clone --depth 1 https://github.com/pyenv/pyenv.git "${PYENV_ROOT}"
    fi
    export PATH="${PYENV_ROOT}/bin:${PATH}"
  else
    echo "[setup] ERROR: pyenv not found on unsupported host: $(uname -s)." >&2
    exit 1
  fi
else
  echo "[setup] pyenv already installed."
fi

if [[ "$USE_SYSTEM_PYTHON" != "1" ]] && ! command_exists pyenv; then
  echo "[setup] ERROR: pyenv bootstrap completed but pyenv is still unavailable." >&2
  exit 1
fi

ensure_pyenv_init() {
  local rc="$1"
  local marker="# >>> pyenv (cinterforge) >>>"

  touch "$rc"
  if grep -Fqs "$marker" "$rc"; then
    return 0
  fi

  cat >> "$rc" <<'EOF'

# >>> pyenv (cinterforge) >>>
export PYENV_ROOT="$HOME/.pyenv"
export PATH="$PYENV_ROOT/bin:$PATH"
if command -v pyenv >/dev/null 2>&1; then
  eval "$(pyenv init -)"
fi
# <<< pyenv (cinterforge) <<<
EOF

  echo "[setup] Added pyenv init to: $rc"
}

if [[ "$USE_SYSTEM_PYTHON" != "1" ]]; then
  ensure_pyenv_init "${HOME}/.zshrc"
  ensure_pyenv_init "${HOME}/.bashrc"
  ensure_pyenv_init "${HOME}/.bash_profile"

  export PYENV_ROOT="${HOME}/.pyenv"
  export PATH="${PYENV_ROOT}/bin:${PATH}"
  eval "$(pyenv init -)"

  echo "[setup] Installing Python ${PYTHON_VERSION} (if needed)..."
  pyenv install -s "${PYTHON_VERSION}"

  echo "[setup] Setting pyenv local to ${PYTHON_VERSION} in CinterForge repo + CinterForgeServer..."
  ( cd "${REPO_ROOT}" && pyenv local "${PYTHON_VERSION}" )
  ( cd "${SERVER_DIR}" && pyenv local "${PYTHON_VERSION}" )
fi


ensure_generative_models_manifest() {
  local reason="$1"
  local runtime_manifest="${BUILDS_ROOT}/Templates/generative_models.json"
  local source_manifest="${REPO_ROOT}/CinterForgeWebApp/data/generative_models.json"
  local dlc_pipeline="${SCRIPT_DIR}/dlc/cinterforge_build_all_dlc.sh"

  echo "[setup] Ensuring app model inventory (${reason})..."
  mkdir -p "$(dirname "$runtime_manifest")"

  if [[ -f "$source_manifest" ]]; then
    cp "$source_manifest" "$runtime_manifest"
    echo "[setup] Staged model inventory: ${source_manifest} -> ${runtime_manifest}"
    return 0
  fi

  if [[ "$SKIP_MODELS" == "1" ]]; then
    echo "[setup] WARNING: model inventory missing and model sync is skipped: ${runtime_manifest}"
    return 0
  fi

  if [[ -f "$dlc_pipeline" ]]; then
    echo "[setup] Source model inventory not found; generating via DLC manifest pipeline..."
    bash "$dlc_pipeline" --manifest-only || {
      echo "[setup] WARNING: DLC/model manifest generation failed." >&2
    }
  else
    echo "[setup] WARNING: DLC pipeline script not found: ${dlc_pipeline}" >&2
  fi

  if [[ ! -f "$runtime_manifest" ]]; then
    echo "[setup] ERROR: missing runtime model inventory after setup: ${runtime_manifest}" >&2
    echo "[setup] Run the model/DLC manifest step or restore CinterForgeWebApp/data/generative_models.json, then rerun setup." >&2
    exit 1
  fi

  echo "[setup] Runtime model inventory ready: ${runtime_manifest}"
}


ensure_raw_template_assets() {
  local source_root="${REPO_ROOT}/CinterForgePlugins/Templates"
  local dest_root="${BUILDS_ROOT}/Templates"

  if [[ ! -d "$source_root" ]]; then
    echo "[setup] WARNING: template source folder not found; Builds/Templates cannot be refreshed: $source_root" >&2
    return 0
  fi

  mkdir -p "$dest_root"
  echo "[setup] Ensuring raw template assets: ${source_root} -> ${dest_root}"

  while IFS= read -r -d '' src; do
    local rel="${src#${source_root}/}"
    case "$rel" in
      .DS_Store|*/.DS_Store|__pycache__/*|*/__pycache__/*|*.pyc|*.pyo)
        continue
        ;;
    esac

    local dest="${dest_root}/${rel}"
    mkdir -p "$(dirname "$dest")"

    if [[ ! -f "$dest" ]]; then
      cp -p "$src" "$dest"
      TEMPLATE_ASSETS_ADDED=$((TEMPLATE_ASSETS_ADDED + 1))
      echo "[setup] TEMPLATE added: Builds/Templates/${rel}"
      continue
    fi

    # Setup owns only raw template-source synchronization. It compares bytes so
    # regenerated cards are never touched, while stale PSD/JS/RAG/source assets
    # are refreshed before the app automation renders final card artwork.
    if ! cmp -s "$src" "$dest"; then
      cp -p "$src" "$dest"
      TEMPLATE_ASSETS_UPDATED=$((TEMPLATE_ASSETS_UPDATED + 1))
      echo "[setup] TEMPLATE updated: Builds/Templates/${rel}"
    else
      TEMPLATE_ASSETS_SKIPPED=$((TEMPLATE_ASSETS_SKIPPED + 1))
    fi
  done < <(find "$source_root" -type f -print0)

  echo "[setup] Raw template assets ready: added=${TEMPLATE_ASSETS_ADDED} updated=${TEMPLATE_ASSETS_UPDATED} unchanged=${TEMPLATE_ASSETS_SKIPPED}"
}


hydrate_template_output_from_pack_payloads() {
  local hydrator="${SCRIPT_DIR}/orchestration/hydrate_template_output.py"
  if [[ ! -f "$hydrator" ]]; then
    echo "[setup] ERROR: template output hydrator not found: $hydrator" >&2
    exit 1
  fi
  echo "[setup] Hydrating Builds/Templates/Output from staged Pack payload cards."
  PYTHONPATH="${SERVER_DIR}:${REPO_ROOT}:${PYTHONPATH:-}" \
    "$VENV_PYTHON" "$hydrator" --repo-root "$REPO_ROOT"
}


cloudflare_sync_packs() {
  local mode="$1"
  local sync_script="${SCRIPT_DIR}/publishing/cloudflare_r2_sync.py"
  local provider="${CINTERFORGE_PACKS_CLOUDFLARE_PROVIDER:-cloudflare_r2_usdz}"
  local prefix="${CINTERFORGE_PACKS_CLOUDFLARE_PREFIX:-packs}"
  local config="${CINTERFORGE_CLOUDFLARE_CONFIG:-${HOME}/dev/config.json}"
  local packs_dir="${BUILDS_ROOT}/SteamPipe/Packs"

  if [[ "$SKIP_PACK_SYNC" == "1" ]]; then
    echo "[setup] Pack Cloudflare sync skipped."
    return 0
  fi
  if [[ ! -f "$sync_script" ]]; then
    echo "[setup] WARNING: Cloudflare sync script not found: $sync_script" >&2
    return 0
  fi
  if [[ "$mode" == "upload-sync" && ! -d "$packs_dir" ]]; then
    echo "[setup] WARNING: Packs folder not found; skipped Cloudflare upload: $packs_dir" >&2
    return 0
  fi

  mkdir -p "$packs_dir"
  echo "[setup] Cloudflare ${mode} Packs: provider=${provider} prefix=${prefix} local=${packs_dir}"
  PYTHONPATH="${SERVER_DIR}:${REPO_ROOT}:${PYTHONPATH:-}" \
    "$VENV_PYTHON" "$sync_script" "$mode" \
      --config "$config" \
      --provider "$provider" \
      --prefix "$prefix" \
      --local "$packs_dir" \
      --extension ".jpg" \
      $([[ "$mode" == "upload-sync" ]] && printf '%s' '--no-delete') || {
        echo "[setup] WARNING: Pack Cloudflare ${mode} failed; keeping local Packs folder as-is." >&2
        return 0
      }
}



update_cinterforge_dlcs() {
  if [[ "$GENERATE_DLCS" != "1" ]]; then
    echo "[setup] DLC/model update skipped. Use ./Cinter setup --update-dlcs to download, plan, and bake DLC model inputs."
    return 0
  fi

  local pipeline="${SCRIPT_DIR}/dlc/cinterforge_build_all_dlc.sh"
  if [[ ! -f "$pipeline" ]]; then
    echo "[setup] ERROR: DLC build pipeline not found: $pipeline" >&2
    exit 1
  fi

  local state_tool="${SCRIPT_DIR}/dlc/compute_dlc_state.py"
  local state_dir="${BUILDS_ROOT}/Intermediates/Dirty/DLC"
  local current_state="${state_dir}/current_inputs.json"
  local applied_state="${state_dir}/applied_inputs.json"
  local current_digest=""
  local applied_digest=""
  local outputs_complete=0

  if [[ -f "$state_tool" ]]; then
    "$VENV_PYTHON" "$state_tool" --repo-root "$REPO_ROOT" --output "$current_state"
    current_digest="$($VENV_PYTHON -c 'import json,sys; print(json.load(open(sys.argv[1])).get("digest", ""))' "$current_state")"
    if [[ -f "$applied_state" ]]; then
      applied_digest="$($VENV_PYTHON -c 'import json,sys; print(json.load(open(sys.argv[1])).get("digest", ""))' "$applied_state")"
    fi
    if [[ -f "${BUILDS_ROOT}/Models/cinterforge_dlcs.json" && -f "${BUILDS_ROOT}/SteamPipe/PlugIns/generative_models.json" ]]; then
      outputs_complete=1
    fi
  fi

  # --update-data is a dirty-driven composition command.  An explicit
  # --update-dlcs remains the maintainer override that always performs the
  # download/plan/bake pass.
  if [[ "$UPDATE_DATA" == "1" && -n "$current_digest" && "$current_digest" == "$applied_digest" && "$outputs_complete" == "1" ]]; then
    echo "[setup] DLC inputs unchanged and required manifests are complete; skipped DLC acquisition and ONNX pipeline."
    return 0
  fi

  echo "[setup] DLC/model update enabled by --generate-dlcs/--update-dlcs."
  echo "[setup] Running download, ONNX bake-plan generation, and bake/export pipeline..."
  # DLC maintenance must not implicitly launch the multi-million-image Cinter training pipeline.
  # Cinter construction is a separate maintainer operation and can still be run directly via
  # dlc/cinterforge_build_all_dlc.sh without this skip flag.
  bash "$pipeline" --skip-cinter-construction

  if [[ -f "$state_tool" ]]; then
    "$VENV_PYTHON" "$state_tool" --repo-root "$REPO_ROOT" --output "$current_state"
    mkdir -p "$state_dir"
    cp "$current_state" "$applied_state"
    echo "[setup] Recorded successful DLC producer input state: $applied_state"
  fi
}

retrieve_published_asset_inputs_for_update() {
  if [[ "$ASSET_DIRTY_CHECK" != "1" ]]; then
    return 0
  fi

  # Maintainer --update-data is the producer. Published source templates and
  # generated RAGs are outputs/reference artifacts, not inputs to download back
  # into an empty intermediate tree. Refresh only genuine external authoring
  # sources; dirty evaluation then compares/rebuilds local producer components.
  if [[ "$UPDATE_DATA" == "1" ]]; then
    local external_assistant_sync="${SCRIPT_DIR}/external/external_assistant_sources.py"
    local external_template_sync="${SCRIPT_DIR}/external/external_template_sources.py"
    echo "[setup] Maintainer update-data: published source-template/RAG download skipped; refreshing external authoring sources only."
    if [[ ! -f "$external_assistant_sync" || ! -f "$external_template_sync" ]]; then
      echo "[setup] ERROR: update-data requires both external Assistant and template source synchronizers." >&2
      echo "[setup] Expected: $external_assistant_sync" >&2
      echo "[setup] Expected: $external_template_sync" >&2
      return 1
    fi
    "$VENV_PYTHON" -u "$external_assistant_sync" --repo-root "$REPO_ROOT"
    "$VENV_PYTHON" -u "$external_template_sync" --repo-root "$REPO_ROOT"
    return 0
  fi

  # --update-assets consumes the local outputs prepared by update-data and local
  # template authoring. It must not replace them with previously published RAGs
  # or source-template archives. Only refresh optional external template mirrors.
  if [[ "$UPDATE_ASSETS" == "1" ]]; then
    local external_template_sync="${SCRIPT_DIR}/external/external_template_sources.py"
    if [[ ! -f "$external_template_sync" ]]; then
      echo "[setup] ERROR: update-assets requires the external template source synchronizer: $external_template_sync" >&2
      return 1
    fi
    echo "[setup] Asset-only mode: refreshing external template mirrors; published input download skipped."
    "$VENV_PYTHON" -u "$external_template_sync" --repo-root "$REPO_ROOT"
    return 0
  fi

  local sync_script="${SCRIPT_DIR}/orchestration/product_asset_sync.py"
  local config_path="${CINTERFORGE_CONFIG_JSON:-$HOME/dev/config.json}"
  if [[ ! -f "$config_path" && -f "$HOME/cfdev/config.json" ]]; then
    config_path="$HOME/cfdev/config.json"
  fi
  if [[ ! -f "$sync_script" ]]; then
    echo "[setup] ERROR: published asset-input sync tool is missing: $sync_script" >&2
    return 1
  fi
  if [[ ! -f "$config_path" ]]; then
    echo "[setup] ERROR: --update-assets requires the internal product config to retrieve published source templates and RAGs: $config_path" >&2
    return 1
  fi

  local external_assistant_sync="${SCRIPT_DIR}/external/external_assistant_sources.py"
  if [[ ! -f "$external_assistant_sync" ]]; then
    echo "[setup] ERROR: external Assistant project sync tool is missing: $external_assistant_sync" >&2
    return 1
  fi
  echo "[setup] Resolving externally-authored Assistant projects before published asset staging."
  "$VENV_PYTHON" -u "$external_assistant_sync" --repo-root "$REPO_ROOT"

  echo "[setup] Retrieving and staging the latest published source templates and generated RAGs before asset evaluation."
  "$VENV_PYTHON" "$sync_script" download \
    --repo-root "$REPO_ROOT" \
    --config "$config_path" \
    --only-asset-inputs \
    --skip-pack-payloads

  local external_template_sync="${SCRIPT_DIR}/external/external_template_sources.py"
  if [[ ! -f "$external_template_sync" ]]; then
    echo "[setup] ERROR: external Assistant template sync tool is missing: $external_template_sync" >&2
    return 1
  fi
  echo "[setup] Resolving externally-authored Assistant templates before dirty evaluation."
  "$VENV_PYTHON" -u "$external_template_sync" --repo-root "$REPO_ROOT"

  echo "[setup] Published and external source templates plus generated RAGs verified and staged before dirty evaluation; Cinter RAG and authoritative CraftMaster RAG source folders were left untouched."
}

build_assistant_catalog() {
  local assistant_root="${REPO_ROOT}/CinterForgePlugins/Assistants"
  local builder="${REPO_ROOT}/CinterForgePlugins/Tools/build_assistant.py"
  local catalog="${BUILDS_ROOT}/Assistants/assistant_catalog.json"

  if [[ ! -f "$builder" ]]; then
    echo "[setup] ERROR: Assistant catalog builder not found: $builder" >&2
    exit 1
  fi
  if [[ ! -d "$assistant_root" ]]; then
    echo "[setup] ERROR: Assistant project root not found: $assistant_root" >&2
    exit 1
  fi

  echo "[setup] Validating and staging all Assistant projects."
  PYTHONPATH="${SCRIPT_DIR}/common${PYTHONPATH:+:${PYTHONPATH}}" \
    "$VENV_PYTHON" -u "$builder" "$assistant_root" --repo-root "$REPO_ROOT" --all --clean

  if [[ ! -f "$catalog" ]]; then
    echo "[setup] ERROR: Assistant catalog was not generated: $catalog" >&2
    exit 1
  fi

  echo "[setup] Assistant catalog current: $catalog"
}


ensure_interactive_fiction_maintainer_compilers() {
  # Source compilation is required only for the full --update-data maintainer
  # workflow. Shipping IFPlayer uses JavaScript Z-machine + Graphviz WASM and
  # must not force ordinary developers/users to install native build tools.
  if [[ "$UPDATE_DATA" != "1" ]]; then
    return 0
  fi
  if [[ "$LINUX_UPDATE_DATA" == "1" ]]; then
    echo "[setup] Linux update-data acceptance slice: skipping story compiler bootstrap."
    return 0
  fi

  echo "[setup] Ensuring Interactive Fiction source compilers for --update-data."

  local tool_root="${BUILDS_ROOT}/InteractiveFiction/Tools"
  local tool_bin="${tool_root}/bin"
  mkdir -p "$tool_bin"
  export CINTERFORGE_IF_TOOL_BIN="$tool_bin"
  export PATH="$tool_bin:$PATH"

  # Inform 6. Prefer an explicitly configured compiler, then an existing host
  # installation. On macOS Homebrew has a maintained inform6 formula; on the
  # Debian/Ubuntu Linux families used by CinterForge the package is named
  # inform6-compiler. Export the resolved path so the Python preflight sees the
  # exact compiler even when setup modified PATH only for this process.
  local inform6="${CINTERFORGE_INFORM6:-}"
  if [[ -z "$inform6" || ! -x "$inform6" ]]; then
    inform6="$(command -v inform6 2>/dev/null || command -v inform 2>/dev/null || true)"
  fi
  if [[ -z "$inform6" ]]; then
    if [[ "$(uname -s)" == "Darwin" ]]; then
      if ! command_exists brew; then
        echo "[setup] ERROR: Inform 6 is required by --update-data and Homebrew was not found." >&2
        return 1
      fi
      echo "[setup] Installing Inform 6 for Interactive Fiction source builds..."
      brew_install_unattended inform6
      inform6="$(command -v inform6 2>/dev/null || command -v inform 2>/dev/null || true)"
    elif [[ "$(uname -s)" == "Linux" ]]; then
      echo "[setup] Installing Inform 6 for Interactive Fiction source builds on Linux..."
      linux_install_packages inform6-compiler
      inform6="$(command -v inform6 2>/dev/null || command -v inform 2>/dev/null || true)"
    fi
  fi
  if [[ -z "$inform6" || ! -x "$inform6" ]]; then
    echo "[setup] ERROR: Inform 6 installation completed but no inform6/inform executable was found." >&2
    return 1
  fi
  export CINTERFORGE_INFORM6="$inform6"
  echo "[setup] Inform 6 ready: $CINTERFORGE_INFORM6"

  # ZILF currently targets .NET 10. Keep the SDK and compiler source under
  # Builds/Tools so setup does not require a machine-global .NET installation.
  # If the host already has a .NET 10 SDK, use it; otherwise stage Microsoft's
  # SDK repo-locally with the official dotnet-install script.
  local zilf="${CINTERFORGE_ZILF:-}"
  if [[ -z "$zilf" || ! -x "$zilf" ]]; then
    zilf="$(command -v zilf 2>/dev/null || true)"
    # `command -v` may report a stale/non-executable file that remains on PATH
    # after an interrupted staging pass. Never let that suppress a rebuild.
    if [[ -n "$zilf" && ! -x "$zilf" ]]; then
      zilf=""
    fi
  fi
  local staged_zilf="$tool_bin/zilf"
  if [[ -z "$zilf" && -x "$staged_zilf" ]]; then
    zilf="$staged_zilf"
  fi

  if [[ -z "$zilf" ]]; then
    local dotnet_exe="$(command -v dotnet 2>/dev/null || true)"
    local have_dotnet10=0
    if [[ -n "$dotnet_exe" ]] && "$dotnet_exe" --list-sdks 2>/dev/null | grep -Eq '^10\.'; then
      have_dotnet10=1
    fi

    if [[ "$have_dotnet10" != "1" ]]; then
      local dotnet_root="$tool_root/dotnet"
      dotnet_exe="$dotnet_root/dotnet"
      if [[ ! -x "$dotnet_exe" ]] || ! "$dotnet_exe" --list-sdks 2>/dev/null | grep -Eq '^10\.'; then
        if ! command_exists curl; then
          echo "[setup] ERROR: curl is required to stage the repo-local .NET 10 SDK for ZILF." >&2
          return 1
        fi
        mkdir -p "$dotnet_root"
        local dotnet_install="$tool_root/dotnet-install.sh"
        echo "[setup] Staging repo-local .NET 10 SDK for ZILF..."
        curl -fL --retry 3 --retry-delay 2 https://dot.net/v1/dotnet-install.sh -o "$dotnet_install"
        chmod 0755 "$dotnet_install"
        "$dotnet_install" --channel 10.0 --install-dir "$dotnet_root" --no-path
      fi
      export DOTNET_ROOT="$dotnet_root"
      export PATH="$dotnet_root:$PATH"
    fi

    if [[ -z "$dotnet_exe" || ! -x "$dotnet_exe" ]]; then
      echo "[setup] ERROR: .NET 10 SDK is required to build ZILF and could not be staged." >&2
      return 1
    fi
    if ! "$dotnet_exe" --list-sdks 2>/dev/null | grep -Eq '^10\.'; then
      echo "[setup] ERROR: ZILF requires a .NET 10 SDK; none is available after setup." >&2
      return 1
    fi
    if ! command_exists git; then
      echo "[setup] ERROR: git is required to stage ZILF." >&2
      return 1
    fi

    local zilf_source="$tool_root/zilf-src"
    if [[ ! -d "$zilf_source/.git" ]]; then
      echo "[setup] Cloning ZILF maintainer compiler..."
      rm -rf "$zilf_source"
      git clone --depth 1 https://github.com/taradinoc/zilf.git "$zilf_source"
    fi
    if [[ ! -f "$zilf_source/Zilf.sln" ]]; then
      echo "[setup] ERROR: ZILF source tree does not contain Zilf.sln: $zilf_source" >&2
      return 1
    fi

    echo "[setup] Building ZILF..."
    "$dotnet_exe" build "$zilf_source/Zilf.sln" -c Release --nologo

    # Modern ZILF builds a native apphost named `zilf` beside its runtimeconfig,
    # assemblies, ZAPF, and zillib support files.  Run that apphost in-place rather
    # than copying/guessing an assembly name (the assembly is currently lowercase
    # `zilf.dll`, and moving only it would strand required sibling files).
    local built_zilf=""
    built_zilf="$(find "$zilf_source" -type f -name zilf -path '*/bin/Release/*' -perm -111 -print -quit 2>/dev/null || true)"
    if [[ -z "$built_zilf" || ! -x "$built_zilf" ]]; then
      echo "[setup] ERROR: ZILF build completed but the zilf executable was not found under $zilf_source/bin/Release." >&2
      return 1
    fi

    # The ZILF apphost is already self-contained with respect to locating the
    # host SDK/runtime used to build it. Do not bake an optional DOTNET_ROOT
    # into this wrapper: under `set -u`, a perfectly valid host `dotnet` with
    # no DOTNET_ROOT environment variable used to abort setup here.
    cat > "$staged_zilf" <<EOF
#!/usr/bin/env bash
exec "$built_zilf" "\$@"
EOF
    chmod 0755 "$staged_zilf"
    zilf="$staged_zilf"
  fi

  if [[ -z "$zilf" || ! -x "$zilf" ]]; then
    echo "[setup] ERROR: ZILF staging completed but no zilf executable was found." >&2
    return 1
  fi
  export CINTERFORGE_ZILF="$zilf"
  echo "[setup] ZILF ready: $CINTERFORGE_ZILF"
  echo "[setup] Interactive Fiction source compiler toolchain ready: Inform 6 + ZILF."
}

if_runtime_platform_key() {
  local system="$(uname -s)"
  local machine="$(uname -m)"
  case "$system" in
    Darwin) system="macos" ;;
    Linux) system="linux" ;;
  esac
  case "$machine" in
    aarch64|arm64) machine="arm64" ;;
    amd64|x86_64) machine="x86_64" ;;
  esac
  printf '%s-%s\n' "$system" "$machine"
}

validate_interactive_fiction_runtime_bundle() {
  local root="$1"
  local platform_key="$(if_runtime_platform_key)"
  local manifest="$root/manifest.json"
  local dot="$root/bin/dot"
  local neato="$root/bin/neato"
  [[ -f "$manifest" && -x "$dot" && -x "$neato" ]] || return 1
  grep -Fq '"schema": "cinterforge.if.runtime-tools.v1"' "$manifest" || return 1
  grep -Fq "\"platform\": \"${platform_key}\"" "$manifest" || return 1


  local old_dyld="${DYLD_LIBRARY_PATH:-}"
  local old_gvbindir="${GVBINDIR:-}"
  export DYLD_LIBRARY_PATH="$root/lib${old_dyld:+:$old_dyld}"
  export GVBINDIR="$root/lib/graphviz"
  if ! printf 'digraph G { a -> b }\n' | "$dot" -Tplain >/dev/null 2>&1; then
    export DYLD_LIBRARY_PATH="$old_dyld"; export GVBINDIR="$old_gvbindir"
    return 1
  fi
  if ! printf 'graph G { a -- b }\n' | "$neato" -Tplain >/dev/null 2>&1; then
    export DYLD_LIBRARY_PATH="$old_dyld"; export GVBINDIR="$old_gvbindir"
    return 1
  fi
  export DYLD_LIBRARY_PATH="$old_dyld"
  export GVBINDIR="$old_gvbindir"
  return 0
}

activate_interactive_fiction_runtime_bundle() {
  local root="$1"
  export CINTERFORGE_IF_RUNTIME_ROOT="$root"
  export CINTERFORGE_GRAPHVIZ_DOT="$root/bin/dot"
  export CINTERFORGE_GRAPHVIZ_NEATO="$root/bin/neato"
  cat > "$root/setup_report.json" <<EOF
{
  "schema": "cinterforge.if.runtime-tools.setup-report.v1",
  "status": "ready",
  "platform": "$(if_runtime_platform_key)",
  "runtime_root": "Tools/InteractiveFiction",
  "dot": "Tools/InteractiveFiction/bin/dot",
  "neato": "Tools/InteractiveFiction/bin/neato"
}
EOF
  echo "[setup] Interactive Fiction product runtime ready: Tools/InteractiveFiction"
  echo "[setup] Interactive Fiction tools: bin/dot, bin/neato; Z-machine runtime=Bocfel WASM"
}

install_interactive_fiction_runtime_archive() {
  local archive="$1"
  local runtime_root="$2"
  local tool_parent="$(dirname "$runtime_root")"
  local staging=""
  staging="$(mktemp -d "${TMPDIR:-/tmp}/cinterforge-if-runtime.XXXXXX")"
  trap 'rm -rf "$staging"' RETURN
  tar -xzf "$archive" -C "$staging"
  local extracted="$staging/InteractiveFiction"
  if ! validate_interactive_fiction_runtime_bundle "$extracted"; then
    echo "[setup] ERROR: Interactive Fiction runtime archive failed validation: $archive" >&2
    return 1
  fi
  mkdir -p "$tool_parent"
  rm -rf "$runtime_root"
  mv "$extracted" "$runtime_root"
  rm -rf "$staging"
  trap - RETURN
}


if_distribution_provider() {
  printf '%s' "${CINTERFORGE_IF_PUBLISH_PROVIDER:-cloudflare_r2_usdz}"
}

if_distribution_config() {
  local requested="${CINTERFORGE_CONFIG_JSON:-${CINTERFORGE_CLOUDFLARE_CONFIG:-}}"
  if [[ -n "$requested" && -f "$requested" ]]; then
    printf '%s' "$requested"
    return 0
  fi
  if [[ -f "$HOME/cfdev/config.json" ]]; then
    printf '%s' "$HOME/cfdev/config.json"
    return 0
  fi
  if [[ -f "$HOME/dev/config.json" ]]; then
    printf '%s' "$HOME/dev/config.json"
    return 0
  fi
  return 1
}

if_distribution_public_base_url() {
  # Internal maintainer configs may carry the public custom-domain URL for the
  # same R2 provider used by publish.  Reading that value keeps publish and
  # setup on one bucket without baking credentials into source.
  local config="${1:-}"
  local provider="${2:-$(if_distribution_provider)}"
  [[ -n "$config" && -f "$config" && -x "$VENV_PYTHON" ]] || return 1
  "$VENV_PYTHON" - "$config" "$provider" <<'PY_IF_PUBLIC_URL'
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
provider_name = sys.argv[2]
data = json.loads(path.read_text(encoding='utf-8'))
providers = data.get('providers') if isinstance(data, dict) else None
provider = providers.get(provider_name) if isinstance(providers, dict) else None
if not isinstance(provider, dict) and isinstance(data, dict):
    provider = data.get(provider_name)
if not isinstance(provider, dict):
    raise SystemExit(1)
merged = dict(provider)
for key in ('env', 'environment'):
    nested = provider.get(key)
    if isinstance(nested, dict):
        merged.update(nested)
for key in (
    'public_base_url', 'publicBaseUrl',
    'CINTERFORGE_CLOUDFLARE_R2_USDZ_PUBLIC_BASE_URL',
    'CINTERFORGE_CLOUDFLARE_R2_DEV_PUBLIC_BASE_URL',
    'CINTERFORGE_CLOUDFLARE_R2_JSON_PUBLIC_BASE_URL',
    'CINTERFORGE_CLOUDFLARE_R2_PUBLIC_BASE_URL',
):
    value = merged.get(key)
    if value is not None and str(value).strip():
        print(str(value).strip().rstrip('/'))
        raise SystemExit(0)
raise SystemExit(1)
PY_IF_PUBLIC_URL
}

if_download_distribution_archive_from_r2() {
  # Maintainer/developer setup may use authenticated R2 access when the bucket's
  # public custom domain is not configured locally yet.  Consumer machines do
  # not need this path: release packaging carries the validated product bundle.
  local prefix="$1"
  local archive_name="$2"
  local destination="$3"
  local config=""
  config="$(if_distribution_config 2>/dev/null || true)"
  [[ -n "$config" ]] || return 1
  local sync_tool="${SCRIPT_DIR}/publishing/cloudflare_r2_sync.py"
  [[ -f "$sync_tool" && -x "$VENV_PYTHON" ]] || return 1
  local provider="$(if_distribution_provider)"
  local staging=""
  staging="$(mktemp -d "${TMPDIR:-/tmp}/cinterforge-if-r2-download.XXXXXX")"
  if ! "$VENV_PYTHON" "$sync_tool" download-sync \
      --config "$config" \
      --provider "$provider" \
      --prefix "${prefix#/}" \
      --local "$staging" \
      --extension .gz \
      --no-delete; then
    rm -rf "$staging"
    return 1
  fi
  if [[ ! -f "$staging/$archive_name" ]]; then
    rm -rf "$staging"
    return 1
  fi
  mkdir -p "$(dirname "$destination")"
  mv "$staging/$archive_name" "$destination"
  rm -rf "$staging"
  return 0
}

ensure_interactive_fiction_toolchain() {
  # Ordinary setup installs the complete finished developer runtime later via
  # product_asset_sync (Graphviz + Inform + CraftMaster). Never reconstruct it here.
  if [[ "$UPDATE_DATA" != "1" ]]; then
    echo "[setup] Interactive Fiction developer tools will be installed from the published developer-runtime artifact."
    return 0
  fi
  echo "[setup] Ensuring Interactive Fiction maintainer runtime tools for --update-data."

  local platform_key="$(if_runtime_platform_key)"
  local runtime_root="${BUILDS_ROOT}/InteractiveFiction/Tools"
  local bundle_name="CinterForge-InteractiveFictionRuntime-v2-${platform_key}.tar.gz"
  local bundle_cache="${BUILDS_ROOT}/InteractiveFiction/ToolBundles/${bundle_name}"
  local checked_in_bundle="${SCRIPT_DIR}/runtime_bundles/${bundle_name}"
  local explicit_bundle="${CINTERFORGE_IF_RUNTIME_BUNDLE_ARCHIVE:-}"
  local bundle_url="${CINTERFORGE_IF_RUNTIME_BUNDLE_URL:-}"
  local bundle_base_url="${CINTERFORGE_IF_RUNTIME_BUNDLE_BASE_URL:-https://cdndev.ucreg.io/interactive-fiction/tools}"

  if validate_interactive_fiction_runtime_bundle "$runtime_root"; then
    activate_interactive_fiction_runtime_bundle "$runtime_root"
    return 0
  fi

  local archive=""
  for archive in "$explicit_bundle" "$bundle_cache" "$checked_in_bundle"; do
    if [[ -n "$archive" && -f "$archive" ]]; then
      echo "[setup] Installing Interactive Fiction runtime bundle: $archive"
      install_interactive_fiction_runtime_archive "$archive" "$runtime_root"
      activate_interactive_fiction_runtime_bundle "$runtime_root"
      return 0
    fi
  done

  if [[ "$(uname -s)" == "Darwin" ]]; then
    # Ordinary Mac setup is a consumer operation: consume the exact archive
    # publish produced before considering any developer-tool bootstrap.
    local runtime_prefix="${CINTERFORGE_IF_RUNTIME_PUBLISH_PREFIX:-interactive-fiction/tools}"
    local distribution_config=""
    distribution_config="$(if_distribution_config 2>/dev/null || true)"
    local configured_public_base=""
    if [[ -z "$bundle_url" && -n "$distribution_config" ]]; then
      configured_public_base="$(if_distribution_public_base_url "$distribution_config" "$(if_distribution_provider)" 2>/dev/null || true)"
      if [[ -n "$configured_public_base" ]]; then
        bundle_url="${configured_public_base%/}/${runtime_prefix#/}/${bundle_name}"
      fi
    fi
    # The historical cdndev URL remains the public consumer default only when
    # there is no internal provider config.  An internal machine with a valid
    # provider but no public_base_url should go straight to authenticated R2
    # rather than knowingly probing an unrelated custom domain.
    if [[ -z "$bundle_url" && -z "$distribution_config" ]]; then
      bundle_url="${bundle_base_url%/}/${bundle_name}"
    fi

    mkdir -p "$(dirname "$bundle_cache")"
    local downloaded_runtime=0
    if [[ -n "$bundle_url" ]] && command_exists curl; then
      echo "[setup] Downloading Interactive Fiction runtime bundle: $bundle_url"
      if curl -fL --retry 2 --retry-delay 2 "$bundle_url" -o "${bundle_cache}.tmp"; then
        mv "${bundle_cache}.tmp" "$bundle_cache"
        downloaded_runtime=1
      else
        rm -f "${bundle_cache}.tmp"
      fi
    fi

    # Internal developer machines can retrieve the exact published object
    # directly from the already-configured R2 bucket when its public custom
    # domain is unavailable/misconfigured. This is still product consumption,
    # not host-tool reconstruction.
    if [[ "$downloaded_runtime" != "1" ]]; then
      echo "[setup] Public IF runtime download unavailable; trying configured product R2 provider."
      if if_download_distribution_archive_from_r2 "$runtime_prefix" "$bundle_name" "$bundle_cache"; then
        downloaded_runtime=1
      fi
    fi

    if [[ "$downloaded_runtime" == "1" ]]; then
      install_interactive_fiction_runtime_archive "$bundle_cache" "$runtime_root"
      activate_interactive_fiction_runtime_bundle "$runtime_root"
      return 0
    fi

    # Host-tool packaging is maintainer bootstrap only. Never let an ordinary
    # ./Cinter setup silently rebuild product tools from Homebrew/PATH.
    if [[ "$UPDATE_DATA" == "1" || "${CINTERFORGE_IF_ALLOW_HOST_TOOL_BOOTSTRAP:-0}" == "1" ]]; then
      local host_dot="$(command -v dot 2>/dev/null || true)"
      local host_neato="$(command -v neato 2>/dev/null || true)"
      if [[ -n "$host_dot" && -n "$host_neato" ]]; then
        echo "[setup] Maintainer bootstrap: building CinterForge-owned macOS IF runtime bundle from existing developer tools."
        CINTERFORGE_GRAPHVIZ_DOT="$host_dot" \
        CINTERFORGE_GRAPHVIZ_NEATO="$host_neato" \
        CINTERFORGE_IF_RUNTIME_ROOT="$runtime_root" \
          "${SCRIPT_DIR}/creativeSuite/apps/cinterforge-os/mac/build_if_runtime_bundle_macos.sh" "$bundle_cache"
        validate_interactive_fiction_runtime_bundle "$runtime_root" || {
          echo "[setup] ERROR: locally built Interactive Fiction runtime did not validate." >&2
          return 1
        }
        activate_interactive_fiction_runtime_bundle "$runtime_root"
        return 0
      fi
    fi

    echo "[setup] ERROR: self-contained IF runtime bundle is unavailable for ${platform_key}." >&2
    echo "[setup] Ordinary setup will not rebuild it from host tools. Publish ${bundle_name} or set CINTERFORGE_IF_RUNTIME_BUNDLE_URL/ARCHIVE." >&2
    return 1
  fi

  # Linux remains a development/test host for now. Preserve its existing local
  # package-manager bootstrap until the Linux product bundle is explicitly
  # promoted; Mac and Windows are the current shipping targets.
  if [[ "$(uname -s)" == "Linux" ]]; then
    local host_dot="$(command -v dot 2>/dev/null || true)"
    if [[ -z "$host_dot" ]]; then
      linux_install_packages graphviz
      host_dot="$(command -v dot 2>/dev/null || true)"
    fi
    [[ -n "$host_dot" ]] || {
      echo "[setup] ERROR: Linux Interactive Fiction developer runtime could not be prepared." >&2
      return 1
    }
    export CINTERFORGE_GRAPHVIZ_DOT="$host_dot"
    echo "[setup] Linux IF developer runtime ready (product bundle work deferred)."
    return 0
  fi

  echo "[setup] ERROR: self-contained Interactive Fiction runtime is not yet implemented for $(uname -s)." >&2
  return 1
}


ensure_interactive_fiction_story_packs() {
  local starter_root="${BUILDS_ROOT}/InteractiveFiction/Intermediates/Interactive Fiction Starter Pack"
  local packs_root="${BUILDS_ROOT}/InteractiveFiction/Projects"
  local cache_root="${BUILDS_ROOT}/InteractiveFiction/ToolBundles/InteractiveFictionStoryPacksDownload"
  local installer="${SCRIPT_DIR}/interactiveFiction/build_if_story_pack_bundle.py"
  local cloudflare_sync="${SCRIPT_DIR}/publishing/cloudflare_r2_sync.py"
  local bundle_base_url="${CINTERFORGE_IF_STARTER_BUNDLE_BASE_URL:-https://cdndev.ucreg.io/interactive-fiction}"
  [[ -f "$installer" ]] || { echo "[setup] ERROR: Interactive Fiction story Pack installer unavailable: $installer" >&2; return 1; }
  echo "[setup] Synchronizing independently published Interactive Fiction story Packs."
  local if_config=""
  if_config="$(if_distribution_config 2>/dev/null || true)"
  if [[ -n "$if_config" && -f "$cloudflare_sync" ]]; then
    local if_provider="$(if_distribution_provider)"
    local if_story_prefix="${CINTERFORGE_IF_STORY_PACK_PREFIX:-interactive-fiction/story-packs}"
    echo "[setup] Using authenticated product R2 manifest for Interactive Fiction story Packs."
    "$VENV_PYTHON" -u "$installer" install-r2 --config "$if_config" --provider "$if_provider" --prefix "$if_story_prefix" --cache-root "$cache_root" --root "$packs_root" --starter-root "$starter_root"
  else
    "$VENV_PYTHON" -u "$installer" install-remote \
      --base-url "${bundle_base_url%/}/story-packs" \
      --cache-root "$cache_root" --root "$packs_root" --starter-root "$starter_root"
  fi
}

ensure_interactive_fiction_product_content() {
  # The generic IF Starter Pack is distributed as individually addressable files
  # under interactive-fiction/resources. Story-specific frozen runtime data stays
  # independently versioned as small story-pack deltas; setup installs those over
  # the generic runtime. The historical monolithic bootstrap remains retired.
  #
  # Maintainer update-data publishes the canonical generated Starter Pack under
  # Intermediates. Do not validate the retired Builds/InteractiveFiction/Packs
  # location after a maintainer build.
  local starter_root="${BUILDS_ROOT}/InteractiveFiction/Intermediates/Interactive Fiction Starter Pack"
  local bundle_base_url="${CINTERFORGE_IF_STARTER_BUNDLE_BASE_URL:-https://cdndev.ucreg.io/interactive-fiction}"
  local builder="${SCRIPT_DIR}/interactiveFiction/build_if_product_bundle.py"
  local resource_sync="${SCRIPT_DIR}/interactiveFiction/if_starter_resource_sync.py"
  local resource_base="${bundle_base_url}/resources"
  local resource_manifest="${resource_base}/resource_manifest.json"

  [[ -x "$VENV_PYTHON" ]] || { echo "[setup] ERROR: Python environment unavailable while validating Interactive Fiction Starter Pack." >&2; return 1; }
  [[ -f "$builder" && -f "$resource_sync" ]] || { echo "[setup] ERROR: Interactive Fiction expanded-resource tools are unavailable." >&2; return 1; }

  if [[ "$UPDATE_ASSETS" == "1" ]]; then
    echo "[setup] Restaging packaged Graphviz WASM runtime into Interactive Fiction Starter Pack."
    "$VENV_PYTHON" "$builder" --root "$starter_root" --stage-shared-runtime --write-manifest >/dev/null || return 1
  fi

  if [[ "$UPDATE_DATA" == "1" || "$UPDATE_ASSETS" == "1" ]]; then
    if "$VENV_PYTHON" "$builder" --root "$starter_root" --write-manifest >/dev/null 2>&1; then
      echo "[setup] Interactive Fiction Starter Pack product data ready."
      return 0
    fi
    echo "[setup] ERROR: maintainer update did not produce a complete Interactive Fiction Starter Pack." >&2
    "$VENV_PYTHON" "$builder" --root "$starter_root" --write-manifest || true
    return 1
  fi

  echo "[setup] Synchronizing expanded Interactive Fiction Starter Pack resources."
  local if_resource_config=""
  if_resource_config="$(if_distribution_config 2>/dev/null || true)"
  local if_resource_provider="$(if_distribution_provider)"
  local if_resource_prefix="${CINTERFORGE_IF_STARTER_RESOURCE_PREFIX:-interactive-fiction/resources}"
  local -a if_resource_args=(install --root "$starter_root" --manifest "$resource_manifest" --base-url "$resource_base")
  if [[ -n "$if_resource_config" ]]; then
    echo "[setup] Using authenticated product R2 for Interactive Fiction resources."
    if_resource_args+=(--r2-config "$if_resource_config" --r2-provider "$if_resource_provider" --r2-prefix "$if_resource_prefix")
  fi
  if "$VENV_PYTHON" "$resource_sync" "${if_resource_args[@]}" && "$VENV_PYTHON" "$builder" --root "$starter_root" --write-manifest >/dev/null 2>&1; then
    echo "[setup] Interactive Fiction Starter Pack resources synchronized."
    ensure_interactive_fiction_story_packs || return 1
    return 0
  fi
  if "$VENV_PYTHON" "$builder" --root "$starter_root" --write-manifest >/dev/null 2>&1; then
    echo "[setup] WARNING: IF resource sync was unavailable; preserving already-valid local Starter Pack." >&2
    ensure_interactive_fiction_story_packs || return 1
    return 0
  fi
  echo "[setup] ERROR: expanded Interactive Fiction resources are unavailable or incomplete; no monolithic bundle fallback exists." >&2
  return 1
}

sync_shared_assets() {
  # Plain setup is the consumer for the complete published product surface.
  # product_asset_sync setup-sync updates only missing/out-of-date content across
  # Registry, USDZ, Examples, source/generated Templates, template RAGs, Pack
  # payload cards, and published product runtime inputs. Collaborative IF/game Assets are app-managed and excluded.
  local sync_script="${SCRIPT_DIR}/orchestration/product_asset_sync.py"
  local config_path="${CINTERFORGE_CONFIG_JSON:-$HOME/dev/config.json}"
  if [[ ! -f "$config_path" && -f "$HOME/cfdev/config.json" ]]; then
    config_path="$HOME/cfdev/config.json"
  fi
  if [[ ! -f "$sync_script" ]]; then
    echo "[setup] ERROR: published product sync tool is missing: $sync_script" >&2
    return 1
  fi
  if [[ ! -f "$config_path" ]]; then
    echo "[setup] WARNING: published product download skipped because product config is unavailable: $config_path" >&2
    return 0
  fi
  echo "[setup] Updating all published product inputs that are missing or out of date; collaborative IF/game Assets remain app-managed."
  PYTHONPATH="${SERVER_DIR}:${REPO_ROOT}:${PYTHONPATH:-}" \
    "$VENV_PYTHON" -u "$sync_script" setup-sync --repo-root "$REPO_ROOT" --config "$config_path"
}


update_cinterforge_data() {
  if [[ "$UPDATE_DATA" != "1" && "$UPDATE_REGISTRY" != "1" && "$UPDATE_RAGS" != "1" && "$UPDATE_CINTER" != "1" ]]; then
    echo "[setup] Maintainer data update skipped. Use --update-registry, --update-rags, or --update-data."
    return 0
  fi

  local pipeline="${SCRIPT_DIR}/orchestration/update_data_pipeline.py"
  if [[ ! -f "$pipeline" ]]; then
    echo "[setup] ERROR: update_data_pipeline.py not found: $pipeline" >&2
    exit 1
  fi

  local args=(--repo-root "$REPO_ROOT" --zmachine-backend "$ZMACHINE_BACKEND")
  if [[ "$UPDATE_CINTER" == "1" ]]; then
    echo "[setup] Force-updating the internal Cinter RAG only."
    args+=(--skip-acquisition --skip-registry --force-rags --rag-topics cinter --skip-auxiliary-data)
  elif [[ "$UPDATE_DATA" == "1" ]]; then
    if [[ "$LINUX_UPDATE_DATA" == "1" ]]; then
      echo "[setup] Running Linux-portable IFPlayer --update-data acceptance slice."
      args+=(--skip-acquisition --skip-registry --skip-rags --linux)
    else
      echo "[setup] Updating Registry data and preparing persistent BuiltIn models during --update-data."
      args+=(--skip-acquisition --prepare-builtin-models)
    fi
  elif [[ "$UPDATE_REGISTRY" == "1" && "$UPDATE_RAGS" == "1" ]]; then
    echo "[setup] Updating Registry and all RAGs without source acquisition."
    args+=(--skip-acquisition --skip-auxiliary-data)
  elif [[ "$UPDATE_REGISTRY" == "1" ]]; then
    echo "[setup] Updating Registry only."
    args+=(--skip-acquisition --skip-rags --skip-auxiliary-data)
  elif [[ "$UPDATE_RAGS" == "1" ]]; then
    echo "[setup] Updating all RAGs only."
    args+=(--skip-acquisition --skip-registry --skip-auxiliary-data)
  fi
  if [[ "$UPDATE_IMAGE_SIGNATURES" == "1" ]]; then
    args+=(--update-image-signatures)
    echo "[setup] Registry image signature rebuild explicitly enabled."
  fi
  if [[ "$UPDATE_CARD_IMAGES" == "1" ]]; then
    args+=(--update-card-images)
    echo "[setup] Registry card image download/canonicalization explicitly enabled."
  fi
  if [[ "$BLOCKBENCH_OVERRIDE" == "1" ]]; then
    args+=(--blockbench-override)
    echo "[setup] Blockbench override enabled; using existing/offline IF assets without refreshing Blockbench."
  fi
  if [[ "$CODEOSS_OVERRIDE" == "1" ]]; then
    args+=(--codeoss-override)
    echo "[setup] Code - OSS override enabled; using the existing staged runtime while still running real-workbench acceptance."
  fi
  # Capture the exact console stream (including child VM/Ardour output) so
  # UpdateDataLogs.zip is sufficient without copying terminal scrollback.
  local update_console_dir="${BUILDS_ROOT}/Manifest/Logs"
  mkdir -p "$update_console_dir"
  local update_console_log="${update_console_dir}/UpdateDataConsole_$(date -u +%Y%m%dT%H%M%SZ).log"
  echo "[setup] Update Data console log: $update_console_log"
  "$VENV_PYTHON" -u "$pipeline" "${args[@]}" 2>&1 | tee "$update_console_log"

  if [[ "$UPDATE_DATA" == "1" && "$LINUX_UPDATE_DATA" == "1" ]]; then
    echo "[setup] Linux update-data acceptance completed; skipped non-portable Registry/RAG/DLC/artwork producers by design."
    exit 0
  fi

  if [[ "$UPDATE_RAGS" == "1" && "$UPDATE_DATA" != "1" ]]; then
    local rag_report="${BUILDS_ROOT}/Intermediates/RAG/build_all_report.json"
    local selector="${REPO_ROOT}/CinterForgePlugins/RAG/select_dirty_rag_assets.py"
    local selection="${BUILDS_ROOT}/Intermediates/Dirty/RAG/dirty_assets.json"
    if [[ -f "$rag_report" && -f "$selector" ]]; then
      "$VENV_PYTHON" "$selector" --repo-root "$REPO_ROOT" --report "$rag_report" --output "$selection" >/dev/null
      RAG_DIRTY_SELECTION_FILE="$selection"
      local dirty_count
      dirty_count="$($VENV_PYTHON -c 'import json,sys; print(len(json.load(open(sys.argv[1]))["dirty_templates"]))' "$selection")"
      if [[ "$dirty_count" == "0" ]]; then
        GENERATE_BUILD_ASSETS=0
        AUTO_ASSET_REFRESH=0
        echo "[setup] All RAG topics are clean; skipping template and Pack regeneration."
      else
        echo "[setup] Dirty RAG templates detected; only their owning templates/Packs will be refreshed."
      fi
    fi
  fi
}

evaluate_asset_input_dirty() {
  if [[ "$GENERATE_BUILD_ASSETS" != "1" || "$ASSET_DIRTY_CHECK" != "1" || "$FORCE_ASSET_REFRESH" == "1" ]]; then
    return 0
  fi
  local state_tool="${SCRIPT_DIR}/assets/compute_asset_input_state.py"
  if [[ ! -f "$state_tool" ]]; then
    echo "[setup] ERROR: asset input state tool not found: $state_tool" >&2
    exit 1
  fi
  "$VENV_PYTHON" "$state_tool" --repo-root "$REPO_ROOT" --output "$ASSET_INPUT_STATE_FILE"
  local current_digest
  current_digest="$($VENV_PYTHON -c 'import json,sys; print(json.load(open(sys.argv[1]))["digest"])' "$ASSET_INPUT_STATE_FILE")"
  local applied_digest=""
  if [[ -f "$ASSET_APPLIED_STATE_FILE" ]]; then
    applied_digest="$($VENV_PYTHON -c 'import json,sys; print(json.load(open(sys.argv[1])).get("digest", ""))' "$ASSET_APPLIED_STATE_FILE")"
  fi
  if [[ "$UPDATE_ASSETS" != "1" && -n "$applied_digest" && "$current_digest" == "$applied_digest" ]]; then
    GENERATE_BUILD_ASSETS=0
    AUTO_ASSET_REFRESH=0
    echo "[setup] Registry, DLC, RAG, and template inputs match the last successful asset build; nothing is dirty."
  else
    local selector="${SCRIPT_DIR}/assets/select_dirty_asset_targets.py"
    local selection="${BUILDS_ROOT}/Intermediates/Dirty/Assets/dirty_targets.json"
    if [[ ! -f "$selector" ]]; then
      echo "[setup] ERROR: asset target selector not found: $selector" >&2
      exit 1
    fi
    local selector_args=(
      --repo-root "$REPO_ROOT"
      --current "$ASSET_INPUT_STATE_FILE"
      --applied "$ASSET_APPLIED_STATE_FILE"
      --output "$selection"
    )
    if [[ "$REPACK_ALL_ASSETS" == "1" ]]; then
      selector_args+=(--force-all)
      echo "[setup] Explicit payload migration: selecting all generated templates, MODs, and Packs."
    fi
    "$VENV_PYTHON" "$selector" "${selector_args[@]}" >/dev/null
    ASSET_DIRTY_SELECTION_FILE="$selection"
    local dirty_templates dirty_mods dirty_packs
    dirty_templates="$($VENV_PYTHON -c 'import json,sys; print(len(json.load(open(sys.argv[1])).get("dirty_templates", [])))' "$selection")"
    dirty_mods="$($VENV_PYTHON -c 'import json,sys; print(len(json.load(open(sys.argv[1])).get("selected_mod_stems", [])))' "$selection")"
    dirty_packs="$($VENV_PYTHON -c 'import json,sys; print(len(json.load(open(sys.argv[1])).get("selected_pack_stems", [])))' "$selection")"
    echo "[setup] Dirty asset targets: templates=${dirty_templates} mods=${dirty_mods} packs=${dirty_packs}."
    if [[ "$dirty_templates" == "0" && "$dirty_mods" == "0" && "$dirty_packs" == "0" ]]; then
      GENERATE_BUILD_ASSETS=0
      AUTO_ASSET_REFRESH=0
      if [[ "$UPDATE_ASSETS" != "1" ]]; then
        mkdir -p "$(dirname "$ASSET_APPLIED_STATE_FILE")"
        cp "$ASSET_INPUT_STATE_FILE" "$ASSET_APPLIED_STATE_FILE"
        echo "[setup] No semantic asset targets are dirty; migrated the applied asset state and skipped generation."
      else
        echo "[setup] No semantic asset targets are dirty."
      fi
    else
      echo "[setup] Rebuilding only those templates and their owning MOD/Pack payloads."
    fi
  fi
}

record_applied_asset_state() {
  if [[ "$GENERATE_BUILD_ASSETS" != "1" ]]; then
    return 0
  fi
  local state_tool="${SCRIPT_DIR}/assets/compute_asset_input_state.py"
  if [[ ! -f "$state_tool" ]]; then
    echo "[setup] ERROR: asset input state tool not found after generation: $state_tool" >&2
    exit 1
  fi
  # Generation can legitimately rewrite watched template/DLC outputs. Record
  # the post-generation state, not the pre-generation snapshot used to decide
  # what was dirty, or the next run will falsely see the generator's own work
  # as new input changes.
  "$VENV_PYTHON" "$state_tool" --repo-root "$REPO_ROOT" --output "$ASSET_INPUT_STATE_FILE"
  mkdir -p "$(dirname "$ASSET_APPLIED_STATE_FILE")"
  cp "$ASSET_INPUT_STATE_FILE" "$ASSET_APPLIED_STATE_FILE"
  echo "[setup] Recorded successful post-generation asset input state: $ASSET_APPLIED_STATE_FILE"
}


refresh_internal_cinter_card() {
  if [[ "$UPDATE_CINTER" != "1" ]]; then
    return 0
  fi

  local generator="${SCRIPT_DIR}/assets/generate_build_assets.py"
  if [[ ! -f "$generator" ]]; then
    echo "[setup] ERROR: generate_build_assets.py not found: $generator" >&2
    exit 1
  fi

  echo "[setup] Repacking only CONV-CINTER from the freshly forced Cinter RAG."
  echo "[setup] This does not touch Packs, MODs, runtime PlugIns, or consumer downloads."
  PYTHONPATH="${SERVER_DIR}:${REPO_ROOT}:${PYTHONPATH:-}" \
    "$VENV_PYTHON" "$generator" \
      --repo-root "$REPO_ROOT" \
      --cinter-root "$(dirname "$REPO_ROOT")" \
      --skip-examples --skip-dlc-update --skip-rags \
      --skip-mods --skip-packs \
      --only-template CONV-CINTER \
      --force-template CONV-CINTER
  echo "[setup] CONV-CINTER refreshed in Builds/Templates/CONV-CINTER.jpg."
  echo "[setup] A running Debug app will read the replacement card on its next Cinter RAG status/chat request."
}

prepare_cinterforge_pack_assets() {
  # Update Data produces Registry/RAG/model inputs. Update Assets alone packages
  # template, MOD, and Pack outputs from those inputs. Do not accidentally run
  # the asset generator because --update-data sets GENERATE_BUILD_ASSETS for
  # dirty-input evaluation earlier in setup.
  if [[ "$UPDATE_DATA" == "1" && "$UPDATE_ASSETS" != "1" ]]; then
    echo "[setup] Update Data producer stage complete; generated Pack/template assets are deferred to --update-assets."
    return 0
  fi
  if [[ "$GENERATE_BUILD_ASSETS" != "1" ]]; then
    echo "[setup] Build asset generation skipped. Using existing/published Templates, MOD cards, Pack thumbnails, and DLC/Models payload cards."
    echo "[setup] Maintainers can regenerate with --generate-assets/--update-assets or CINTERFORGE_GENERATE_BUILD_ASSETS=1."
    return 0
  fi

  # Maintainer/source-authoring mode rebuilds Pack masters/archives only.
  # Setup/update-assets must never alter the live Debug install set under
  # Builds/Models; that directory is CinterSteam's installed-state authority.
  # Publishing/finalization stages Pack payload cards explicitly.
  # Assistant projects are validated/staged earlier in setup. Asset generation
  # then runs the production generator, which performs the final strict PSD/output
  # parity audit against Builds/Manifest/assistant_template_sources.json. That
  # manifest is the common declaration authority for project-owned templates and
  # Pack-owned producers such as Agatha/Interactive Fiction, so one validator sees
  # the exact same declarations that generation consumes.
  local generator="${SCRIPT_DIR}/assets/generate_build_assets.py"
  if [[ ! -f "$generator" ]]; then
    echo "[setup] ERROR: build asset generator not found: $generator" >&2
    exit 1
  fi

  echo "[setup] Build asset generation enabled by --generate-assets/--update-assets/CINTERFORGE_GENERATE_BUILD_ASSETS."
  echo "[setup] Rebuilding dirty/missing assets from validated staged Assistant/template inputs..."
  local tmp_log
  # Keep producer diagnostics beside generated manifests, not in system temp.
  mkdir -p "${BUILDS_ROOT}/Manifest"
  tmp_log="$(mktemp "${BUILDS_ROOT}/Manifest/generate_assets_setup.XXXXXXXX")"
  set +e
  local generator_args=(
    --repo-root "$REPO_ROOT"
    --cinter-root "$(dirname "$REPO_ROOT")"
    --skip-dlc-update
    --mode setup
    --write-pack-archives
    --stage-pack-payload-cards
  )
  # Asset generation is a pure consumer of the already-current inputs. It never
  # performs Registry, RAG, or DLC acquisition itself. Dirty template detection
  # is content-fingerprint based inside generate_build_assets.py.
  generator_args+=(--skip-rags --skip-dlc-update)
  if [[ "$UPDATE_REGISTRY" == "1" && "$GENERATE_DLCS" != "1" ]]; then
    generator_args+=(--skip-mods)
  fi
  if [[ -n "$ASSET_DIRTY_SELECTION_FILE" && -f "$ASSET_DIRTY_SELECTION_FILE" ]]; then
    generator_args+=(--dirty-items-file "$ASSET_DIRTY_SELECTION_FILE")
  elif [[ -n "$RAG_DIRTY_SELECTION_FILE" && -f "$RAG_DIRTY_SELECTION_FILE" ]]; then
    generator_args+=(--dirty-items-file "$RAG_DIRTY_SELECTION_FILE")
  fi
  if [[ "$REPACK_ALL_ASSETS" == "1" ]]; then
    if [[ ! -f "$ASSET_DIRTY_SELECTION_FILE" ]]; then
      echo "[setup] ERROR: full repack requires a resolved dirty target selection." >&2
      exit 1
    fi
    # Process substitution hides the producer's exit status. Resolve the
    # selection first so malformed/missing JSON cannot silently become an empty
    # force-template list and produce a misleading successful repack.
    local forced_templates
    if ! forced_templates="$("$VENV_PYTHON" -c 'import json,sys; data=json.load(open(sys.argv[1])); names=data["dirty_templates"]; assert isinstance(names,list) and all(isinstance(n,str) and n for n in names), "invalid dirty_templates"; print("\n".join(names))' "$ASSET_DIRTY_SELECTION_FILE")"; then
      echo "[setup] ERROR: cannot read forced template selection: $ASSET_DIRTY_SELECTION_FILE" >&2
      exit 1
    fi
    while IFS= read -r template_name; do
      [[ -n "$template_name" ]] && generator_args+=(--force-template "$template_name")
    done <<< "$forced_templates"
    echo "[setup] Forcing regeneration for every selected template."
  fi
  echo "[setup] Asset refresh is consuming current Registry, DLC, RAG, and template inputs; no acquisition will run here."
  PYTHONPATH="${SERVER_DIR}:${REPO_ROOT}:${PYTHONPATH:-}" \
    "$VENV_PYTHON" "$generator" "${generator_args[@]}" 2>&1 | tee "$tmp_log"
  local rc=${PIPESTATUS[0]}
  set -e
  if [[ "$rc" != "0" ]]; then
    echo "[setup] ERROR: base asset priming failed. See: $tmp_log" >&2
    exit "$rc"
  fi

  if grep -E "psd_to_json|removed stale template card|forcing rebuild" "$tmp_log" >/dev/null 2>&1; then
    TEMPLATE_ASSETS_ADDED=$((TEMPLATE_ASSETS_ADDED + 1))
  fi
  # setup/update-assets is not an installer. Preserve the existing Debug
  # install state exactly. If an earlier asset run recreated a payload that is
  # still quarantined by the native uninstall transaction, remove only that
  # exact live folder again. Folder identity is deterministic; no name search
  # or alias matching is used here.
  local deleted_models_root="${BUILDS_ROOT}/Intermediates/DeletedDLCs/Models"
  local live_models_root="${BUILDS_ROOT}/Models"
  if [[ -d "$deleted_models_root" ]]; then
    local deleted_folder live_folder
    while IFS= read -r -d '' deleted_folder; do
      live_folder="${live_models_root}/$(basename "$deleted_folder")"
      if [[ -d "$live_folder" ]]; then
        rm -rf "$live_folder"
        echo "[setup] Restored native uninstall state; removed regenerated live payload: $live_folder"
      fi
    done < <(find "$deleted_models_root" -mindepth 1 -maxdepth 1 -type d -print0)
  fi

  "$VENV_PYTHON" "${PACK_STAGER}" prepare --builds-root "$BUILDS_ROOT"
  if [[ "$UPDATE_ASSETS" == "1" ]]; then
    "$VENV_PYTHON" "${SCRIPT_DIR}/assets/verify_update_assets.py" \
      --builds-root "$BUILDS_ROOT" --repo-root "$REPO_ROOT" --staged-only
  fi
  "$VENV_PYTHON" "${PACK_STAGER}" install --builds-root "$BUILDS_ROOT"
  echo "[setup] Final Pack cards generated and installed into Steam DLC/Packs. Log: $tmp_log"
  record_applied_asset_state
}


stage_cinterforge_plugin_layout() {
  # Runtime PlugIns/Templates are derived from installed Pack payload cards at
  # launch.  After setup generated a new Pack baseline, remove any old unpacked
  # Templates cache so the app is forced to materialize the current templates
  # from the staged Pack payload cards instead of reading stale folders.
  local runtime_templates="${BUILDS_ROOT}/SteamPipe/PlugIns/Templates"
  if [[ "$GENERATE_BUILD_ASSETS" == "1" ]]; then
    if [[ -e "$runtime_templates" ]]; then
      rm -rf "$runtime_templates"
      echo "[setup] Removed stale runtime PlugIns/Templates cache: $runtime_templates"
    else
      echo "[setup] Runtime PlugIns/Templates cache absent; launch will unpack from staged Pack payload cards."
    fi
  else
    echo "[setup] Using existing/published DLC/Models Pack payload cards; launch will derive DLC/PlugIns from installed Pack payload cards."
  fi
}

if [[ "$USE_SYSTEM_PYTHON" == "1" ]]; then
  SETUP_PYTHON="$(command -v python3)"
  echo "[setup] Verifying runtime system Python..."
  "$SETUP_PYTHON" --version
else
  echo "[setup] Verifying python version via pyenv..."
  pyenv exec python --version
  SETUP_PYTHON="$(pyenv which python)"
fi

if [[ ! -d "$VENV_DIR" ]]; then
  echo "[setup] Creating venv: ${VENV_DIR}"
  mkdir -p "${BUILDS_ROOT}"
  "$SETUP_PYTHON" -m venv "${VENV_DIR}"
else
  echo "[setup] venv already exists: ${VENV_DIR}"
fi

VENV_PYTHON="${VENV_DIR}/bin/python"
if [[ ! -x "$VENV_PYTHON" ]]; then
  echo "[setup] ERROR: venv python not found: $VENV_PYTHON" >&2
  exit 1
fi

"$VENV_PYTHON" --version
echo "[setup] Venv python: ${VENV_PYTHON}"

# Interactive Fiction runtime prerequisites are staged before the large application
# requirements set so a slow/failed optional Python wheel cannot prevent IF maintenance.
# Minecraft/Java/container provisioning is intentionally not part of normal setup.
ensure_interactive_fiction_toolchain
ensure_interactive_fiction_maintainer_compilers
if [[ "$UPDATE_DATA" != "1" ]]; then
  ensure_interactive_fiction_product_content 0
fi
if [[ "$RUNTIME_ONLY" == "1" ]]; then
  ensure_interactive_fiction_product_content
  echo "[setup] Runtime-only setup complete."
  exit 0
fi

REQ="${SERVER_DIR}/requirements.txt"
REQ_INSTALL="$REQ"
REQ_TEMP=""
if [[ "$(uname -s)" == "Linux" && "$LINUX_CUDA" == "1" ]]; then
  case "$(uname -m)" in
    x86_64|amd64) ;;
    *)
      echo "[setup] ERROR: --linux-cuda requires Linux x86-64 (intended for NVIDIA CUDA / WSL2); found $(uname -m)." >&2
      exit 1
      ;;
  esac
  REQ_TEMP="$(mktemp -t cinterforge-requirements.XXXXXX)"
  trap '[[ -n "${REQ_TEMP:-}" ]] && rm -f "$REQ_TEMP"' EXIT
  sed \
    -e 's/torch==2.4.1; platform_system == "Linux"/torch==2.4.1+cu121; platform_system == "Linux"/' \
    -e 's/torchvision==0.19.1; platform_system == "Linux"/torchvision==0.19.1+cu121; platform_system == "Linux"/' \
    -e 's/torchaudio==2.4.1; platform_system == "Linux"/torchaudio==2.4.1+cu121; platform_system == "Linux"/' \
    "$REQ" > "$REQ_TEMP"
  REQ_INSTALL="$REQ_TEMP"
  echo "[setup] Linux accelerator profile: NVIDIA CUDA 12.1"
else
  [[ "$(uname -s)" != "Linux" ]] || echo "[setup] Linux accelerator profile: portable CPU"
fi
DEPENDENCY_MARKER="${VENV_DIR}/.cinterforge_requirements.sha256"
DEPENDENCY_FINGERPRINT=""
if [[ -f "$REQ" ]]; then
  if command_exists shasum; then
    DEPENDENCY_FINGERPRINT="$({ printf 'python=%s\nlinux_cuda=%s\n' "$PYTHON_VERSION" "$LINUX_CUDA"; cat "$REQ_INSTALL"; } | shasum -a 256 | awk '{print $1}')"
  elif command_exists sha256sum; then
    DEPENDENCY_FINGERPRINT="$({ printf 'python=%s\nlinux_cuda=%s\n' "$PYTHON_VERSION" "$LINUX_CUDA"; cat "$REQ_INSTALL"; } | sha256sum | awk '{print $1}')"
  else
    echo "[setup] ERROR: SHA-256 utility not found (need shasum or sha256sum)." >&2
    exit 1
  fi
fi
DEPENDENCY_IMPORTS_CURRENT=1
for required_import in objaverse huggingface_hub cairosvg PIL; do
  if ! "$VENV_PYTHON" -c "import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('$required_import') is not None else 1)" >/dev/null 2>&1; then
    echo "[setup] Required runtime Python module missing despite dependency marker: ${required_import}; reinstalling requirements."
    DEPENDENCY_IMPORTS_CURRENT=0
    break
  fi
done
if [[ -n "$DEPENDENCY_FINGERPRINT" && -f "$DEPENDENCY_MARKER" && "$(cat "$DEPENDENCY_MARKER")" == "$DEPENDENCY_FINGERPRINT" && "$DEPENDENCY_IMPORTS_CURRENT" == "1" ]]; then
  echo "[setup] Python dependencies are current; skipping pip install."
else
  echo "[setup] Upgrading pip/setuptools in venv..."
  "$VENV_PYTHON" -m pip install --disable-pip-version-check --upgrade pip setuptools --prefer-binary --upgrade-strategy only-if-needed
  if [[ -f "$REQ" ]]; then
    echo "[setup] Installing CinterForgeServer requirements.txt..."
    "$VENV_PYTHON" -m pip install --disable-pip-version-check --progress-bar on -r "$REQ_INSTALL"
    printf '%s\n' "$DEPENDENCY_FINGERPRINT" > "$DEPENDENCY_MARKER"
  else
    echo "[setup] WARNING: requirements.txt not found at $REQ; skipping."
  fi
fi


ensure_objaverse_index() {
  local builder="${SCRIPT_DIR}/indexing/build_objaverse_index.py"
  local index="${BUILDS_ROOT}/Databases/ObjaverseSearch/objaverse_index.db"
  if [[ ! -f "$builder" ]]; then
    echo "[setup] ERROR: Objaverse index builder not found: $builder" >&2
    exit 1
  fi
  if [[ -s "$index" ]]; then
    echo "[setup] Reusing existing Objaverse search index: $index ($(du -h "$index" | awk '{print $1}'))"
    return 0
  fi
  echo "[setup] Objaverse search index is missing; building it once for publication."
  "$VENV_PYTHON" -u "$builder"
  if [[ ! -s "$index" ]]; then
    echo "[setup] ERROR: Objaverse index build did not produce: $index" >&2
    exit 1
  fi
  echo "[setup] Objaverse index ready: $index ($(du -h "$index" | awk '{print $1}'))"
}

ensure_pd12m_metadata_checkout() {
  local checkout="${BUILDS_ROOT}/InteractiveFiction/MaintainerTools/PD12M/repo"
  local revision="cc777e23d7ec85bc1fb62f135b2305427917a88c"
  local snapshot="${SCRIPT_DIR}/dlc/huggingface_snapshot_subset.py"
  [[ -f "$snapshot" ]] || { echo "[setup] ERROR: Hugging Face snapshot helper not found: $snapshot" >&2; exit 1; }
  local count
  # A fresh maintainer machine legitimately has no snapshot directory yet.
  # With set -euo pipefail, running find against that missing directory makes
  # this assignment fail before the acquisition branch can create it.
  if [[ -d "$checkout/metadata" ]]; then
    count=$(find "$checkout/metadata" -maxdepth 1 -type f -name 'pd12m.*.parquet' | wc -l | tr -d ' ')
  else
    count=0
  fi
  if [[ "$count" -ge 124 ]]; then
    echo "[setup] Reusing existing PD12M metadata snapshot: $checkout/metadata ($count parquet shards)"
  else
    rm -rf "$checkout/.git"
    echo "[setup] Ensuring pinned PD12M metadata snapshot through the standard Hugging Face acquisition path."
    "$VENV_PYTHON" -u "$snapshot" \
      --repo-id Spawning/PD12M --repo-type dataset --revision "$revision" --local-dir "$checkout" \
      --allow 'metadata/*.parquet' --min-files 124
    count=$(find "$checkout/metadata" -maxdepth 1 -type f -name 'pd12m.*.parquet' | wc -l | tr -d ' ')
  fi
  [[ "$count" -ge 124 ]] || { echo "[setup] ERROR: PD12M snapshot contains only $count metadata parquet files." >&2; exit 1; }
  "$VENV_PYTHON" - "$checkout/metadata" <<'PYCHECK'
from pathlib import Path
import sys
root = Path(sys.argv[1])
files = sorted(root.glob("pd12m.*.parquet"))
bad = []
for path in files:
    with path.open("rb") as handle:
        if handle.read(4) != b"PAR1":
            bad.append(str(path))
if bad:
    raise SystemExit("[setup] ERROR: PD12M snapshot contains non-parquet payload bytes; first file: " + bad[0])
print(f"[setup] PD12M metadata snapshot ready: {root} ({len(files)} parquet shards)")
PYCHECK
}

ensure_mixamo_checkout() {
  local checkout="${BUILDS_ROOT}/InteractiveFiction/MaintainerTools/Mixamo/repo"
  local snapshot="${SCRIPT_DIR}/dlc/huggingface_snapshot_subset.py"
  [[ -f "$snapshot" ]] || { echo "[setup] ERROR: Hugging Face snapshot helper not found: $snapshot" >&2; exit 1; }
  mkdir -p "$checkout"
  local animations characters
  # Missing snapshot directories mean "not acquired yet", not setup failure.
  # Guard find explicitly so pipefail cannot terminate setup before download.
  if [[ -d "$checkout/animation_motion" ]]; then
    animations=$(find "$checkout/animation_motion" -type f -name '*.fbx' | wc -l | tr -d ' ')
  else
    animations=0
  fi
  if [[ -d "$checkout/character_refined_glb" ]]; then
    characters=$(find "$checkout/character_refined_glb" -type f -name '*.glb' | wc -l | tr -d ' ')
  else
    characters=0
  fi
  if [[ "$animations" -ge 2000 && "$characters" -ge 50 \
        && -s "$checkout/characters.csv" \
        && -s "$checkout/animation_motion_frames.json" \
        && -s "$checkout/animation_motion_prompts.json" ]]; then
    echo "[setup] Reusing existing Mixamo snapshot: $animations animations, $characters characters."
  else
    rm -rf "$checkout/.git" 2>/dev/null || true
    echo "[setup] Ensuring Mixamo animation + character snapshot through the standard Hugging Face acquisition path."
    "$VENV_PYTHON" -u "$snapshot" \
      --repo-id Linzhan/Mixamo-Animations-Characters --repo-type dataset \
      --revision 7f134bc734557b1d9516cb476d25ea1f577e45c1 --local-dir "$checkout" \
      --allow 'animation_motion/*.fbx' \
      --allow 'character_refined_glb/*.glb' \
      --allow 'characters.csv' \
      --allow 'animation_motion_frames.json' \
      --allow 'animation_motion_prompts.json' \
      --min-files 2400 --max-workers 3
    animations=$(find "$checkout/animation_motion" -type f -name '*.fbx' | wc -l | tr -d ' ')
    characters=$(find "$checkout/character_refined_glb" -type f -name '*.glb' | wc -l | tr -d ' ')
  fi
  [[ "$animations" -ge 2000 ]] || { echo "[setup] ERROR: Mixamo snapshot has only $animations animations." >&2; exit 1; }
  [[ "$characters" -ge 50 ]] || { echo "[setup] ERROR: Mixamo snapshot has only $characters characters." >&2; exit 1; }
  echo "[setup] Mixamo snapshot ready: $animations animations, $characters characters."
}

ensure_ifplayer_asset_indexes() {
  local pd12m_builder="${SCRIPT_DIR}/indexing/build_pd12m_index.py"
  local pd12m_index="${BUILDS_ROOT}/Databases/PD12MSearch/pd12m_index.db"
  local mixamo_builder="${SCRIPT_DIR}/indexing/build_mixamo_index.py"
  local mixamo_index="${BUILDS_ROOT}/Databases/MixamoSearch/mixamo_index.db"
  [[ -f "$pd12m_builder" ]] || { echo "[setup] ERROR: PD12M search-index builder not found: $pd12m_builder" >&2; exit 1; }
  [[ -f "$mixamo_builder" ]] || { echo "[setup] ERROR: Mixamo search-index builder not found: $mixamo_builder" >&2; exit 1; }
  local pd12m_help
  if ! pd12m_help=$("$VENV_PYTHON" "$pd12m_builder" --help 2>&1); then
    echo "[setup] ERROR: PD12M index builder could not start: $pd12m_builder" >&2
    echo "$pd12m_help" >&2
    exit 1
  fi
  if ! grep -q -- "--metadata-root" <<< "$pd12m_help"; then
    echo "[setup] ERROR: PD12M index builder does not support --metadata-root: $pd12m_builder" >&2
    exit 1
  fi
  if [[ -s "$pd12m_index" ]]; then
    echo "[setup] Reusing completed PD12M image index: $pd12m_index ($(du -h "$pd12m_index" | awk '{print $1}'))"
  else
    if "$VENV_PYTHON" -u "$pd12m_builder" --has-training-source; then
      echo "[setup] PD12M index needs rebuild; using existing Cinter ELLA-PD12M ingestion database (no metadata download)."
    else
      ensure_pd12m_metadata_checkout
      echo "[setup] PD12M index needs rebuild; using pinned local metadata snapshot."
    fi
    "$VENV_PYTHON" -u "$pd12m_builder" --metadata-root "${BUILDS_ROOT}/InteractiveFiction/MaintainerTools/PD12M/repo/metadata"
    "$VENV_PYTHON" -u "$pd12m_builder" --check-ready || { echo "[setup] ERROR: PD12M index build did not produce a complete reusable index: $pd12m_index" >&2; exit 1; }
    echo "[setup] PD12M image index ready: $pd12m_index ($(du -h "$pd12m_index" | awk '{print $1}'))"
  fi
  if [[ -s "$mixamo_index" ]]; then
    echo "[setup] Reusing completed Mixamo animation + character index: $mixamo_index ($(du -h "$mixamo_index" | awk '{print $1}'))"
  else
    ensure_mixamo_checkout
    echo "[setup] Mixamo index needs rebuild; using pinned local snapshot."
    "$VENV_PYTHON" -u "$mixamo_builder" --repo "${BUILDS_ROOT}/InteractiveFiction/MaintainerTools/Mixamo/repo"
    "$VENV_PYTHON" -u "$mixamo_builder" --check-ready || { echo "[setup] ERROR: Mixamo index build did not produce a complete reusable index: $mixamo_index" >&2; exit 1; }
    echo "[setup] Mixamo animation + character index ready: $mixamo_index ($(du -h "$mixamo_index" | awk '{print $1}'))"
  fi
}

if [[ "$SKIP_HUGO" == "1" ]]; then
  echo "[setup] Hugo site build skipped."
elif [[ -f "${SCRIPT_DIR}/build_site.sh" ]]; then
  bash "${SCRIPT_DIR}/build_site.sh" || echo "[setup] WARNING: Hugo site build failed."
else
  echo "[setup] Hugo site build skipped."
fi

if [[ "$UPDATE_DATA" == "1" ]]; then
  echo "[setup] Maintainer update-data: building/reusing finished Objaverse, PD12M, and Mixamo search databases for publication."
  ensure_objaverse_index
  ensure_ifplayer_asset_indexes
  echo "[setup] Media-provider search indexes and Data Sources catalogs are owned by update_data_pipeline.py; Creative Suite setup/build/stage is separate."
elif [[ "$UPDATE_ASSETS" == "1" ]]; then
  echo "[setup] Asset-only mode: Objaverse, PD12M, and Mixamo index maintenance skipped."
else
  echo "[setup] Consumer setup: Objaverse, PD12M, and Mixamo search databases are published product artifacts; local reconstruction skipped."
fi
if [[ "$UPDATE_DATA" == "0" && "$UPDATE_REGISTRY" == "0" && "$UPDATE_RAGS" == "0" && "$UPDATE_CINTER" == "0" && "$GENERATE_BUILD_ASSETS" == "0" && "$GENERATE_DLCS" == "0" ]]; then
  sync_shared_assets
else
  echo "[setup] Shared Builds/InteractiveFiction/Assets consumer download skipped during maintainer update; existing local Assets are preserved."
fi

retrieve_published_asset_inputs_for_update
# The Starter Pack is an output of the maintainer data pipeline.  Do not require
# that output to be complete before --update-data gets a chance to build it.
# The strict product validation/package gate remains immediately after the
# producer so an incomplete maintenance run still fails loudly.
echo "[setup] === UPDATE-DATA STAGE: IF + Registry + RAG producers ==="
update_cinterforge_data
# Validate the newly produced product only. Distribution archives/deltas are
# created by Publish, never by --update-data.
echo "[setup] === UPDATE-DATA STAGE: IF product validation ==="
ensure_interactive_fiction_product_content 1
echo "[setup] === UPDATE-DATA STAGE: Assistant validation/staging ==="
build_assistant_catalog
refresh_internal_cinter_card
echo "[setup] === MODEL CATALOG: prepare Cinter Pleias Q4 only ==="
if [[ "$UPDATE_DATA" == "1" ]]; then
  "$VENV_PYTHON" -u "${SCRIPT_DIR}/creativeSuite/shared/model_pipeline.py" prepare --builds "${BUILDS_ROOT}" || exit 1
fi
echo "[setup] === UPDATE-DATA STAGE: explicit legacy DLC dirty evaluation ==="
update_cinterforge_dlcs
echo "[setup] === UPDATE-DATA STAGE: generated asset dirty evaluation ==="
evaluate_asset_input_dirty

# Data-producing maintenance commands stop here. They deliberately do not
# rebuild templates, Packs, MOD cards, stage runtime caches, or download
# published assets. --update-assets is the only command that consumes these
# outputs and performs the dirty generated-asset rebuild.
if [[ "$UPDATE_REGISTRY" == "1" && "$UPDATE_DATA" != "1" && "$UPDATE_RAGS" != "1" && "$GENERATE_DLCS" != "1" && "$GENERATE_BUILD_ASSETS" != "1" ]]; then
  echo "[setup] Registry-only mode complete; Registry outputs are ready for a later --update-assets run."
  echo "[setup] Done."
  exit 0
elif [[ "$GENERATE_DLCS" == "1" && "$UPDATE_DATA" != "1" && "$GENERATE_BUILD_ASSETS" != "1" ]]; then
  echo "[setup] DLC-only mode complete; DLC/model outputs are ready for a later --update-assets run."
  echo "[setup] Done."
  exit 0
elif [[ "$UPDATE_CINTER" == "1" ]]; then
  echo "[setup] Cinter-only mode complete; forced Cinter RAG and CONV-CINTER card are current."
  echo "[setup] Done."
  exit 0
elif [[ "$UPDATE_RAGS" == "1" && "$UPDATE_DATA" != "1" && "$GENERATE_BUILD_ASSETS" != "1" ]]; then
  echo "[setup] RAG-only mode complete; RAG outputs are ready for a later --update-assets run."
  echo "[setup] Done."
  exit 0
fi

echo "[setup] === UPDATE-DATA STAGE: template/MOD/Pack asset generation ==="
prepare_cinterforge_pack_assets
# An up-to-date asset build still needs to stage its existing final Packs.
# Dirty-input evaluation may have disabled regeneration; it must never disable
# installation into the shared Steam DLC directory.
if [[ "$UPDATE_ASSETS" == "1" && "$GENERATE_BUILD_ASSETS" != "1" ]]; then
  echo "[setup] Assets unchanged; preparing and staging existing final Packs into Steam."
  "$VENV_PYTHON" "${PACK_STAGER}" prepare --builds-root "$BUILDS_ROOT"
  "$VENV_PYTHON" "${SCRIPT_DIR}/assets/verify_update_assets.py" \
    --builds-root "$BUILDS_ROOT" --repo-root "$REPO_ROOT" --staged-only
  "$VENV_PYTHON" "${PACK_STAGER}" install --builds-root "$BUILDS_ROOT"
fi


# Maintainer asset-producing commands end after their requested generation.
# Runtime cache staging and published Pack/MOD downloads belong only to plain
# setup, where the machine is consuming already-published products.
if [[ "$UPDATE_DATA" == "1" || "$ASSET_DIRTY_CHECK" == "1" ]]; then
  if [[ "$UPDATE_DATA" == "1" ]]; then
    echo "[setup] Full data maintenance complete; stopping before runtime staging and consumer downloads."
  else
    echo "[setup] Asset maintenance complete; stopping before runtime staging and consumer downloads."
  fi
  echo "[setup] Done."
  exit 0
fi

stage_cinterforge_plugin_layout

  ensure_generative_models_manifest "setup"

  if [[ "$SKIP_MODELS" == "1" ]]; then
    echo "[setup] Model sync/generation skipped."
  fi

  if [[ "$GENERATE_BUILD_ASSETS" == "1" ]]; then
    echo "[setup] Published Pack/MOD card sync skipped because build asset generation is enabled; using freshly staged local Pack archives and DLC/Models payload cards."
  else
    echo "[setup] Published Pack/MOD card sync enabled because build asset generation is off."
    cloudflare_sync_packs "download-sync"
    "$VENV_PYTHON" "${PACK_STAGER}" install --builds-root "$BUILDS_ROOT"
  fi

  # Plain setup is a consumer path: after Pack payloads are staged/downloaded,
  # materialize their embedded template cards into the build-time template
  # output surface used by automation and developer tooling.
  hydrate_template_output_from_pack_payloads

echo ""
if [[ "$TEMPLATE_ASSETS_ADDED" -gt 0 || "$TEMPLATE_ASSETS_UPDATED" -gt 0 ]]; then
  echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
  echo "[setup] WARNING: setup rebuilt the installable Pack baseline in Builds/SteamPipe."
  echo "[setup] WARNING: launch should unpack Templates from staged Pack payload cards."
  echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
  echo ""
fi
echo "[setup] Done."
echo "To activate this venv in the current shell:"
echo "  source '${VENV_DIR}/bin/activate'"
echo "Then run:"
echo "  ./Cinter run"
