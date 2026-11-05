#!/usr/bin/env bash
# DISPATCHER -- main command-handling logic. Entry launcher sets repository root.
#
# Ownership: standalone public CinterForge functionality.
# Do not put command logic into the root entry point. Paths must be anchored to
# the launcher-provided repository root (never the current working directory).
# Arguments and process exit status are forwarded without rewriting.

set -euo pipefail

# COMMAND MAP AND OWNERSHIP
# setup: provision public CinterForge Python/server prerequisites.
# update: update standalone CinterForge components.
# build: compile/package public CinterForge application.
# run: invoke the CinterCore server in its prepared Python environment.
# ifplayer: validate IF starter pack and launch the game engine.
# publish: invoke standalone publishing only when explicitly installed.
#
# This dispatcher deliberately has NO private Cinter-only policy, registry
# publishing, private credentials, or internal asset synchronization.
# `exec` forwards arguments, signals and exit codes to the appropriate tool.
# Repo root is provided by the thin root-level Cinter launcher.
ROOT="${CINTER_REPO_ROOT:?Cinter launcher must supply repository root}"
SERVER="${CINTER_SERVER_ROOT:-$(dirname "$ROOT")/CinterForgeServer}"
BUILD_DIR="$SERVER/cinter/build_cinterforge"
VENV_PY="$(dirname "$ROOT")/Builds/cinterenv/bin/python"
CORE="$SERVER/CinterCore.py"

usage() {
  cat <<'USAGE'
Usage: ./Cinter <setup|update|build|publish|run|ifplayer> [args...]
       ./Cinter ifplayer cca|zork1|zork2|zork3|dracula|frobozz
       ./Cinter ifplayer linux <setup|verify|reset|run|minecraft> [args...]
USAGE
}

[[ $# -ge 1 ]] || { usage; exit 2; }
cmd="$1"; shift
case "$cmd" in
  setup) exec bash "$BUILD_DIR/setup_cinterforge.sh" "$@" ;;
  build) exec bash "$BUILD_DIR/build_cinterforge.sh" "$@" ;;
  run)
    if [[ -x "$VENV_PY" ]]; then exec "$VENV_PY" "$CORE" "$@"; fi
    exec python3 "$CORE" "$@"
    ;;
  ifplayer)
    [[ $# -ge 1 ]] || { echo "Usage: ./Cinter ifplayer cca|zork1|zork2|zork3|dracula|frobozz" >&2; exit 2; }
    title="$1"; shift
    case "$title" in
      cca|zork1|zork2|zork3|dracula|frobozz|all|linux) ;;
      *) echo "ERROR: unknown Interactive Fiction title '$title'. Use cca, zork1, zork2, zork3, dracula, frobozz, or linux. ('all' remains a compatibility alias.)" >&2; exit 2 ;;
    esac
    if [[ ! -x "$VENV_PY" ]]; then
      echo "[Cinter ifplayer] Python environment is not staged; running setup first."
      bash "$BUILD_DIR/setup_cinterforge.sh"
    fi
    [[ -x "$VENV_PY" ]] || { echo "ERROR: CinterForge Python environment was not created: $VENV_PY" >&2; exit 1; }
    # IFPlayer uses browser Bocfel for Z-machine execution.  The remaining native
    # runtime bundle contains Graphviz only; no native Z-machine interpreter is required.
    IF_RUNTIME_ROOT="${CINTERFORGE_IF_RUNTIME_ROOT:-$(dirname "$ROOT")/Builds/Tools/InteractiveFiction}"
    IF_STARTER_ROOT="$(dirname "$ROOT")/Builds/InteractiveFiction/Interactive Fiction Starter Pack"
    if [[ ! -x "$IF_RUNTIME_ROOT/bin/dot" && ! -x "$IF_RUNTIME_ROOT/graphviz/bin/dot" || ! -f "$IF_RUNTIME_ROOT/manifest.json" ]]; then
      echo "[Cinter ifplayer] Interactive Fiction product runtime is not staged; running regular setup first."
      bash "$BUILD_DIR/setup_cinterforge.sh"
    fi
    [[ -f "$IF_RUNTIME_ROOT/manifest.json" ]] || {
      echo "ERROR: Interactive Fiction Graphviz runtime bundle is incomplete: $IF_RUNTIME_ROOT" >&2
      exit 1
    }
    [[ -f "$IF_STARTER_ROOT/product_manifest.json" ]] || {
      echo "ERROR: Interactive Fiction Starter Pack product data is incomplete: $IF_STARTER_ROOT" >&2
      echo "Run ./Cinter setup. Maintainers can regenerate/publish the product bundle with ./Cinter setup --update-data." >&2
      exit 1
    }
    export CINTERFORGE_IF_RUNTIME_ROOT="$IF_RUNTIME_ROOT"
    # Do not inject host-tool environment overrides.  The Python resolver will
    # select and report the CinterForge-owned bundle directly.
    unset CINTERFORGE_GRAPHVIZ_DOT CINTERFORGE_GRAPHVIZ_NEATO CINTERFORGE_ZMACHINE_TESTER
    # The Python package root is CinterForgeServer/, not the repository root.
    # Make that explicit so ifplayer works from ./Cinter, the parent ./Cinter wrapper,
    # an activated venv, or a clean shell without relying on caller PYTHONPATH.
    export PYTHONPATH="$SERVER${PYTHONPATH:+:$PYTHONPATH}"
    cd "$ROOT"
    exec "$VENV_PY" -m cinter.ifplayer.Server.engine.ifplayer "$title" "$@"
    ;;
  update)
    target="$BUILD_DIR/update_cinterforge.sh"
    [[ -f "$target" ]] || { echo "ERROR: command script not found: $target" >&2; exit 1; }
    exec bash "$target" "$@"
    ;;
  publish)
    target="$BUILD_DIR/publish_cinterforge.sh"
    [[ -f "$target" ]] || { echo "ERROR: standalone publish is not available; use the parent ./Cinter publish command." >&2; exit 1; }
    exec bash "$target" "$@"
    ;;
  help|-h|--help) usage ;;
  *) echo "Unknown command: $cmd" >&2; usage; exit 2 ;;
esac
