#!/usr/bin/env bash
# DISPATCHER -- main command-handling logic. Entry launcher sets repository root.
#
# Ownership: CinterForge lifecycle orchestration (migrated from Cinter).
# Do not put command logic into the root entry point. Paths must be anchored to
# the launcher-provided repository root (never the current working directory).
# Arguments and process exit status are forwarded without rewriting.

set -euo pipefail

# Beta 1 owner cutover: no legacy global data/asset producer dispatch.
for legacy in "$@"; do
  case "$legacy" in
    --update-data|--update_data|--update-assets|--update_assets|--update-rags|--update_rags|--update-registry|--update_registry|--update-cinter|--update_cinter)
      echo "[Cinter] RETIRED: $legacy. Use CinterForgePlugins ./Cinter <setup|build|stage|test> plugins; WebApp IFPlayer lifecycle; Converter ./CC; or CFOS ./CFOS models." >&2
      exit 64 ;;
  esac
done

# The native Desktop exposes ./Cinter. This independently maintained Server
# checkout implements the command lifecycle and owns its Python backend,
# recipes, data production, tests and publishing. No parent monorepo or
# nested CinterForgeServer directory is assumed.
# All paths resolve from CINTER_REPO_ROOT or the sibling workspace.

SCRIPT_DIR="${CINTER_REPO_ROOT:?Cinter launcher must supply repository root}"
CINTER_SERVER_ROOT="${CINTER_SERVER_ROOT:-$(dirname "$SCRIPT_DIR")/CinterForgeServer}"
CINTER_WEBAPP_ROOT="${CINTER_WEBAPP_ROOT:-$(dirname "$SCRIPT_DIR")/CinterForgeWebApp}"
CINTER_DESKTOP_ROOT="${CINTER_DESKTOP_ROOT:-$(dirname "$SCRIPT_DIR")/CinterForgeSteam}"
# The generic ServerSDK is a platform-neutral source distribution.
if [[ $# -eq 2 && "$2" == serversdk && ( "$1" == build || "$1" == stage ) ]]; then
  exec python3 -B "$SCRIPT_DIR/cf/build_cinterforge/runtime/server_sdk.py" "$1"
fi
# Read-only local dependency status; no provisioning or build side effects.
if [[ "$#" -eq 2 && "$1" == status && "$2" == hosting ]]; then
  cd "$CINTER_SERVER_ROOT"
  exec python3 -B -c 'from cf.build_cinterforge.runtime.developer_runtime_bundle import verify_hosting_status; verify_hosting_status()'
fi
# Server owns its own platform lifecycle. Route before legacy suite delegation.
case "${1:-}" in
  setup|build|stage|test|all|publish)
    case "${2:-}" in
      mac|win|linux|all|runtimeenv)
        # Always execute this checkout's lifecycle, even when invoked from a
        # sibling repository or a directory containing another cf package.
        cd "$CINTER_SERVER_ROOT"
        exec python3 -B -c '
import os, sys
from pathlib import Path
root = Path(os.environ["CINTER_SERVER_ROOT"]).resolve()
sys.path.insert(0, str(root))
from cf.build_cinterforge.runtime import developer_runtime_bundle as lifecycle
source = Path(lifecycle.__file__).resolve()
expected = root / "cf/build_cinterforge/runtime/developer_runtime_bundle.py"
if source != expected:
    raise SystemExit(f"[Cinter] Wrong lifecycle module: {source}; expected {expected}")
print(f"[Cinter] Lifecycle source: {source}", flush=True)
sys.exit(lifecycle.server_lifecycle(sys.argv[1:]))
' "$@" ;;
    esac ;;
esac
case "${2:-}" in
  runtime|environment-bases)
    echo 'Retired Server target. Use ./Cinter <setup|build|stage|test|all> <mac|win|linux|all> [publish <channel>].' >&2
    exit 64 ;;
esac
# All Creative Suite applications are now built by CFOS, not Server.
# Preserve the public ./Cinter interface while delegating before any Server
# lifecycle code creates build outputs or rewrites a recipe.
if [[ $# -ge 3 && "${2:-}" != 'cinterforge-os' ]]; then
  case "${1:-}" in setup|build|stage|test|publish|inspect|all)
    case "${3:-}" in mac|linux|win)
      exec bash "$(dirname "$CINTER_SERVER_ROOT")/CinterForgeOS/CFOS" "$@" ;;
    esac ;;
  esac
fi
[[ -d "$CINTER_SERVER_ROOT/cf" ]] || { echo "ERROR: sibling CinterForgeServer missing: $CINTER_SERVER_ROOT" >&2; exit 1; }
[[ -d "$CINTER_WEBAPP_ROOT" ]] || { echo "ERROR: sibling CinterForgeWebApp missing: $CINTER_WEBAPP_ROOT" >&2; exit 1; }
# Use the same central workspace/Builds resolver as Python Setup and Build.
# In particular, a checkout nested under a legacy wrapper must not redirect
# generated outputs into that wrapper's own Builds directory.
CINTER_BUILDS_ROOT="$(PYTHONPATH="$CINTER_SERVER_ROOT${PYTHONPATH:+:$PYTHONPATH}" \
  python3 -c 'from cf.io.CinterIO import cinterforgeBuildsRootPath; print(cinterforgeBuildsRootPath())')"
export CINTER_BUILDS_ROOT

# Resolve the installed Steam product through the SAME Creative Suite resolver
# used by Stage and Test. Works with registered external Steam libraries.
cinter_product_root() {
  local suite="$(dirname "$CINTER_SERVER_ROOT")/CinterForgeOS/build/creativeSuite"
  local root
  root="$(python3 "$suite/lifecycle.py" resolve-steamapps cfaudio mac)" || return $?
  printf '%s/common/CinterForge\n' "$root"
}

# The only Ubuntu readiness owner is the sibling CFOS Linux Test receipt.
# Never create or repair the image as a hidden side effect of another product.
cinter_require_ubuntu() {
  local os_entry="$(dirname "$SCRIPT_DIR")/CinterForgeOS/CFOS"
  [[ -f "$os_entry" ]] || { echo "ERROR: CFOS Linux prerequisite is missing: $os_entry" >&2; return 1; }
  # CFOS is the only owner of Ubuntu readiness. Use its public CLI; do not
  # import its private Python build implementation into Cinter's dispatcher.
  python3 -u "$(dirname "$SCRIPT_DIR")/CinterForgeOS/build/linux/ubuntu_pipeline.py" verify \
    --repo-root "$(dirname "$SCRIPT_DIR")/CinterForgeOS" --configuration Release || {
    echo 'ERROR: CFOS Ubuntu Release must complete Build → Stage → Test before application lifecycle operations.' >&2
    return 1
  }
}

# OS is a managed sibling product. Aggregate phases delegate once per supported
# platform. Never discover it through the Creative Suite adapter directory.
cinter_cfos() {
  local phase="$1" target="$2" configuration="$3" platform
  local os_entry="$(dirname "$SCRIPT_DIR")/CinterForgeOS/CFOS"
  local -a options=()
  [[ "${4:-}" != '--dry-run' ]] || options+=(--dry-run)
  [[ -f "$os_entry" ]] || { echo "ERROR: missing CinterForgeOS/CFOS: $os_entry" >&2; return 1; }
  for platform in mac linux; do
    if [[ "$target" == all || "$target" == "$platform" ]]; then
      if [[ "$phase" == build && "$platform" == linux ]]; then
        # Linux is a pre-built and TESTED prerequisite, not an implicit rebuild
        # in the middle of an aggregate application Build. Rebuilding it here
        # would invalidate the receipt needed by all later applications.
        if [[ "${4:-}" == '--dry-run' ]]; then
          echo '[Cinter build] DRY RUN: require already-tested CFOS Ubuntu Release'
        else
          cinter_require_ubuntu || return $?
          echo '[Cinter build] Reusing already-verified CFOS Ubuntu Linux Release'
        fi
        continue
      fi
      local os_configuration="$configuration"
      # There is one shipping Ubuntu Release image, also for Debug app tests.
      [[ "$platform" == linux ]] && os_configuration=Release
      echo "[Cinter $phase] CFOS $platform $os_configuration"
      bash "$os_entry" "$phase" cinterforge-os "$platform" "$os_configuration" "${options[@]}" || return $?
    fi
  done
}

# Native publisher reference baseline; never invokes the Linux build lifecycle.
if [[ "${1:-}" == "baseline" ]]; then
  if [[ $# -ne 2 || "${2:-}" != "mac" ]]; then
    echo 'Usage: ./Cinter baseline mac (Linux and Wine baselines run inside CinterForgeOS Konsole)' >&2
    exit 2
  fi
  baseline_script="$(dirname "$CINTER_SERVER_ROOT")/CinterForgeOS/build/creativeSuite/shared/mac/environment_baseline.py"
  echo "[Cinter baseline] Collector: $baseline_script (macOS SHA-256 / schema v2)"
  exec python3 "$baseline_script"
fi

# Stream every Cinter invocation to the terminal and a persistent, operation-owned log.
# Initialize before dispatch so nested builds, installers, and failures are captured.
# tee is deliberately attached to stdout and stderr, not a buffered output collector.
if [[ "${CINTER_HOPE_PROGRESS_ACTIVE:-0}" != "1" ]]; then
  export CINTER_HOPE_PROGRESS_ACTIVE=1
  export PYTHONUNBUFFERED=1
  operation="${1:-help}"
  application="${2:-}"
  platform="${3:-}"
  if [[ "$operation" == "inspect" || ( "$operation" == "stage" && "${4:-}" == "Inspect" ) ]]; then
    # Inspection transcripts are global diagnostic outputs, not versioned
    # build logs; use the same stable name on each repeat invocation.
    log_directory="$CINTER_BUILDS_ROOT/CreativeSuite/Logs"
    log_name="inspection"
    [[ "$operation" == "stage" ]] && log_name+="-${application}-${platform}"
    [[ "$operation" == "inspect" && -n "$application" ]] && log_name+="-${application}"
  else
  case "$operation" in
    build|stage|test|remove|publish|inspect)
      if [[ -n "$application" && "$application" != -* && -n "$platform" ]]; then
        case "$platform" in mac|win|linux|windows|macos)
          # Keep every application operation log with its selected version.
          # This is resolved before dispatch; Build may later select New.
          product_root="$CINTER_BUILDS_ROOT/CreativeSuite/Built/${application}/${platform}"
          version="2026"
          if [[ -s "$product_root/CURRENT_VERSION" ]]; then
            IFS= read -r version < "$product_root/CURRENT_VERSION"
          fi
          if [[ ! "$version" =~ ^[0-9]{4}(\.[0-9]{1,2}){0,2}(\.[0-9]+)*$ ]]; then
            echo "ERROR: Invalid product version marker: $version" >&2
            exit 2
          fi
          log_directory="$product_root/$version/Logs" ;;
          *)
            if [[ "$application" == "web" || "$application" == "assets" || "$application" == "builds" || "$operation" == "publish" ]]; then
              log_directory="$CINTER_BUILDS_ROOT/Logs/Cinter"
            else
              log_directory="$CINTER_BUILDS_ROOT/CreativeSuite/Logs"
            fi ;;
        esac
      elif [[ "$application" == "web" || "$application" == "assets" || "$application" == "builds" || "$operation" == "publish" ]]; then
        # The website and static-asset publisher are not Creative Suite apps.
        log_directory="$CINTER_BUILDS_ROOT/Logs/Cinter"
      else
        log_directory="$CINTER_BUILDS_ROOT/CreativeSuite/Logs"
      fi
      ;;
    setup|update) log_directory="$CINTER_BUILDS_ROOT/Logs/UpdateData" ;;
    steam-publish) log_directory="$CINTER_BUILDS_ROOT/Logs/SteamPipe" ;;
    *) log_directory="$CINTER_BUILDS_ROOT/Logs/Cinter" ;;
  esac
  fi
  mkdir -p "$log_directory"
  if [[ "$log_directory" == */Built/*/*/Logs ]]; then
    # One current log per operation and installed version. Never accumulate runs.
    # Remove legacy timestamped logs from before this naming convention.
    shopt -s nullglob
    for old_log in "$log_directory/${operation}-"*.log; do
      rm -f -- "$old_log"
    done
    shopt -u nullglob
    log_file="$log_directory/${operation}-${version}.log"
    exec > >(tee "$log_file") 2>&1
  elif [[ "$operation" == "setup" ]]; then
    # Setup diagnostics are replaced on each run rather than accumulating.
    shopt -s nullglob
    for old_log in "$log_directory/setup-"*.log; do
      rm -f -- "$old_log"
    done
    shopt -u nullglob
    log_file="$log_directory/setup.log"
    exec > >(tee "$log_file") 2>&1
  else
    # A repeat of the same command replaces its log; no timestamp or PID files.
    # Keep distinct scopes (e.g. build web, publish web dev) independently named.
    log_name="${log_name:-$operation}"
    if [[ "$log_name" == "$operation" && "$application" =~ ^[A-Za-z0-9][A-Za-z0-9_-]*$ ]]; then
      log_name+="-${application}"
    fi
    if [[ "$log_name" == "$operation" || "$log_name" == "${operation}-${application}" ]]; then
      if [[ "$platform" =~ ^[A-Za-z0-9][A-Za-z0-9_-]*$ ]]; then
        log_name+="-${platform}"
      fi
    fi
    log_file="$log_directory/${log_name}.log"
    exec > >(tee "$log_file") 2>&1
  fi
  printf '[Cinter progress] command:'
  printf ' %q' "$0" "$@"
  printf '\n[Cinter progress] log: %s\n' "$log_file"
fi

# The local website and its Python API are a single supervised development
# session. All paths are resolved from the repo/Builds roots above; no global
# services, port forwarding, or standalone support scripts are installed.
cinter_web_pid_file="$CINTER_BUILDS_ROOT/Logs/Cinter/local-web.pids"

cinter_web_pid_matches() {
  local pid="$1" expected="$2" description
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  description="$(ps -p "$pid" -o command= 2>/dev/null || true)"
  [[ -n "$description" && "$description" == *"$expected"* ]]
}

cinter_stop_local_web() {
  local controller="" api="" hugo_pid="" key value
  if [[ ! -f "$cinter_web_pid_file" ]]; then
    echo '[Cinter stop web] No managed local servers are running.'
    return 0
  fi
  while IFS='=' read -r key value; do
    case "$key" in
      controller) controller="$value" ;;
      api) api="$value" ;;
      hugo) hugo_pid="$value" ;;
    esac
  done < "$cinter_web_pid_file"
  # Never kill unowned services (especially an independently running Desktop
  # backend on 20380), even if a stale PID file points to their process IDs.
  if cinter_web_pid_matches "$api" 'CinterRuntime.py'; then kill -TERM "$api" 2>/dev/null || true; fi
  if cinter_web_pid_matches "$hugo_pid" 'hugo server'; then kill -TERM "$hugo_pid" 2>/dev/null || true; fi
  if [[ "$controller" != "$$" ]] && cinter_web_pid_matches "$controller" 'Cinter.lifecycle.sh serve web'; then
    kill -TERM "$controller" 2>/dev/null || true
  fi
  rm -f -- "$cinter_web_pid_file"
  echo '[Cinter stop web] Managed servers stopped; port 20380 is available for Desktop.'
}

cinter_build_web() {
  local hugo_bin
  hugo_bin="${HUGO_BIN:-$(command -v hugo || true)}"
  [[ -n "$hugo_bin" ]] || { echo 'ERROR: Hugo is required to build the CinterForge WebApp.' >&2; return 1; }
  # CFOS owns the Session console used by both its Swift WebView and IFPlayer.
  # Sync only the verified built product, never a separately maintained copy.
  local cfos_session="$SCRIPT_DIR/../CinterForgeOS/scripts/session_console.py"
  [[ -f "$cfos_session" ]] || { echo 'ERROR: CFOS Session producer missing; build CinterForgeOS first.' >&2; return 1; }
  python3 "$cfos_session" sync-web --repo-root "$SCRIPT_DIR/../CinterForgeOS" \
    --webapp "$CINTER_WEBAPP_ROOT" || return 1
  # WebApp owns its minimal HTTP/API runtime; it is packaged separately
  # from the complete Python Server and never enters Hugo's public static tree.
  local web_runtime="$CINTER_WEBAPP_ROOT/runtime/package.py"
  [[ -f "$web_runtime" ]] || { echo 'ERROR: WebApp runtime packager missing.' >&2; return 1; }
  echo '[Cinter build web] Building CinterForge WebApp with Hugo...'
  "$hugo_bin" --source "$CINTER_WEBAPP_ROOT" --environment production \
    --destination "$CINTER_BUILDS_ROOT/websites/dev"
  [[ -s "$CINTER_BUILDS_ROOT/websites/dev/index.html" ]] || {
    echo 'ERROR: WebApp Hugo build did not produce Builds/websites/dev/index.html' >&2; return 1;
  }
  # Check the rendered HTML against the staged tree. The website includes this
  # tree at /websites/dev/; broken URLs must fail during Build, not on launch.
  python3 - "$CINTER_BUILDS_ROOT/websites/dev" <<'PYASSETS'
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit
import sys

root = Path(sys.argv[1]).resolve()
class References(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []
    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        if tag == 'script' and props.get('src'):
            self.urls.append(props['src'])
        if tag == 'link' and 'stylesheet' in props.get('rel', '').split() and props.get('href'):
            self.urls.append(props['href'])

parsed = References()
parsed.feed((root / 'index.html').read_text(encoding='utf-8-sig'))
missing = []
css = scripts = 0
for reference in parsed.urls:
    url = urlsplit(urljoin('https://local.invalid/websites/dev/', reference))
    if url.netloc != 'local.invalid':
        continue  # Externally hosted libraries are not Build outputs.
    prefix = '/websites/dev/'
    if not url.path.startswith(prefix):
        missing.append(f'{reference} (outside {prefix})')
        continue
    relative = unquote(url.path[len(prefix):])
    file = (root / relative).resolve()
    if not file.is_relative_to(root) or not file.is_file():
        missing.append(reference)
    css += int(url.path.endswith('.css'))
    scripts += int(url.path.endswith('.js'))
if not css or not scripts:
    missing.append('WebApp CSS/JS resource pipeline produced no references')
if missing:
    print('[Cinter build web] Missing or invalid staged CSS/JS references:', file=sys.stderr)
    for reference in missing[:30]:
        print('  ' + reference, file=sys.stderr)
    if len(missing) > 30:
        print(f'  ... and {len(missing)-30} more', file=sys.stderr)
    sys.exit(1)
print(f'[Cinter build web] Verified {css} stylesheet(s) and {scripts} JavaScript reference(s).')
PYASSETS
  # The WebApp owns its mini-server, and Code/Voxel/Converter are embedded
  # in one Hugo site while retaining independent versioned ZIP packages.
  python3 "$CINTER_WEBAPP_ROOT/tools/build_integrated_webapps.py" \
    --repo-root "$CINTER_WEBAPP_ROOT" --builds "$CINTER_BUILDS_ROOT" || return 1
  python3 "$web_runtime" build --repo-root "$CINTER_WEBAPP_ROOT" \
    --builds "$CINTER_BUILDS_ROOT" || return 1
  echo '[Cinter build web] Ready: standalone Builds/WebApps/CinterForgeWebApp/2026 and versioned component ZIPs.'
  echo '[Cinter build web] Preview: Hugo at localhost:1313 and Python at localhost:20380.'
}

cinter_serve_local_web() {
  local runtime="$CINTER_BUILDS_ROOT/WebApps/CinterForgeWebApp/2026/runtime/CinterRuntime.py"
  local website="$SCRIPT_DIR/../CinterForgeWebSite"
  local catalog="$CINTER_BUILDS_ROOT/Intermediates/Reports/Builds/BUILDS_CATALOG.json"
  local api_pid="" hugo_pid="" attempt
  [[ -f "$website/config/_default/config.toml" ]] || {
    echo "ERROR: Missing sibling website checkout: $website" >&2; return 1;
  }
  command -v hugo >/dev/null || { echo 'ERROR: Hugo is not installed.' >&2; return 1; }
  command -v curl >/dev/null || { echo 'ERROR: curl is not installed.' >&2; return 1; }
  # Check bindability instead of terminating whichever process occupies a
  # port; the Desktop app may legitimately own 20380 already.
  python3 - <<'PYPORTS'
import socket
for port in (20380, 1313):
    with socket.socket() as s:
        # Allow immediate restart after Stop while old HTTP connections are in
        # TCP TIME_WAIT; a genuinely listening server still blocks the bind.
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError as exc:
            raise SystemExit(f"ERROR: Port {port} is already in use: {exc}")
PYPORTS
  mkdir -p -- "$(dirname "$cinter_web_pid_file")"
  if [[ -f "$cinter_web_pid_file" ]]; then
    echo "ERROR: Managed session state already exists: $cinter_web_pid_file" >&2
    echo 'Run ./Cinter stop web before starting another session.' >&2
    return 1
  fi
  # Always rebuild the WebApp Hugo site before starting the main website Hugo
  # server. Its mount reflects this generated tree, not the authored WebApp.
  cinter_build_web || return $?
  if [[ ! -s "$catalog" ]]; then
    echo '[Cinter serve web] No Builds catalog yet; data previews may be empty until an explicit inventory refresh.'
  fi
  cinter_web_cleanup() {
    [[ -n "$api_pid" ]] && kill -TERM "$api_pid" 2>/dev/null || true
    [[ -n "$hugo_pid" ]] && kill -TERM "$hugo_pid" 2>/dev/null || true
    if [[ -f "$cinter_web_pid_file" ]] && grep -qx "controller=$$" "$cinter_web_pid_file"; then
      rm -f -- "$cinter_web_pid_file"
    fi
  }
  trap 'exit 143' INT TERM
  trap 'cinter_web_cleanup' EXIT
  echo '[Cinter serve web] Starting local Python API and Hugo website...'
  python3 -u "$runtime" --builds "$CINTER_BUILDS_ROOT" --port 20380 --host 127.0.0.1 &
  api_pid=$!
  hugo server --source "$website" --environment development --port 1313 --bind 127.0.0.1 &
  hugo_pid=$!
  { printf 'controller=%s\napi=%s\nhugo=%s\n' "$$" "$api_pid" "$hugo_pid"; } > "$cinter_web_pid_file"
  for ((attempt=0; attempt<90; attempt++)); do
    if ! kill -0 "$api_pid" 2>/dev/null || ! kill -0 "$hugo_pid" 2>/dev/null; then
      echo 'ERROR: A local server exited before readiness; see server output above.' >&2
      return 1
    fi
    if curl -fsS --max-time 1 'http://127.0.0.1:20380/api?resource=health' >/dev/null 2>&1 &&
       curl -fsS --max-time 1 'http://127.0.0.1:1313/products/cinterforge-desktop/' >/dev/null 2>&1; then
      echo '[Cinter serve web] Ready: http://127.0.0.1:1313/products/cinterforge-desktop/ (API 127.0.0.1:20380)'
      while kill -0 "$api_pid" 2>/dev/null && kill -0 "$hugo_pid" 2>/dev/null; do sleep 1; done
      echo 'ERROR: A local server exited; shutting down the companion server.' >&2
      return 1
    fi
    sleep 1
  done
  echo 'ERROR: Local servers did not become ready.' >&2
  return 1
}

if [[ "${1:-}" == 'serve' || "${1:-}" == 'stop' ]]; then
  if [[ $# -ne 2 || "${2:-}" != 'web' ]]; then
    echo 'Usage: ./Cinter <serve|stop> web' >&2
    exit 2
  fi
  if [[ "$1" == 'stop' ]]; then
    cinter_stop_local_web
    exit 0
  fi
  cinter_serve_local_web
  exit $?
fi

# Generated output must never live inside the Cinter source checkout.
# This cleanup is explicit because the directory may contain old, unique artifacts.
if [[ "${1:-}" == "cleanup-builds" ]]; then
  shift
  exec python3 -u "$(dirname "$CINTER_SERVER_ROOT")/CinterForgeOS/build/creativeSuite/shared/cleanup_inrepo_builds.py" "$SCRIPT_DIR" "$@"
fi

# CFOS owns all maintained source acquisitions. Cinter's historical commands
# forward only; no clone/fork implementation is duplicated in this repository.
if [[ "${1:-}" == "fork" || "${1:-}" == "clone" ]]; then
  source_action="$1"
  shift
  cfos="$SCRIPT_DIR/../CinterForgeOS/CFOS"
  [[ -f "$cfos" ]] || { echo 'ERROR: CinterForgeOS sibling source is required for fork/clone.' >&2; exit 1; }
  exec bash "$cfos" "$source_action" "$@"
fi

# Application-specific toolchain setup is distinct from product/runtime setup.
# The Creative Suite CSV supplies the application inventory and upstream URLs.
if [[ "${1:-}" == "setup" && $# -ge 3 ]]; then
  case "${3:-}" in
    mac|macos|linux|win|windows|all)
      shift
      exec python3 -u "$(dirname "$CINTER_SERVER_ROOT")/CinterForgeOS/build/creativeSuite/shared/build/setup_toolchain.py" "$@"
      ;;
  esac
fi

# Upload an existing repository package to the current ChatGPT Classic conversation.
# This branch must run before normal setup/config checks.
if [[ "${1:-}" == "--chatgpt" ]]; then
  shift
  CHATGPT_PYTHON="$CINTER_BUILDS_ROOT/cinterenv/bin/python"
  CHATGPT_UPLOADER="$CINTER_SERVER_ROOT/cf/dispatch/upload.py"
  if [[ ! -x "$CHATGPT_PYTHON" ]]; then
    echo "ERROR: Python environment missing: $CHATGPT_PYTHON" >&2
    exit 1
  fi
  if [[ ! -f "$CHATGPT_UPLOADER" ]]; then
    echo "ERROR: ChatGPT uploader missing: $CHATGPT_UPLOADER" >&2
    exit 1
  fi
  cd "$SCRIPT_DIR"
  exec "$CHATGPT_PYTHON" -u "$CHATGPT_UPLOADER" "$@"
fi
ROOT_DIR="${ROOT_DIR:-$SCRIPT_DIR}"
CONFIG_PATH="${CINTERFORGE_CONFIG_JSON:-$HOME/dev/config.json}"
if [[ ! -f "$CONFIG_PATH" && -f "$HOME/cfdev/config.json" ]]; then
  CONFIG_PATH="$HOME/cfdev/config.json"
fi


usage() {
  cat <<'USAGE'
Usage:
  ./Cinter <setup|update|build|stage|test|inspect|remove|publish|steam-publish|run|ifplayer|play|fork|clone> [args...]
  ./Cinter --chatgpt [--start N] [--repackage]

Internal setup examples:
  ./Cinter setup
  ./Cinter fork --dry-run                 # inspect CinterForge/CinterForgeOS fork
  ./Cinter fork                           # fork fxgl/steamac into CinterForge
  ./Cinter fork cfaudio --dry-run          # inspect local CinterForge Audio source
  ./Cinter fork cfaudio                    # fork upstream into CinterForge
  ./Cinter fork all --dry-run            # check all CSV source repos, no changes
  ./Cinter fork all                      # fork missing GitHub repos only
  ./Cinter clone cfaudio                   # forwards to CFOS-owned source clone implementation
  ./Cinter clone CinterForgeOS                  # clone CinterForge/CinterForgeOS into ../CinterForgeOS
  ./Cinter setup all all --dry-run        # report evidence-backed toolchain versions per app/platform
  ./Cinter setup --preflight
  ./Cinter setup --update-registry
  ./Cinter setup --update-rags
  ./Cinter setup --update-data
  ./Cinter setup --nuclear               # reset disposable Debug runtime, then reinstall
  ./Cinter setup --nuclear --dryrun      # inspect all Builds; no deletion or setup
  ./Cinter setup --nuclear-registry --confirm-registry-delete  # delete Registry only
  ./Cinter ifplayer [<title-id>|list|frobozz]
  ./Cinter play <title-id>
  ./Cinter craftmaster serve <world.mcworld>
  ./Cinter build cfaudio win           # Windows cross-build and produce a distributable ZIP
  ./Cinter stage cfaudio win           # Extract completed ZIP, install to Steam, create launcher
  ./Cinter stage all all             # Stage existing builds for all adapters
  ./Cinter build cinterforge Debug   # CinterForge app build
  ./Cinter test cfaudio linux headless # installed Linux smoke test

Notes:
  - Registry/USD/Cloudflare product sync is owned by this Cinter wrapper.
  - The nested CinterForge ./Cinter setup stays standalone and does not perform
    product registry/USD/Cloudflare staging.
USAGE
}

require_internal_config() {
  if [[ -f "$CONFIG_PATH" ]]; then
    return 0
  fi

  cat >&2 <<MSG

ERROR: Missing internal CinterForge config file:
  $CONFIG_PATH

This internal Cinter/CinterForge product setup requires ~/dev/config.json or ~/cfdev/config.json.
External/open-source CinterForge contributors should run setup from the CinterForge repo instead:
  cd CinterForge
  ./Cinter setup

Request the internal config from the CinterForge Repo Admin, then run this command again.

MSG
  exit 1
}

contains_arg() {
  local needle="$1"
  shift || true
  local arg
  for arg in "$@"; do
    if [[ "$arg" == "$needle" ]]; then
      return 0
    fi
  done
  return 1
}

ensure_node_dev() {
  # Blockbench is built from source in developer checkouts, so Node is a
  # developer/build-time dependency.  End-user distributions ship the built
  # Blockbench web runtime and must not need Node.
  local node_major=0
  if command -v node >/dev/null 2>&1; then
    node_major="$(node -p "Number(process.versions.node.split('.')[0])" 2>/dev/null || printf '0')"
  fi

  if [[ "$node_major" =~ ^[0-9]+$ ]] && (( node_major >= 20 )) && command -v npm >/dev/null 2>&1; then
    echo "[Cinter setup] Node ready: $(node --version) ($(command -v node))"
    return 0
  fi

  # The extensionless Cinter launcher is also used from Git Bash on Windows.
  # Homebrew provisioning belongs only to the macOS developer path.
  if [[ "$(uname -s 2>/dev/null || true)" != "Darwin" ]]; then
    echo "ERROR: Blockbench development requires Node.js 20+ and npm." >&2
    echo "Install Node.js 20+ for this platform, then rerun Cinter." >&2
    return 1
  fi

  if ! command -v brew >/dev/null 2>&1; then
    echo "ERROR: Blockbench development requires Node.js 20+, but Homebrew is not installed." >&2
    echo "Install Homebrew, then rerun Cinter; Cinter will install node@20 automatically." >&2
    return 1
  fi

  echo "[Cinter setup] Node.js 20+ not found; installing Homebrew node@20 for Blockbench..."
  brew install node@20

  local node_prefix
  node_prefix="$(brew --prefix node@20)"
  export PATH="$node_prefix/bin:$PATH"
  hash -r 2>/dev/null || true

  if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
    echo "ERROR: Homebrew installed node@20 but node/npm are still not available on PATH." >&2
    echo "Expected binaries under: $node_prefix/bin" >&2
    return 1
  fi

  node_major="$(node -p "Number(process.versions.node.split('.')[0])" 2>/dev/null || printf '0')"
  if [[ ! "$node_major" =~ ^[0-9]+$ ]] || (( node_major < 20 )); then
    echo "ERROR: Blockbench requires Node.js 20+; found $(node --version)." >&2
    return 1
  fi

  echo "[Cinter setup] Node ready: $(node --version) ($(command -v node))"
  echo "[Cinter setup] npm ready:  $(npm --version) ($(command -v npm))"
}

build_cinter_args() {
  local out=()
  local arg
  for arg in "$@"; do
    case "$arg" in
      registry|--registry|--force-registry)
        out+=(--update-registry)
        ;;
      --nuclear|--nuclear-registry|--confirm-registry-delete|--dryrun|--migrate|--skip-registry|--skip-models)
        ;;
      *)
        out+=("$arg")
        ;;
    esac
  done
  printf '%s\0' "${out[@]}"
}


run_product_asset_publish_syncs() {
  # USDZ and Examples source publishing are implemented in shared Python so the
  # macOS and Windows wrappers stay thin and the detailed behavior is testable.
  if [[ "${HOPE_SETUP_SKIP_PRODUCT_ASSET_PUBLISH:-0}" == "1" ]]; then
    echo "[Cinter setup] Skipping product asset publish because HOPE_SETUP_SKIP_PRODUCT_ASSET_PUBLISH=1"
    return 0
  fi

  local cinter_root="$ROOT_DIR"
  local cinter_server="${CINTER_SERVER_ROOT}"
  local asset_sync_script="${cinter_server}/cf/build_cinterforge/orchestration/product_asset_sync.py"
  local venv_python="${CINTER_BUILDS_ROOT}/cinterenv/bin/python"

  if [[ ! -f "$asset_sync_script" ]]; then
    echo "[Cinter setup] Product asset sync script not found; skipping publish syncs: $asset_sync_script"
    return 0
  fi
  if [[ ! -x "$venv_python" ]]; then
    echo "[Cinter setup] CinterForge venv python not found; skipping product asset publish syncs: $venv_python"
    return 0
  fi

  require_internal_config

  local publish_args=(
    publish
    --repo-root "$cinter_root"
    --cinter-root "$SCRIPT_DIR"
    --config "$CONFIG_PATH"
  )

  "$venv_python" "$asset_sync_script" "${publish_args[@]}" || {
    echo "[Cinter setup] WARNING: product asset publish sync failed; continuing."
  }
}


publish_interactive_fiction_product_bundles() {
  # Keep the Cinter launcher thin: IF-specific validation, packaging, platform
  # naming, and CDN layout belong to the build_cinterforge product publisher.
  local cinter_root="$ROOT_DIR"
  local publisher="${CINTER_SERVER_ROOT}/cf/build_cinterforge/interactiveFiction/publish_interactive_fiction.py"
  local venv_python="${CINTER_BUILDS_ROOT}/cinterenv/bin/python"

  if [[ ! -x "$venv_python" ]]; then
    echo "ERROR: CinterForge venv python not found: $venv_python" >&2
    return 1
  fi
  if [[ ! -f "$publisher" ]]; then
    echo "ERROR: Interactive Fiction publisher not found: $publisher" >&2
    return 1
  fi

  "$venv_python" "$publisher" \
    --repo-root "$cinter_root" \
    --config "$CONFIG_PATH"
}


run_artwork_publish() {
  # Publish only the last locally finalized Update Artwork outputs. This command
  # never regenerates artwork; it uploads exactly what app-finalize left behind.
  require_internal_config

  local cinter_root="$ROOT_DIR"
  local script_root="${CINTER_SERVER_ROOT}/cf/build_cinterforge"
  local venv_python="${CINTER_BUILDS_ROOT}/cinterenv/bin/python"
  local product_sync="${script_root}/orchestration/product_asset_sync.py"
  local cloudflare_sync="${script_root}/publishing/cloudflare_r2_sync.py"
  local pack_masters="${CINTER_BUILDS_ROOT}/Intermediates/DLC/PackMasters"
  local mod_masters="${CINTER_BUILDS_ROOT}/Intermediates/DLC/MODMasters"
  local provider="${CINTERFORGE_PACKS_CLOUDFLARE_PROVIDER:-cloudflare_r2_usdz}"
  local prefix="${CINTERFORGE_PACKS_CLOUDFLARE_PREFIX:-packs}"

  if [[ ! -x "$venv_python" ]]; then
    echo "ERROR: CinterForge venv python not found: $venv_python" >&2
    return 1
  fi
  if [[ ! -f "$product_sync" || ! -f "$cloudflare_sync" ]]; then
    echo "ERROR: Cloudflare publish tools are missing from the reorganized build_cinterforge tree: $script_root" >&2
    return 1
  fi
  if [[ ! -d "$pack_masters" || ! -d "$mod_masters" ]]; then
    echo "ERROR: Finalized artwork folders are missing. Run Update Artwork locally first." >&2
    echo "  Pack masters: $pack_masters" >&2
    echo "  MOD masters:  $mod_masters" >&2
    return 1
  fi

  export CINTERFORGE_CLOUDFLARE_UPLOADS_ALLOWED=1
  export CINTERFORGE_SETUP_DISABLE_UPLOADS=0
  export CINTERFORGE_ALLOW_PACK_MODEL_PAYLOAD_SYNC=1

  echo "[Cinter publish] Uploading last finalized Pack payload cards..."
  "$venv_python" "$product_sync" publish \
    --repo-root "$cinter_root" \
    --cinter-root "$SCRIPT_DIR" \
    --config "$CONFIG_PATH" \
    --skip-usdz \
    --skip-examples \
    --allow-upload

  echo "[Cinter publish] Uploading last finalized Pack master artwork..."
  "$venv_python" "$cloudflare_sync" upload-sync \
    --config "$CONFIG_PATH" \
    --provider "$provider" \
    --prefix "${prefix#/}" \
    --local "$pack_masters" \
    --extension .jpg \
    --preserve-remote-subprefix MODS \
    --allow-upload

  echo "[Cinter publish] Uploading last finalized MOD master artwork..."
  "$venv_python" "$cloudflare_sync" upload-sync \
    --config "$CONFIG_PATH" \
    --provider "$provider" \
    --prefix "${prefix#/}/MODS" \
    --local "$mod_masters" \
    --extension .jpg \
    --allow-upload

  publish_interactive_fiction_product_bundles

  echo "[Cinter publish] Complete. Artwork was not regenerated; product publishers completed."
}

run_product_download_syncs() {
  # Registry, USDZ, and Examples runtime downloads are implemented in shared
  # Python so the top-level wrapper only owns orchestration.
  if [[ "${HOPE_SETUP_SKIP_CLOUDFLARE_DOWNLOADS:-0}" == "1" ]]; then
    echo "[Cinter setup] Skipping Cloudflare download syncs because HOPE_SETUP_SKIP_CLOUDFLARE_DOWNLOADS=1"
    return 0
  fi

  local cinter_root="$ROOT_DIR"
  local cinter_server="${CINTER_SERVER_ROOT}"
  local asset_sync_script="${cinter_server}/cf/build_cinterforge/orchestration/product_asset_sync.py"
  local venv_python="${CINTER_BUILDS_ROOT}/cinterenv/bin/python"

  if [[ ! -f "$asset_sync_script" ]]; then
    echo "[Cinter setup] Product asset sync script not found; skipping download syncs: $asset_sync_script"
    return 0
  fi
  if [[ ! -x "$venv_python" ]]; then
    echo "[Cinter setup] CinterForge venv python not found; skipping product asset download syncs: $venv_python"
    return 0
  fi

  require_internal_config

  "$venv_python" "$asset_sync_script" download \
    --repo-root "$cinter_root" \
    --cinter-root "$SCRIPT_DIR" \
    --config "$CONFIG_PATH" || {
      echo "ERROR: Cinter product asset download failed. Generated product RAGs were not safely restored." >&2
      return 1
    }
}

run_setup_registry_artifacts() {
  local registry_requested="${1:-0}"
  local force_registry="${2:-0}"

  if [[ "$registry_requested" != "1" && "$force_registry" != "1" ]]; then
    echo "[Cinter setup] Registry generation not requested. Use './Cinter setup registry' to generate/upload registry artifacts."
    return 0
  fi

  if [[ "${HOPE_SETUP_SKIP_REGISTRY:-0}" == "1" ]]; then
    echo "[Cinter setup] Skipping registry artifact generation because HOPE_SETUP_SKIP_REGISTRY=1"
    return 0
  fi

  require_internal_config

  local cinter_root="$SCRIPT_DIR"
  local cinter_root="$ROOT_DIR"
  local cinter_server="${CINTER_SERVER_ROOT}"
  local registry_script="${cinter_server}/cf/build_cinterforge/registry/create_registry.py"
  local venv_python="${CINTER_BUILDS_ROOT}/cinterenv/bin/python"

  if [[ ! -f "$registry_script" ]]; then
    echo "[Cinter setup] Registry script not found, skipping: $registry_script"
    return 0
  fi

  if [[ ! -x "$venv_python" ]]; then
    echo "[Cinter setup] CinterServer venv python not found, skipping registry artifacts: $venv_python"
    return 0
  fi

  if [[ ! -d "$cinter_server" ]]; then
    echo "[Cinter setup] CinterForgeServer not found, skipping registry artifacts: $cinter_server"
    return 0
  fi

  echo "[Cinter setup] Generating/publishing compact registry artifacts..."
  echo "[Cinter setup] Source data: $CINTER_BUILDS_ROOT/Registry/UCReg"
  echo "[Cinter setup] Output: $CINTER_BUILDS_ROOT/Registry/Output"

  registry_args=(
    -m True
    -p False
    -y False
    -x True
    -d True
    -i False
  )

  if [[ "$force_registry" == "1" ]]; then
    registry_args+=(--force)
  fi


  # create_registry.py owns registry staging and upload.  Do not run a second
  # generic sync over Builds/Registry here, because that uploads internal working
  # folders such as WIZCST/ and Prices/.  The only public registry upload payload
  # should be the prepared Upload contents produced by the registry script.
  PYTHONPATH="${cinter_server}:${cinter_root}:${PYTHONPATH:-}" \
    CINTERFORGE_CONFIG_JSON="$CONFIG_PATH" \
    "$venv_python" "$registry_script" "${registry_args[@]}"
}

if [[ $# -lt 1 ]]; then
  usage
  exit 2
fi

if [[ ! -d "$ROOT_DIR" ]]; then
  echo "ERROR: CinterForge folder not found: $ROOT_DIR" >&2
  echo "Run: git submodule update --init --recursive CinterForge" >&2
  exit 1
fi

CINTER_LAUNCHER="$CINTER_SERVER_ROOT/cf/dispatch/Cinter.dispatch.sh"
cmd="${1:-}"
# Keep the common "setyup" typo usable for the preflight/setup entry point.
if [[ "$cmd" == "setyup" ]]; then
  set -- setup "${@:2}"
  cmd="setup"
fi
if [[ "$cmd" != "ifplayer" && "$cmd" != "play" && ! -f "$CINTER_LAUNCHER" ]]; then
  echo "ERROR: Cinter launcher not found: $CINTER_LAUNCHER" >&2
  exit 1
fi

if [[ "$cmd" == "setup" && "${2:-}" == "linux-rosetta" ]]; then
  [[ $# -eq 2 ]] || { echo 'Usage: ./Cinter setup linux-rosetta' >&2; exit 2; }
  exec bash "$(dirname "$SCRIPT_DIR")/CinterForgeOS/CFOS" setup cinterforge-os linux Release
fi

if [[ "$cmd" == "setup" ]]; then
  # Preflight must inspect/package the existing machine before Cinter mutates it.
  if contains_arg "--preflight" "$@" || contains_arg "preflight" "$@"; then
    cinter_args=()
    while IFS= read -r -d '' item; do cinter_args+=("$item"); done < <(build_cinter_args "$@")
    cd "$ROOT_DIR"
    bash "$CINTER_LAUNCHER" "${cinter_args[@]}"
    exit $?
  fi

  # Nuclear is a consumer reinstall, not a maintainer data-production pass.
  # Restrict deletion to a fixed allowlist beneath the known Builds root.
  if contains_arg "--dryrun" "$@" && ! contains_arg "--nuclear" "$@"; then
    echo "ERROR: --dryrun requires --nuclear." >&2
    exit 2
  fi
  if contains_arg "--migrate" "$@" && ! contains_arg "--nuclear" "$@"; then
    echo "ERROR: --migrate requires --nuclear." >&2
    exit 2
  fi
  if contains_arg "--migrate" "$@" && contains_arg "--dryrun" "$@"; then
    echo "ERROR: --migrate and --dryrun are separate modes." >&2
    exit 2
  fi
  if contains_arg "--migrate" "$@"; then
    local_steam_root="$(cinter_product_root)" || exit 1
    python3 "$CINTER_SERVER_ROOT/cf/build_cinterforge/orchestration/nuclear_migrate.py" \
      --repo-root "$SCRIPT_DIR" --steam-root "$local_steam_root" \
      --report-root "${CINTER_BUILDS_ROOT}/Diagnostics" --execute
    exit $?
  fi
  if contains_arg "--nuclear" "$@" && contains_arg "--nuclear-registry" "$@"; then
    echo "ERROR: --nuclear and --nuclear-registry are independent operations." >&2
    exit 2
  fi
  if contains_arg "--nuclear" "$@" || contains_arg "--nuclear-registry" "$@"; then
    nuclear_script="$CINTER_SERVER_ROOT/cf/build_cinterforge/orchestration/nuclear_runtime.py"
    nuclear_root="${CINTER_BUILDS_ROOT}"
    nuclear_args=(--runtime-root "$nuclear_root")
    if contains_arg "--nuclear-registry" "$@"; then
      nuclear_args+=(--registry-only)
      if contains_arg "--confirm-registry-delete" "$@"; then
        nuclear_args+=(--confirm-registry-delete)
      fi
    fi
    if contains_arg "--nuclear" "$@" && ! contains_arg "--dryrun" "$@"; then
      nuclear_diagnostics_script="$CINTER_SERVER_ROOT/cf/build_cinterforge/orchestration/nuclear_diagnostics.py"
      nuclear_diagnostics_root="$nuclear_root"
      nuclear_diagnostics_done=0
      nuclear_diagnostics_on_exit() {
        local setup_exit_code="$1"
        if [[ "$nuclear_diagnostics_done" == "0" ]]; then
          nuclear_diagnostics_done=1
          python3 "$nuclear_diagnostics_script" --runtime-root "$nuclear_diagnostics_root" --setup-exit-code "$setup_exit_code" || true
        fi
      }
      trap 'nuclear_diagnostics_on_exit "$?"' EXIT
    fi
    if contains_arg "--dryrun" "$@"; then
      nuclear_args+=(--dry-run)
      python3 "$nuclear_script" "${nuclear_args[@]}" || exit $?
      python3 "$CINTER_SERVER_ROOT/cf/build_cinterforge/orchestration/nuclear_diagnostics.py" --runtime-root "$nuclear_root" --dry-run
      exit $?
    fi
    python3 "$nuclear_script" "${nuclear_args[@]}"
    if contains_arg "--nuclear-registry" "$@"; then
      echo "[Cinter setup] Registry-only cleanup complete. Registry regeneration is a separate maintainer operation."
      exit 0
    fi
  fi

  ensure_node_dev

  registry_requested=0
  force_registry=0
  generate_assets_requested=0
  maintenance_requested=0
  targeted_rag_only=0
  targeted_cinter_only=0
  targeted_registry_only=0

  for retired_arg in "$@"; do
    case "$retired_arg" in
      --update-dlcs|--update-dlc|--update_dlcs|--update_dlc|--skip-model-sync|--blockbench-override|--skip-blockbench|no-publish|--no-publish)
        echo "ERROR: Deprecated setup argument: $retired_arg" >&2
        exit 2
        ;;
    esac
  done

  if [[ ! -d "$CINTER_SERVER_ROOT" ]]; then
    git submodule update --init --recursive CinterForge
  fi
  contains_arg "registry" "$@" && registry_requested=1
  contains_arg "--registry" "$@" && registry_requested=1
  contains_arg "--force-registry" "$@" && force_registry=1
  contains_arg "--generate-assets" "$@" && generate_assets_requested=1
  contains_arg "--generate_assets" "$@" && generate_assets_requested=1
  contains_arg "--update-assets" "$@" && generate_assets_requested=1
  contains_arg "--update-assets" "$@" && maintenance_requested=1
  contains_arg "--update_assets" "$@" && generate_assets_requested=1
  contains_arg "--update_assets" "$@" && maintenance_requested=1
  contains_arg "--update-data" "$@" && generate_assets_requested=1
  contains_arg "--update-data" "$@" && maintenance_requested=1
  contains_arg "--update_data" "$@" && generate_assets_requested=1
  contains_arg "--update_data" "$@" && maintenance_requested=1
  contains_arg "--update-rags" "$@" && maintenance_requested=1
  contains_arg "--update-rags" "$@" && targeted_rag_only=1
  contains_arg "--update_rags" "$@" && maintenance_requested=1
  contains_arg "--update_rags" "$@" && targeted_rag_only=1
  contains_arg "--update-cinter" "$@" && maintenance_requested=1
  contains_arg "--update-cinter" "$@" && targeted_cinter_only=1
  contains_arg "--update_cinter" "$@" && maintenance_requested=1
  contains_arg "--update_cinter" "$@" && targeted_cinter_only=1
  contains_arg "--update-registry" "$@" && maintenance_requested=1
  contains_arg "--update-registry" "$@" && targeted_registry_only=1
  contains_arg "--update_registry" "$@" && maintenance_requested=1
  contains_arg "--update_registry" "$@" && targeted_registry_only=1
  if [[ "${CINTERFORGE_GENERATE_BUILD_ASSETS:-0}" == "1" ]]; then
    generate_assets_requested=1
  fi

  cinter_args=()
  while IFS= read -r -d '' item; do
    cinter_args+=("$item")
  done < <(build_cinter_args "$@")

  cd "$ROOT_DIR"
  bash "$CINTER_LAUNCHER" "${cinter_args[@]}"
  setup_status=$?
  if [[ "$setup_status" -ne 0 ]]; then
    exit "$setup_status"
  fi

  if [[ "$generate_assets_requested" == "1" ]]; then
    # The CinterForge setup pass has just generated authoritative local Pack
    # payload cards under Builds/DLC/Models.  The Cinter post-setup Cloudflare
    # sync must not publish them and then download them back over the freshly
    # generated files during the same run.  Publishing reviewed cards is a
    # separate explicit step.
    export CINTERFORGE_SKIP_PACK_MODEL_PAYLOAD_SYNC=1
    echo "[Cinter setup] Generated assets are authoritative; skipping Pack payload Cloudflare publish/download in post-setup sync."
  fi

  # Maintainer update commands are local production stages and stop when their
  # requested work is complete. Only plain ./Cinter setup performs the consumer
  # Cloudflare download/install pass.
  if [[ "$maintenance_requested" == "1" ]]; then
    if [[ "$targeted_cinter_only" == "1" ]]; then
      echo "[Cinter setup] Cinter RAG/card update complete; the running Debug app can use it on the next request."
    elif [[ "$targeted_registry_only" == "1" ]]; then
      echo "[Cinter setup] Registry update complete; stopping before consumer downloads."
    elif [[ "$targeted_rag_only" == "1" ]]; then
      echo "[Cinter setup] RAG update complete; stopping before consumer downloads."
    else
      echo "[Cinter setup] Maintainer update complete; stopping before consumer downloads."
    fi
    exit 0
  fi

  # Plain Setup (including setup all all) prepares independently owned
  # platform prerequisites. Maintainer update-data/update-assets never build OS.
  # Preserve the caller's --dry-run contract across the CFOS boundary.
  if contains_arg '--dry-run' "$@"; then
    cinter_cfos setup all Release --dry-run || exit $?
  else
    cinter_cfos setup all Release || exit $?
  fi

  # Plain setup is the consumer reconstruction path.
  run_product_download_syncs

  if [[ "$registry_requested" == "1" || "$force_registry" == "1" ]]; then
    echo "[Cinter setup] Registry update completed by the CinterForge setup pipeline."
  fi
  exit 0
fi

# Build and test operate on target platforms, independent of the host OS.
# Build leaves unpacked output; Stage customizes, ZIPs and installs from the ZIP.
lowercase_argument() {
  printf '%s' "$1" | LC_ALL=C tr '[:upper:]' '[:lower:]'
}

normalize_suite_application() {
  case "$(lowercase_argument "$1")" in
    codeoss|code-oss) printf 'code-oss' ;;
    cinterforgeos|cinterforge-os|"cinterforge os") printf 'cinterforge-os' ;;
    *) lowercase_argument "$1" ;;
  esac
}

normalize_target() {
  case "$(lowercase_argument "$1")" in
    win|windows) printf 'win' ;;
    mac|macos) printf 'mac' ;;
    linux|lunx) printf 'linux' ;;
    all) printf 'all' ;;
    *) echo "ERROR: Unknown target platform: $1" >&2; return 2 ;;
  esac
}

# Acquired/prepared application artifacts are generated development state.
# Actual installed versions are resolved by lifecycle.steamapps() at Stage.
export CINTER_APPLICATIONS_ROOT="${CINTER_APPLICATIONS_ROOT:-$CINTER_BUILDS_ROOT/CreativeSuite}"

# Discover application adapters from the authored Creative Suite implementation.
creative_suite_scripts_root() {
  printf '%s' "$(dirname "$CINTER_SERVER_ROOT")/CinterForgeOS/build/creativeSuite"
}

registered_suite_applications() {
  local applications_dir
  applications_dir="$(creative_suite_scripts_root)/apps"
  [[ -d "$applications_dir" ]] || { echo "ERROR: Creative Suite applications directory missing: $applications_dir" >&2; return 1; }
  local directory
  for directory in "$applications_dir"/*; do
    [[ -d "$directory" ]] || continue
    local app_name="${directory##*/}"
    [[ "$app_name" == cinterforge-os ]] && continue
    # `shared` is build infrastructure, not an application.
    [[ "$app_name" == "shared" ]] && continue
    printf '%s\n' "$app_name"
  done
}

# Build creates only the application output. Stage packages that output and installs from its ZIP.
creative_suite_lifecycle() {
  local op="$1" app="$2" target="$3"
  local tool="$(creative_suite_scripts_root)/lifecycle.py"
  [[ -f "$tool" ]] || { echo "ERROR: Creative Suite lifecycle missing: $tool" >&2; return 1; }
  if [[ -n "${CINTER_INSTALL_VERSION:-}" && "$op" != "select-build-version" ]]; then
    python3 "$tool" "$op" "$app" "$target" --version "$CINTER_INSTALL_VERSION"
  else
    python3 "$tool" "$op" "$app" "$target"
  fi
}

build_suite_application() {
  local application="$1" target="$2" scripts_root app_dir build_script
  scripts_root="$(creative_suite_scripts_root)"
  app_dir="$scripts_root/apps/$application/$target"
  build_script="$app_dir/build.sh"
  [[ -f "$build_script" ]] || { echo "ERROR: No Creative Suite build adapter: $build_script" >&2; return 1; }
  # Keep a stable product version across repeated builds. Only New advances it.
  # The timestamp is a separate identifier for the current build invocation.
  local build_version
  build_version="$(CINTER_HOPE_ROOT="$SCRIPT_DIR" creative_suite_lifecycle select-build-version "$application" "$target")" || return 1
  export CINTER_INSTALL_VERSION="$build_version"
  export CINTER_SCRIPTS_ROOT="$scripts_root" CINTER_HOPE_ROOT="$SCRIPT_DIR"
  export CINTER_BUILT_ROOT="$CINTER_BUILDS_ROOT/CreativeSuite/Built/$application/$target/$build_version"
  local root_preexisted=0
  [[ -d "$CINTER_BUILT_ROOT" ]] && root_preexisted=1
  mkdir -p "$CINTER_BUILT_ROOT"
  if [[ -z "${CINTER_APP_VERSION:-}" ]]; then
    CINTER_APP_VERSION="$(date '+%Y-%m-%d_%H-%M-%S')"
    export CINTER_APP_VERSION
  fi
  echo "[Cinter build] app=$application platform=$target version=$build_version output=$CINTER_BUILT_ROOT"
  local recipe_tool="$scripts_root/recipe.py"
  # Invalidate any previous READY before attempting a new build.
  python3 "$recipe_tool" build-start "$application" "$target" --version "$build_version" || return 1
  local build_status=0
  local built_payload="$CINTER_BUILT_ROOT/Output"
  local completed_zip="$CINTER_BUILDS_ROOT/CreativeSuite/Built/$application/$target/$application-$target-$build_version.zip"
  # Most adapters can reuse a completed Output. For CMake/Ninja-based
  # Kdenlive on macOS, Output is only an installed snapshot: it says nothing
  # about whether source files or build inputs have changed. Always invoke
  # the incremental upstream build adapter and let Ninja detect dirty targets.
  # A New configuration deliberately requests a fresh product version.
  # Ardour Windows changed its dependency ABI contract. A nonempty prior
  # Output is NOT evidence of a successful upstream-stack rebuild. Do not
  # repackage/stage the old rolling-MSYS2 binary; the adapter must validate
  # the upstream recipe first, and fail until its build implementation exists.
  if [[ "$application" == "cfaudio" && "$target" == "win" ]]; then
    echo '[Cinter build] Ardour Windows: bypass stale Output cache; enforce upstream stack build contract'
    if ! bash "$build_script"; then
      echo '[Cinter build] FAILED: Windows Ardour upstream dependency build is not ready' >&2
      return 1
    fi
    if ! creative_suite_lifecycle package "$application" "$target"; then
      echo '[Cinter build] FAILED packaging rebuilt Windows Ardour' >&2
      return 1
    fi
    printf '%s\n' "$CINTER_APP_VERSION" > "$CINTER_BUILT_ROOT/VERSION"
    printf '%s\n' "$build_version" > "$CINTER_BUILDS_ROOT/CreativeSuite/Built/$application/$target/CURRENT_VERSION"
    python3 "$recipe_tool" build-success "$application" "$target" --version "$build_version" || return 1
    return 0
  fi
  if [[ "$application" == "cfvideo" && "$target" == "mac" ]]; then
    echo '[Cinter build] Kdenlive macOS: checking source freshness with incremental CMake/Ninja (ignoring Output cache)'
  fi
  # A populated GIMP Output is not proof that Meson installed the GUI.
  # An incomplete cached prefix must go through the normal incremental build,
  # not the package-only path, which cannot create a missing executable.
  local cfimage_cache_complete=1
  if [[ "$application" == "cfimage" && "$target" == "mac" ]]; then
    local gui_count=0
    local gui_file
    for gui_file in "$built_payload"/bin/cfimage-[0-9]*.[0-9]*; do
      if [[ -f "$gui_file" && -x "$gui_file" ]]; then
        ((gui_count += 1))
      fi
    done
    if [[ "$gui_count" -ne 1 ]]; then
      cfimage_cache_complete=0
      echo "[Cinter build] GIMP cached Output lacks exactly one versioned GUI executable; running incremental source build"
    fi
  fi
  if [[ "${CINTER_BUILD_CONFIGURATION:-}" != "New" && "$cfimage_cache_complete" -eq 1 && -d "$built_payload" && !( "$application" == "cf3d" && "$target" == "linux" ) && !( "$application" == "cfvideo" && "$target" == "mac" ) ]]; then
    if [[ -n "$(find "$built_payload" -mindepth 1 -print -quit)" ]]; then
      echo "[Cinter build] Reusing existing completed build: $built_payload"
      if [[ "$application" == "cfvector" && "$target" == "mac" ]]; then
        # Inkscape's upstream CMake install is a Unix-style prefix. The
        # previous compile is reusable, but a populated Output is not a
        # complete macOS app until its native bundle has been assembled.
        # Run the app-owned package-only adapter without recompiling or
        # discarding the already-installed executable and resources.
        if [[ ! -d "$built_payload/CinterForge Vector.app" ]]; then
          echo '[Cinter build] Completing cached Inkscape macOS application bundle (no rebuild)'
          if ! python3 "$app_dir/stage.py" \
                  "$SCRIPT_DIR/../CinterForgeVector" "$built_payload" 'CinterForge Vector'; then
            echo '[Cinter build] FAILED assembling cached Inkscape macOS bundle' >&2
            return 1
          fi
        fi
        if ! creative_suite_lifecycle package "$application" "$target"; then
          echo '[Cinter build] FAILED validating and packaging Inkscape macOS bundle' >&2
          return 1
        fi
      elif [[ "$application" == "cfimage" && "$target" == "mac" ]]; then
        # GIMP Meson installs a complete Unix-style prefix; the macOS bundle
        # assembler runs after a fresh build but must also run on cached Output.
        # Reuse the compiled installation and validate its dependency closure.
        if [[ ! -d "$built_payload/CinterForge Image.app" ]]; then
          echo '[Cinter build] Completing cached GIMP macOS application bundle (no rebuild)'
          if ! python3 "$app_dir/package.py" "$built_payload" 'CinterForge Image'; then
            echo '[Cinter build] FAILED assembling cached GIMP macOS bundle' >&2
            return 1
          fi
        fi
        # Packaging sources may change after the native build was completed.
        # Refresh the cached launcher before ZIP creation; do not touch Meson.
        echo '[Cinter build] Refreshing cached GIMP launcher (no dependency rebuild)'
        if ! python3 "$app_dir/package.py" "$built_payload" 'CinterForge Image' --refresh-launcher; then
          echo '[Cinter build] FAILED refreshing cached GIMP launcher' >&2
          return 1
        fi
        if ! creative_suite_lifecycle package "$application" "$target"; then
          echo '[Cinter build] FAILED validating and packaging GIMP macOS bundle' >&2
          return 1
        fi
      elif [[ "$application" == "cfaudio" && "$target" == "linux" ]]; then
        # A populated Output alone does not mean that the portable GUI is
        # usable. Earlier Waf installs wrote these resources to host /etc,
        # outside the packaged installation. Validate both the runtime ELF
        # closure and the installed UI configuration before reusing the ZIP.
        local -a ardour_required=(
          "lib/runtime/libcurl-gnutls.so.4"
          "etc/ardour9/clearlooks.rc"
          "etc/ardour9/clearlooks.ardoursans.rc"
          "etc/ardour9/default_ui_config"
          # Waf installs these under their upstream filenames. Renaming the
          # application does not rename the configuration files it loads.
          "etc/ardour9/ardour.menus"
          "etc/ardour9/ardour.keys"
          "etc/ardour9/system_config"
        )
        local -a ardour_missing=()
        local required
        for required in "${ardour_required[@]}"; do
          [[ -s "$built_payload/$required" ]] || ardour_missing+=("$required")
        done
        if (( ${#ardour_missing[@]} > 0 )); then
          printf '[Cinter build] Ardour Linux cached Output incomplete; missing: %s\n' "${ardour_missing[*]}"
          echo '[Cinter build] Refreshing Ardour Waf installation and portable payload'
          if ! bash "$build_script"; then
            echo '[Cinter build] FAILED refreshing Ardour Linux portable payload' >&2
            return 1
          fi
          for required in "${ardour_required[@]}"; do
            if [[ ! -s "$built_payload/$required" ]]; then
              echo "[Cinter build] FAILED: required Ardour Linux payload file missing: $built_payload/$required" >&2
              return 1
            fi
          done
          if ! creative_suite_lifecycle package "$application" "$target"; then
            echo '[Cinter build] FAILED repackaging Ardour Linux portable payload' >&2
            return 1
          fi
        elif [[ "$application" == "cfpaint" && "$target" == "mac" && -d "$built_payload/bin/cfpaint.app" ]]; then
        echo '[Cinter build] Packaging existing Krita upstream installation (no recompile)'
        if ! python3 "$CINTER_SCRIPTS_ROOT/apps/cfpaint/mac/package.py" "$built_payload"; then
          echo '[Cinter build] FAILED packaging Krita macOS app' >&2
          return 1
        fi
        if ! creative_suite_lifecycle package "$application" "$target"; then
          echo '[Cinter build] FAILED creating Krita macOS ZIP' >&2
          return 1
        fi
      elif [[ -f "$completed_zip" ]]; then
          echo "[Cinter build] Reusing existing ZIP: $completed_zip"
        elif ! creative_suite_lifecycle package "$application" "$target"; then
          echo '[Cinter build] FAILED packaging Ardour Linux payload' >&2
          return 1
        fi
      elif [[ "$application" == "cfpaint" && "$target" == "mac" ]]; then
        # An upstream CMake install is not the finished distributable: Krita
        # installs bin/cfpaint.app beside lib/ and share/. The build cache may
        # contain that complete prefix from an earlier failed packaging pass.
        # Finish the app-owned packaging without recompiling thousands of files.
        # A cached .app may still contain SDL2-compat without its dynamically
        # loaded SDL3 runtime. Always validate/repair before generating the ZIP.
        echo '[Cinter build] Validating cached Krita macOS runtime closure (no compilation)'
        if ! python3 -u "$app_dir/package.py" "$built_payload"; then
          echo '[Cinter build] FAILED packaging/validating cached Krita installation' >&2
          return 1
        fi
        if ! creative_suite_lifecycle package "$application" "$target"; then
          echo '[Cinter build] FAILED packaging Krita macOS application ZIP' >&2
          return 1
        fi
      elif [[ "$application" == "cfaudio" && "$target" == "win" ]]; then
        # A DLL count cannot validate PE import closure: Ardour's original
        # Waf install already includes DLLs, even when required external
        # MinGW runtime dependencies are missing. Run the deterministic
        # package-only closure check for every cached Windows build. It
        # reuses the installed binaries and never invokes Waf or recompiles.
        # Regenerate the ZIP only after successful validation, so Stage
        # cannot silently publish a stale pre-fix distribution.
        echo '[Cinter build] Verifying and packaging cached Ardour Windows PE runtime closure (no compilation)'
        if ! python3 "$app_dir/build.py" --package-only; then
          echo '[Cinter build] FAILED validating Ardour Windows runtime DLL closure' >&2
          return 1
        fi
        if ! creative_suite_lifecycle package "$application" "$target"; then
          echo '[Cinter build] FAILED updating Windows Ardour distribution ZIP' >&2
          return 1
        fi
      elif [[ -f "$completed_zip" ]]; then
        echo "[Cinter build] Reusing existing ZIP: $completed_zip"
      elif ! creative_suite_lifecycle package "$application" "$target"; then
        echo "[Cinter build] FAILED to package existing build app=$application platform=$target" >&2
        return 1
      fi
      if [[ ! -f "$CINTER_BUILT_ROOT/VERSION" ]]; then
        printf '%s\n' "$CINTER_APP_VERSION" > "$CINTER_BUILT_ROOT/VERSION"
      fi
      printf '%s\n' "$build_version" > "$CINTER_BUILDS_ROOT/CreativeSuite/Built/$application/$target/CURRENT_VERSION"
      python3 "$recipe_tool" build-success "$application" "$target" --version "$build_version" || return 1
      echo "[Cinter build] Complete, versioned payload: $CINTER_BUILT_ROOT"
      return 0
    fi
  fi
  if [[ "${CINTER_BUILD_CONFIGURATION:-}" == "New" ]]; then
    CINTER_BUILD_CONFIGURATION=Debug bash "$build_script" || build_status=$?
  else
    bash "$build_script" || build_status=$?
  fi
  if [[ "$build_status" -eq 0 ]]; then
    # A successful adapter must produce the immutable ZIP consumed by Stage.
    # Packaging belongs to Build; Stage must never compile or package assets.
    if ! creative_suite_lifecycle package "$application" "$target"; then
      echo "[Cinter build] FAILED to package app=$application platform=$target" >&2
      build_status=1
    else
      printf '%s\n' "$CINTER_APP_VERSION" > "$CINTER_BUILT_ROOT/VERSION"
      printf '%s\n' "$build_version" > "$CINTER_BUILDS_ROOT/CreativeSuite/Built/$application/$target/CURRENT_VERSION"
      python3 "$recipe_tool" build-success "$application" "$target" --version "$build_version" || build_status=$?
      echo "[Cinter build] Complete, versioned payload: $CINTER_BUILT_ROOT"
    fi
  else
    echo "[Cinter build] FAILED app=$application platform=$target exit=$build_status" >&2
    # A failed new build must not leave an empty version directory behind.
    # Never delete a pre-existing directory or generated diagnostic files.
    if (( root_preexisted == 0 )); then
      rmdir -- "$CINTER_BUILT_ROOT" 2>/dev/null || true
    fi
  fi
  # Build diagnostics are just as important as Stage/Test diagnostics. Collect
  # on both outcomes, retaining the real Build failure status.
  return "$build_status"

}

stage_suite_application() {
  local application="$1" target="$2" status=0
  # Always collect diagnostics on both success and failure, without hiding the real exit code.
  creative_suite_lifecycle stage "$application" "$target" || status=$?
  return "$status"
}

run_installed_smoke() {
  local application="$1" target="$2" mode="$3"
  local scripts_root test_script
  scripts_root="$(creative_suite_scripts_root)"
  # Debug Linux applications always execute in the installed headless Ubuntu
  # AMD64 rootfs. Never dispatch them to SteamOS or app-specific GUI scripts.
  if [[ "$target" == linux && "$mode" == headless ]]; then
    local version="${CINTER_INSTALL_VERSION:-${CINTER_APP_VERSION:-}}"
    if [[ -z "$version" ]]; then
      version="$(creative_suite_lifecycle resolve-version "$application" linux)" || return 1
    fi
    CINTER_HOPE_ROOT="$SCRIPT_DIR" python3 -u "$scripts_root/shared/linux/headless_installed_smoke.py" \
      "$application" --version "$version"
    return $?
  fi
  # First-pass Release acceptance on macOS is deliberately launch-only.
  # All native Creative Suite products use one installed-bundle launch contract;
  # preserve the OS guest smoke route and existing Linux/Windows tests.
  if [[ "$target" == mac && "$application" != cinterforge-os ]]; then
    local mac_launcher="$scripts_root/shared/mac/mac_installed_launch.py"
    if [[ ! -f "$mac_launcher" ]]; then
      echo "ERROR: Installed macOS launch test missing: $mac_launcher" >&2
      return 1
    fi
    local launch_status=0
    CINTER_HOPE_ROOT="$ROOT_DIR" CINTER_SCRIPTS_ROOT="$scripts_root" \
      python3 -u "$mac_launcher" "$application" || launch_status=$?
    return "$launch_status"
  fi
  # Prefer the application's own platform launch test; no duplicate shared
  # smoke script is required for a platform-specific native application.
  test_script="$scripts_root/apps/$application/$target/test.sh"
  if [[ ! -f "$test_script" ]]; then
    test_script="$scripts_root/apps/$application/test/test.sh"
  fi
  if [[ ! -f "$test_script" ]]; then
    echo "ERROR: No shared installed smoke contract for app=$application." >&2
    return 1
  fi
  if [[ -z "${CINTER_APP_VERSION:-}" ]]; then
    CINTER_APP_VERSION="$(creative_suite_lifecycle resolve-version "$application" "$target")" || return 1
    export CINTER_APP_VERSION
  fi
  local status=0
  if [[ "$test_script" == "$scripts_root/apps/$application/$target/test.sh" ]]; then
    CINTER_HOPE_ROOT="$ROOT_DIR" CINTER_SCRIPTS_ROOT="$scripts_root" \
      bash "$test_script" "$mode" || status=$?
  else
    CINTER_HOPE_ROOT="$ROOT_DIR" CINTER_SCRIPTS_ROOT="$scripts_root" \
      bash "$test_script" "$target" "$mode" || status=$?
  fi
  return "$status"
}

# The Cinter entry point delegates all direct CFOS operations to sibling CFOS.
# Do not add an alternate Ubuntu/OS lifecycle to this dispatcher.

# Full macOS Creative Suite pipeline: each app completes Build, Stage, Test.
# Reuse the public entry point so each phase retains its existing logging,
# version selection, signing, installation, and GUI launch contract.
if [[ "$cmd" == "all" ]]; then
  if [[ $# -ne 4 || "$2" != "all" || "$3" != "mac" || ( "$4" != "Release" && "$4" != "Debug" ) ]]; then
    echo 'Usage: ./Cinter all all mac <Release|Debug>' >&2
    exit 2
  fi
  suite="$(creative_suite_scripts_root)"
  summary="$suite/shared/mac/all_pipeline_summary.py"
  [[ -f "$summary" ]] || { echo "ERROR: Missing aggregate report: $summary" >&2; exit 1; }
  apps=()
  while IFS= read -r app; do
    [[ "$app" == "audacity" || "$app" == "cinterforge-os" || "$app" == "cinterforge" ]] && continue
    [[ -f "$suite/apps/$app/mac/build.sh" && -f "$suite/apps/$app/mac/stage.sh" ]] || continue
    apps+=("$app")
  done < <(registered_suite_applications)
  (( ${#apps[@]} )) || { echo 'ERROR: No macOS application adapters found.' >&2; exit 1; }
  results_file="$(mktemp "${TMPDIR:-/tmp}/cinter-all-results.XXXXXXXX")"
  trap 'rm -f -- "$results_file"' EXIT
  failures=0
  echo "[Cinter all] CFOS mac: setup/build/stage/test"
  if ! bash "$SCRIPT_DIR/Cinter" all cinterforge-os mac "$4"; then
    echo 'ERROR: CinterForgeOS mac lifecycle failed.' >&2
    exit 1
  fi
  for app in "${apps[@]}"; do
    status=OK
    for phase in build stage test; do
      echo "[Cinter all] $app: $phase"
      if ! bash "$SCRIPT_DIR/Cinter" "$phase" "$app" mac "$4"; then
        status="FAILED:$phase"
        failures=$((failures + 1))
        echo "ERROR: $app failed during $phase; continuing with next app." >&2
        break
      fi
    done
    printf '%s\t%s\n' "$app" "$status" >> "$results_file"
  done
  python3 -u "$summary" "$results_file"
  (( failures == 0 )) || { echo "ERROR: $failures application(s) failed." >&2; exit 1; }
  exit 0
fi

# Web content is a first-class product, but not a Creative Suite compiler.
# Hugo and the native desktop consume exactly this generated Builds tree.
if [[ "$cmd" == "build" && "${2:-}" == "web" ]]; then
  [[ $# -eq 2 ]] || { echo 'Usage: ./Cinter build web' >&2; exit 2; }
  cinter_build_web
  exit 0
fi

if [[ "$cmd" == "build" ]]; then
  shift
  if [[ $# -lt 2 || $# -gt 3 ]]; then
    echo 'Usage: ./Cinter build <app|all> <mac|linux|win|all> [Debug|Release|New]' >&2
    exit 2
  fi
  case "${3:-Release}" in
    Debug|Release) export CINTER_BUILD_CONFIGURATION="${3:-Release}" ;;
    New) export CINTER_BUILD_CONFIGURATION=New ;;
    *) echo "ERROR: Unknown build configuration: $3 (expected Debug, Release or New)" >&2; exit 2 ;;
  esac
  application="$(normalize_suite_application "$1")"
  target="$(normalize_target "$2")" || exit $?
  [[ "$application" == "cinterforge-os" ]] || cinter_require_ubuntu || exit $?
  if [[ "$application" == "all" ]]; then
    applications=()
    while IFS= read -r registered_app; do
      # CinterForgeOS Linux is the mandatory aggregate prerequisite below.
      # It is not one of the 11 Creative Suite application adapters.
      if [[ "$target" == "linux" ]]; then
        case "$registered_app" in cinterforge-os|cinterforge|audacity) continue ;; esac
      fi
      applications+=("$registered_app")
    done < <(registered_suite_applications)
    if (( ${#applications[@]} == 0 )); then
      echo 'ERROR: No Creative Suite applications discovered.' >&2
      exit 1
    fi
  else
    if [[ "$application" == "shared" || ! -d "$(creative_suite_scripts_root)/apps/$application" ]]; then
      echo "ERROR: Unknown Creative Suite application: $application" >&2
      exit 2
    fi
    applications=("$application")
  fi
  if [[ "$target" == "all" ]]; then
    targets=(win mac linux)
  else
    targets=("$target")
  fi
  if [[ "$application" == all ]]; then
    cinter_cfos build "$target" "$CINTER_BUILD_CONFIGURATION" || exit $?
  fi
  # The prepared Linux scripts from the relocation pass are not substitutes
  # for the working acquisition/build implementations.
  if [[ "$application" == "all" && "$target" == "linux" && "$CINTER_BUILD_CONFIGURATION" == Debug ]]; then
    missing=0
    echo "[Cinter build all linux] Creative Suite applications: ${#applications[@]}"
    for app in "${applications[@]}"; do
      adapter="$(creative_suite_scripts_root)/apps/$app/linux/build.sh"
      if [[ ! -f "$adapter" ]]; then
        echo "[Cinter build all linux] NOT CONNECTED: $app (missing linux/build.sh)" >&2
        missing=$((missing + 1))
      fi
    done
    if (( missing > 0 )); then
      echo "ERROR: $missing Linux application adapter(s) are not connected yet. Prepared relocation scripts are preserved; no fake builds were created." >&2
      exit 1
    fi
  fi
  # Select one build identifier at the beginning of the batch, not one per app.
  if [[ -z "${CINTER_APP_VERSION:-}" ]]; then
    CINTER_APP_VERSION="$(date "+%Y-%m-%d_%H-%M-%S")"
    export CINTER_APP_VERSION
  fi
  failures=0
  for app in "${applications[@]}"; do
    for platform in "${targets[@]}"; do
      build_suite_application "$app" "$platform" || failures=$((failures + 1))
    done
  done
  if (( failures > 0 )); then
    echo "ERROR: $failures Creative Suite build/stage target(s) failed or are unsupported." >&2
    exit 1
  fi
  exit 0
fi

# Download ORIGINAL publisher distributions into the persistent CFOS-visible
# Applications/UnforkedInstallers directory. Never stages CinterForge forks.
if [[ "${1:-}" == "stage" && ( "${3:-}" == "mac" || "${3:-}" == "linux" || "${3:-}" == "win" || "${3:-}" == "all" ) && "${4:-}" == "Download" ]]; then
  [[ $# -eq 4 ]] || { echo 'Usage: ./Cinter stage <app|all> <mac|linux|win|all> Download' >&2; exit 2; }
  product_root="$(cinter_product_root)" || exit 1
  exec python3 -u "$(creative_suite_scripts_root)/shared/reference_installer_download.py" \
    --product-root "$product_root" --platform "$3" --application "$2"
fi

# Inspect existing macOS reference installs, or acquire missing ones with the
# pre-existing Creative Suite Baseline installer before inspecting their files.
# Never treat these reference copies as staged source-built installations.
if [[ "${1:-}" == "stage" && "${3:-}" == "mac" && ( "${4:-}" == "Inspect" || "${4:-}" == "InstallInspect" ) ]]; then
  [[ $# -eq 4 ]] || { echo 'Usage: ./Cinter stage <app|all> mac <Inspect|InstallInspect>' >&2; exit 2; }
  suite="$(creative_suite_scripts_root)"
  builds="${CINTER_BUILDS_ROOT}"
  product_root="$(cinter_product_root)" || exit 1
  # Bash 3.2 (macOS) + set -u treats an empty array expansion as unbound.
  # Use explicit invocation so Inspect never needs an empty optional-flag array.
  if [[ "${4:-}" == "InstallInspect" ]]; then
    exec python3 -u "$suite/shared/mac/reference_install_inspection.py" \
      --product-root "$product_root" --builds-root "$builds/CreativeSuite" --application "$2" --install
  fi
  exec python3 -u "$suite/shared/mac/reference_install_inspection.py" \
    --product-root "$product_root" --builds-root "$builds/CreativeSuite" --application "$2"
fi

# Windows reference-distribution inspection is read-only on macOS. Executing
# installers and validating Wine is done separately inside the FEX guest.
if [[ "$cmd" == "stage" && "${3:-}" == "win" && "${4:-}" == "Inspect" ]]; then
  [[ $# -eq 4 ]] || { echo 'Usage: ./Cinter stage <app|all> win Inspect' >&2; exit 2; }
  suite="$(creative_suite_scripts_root)"
  builds="${CINTER_BUILDS_ROOT}"
  # The installed application inspection lives in the persistent Steam Applications
  # tree. Add host-visible Git/dependency evidence to that same report. Do not
  # create a separate source-inspection product or bypass the app inspector.
  if [[ "$2" == "cfaudio" ]]; then
    product_root="$(cinter_product_root)" || exit 1
    inspection_root="$product_root/Applications/Logs/Inspections/CinterForge Audio/Windows"
    [[ -d "$inspection_root" ]] || {
      echo "[inspect] Missing installed inspection directory: $inspection_root" >&2
      echo '[inspect] Run the existing guest Cinter inspect installed Windows "CinterForge Audio" first.' >&2
      exit 1
    }
    inspection_report="$(find "$inspection_root" -mindepth 2 -maxdepth 2 -name Inspection.json -type f | LC_ALL=C sort -V | tail -n 1)"
    [[ -n "$inspection_report" ]] || {
      echo "[inspect] No installed Inspection.json in $inspection_root" >&2
      exit 1
    }
    exec python3 -u "$suite/shared/source/repository_inspection.py" \
      --app cfaudio --source-root "$(dirname "$SCRIPT_DIR")" --builds-root "$builds/CreativeSuite" \
      --installed-inspection "$inspection_report"
  fi
  exec python3 -u "$suite/shared/win/inspect.py" \
    --builds-root "$builds/CreativeSuite" --application "$2"
fi

# First-class, read-only source inspection. No staging or installation.
# Inspect all applications or a single registered Creative Suite adapter.
if [[ "$cmd" == "inspect" ]]; then
  [[ $# -le 2 ]] || { echo 'Usage: ./Cinter inspect [app|all]' >&2; exit 2; }
  app="${2:-all}"
  suite="$(creative_suite_scripts_root)"
  # Cache source inspection, Artwork and candidate recipes under Builds.
  # Installed-guest Inspection.json remains an independent runtime artifact.
  builds="${CINTER_BUILDS_ROOT}/CreativeSuite"
  # Source inspection must work on a clean developer machine *without*
  # installed Steam. Native reference-install evidence is optional and
  # inspected only when a real installed product can be resolved.
  product_root="$(cinter_product_root 2>/dev/null)" || product_root=""
  inspection_root="$builds/Inspection"
  inspector_args=(--builds-root "$builds" --source-root "$ROOT_DIR/.." --inspection-root "$inspection_root" --app "$app")
  [[ -z "$product_root" ]] || inspector_args+=(--product-root "$product_root")
  exec python3 -u "$suite/shared/source/repository_inspection.py" "${inspector_args[@]}"
fi

# Read-only repository/recipe inspection for every platform and application.
# Uses existing checked-out sources; never clones or changes a working tree.
if [[ "$cmd" == "stage" && "${2:-}" == "all" && "${3:-}" == "all" && "${4:-}" == "Inspect" ]]; then
  [[ $# -eq 4 ]] || { echo 'Usage: ./Cinter stage all all Inspect' >&2; exit 2; }
  suite="$(creative_suite_scripts_root)"
  builds="${CINTER_BUILDS_ROOT}/CreativeSuite"
  product_root="$(cinter_product_root 2>/dev/null)" || product_root=""
  inspector_args=(--builds-root "$builds" --source-root "$ROOT_DIR/.." --inspection-root "$builds/Inspection" --app all)
  [[ -z "$product_root" ]] || inspector_args+=(--product-root "$product_root")
  exec python3 -u "$suite/shared/source/repository_inspection.py" "${inspector_args[@]}"
fi

if [[ "$cmd" == "stage" ]]; then
  shift
  if [[ $# -lt 2 || $# -gt 3 ]]; then
    echo 'Usage: ./Cinter stage <app|all> <mac|linux|win|all> [Debug|Release]' >&2
    exit 2
  fi
  case "${3:-Release}" in
    Debug|Release) export CINTER_BUILD_CONFIGURATION="${3:-Release}" ;;
    *) echo "ERROR: Unknown build configuration: $3 (expected Debug or Release)" >&2; exit 2 ;;
  esac
  application="$(normalize_suite_application "$1")"
  target="$(normalize_target "$2")" || exit $?
  [[ "$application" == "cinterforge-os" ]] || cinter_require_ubuntu || exit $?
  if [[ "$application" == "all" ]]; then
    applications=()
    while IFS= read -r registered_app; do
      # The Linux distro and CinterForge host have their own lifecycles.
      # Aggregate Linux staging handles Creative Suite applications only.
      if [[ "$target" == "linux" ]]; then
        case "$registered_app" in cinterforge-os|cinterforge|audacity) continue ;; esac
      fi
      applications+=("$registered_app")
    done < <(registered_suite_applications)
    if (( ${#applications[@]} == 0 )); then
      echo 'ERROR: No Creative Suite applications discovered.' >&2
      exit 1
    fi
  else
    if [[ "$application" == "shared" || ! -d "$(creative_suite_scripts_root)/apps/$application" ]]; then
      echo "ERROR: Unknown Creative Suite application: $application" >&2
      exit 2
    fi
    applications=("$application")
  fi
  if [[ "$target" == "all" ]]; then
    targets=(win mac linux)
  else
    targets=("$target")
  fi
  if [[ "$application" == all ]]; then
    cinter_cfos stage "$target" "$CINTER_BUILD_CONFIGURATION" || exit $?
  fi
  # Match `build all linux`: do not silently stage the OS or claim that
  # prepared relocation scripts are executable lifecycle adapters. This is
  # deliberately only dispatch/preflight until the integration pass.
  if [[ "$application" == "all" && "$target" == "linux" && "$CINTER_BUILD_CONFIGURATION" == Debug ]]; then
    missing=0
    echo "[Cinter stage all linux] Creative Suite applications: ${#applications[@]}"
    for app in "${applications[@]}"; do
      adapter="$(creative_suite_scripts_root)/apps/$app/linux/stage.sh"
      if [[ ! -f "$adapter" ]]; then
        echo "[Cinter stage all linux] NOT CONNECTED: $app (missing linux/stage.sh)" >&2
        missing=$((missing + 1))
      fi
    done
    if (( missing > 0 )); then
      echo "ERROR: $missing Linux stage adapter(s) are not connected yet. No applications were staged." >&2
      exit 1
    fi
  fi
  failures=0
  for app in "${applications[@]}"; do
    for platform in "${targets[@]}"; do
      stage_suite_application "$app" "$platform" || failures=$((failures + 1))
    done
  done
  if (( failures > 0 )); then
    echo "ERROR: $failures Creative Suite stage target(s) failed or are unsupported." >&2
    exit 1
  fi
  exit 0
fi

# App-specific remove adapters own installed app cleanup; never remove arbitrary directories.
if [[ "$cmd" == "remove" ]]; then
  shift
  if [[ $# -lt 2 || $# -gt 3 ]]; then
    echo 'Usage: ./Cinter remove <app> <mac|linux|win> [version]' >&2
    exit 2
  fi
  application="$(normalize_suite_application "$1")"
  target="$(normalize_target "$2")" || exit $?
  if [[ "$application" == "all" || "$target" == "all" ]]; then
    echo 'ERROR: Remove requires an explicit app and platform.' >&2
    exit 2
  fi
  adapter="$(creative_suite_scripts_root)/apps/$application/$target/remove.sh"
  [[ -f "$adapter" ]] || { echo "ERROR: Missing application remove adapter: $adapter" >&2; exit 2; }
  if [[ $# -eq 3 ]]; then
    bash "$adapter" --version "$3"
  else
    bash "$adapter"
  fi
  exit $?
fi

if [[ "$cmd" == "test" ]]; then
  shift
  if [[ $# -lt 2 || $# -gt 4 ]]; then
    echo 'Usage: ./Cinter test <app|all> <mac|linux|win|all> [Debug|Release] [headless]' >&2
    exit 2
  fi
  if [[ "${3:-}" == headless ]]; then
    set -- "$1" "$2" Release headless
  fi
  case "${3:-Release}" in
    Debug|Release) export CINTER_BUILD_CONFIGURATION="${3:-Release}" ;;
    *) echo "ERROR: Unknown build configuration: $3 (expected Debug or Release)" >&2; exit 2 ;;
  esac
  if [[ $# -eq 4 && "$4" != headless ]]; then
    echo 'ERROR: Optional test mode must be headless.' >&2
    exit 2
  fi
  if [[ "$1" == "wine" ]]; then
    [[ "$2" == "win" && $# -eq 2 ]] || { echo 'Usage: ./Cinter test wine win' >&2; exit 2; }
    cinter_require_ubuntu || exit $?
    python_bin="${CINTER_PYTHON:-python3}"
    suite="$(creative_suite_scripts_root)"
    "$python_bin" -u "$suite/apps/wine/test/guest_dispatch.py" --repo-root "$ROOT_DIR"
    exit $?
  fi
  application="$(normalize_suite_application "$1")"
  target="$(normalize_target "$2")" || exit $?
  [[ "$application" == "cinterforge-os" ]] || cinter_require_ubuntu || exit $?
  mode="${4:-gui}"
  # Linux application test routing is universal: Debug is Ubuntu/headless;
  # Release is SteamOS/KDE/FEX GUI. The caller cannot override this with
  # the obsolete explicit headless switch.
  if [[ "$target" == "linux" ]]; then
    if [[ $# -eq 4 ]]; then
      echo 'ERROR: Linux test mode is selected by Debug/Release; do not pass headless.' >&2
      exit 2
    fi
    if [[ "$CINTER_BUILD_CONFIGURATION" == "Debug" ]]; then mode=headless; else mode=gui; fi
  fi
  if [[ "$application" == "all" ]]; then
    applications=()
    while IFS= read -r registered_app; do
      if [[ "$target" == "linux" ]]; then
        case "$registered_app" in cinterforge-os|cinterforge|audacity) continue ;; esac
      fi
      if [[ "$target" == mac && "$registered_app" == audacity ]]; then
        continue  # Retired from Creative Suite.
      fi
      applications+=("$registered_app")
    done < <(registered_suite_applications)
    if (( ${#applications[@]} == 0 )); then
      echo 'ERROR: No Creative Suite applications discovered.' >&2
      exit 1
    fi
  elif [[ "$application" == "cinterforge" ]]; then
    applications=(cinterforge)
  else
    if [[ "$application" == "shared" || ! -d "$(creative_suite_scripts_root)/apps/$application" ]]; then
      echo "ERROR: Unknown Creative Suite application: $application" >&2
      exit 2
    fi
    applications=("$application")
  fi
  if [[ "$target" == "all" ]]; then
    targets=(win mac linux)
  else
    targets=("$target")
  fi
  if [[ "$application" == all ]]; then
    cinter_cfos test "$target" "$CINTER_BUILD_CONFIGURATION" || exit $?
  fi
  failures=0
  for app in "${applications[@]}"; do
    for platform in "${targets[@]}"; do
      current_mode="$mode"
      if [[ "$platform" == linux ]]; then
        if [[ "$CINTER_BUILD_CONFIGURATION" == Debug ]]; then current_mode=headless; else current_mode=gui; fi
      fi
      echo "[Cinter test] app=$app platform=$platform configuration=$CINTER_BUILD_CONFIGURATION mode=$current_mode"
      run_installed_smoke "$app" "$platform" "$current_mode" || failures=$((failures + 1))
    done
  done
  if (( failures > 0 )); then
    echo "ERROR: $failures installed smoke-test target(s) failed or are unsupported." >&2
    exit 1
  fi
  exit 0
fi

if [[ "$cmd" == "craftmaster" ]]; then
  shift
  subcmd="${1:-}"
  if [[ "$subcmd" != "serve" || $# -ne 2 ]]; then
    echo 'Usage: ./Cinter craftmaster serve <world.mcworld>' >&2
    exit 2
  fi
  world="$2"
  if [[ "$world" != /* ]]; then
    world="$SCRIPT_DIR/$world"
  fi
  server="$CINTER_BUILDS_ROOT/CraftMaster/Server/Linux/Server"
  prepare="$CINTER_SERVER_ROOT/cf/build_cinterforge/craftmaster/craftmaster_serve.py"
  cfos="${CINTER_CFOS_LAUNCHER:-$ROOT_DIR/../CinterForgeOS/CFOS}"
  if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
    echo 'ERROR: CFOS LinuxKit/Rosetta Bedrock hosting requires Apple Silicon macOS.' >&2
    exit 1
  fi
  [[ -f "$prepare" && -x "$cfos" ]] || {
    echo 'ERROR: CraftMaster world preparation or sibling CFOS public launcher is missing.' >&2
    exit 1
  }
  [[ -x "$server/bedrock_server" ]] || {
    echo "ERROR: Bedrock server not installed: $server/bedrock_server" >&2
    exit 1
  }
  # Import authored world content before invoking the sole CFOS-owned VM host.
  python3 "$prepare" "$world" --server "$server" --prepare-only || exit $?
  echo '[Cinter craftmaster] Launching Bedrock through verified CFOS LinuxKit.'
  exec "$cfos" launch cinterforge-os linuxkit Release --server "$server"
fi

if [[ "$cmd" == "play" ]]; then
  shift
  if [[ $# -ne 1 ]]; then
    echo "Usage: ./Cinter play <title-id>" >&2
    exit 2
  fi
  cinter_server="$CINTER_SERVER_ROOT"
  venv_python=""
  for candidate in \
    "$CINTER_BUILDS_ROOT/cinterenv/bin/python" \
    "$CINTER_BUILDS_ROOT/cinterenv/Scripts/python.exe" \
    "$CINTER_BUILDS_ROOT/cinterenv/Scripts/python"; do
    if [[ -x "$candidate" || -f "$candidate" ]]; then
      venv_python="$candidate"
      break
    fi
  done
  if [[ -z "$venv_python" ]]; then
    echo "[Cinter play] Python environment not found. Run ./Cinter setup first." >&2
    exit 1
  fi
  cd "$cinter_server"
  exec "$venv_python" -u -m cf.ifplayer.Server.engine.ifplayer play-built "$1"
fi

if [[ "$cmd" == "ifplayer" ]]; then
  shift
  cinter_server="$CINTER_SERVER_ROOT"

  # The extensionless ./Cinter launcher is also our Git-Bash/MSYS entry point on
  # Windows.  Resolve the venv layout explicitly instead of assuming the Unix
  # bin/python layout.  This keeps `./Cinter ifplayer frobozz` identical on macOS and
  # Windows when invoked from the repo shell.
  venv_python=""
  for candidate in \
    "$CINTER_BUILDS_ROOT/cinterenv/bin/python" \
    "$CINTER_BUILDS_ROOT/cinterenv/Scripts/python.exe" \
    "$CINTER_BUILDS_ROOT/cinterenv/Scripts/python"; do
    if [[ -x "$candidate" || -f "$candidate" ]]; then
      venv_python="$candidate"
      break
    fi
  done
  if [[ -z "$venv_python" ]]; then
    echo "[Cinter ifplayer] Python environment not found. Run ./Cinter setup first." >&2
    echo "[Cinter ifplayer] Checked:" >&2
    echo "  $CINTER_BUILDS_ROOT/cinterenv/bin/python" >&2
    echo "  $CINTER_BUILDS_ROOT/cinterenv/Scripts/python.exe" >&2
    echo "  $CINTER_BUILDS_ROOT/cinterenv/Scripts/python" >&2
    exit 1
  fi
  ifplayer_module="$cinter_server/cf/ifplayer/Server/engine/ifplayer.py"
  if [[ ! -f "$ifplayer_module" ]]; then
    echo "[Cinter ifplayer] IFPlayer module not found: $ifplayer_module" >&2
    exit 1
  fi

  if [[ $# -gt 0 ]]; then
    echo "[Cinter ifplayer] python=$venv_python target=$1"
  else
    echo "[Cinter ifplayer] python=$venv_python target=catalog"
  fi

  # Launch from CinterForgeServer itself.  That puts the `cinter` package on
  # sys.path without relying on Unix-vs-Windows PYTHONPATH list separators.
  cd "$cinter_server"
  exec "$venv_python" -u -m cf.ifplayer.Server.engine.ifplayer "$@"
fi

if [[ "$cmd" == "steam-publish" ]]; then
  shift
  publisher="$CINTER_SERVER_ROOT/cf/build_cinterforge/publishing/steam/upload_to_steam.py"
  if [[ ! -f "$publisher" ]]; then
    echo "ERROR: Public Steam publisher missing: $publisher" >&2
    exit 1
  fi
  # Official depot identifiers are supplied explicitly, never from the retired
  # private Steam configuration or the public empty example configuration.
  has_config=0
  for argument in "$@"; do
    case "$argument" in
      --steam-publish-config|--steam-publish-config=*) has_config=1 ;;
    esac
  done
  if [[ "$has_config" != 1 && -z "${CINTERFORGE_STEAM_PUBLISH_CONFIG:-}" ]]; then
    echo "ERROR: Supply --steam-publish-config /path/to/config.json (or CINTERFORGE_STEAM_PUBLISH_CONFIG)." >&2
    exit 2
  fi
  export CINTERFORGE_STEAM_VDF_ROOT="${CINTERFORGE_STEAM_VDF_ROOT:-$CINTER_BUILDS_ROOT/SteamPipe}"
  cd "$ROOT_DIR"
  exec "${CINTER_BUILDS_ROOT}/cinterenv/bin/python" -u "$publisher" "$@"
fi

if [[ "$cmd" == "publish" ]]; then
  shift
  if [[ "${1:-}" == "web" || "${1:-}" == "assets" || "${1:-}" == "builds" ]]; then
    publisher="$CINTER_SERVER_ROOT/cf/build_cinterforge/publishing/publish_expanded_assets.py"
    scope="$1"
    shift
    if [[ $# -lt 1 ]]; then
      echo "Usage: ./Cinter publish ${scope} <dev|production> [--dry-run|--allow-upload] [--refresh-catalog]" >&2
      exit 2
    fi
    exec python3 -u "$publisher" "$scope" "$@" --repo-root "$SCRIPT_DIR"
  fi
  if [[ $# -eq 0 ]]; then
    # The established product/artwork publisher is unchanged.
    run_artwork_publish
    exit $?
  fi
  if [[ $# -lt 2 || $# -gt 3 ]]; then
    echo 'Usage: ./Cinter publish [<app> <mac|linux|win> [Debug|Release]]' >&2
    exit 2
  fi
  case "${3:-Release}" in
    Release) export CINTER_BUILD_CONFIGURATION=Release ;;
    Debug) echo 'ERROR: Debug artifacts may not be published.' >&2; exit 2 ;;
    *) echo "ERROR: Invalid build configuration: $3" >&2; exit 2 ;;
  esac
  application="$(normalize_suite_application "$1")"
  target="$(normalize_target "$2")" || exit $?
  if [[ "$application" == "all" || "$target" == "all" ]]; then
    echo 'ERROR: Publish requires one explicit app and platform.' >&2
    exit 2
  fi
  cinter_require_ubuntu || exit $?
  adapter="$(creative_suite_scripts_root)/apps/$application/$target/publish.sh"
  [[ -f "$adapter" ]] || { echo "ERROR: Missing application publish adapter: $adapter" >&2; exit 2; }
  # Only staged Release outputs may be published; the adapter handles destination.
  exec bash "$adapter"
fi

cd "$ROOT_DIR"
exec bash "$CINTER_LAUNCHER" "$@"
