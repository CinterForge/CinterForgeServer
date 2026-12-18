# -*- coding: utf-8 -*-

#
# CinterCore.py
# Copyright 2025 CinterForge, Inc.
#
# Runs until user sleeps her



import os    
import json
import time
import threading
import sys
import socket
import argparse
import asyncio
import importlib.util

import os, sys, multiprocessing as mp
from datetime import datetime
# Starting the servers
from cf.io.CinterHTTP import start_http_in_thread
from cf.io.CinterHTTP import start_http_progress_in_thread
from cf.io.CinterHTTP import start_http_files_in_thread
from cf.io.CinterLog import print_log
from cf.io.CinterLocalHTTP import read_native_token, watch_native_owner, native_ready_line

heartIndex = 0

import subprocess, traceback
from contextlib import ExitStack

_real_popen = subprocess.Popen
_real_run = subprocess.run

def _log_spawn(kind, *a, **kw):
    try:
        args = a[0] if a else None
        print_log(f"[spawn-debug] {kind} args={args}")
        # print_log("".join(traceback.format_stack(limit=12)))
    except Exception:
        pass

def Popen_logged(*a, **kw):
    _log_spawn("Popen", *a, **kw)
    return _real_popen(*a, **kw)

def run_logged(*a, **kw):
    _log_spawn("run", *a, **kw)
    return _real_run(*a, **kw)

subprocess.Popen = Popen_logged
subprocess.run = run_logged

#Note - different from Cinter
base_dir = os.path.realpath(os.path.dirname(os.path.realpath(__file__)))
_repo_root = os.path.realpath(os.path.join(base_dir, ".."))
if sys.platform.startswith("win"):
  venv_py = os.path.join(_repo_root, "Builds", "cinterenv", "Scripts", "pythonw.exe")
else:
  venv_py = os.path.join(_repo_root, "Builds", "cinterenv", "bin", "python")

# # 1) Make any code that consults sys.executable not relaunch the app
# sys.executable = venv_py
# if hasattr(sys, "_base_executable"):
#     sys._base_executable = venv_py

# # 2) Make multiprocessing spawn use the venv python
# try:
#     mp.set_executable(venv_py)
# except Exception as e:
#     print_log(f"[embed] mp.set_executable failed: {e}")

# # 3) Some libs also consult this env var
# os.environ["PYTHONEXECUTABLE"] = venv_py


# heartbeat_thread = None
# http_thread2 = None
# http_thread3 = None
discord_thread = None


# Cinter session object
from cf.io.CinterSession import CinterSession
from cf.io.CinterFileIO import cinterforgeProgressPath, cinterforgeProgressImagesPath
from cf.CinterDispatcher import HandleCinterCommand
global gCinter





#############################################################
#  Utilities
#############################################################
import subprocess
from subprocess import DEVNULL
import shutil
_worker_proc = None


def clear_cinterforge_progress_on_launch():
    """Empty the CinterForge progress folder at app launch.

    Stale job tickets in Progress/jobs/queue/pending or running can make the
    worker immediately resume an old conversion/generation after relaunch.
    Keep the Progress directory itself, but remove all launch-stale contents.
    """
    try:
        progress_path = cinterforgeProgressPath()
        if not progress_path:
            print_log("[startup-cleanup] progress path is empty; skipping")
            return

        progress_path = os.path.abspath(progress_path)
        if progress_path in (os.path.abspath(os.sep), os.path.expanduser("~")):
            print_log(f"[startup-cleanup] refusing unsafe progress path: {progress_path}")
            return

        if os.path.exists(progress_path) and not os.path.isdir(progress_path):
            print_log(f"[startup-cleanup] progress path is not a directory: {progress_path}")
            return

        os.makedirs(progress_path, exist_ok=True)

        removed = 0
        preserved_console_logs = 0
        for name in os.listdir(progress_path):
            # Native startup creates the per-run console log before embedded
            # Python starts. Preserve those files here; Main.cpp owns their
            # five-run retention policy.
            if name.startswith("console-") and name.endswith(".log"):
                preserved_console_logs += 1
                continue

            child = os.path.join(progress_path, name)
            try:
                if os.path.isdir(child) and not os.path.islink(child):
                    shutil.rmtree(child)
                else:
                    os.remove(child)
                removed += 1
            except FileNotFoundError:
                continue
            except Exception as e:
                print_log(f"[startup-cleanup] failed to remove {child}: {e}")

        os.makedirs(progress_path, exist_ok=True)
        print_log(
            f"[startup-cleanup] emptied progress folder: {progress_path} "
            f"removed={removed} preserved_console_logs={preserved_console_logs}"
        )
    except Exception as e:
        print_log(f"[startup-cleanup] failed: {e}")


def log_launch_inventory():
    """Write a bounded, shareable startup inventory into the native console log.

    Native Main.cpp already captures stdout/stderr in Progress/console-*.log.
    Keep diagnostics in that single per-run file rather than creating a second log.
    """
    import hashlib
    import platform
    from pathlib import Path

    def report(message):
        print_log(f"[launch-inventory] {message}")

    def inspect_tree(label, root, max_entries=350):
        root = Path(root)
        report(f"TREE {label}: {root} exists={root.exists()}")
        if not root.is_dir():
            return
        directories = 0
        files = 0
        total_bytes = 0
        entries = []
        try:
            for current, directory_names, file_names in os.walk(root, followlinks=False):
                directory_names.sort()
                file_names.sort()
                directories += len(directory_names)
                for name in file_names:
                    file_path = Path(current) / name
                    try:
                        info = file_path.stat()
                        size = info.st_size
                        total_bytes += size
                        files += 1
                        if len(entries) < max_entries:
                            entries.append(f"{file_path.relative_to(root)} size={size}")
                    except OSError as error:
                        entries.append(f"{file_path.relative_to(root)} ERROR={error}")
            report(f"TREE SUMMARY {label}: directories={directories} files={files} bytes={total_bytes}")
            for entry in entries[:max_entries]:
                report(f"  {label}/{entry}")
            if files > max_entries:
                report(f"  {label}: {files - max_entries} additional files omitted (bounded inventory)")
        except Exception as error:
            report(f"TREE ERROR {label}: {error}")

    def inspect_file(label, path):
        path = Path(path)
        if not path.is_file():
            report(f"FILE {label}: {path} MISSING")
            return
        try:
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            report(f"FILE {label}: {path} size={path.stat().st_size} sha256={digest.hexdigest()}")
            # Inspect only explicitly selected non-secret runtime configuration.
            if path.name == "ifplayer_settings.json":
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    report(f"CONTENT {label} top-level keys={sorted(data.keys())}")
                else:
                    report(f"CONTENT {label} JSON type={type(data).__name__}")
        except Exception as error:
            report(f"FILE ERROR {label}: {error}")

    report("========== STARTUP INVENTORY BEGIN ==========")
    report(f"timestamp={datetime.now().astimezone().isoformat()} pid={os.getpid()}")
    report(f"platform={platform.platform()} python={sys.version.split()[0]}")
    report(f"executable={sys.executable} cwd={os.getcwd()} entrypoint={__file__}")
    report(f"python_prefix={sys.prefix} python_base_prefix={sys.base_prefix}")
    for name in ("CINTERFORGE_BUILD_MODE", "CINTERFORGE_INSTALL_STORAGE_ROOT", "CINTERFORGE_STORAGE_ROOT", "CINTERFORGE_STEAM_APP_INSTALL_DIR"):
        report(f"ENV {name}={os.environ.get(name, '<unset>')}")
    try:
        storage_root = Path(cinterforgeProgressPath()).parent
        report(f"storage_root={storage_root}")
        for label in ("DLC", "Registry", "Cards", "Models", "Templates", "Progress"):
            candidate = storage_root / label
            report(f"PATH {label}={candidate} exists={candidate.exists()}")
        inspect_tree("Packs", storage_root / "Packs")
        inspect_tree("PlugIns", storage_root / "PlugIns")
        inspect_tree("Models", storage_root / "Models")
        inspect_tree("Registry", storage_root / "Registry")
    except Exception as error:
        report(f"STORAGE ERROR: {error}")
    application_root = Path(__file__).resolve().parent
    inspect_file("CinterCore.py", application_root / "CinterCore.py")
    inspect_file("CinterDispatcher.py", application_root / "cinter" / "CinterDispatcher.py")
    inspect_file("IFPlayer settings", application_root / "cinter" / "Runtime" / "Engine" / "Settings" / "ifplayer_settings.json")
    inspect_tree("Runtime/Engine", application_root / "cinter" / "Runtime" / "Engine", max_entries=120)
    report("========== STARTUP INVENTORY END ==========")


def _jobs_root():
    """Return the Progress/jobs root used by the disk queue."""
    root = os.path.join(cinterforgeProgressPath(), "jobs")
    for rel in ["queue/pending", "queue/running", "queue/done", "queue/error", "queue/canceled"]:
        os.makedirs(os.path.join(root, rel), exist_ok=True)
    return root


def _queue_dir(name: str) -> str:
    return os.path.join(_jobs_root(), "queue", name)


def _pending_worker_jobs():
    """Return concrete pending .job files. The pending queue is the source of truth."""
    try:
        pending = _queue_dir("pending")
        jobs = []
        for name in os.listdir(pending):
            if name.endswith(".job"):
                jobs.append(os.path.join(pending, name))
        jobs.sort(key=lambda p: os.path.getmtime(p))
        return jobs
    except Exception as e:
        print_log(f"[worker-supervisor] pending check failed: {e}")
        return []


def _pending_worker_job_exists() -> bool:
    """Return True only when there is actual queued worker work."""
    return len(_pending_worker_jobs()) > 0


def _job_dir(job_id: str) -> str:
    return os.path.join(_jobs_root(), job_id)


def _read_json_file(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _atomic_write_json_file(path: str, obj: dict):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _update_job_status(job_id: str, **updates):
    """Best-effort status update from the parent process."""
    try:
        sp = os.path.join(_job_dir(job_id), "status.json")
        status = _read_json_file(sp)
        status.update(updates)
        _atomic_write_json_file(sp, status)
    except Exception as e:
        print_log(f"[worker-supervisor] failed to update job status {job_id}: {e}")


def _append_job_event(job_id: str, event: dict):
    try:
        jdir = _job_dir(job_id)
        event.setdefault("ts", time.time())
        with open(os.path.join(jdir, "events.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
    except Exception as e:
        print_log(f"[worker-supervisor] failed to append job event {job_id}: {e}")


def _claim_next_pending_job_for_worker():
    """Atomically move the oldest pending ticket to running before spawning.

    This is the critical Windows Release fix: the parent consumes the spawn
    trigger before CreateProcess/Popen. If the worker process fails before it
    reaches worker_main.py, the same .job is no longer in pending and cannot
    trigger an infinite process storm.
    """
    pending_jobs = _pending_worker_jobs()
    if not pending_jobs:
        return None

    src = pending_jobs[0]
    name = os.path.basename(src)
    job_id = name[:-4]
    dst = os.path.join(_queue_dir("running"), name)

    try:
        os.replace(src, dst)
    except FileNotFoundError:
        return None
    except Exception as e:
        print_log(f"[worker-supervisor] failed to claim pending job {src}: {e}")
        return None

    print_log(f"[worker-supervisor] claimed job pending->running job_id={job_id} src={src} dst={dst}")
    _update_job_status(job_id, state="starting_worker", message="Starting worker", started_ts=time.time())
    _append_job_event(job_id, {"type": "worker_claimed_by_parent"})
    return job_id


def _mark_claimed_job_spawn_failed(job_id: str, err: str):
    """Move an already-claimed running ticket to error if the worker cannot be spawned."""
    ticket = f"{job_id}.job"
    running = os.path.join(_queue_dir("running"), ticket)
    error = os.path.join(_queue_dir("error"), ticket)
    _update_job_status(job_id, state="error", finished_ts=time.time(), message="Worker failed to start", error=err)
    _append_job_event(job_id, {"type": "worker_spawn_failed", "error": err})
    try:
        if os.path.exists(running):
            os.replace(running, error)
    except Exception as e:
        print_log(f"[worker-supervisor] failed to move failed worker ticket to error job_id={job_id}: {e}")


def worker_supervisor_loop(poll_s: float = 1.0):
    """Claim one pending job, then start one worker for that claimed job.

    The worker no longer claims from pending. The parent does. That makes
    pending a true spawn trigger instead of a repeated hint.
    """
    if os.environ.get("CINTERFORGE_WORKER_CHILD") == "1":
        print_log("[worker-supervisor] disabled in worker child")
        return

    print_log(f"[worker-supervisor] started poll_s={poll_s}")

    while not gCinter.stop_event.is_set():
        try:
            if _worker_proc is not None and _worker_proc.poll() is None:
                time.sleep(poll_s)
                continue

            job_id = _claim_next_pending_job_for_worker()
            if not job_id:
                time.sleep(poll_s)
                continue

            print_log(f"[worker-supervisor] spawning worker for claimed job_id={job_id}")
            start_ai_worker_once(job_id)

        except Exception as e:
            print_log(f"[worker-supervisor] start failed: {e}")
            try:
                print_log(traceback.format_exc())
            except Exception:
                pass

        time.sleep(poll_s)


def start_ai_worker_once(job_id=None):
    global _worker_proc
    global base_dir
    if _worker_proc is not None and _worker_proc.poll() is None:
        return

    if not job_id:
        claimed = _claim_next_pending_job_for_worker()
        if not claimed:
            print_log("[worker] start requested but no pending job could be claimed")
            return
        job_id = claimed

    base_app_dir = os.path.dirname(os.path.realpath(__file__))  # directory containing CinterCore.py

    if sys.platform.startswith("win"):
      # Windows app runtime must never open a visible console for worker launches.
      # Prefer the packaged GUI interpreter path provided by the native app bridge.
      # Do not default to python.exe unless every pythonw.exe candidate is missing.
      py_root = os.environ.get("CINTERFORGE_PYTHON_ROOT") or os.path.dirname(base_app_dir)
      worker_python_env = os.environ.get("CINTERFORGE_WORKER_PYTHON") or ""
      worker_python_candidates = [
          worker_python_env,
          os.path.join(base_app_dir, "cinterenv", "Scripts", "pythonw.exe"),
          os.path.join(py_root, "pythonw.exe"),
      ]
      py = ""
      for candidate in worker_python_candidates:
          if candidate and os.path.exists(candidate):
              py = candidate
              break
      if not py:
          # Last-resort fallback only. The Popen call below also sets
          # CREATE_NO_WINDOW/SW_HIDE so even this should not flash a console.
          py = os.path.join(py_root, "python.exe")
    else:
      py_root = os.environ.get("CINTERFORGE_PYTHON_ROOT") or os.path.dirname(base_app_dir)
      py = os.path.join(base_app_dir, "cinterenv", "bin", "python")
      
    worker_py = os.path.join(base_app_dir, "cinter", "scheduling", "worker_main.py")

    if not os.path.exists(cinterforgeProgressPath()):
        os.makedirs(cinterforgeProgressPath())

    log_path = os.path.join(cinterforgeProgressPath(), "worker.log")
    log = open(log_path, "a", buffering=1)

    env = os.environ.copy()
    app_root = os.environ.get("CINTERFORGE_PYTHON_APP") or base_app_dir

    if sys.platform.startswith("win"):
        # Windows Release uses the bundled embedded Python root. That interpreter
        # needs PYTHONHOME so it can find the stdlib next to python.exe.
        site_packages = os.environ.get("CINTERFORGE_SITE_PACKAGES") or os.path.join(base_app_dir, "cinterenv", "Lib", "site-packages")
        py_root = os.environ.get("CINTERFORGE_PYTHON_ROOT") or os.path.dirname(base_app_dir)
        scripts_root = os.path.join(base_app_dir, "cinterenv", "Scripts")
        dlls_root = os.path.join(py_root, "DLLs")

        env["PYTHONHOME"] = py_root
        env["PYTHONPATH"] = app_root + os.pathsep + site_packages
        env["CINTERFORGE_PYTHON_ROOT"] = py_root
        env["CINTERFORGE_PYTHON_APP"] = app_root
        env["CINTERFORGE_SITE_PACKAGES"] = site_packages

        old_path = env.get("PATH", "")
        path_parts = [scripts_root, dlls_root, py_root]
        env["PATH"] = os.pathsep.join([p for p in path_parts if p]) + (os.pathsep + old_path if old_path else "")
    else:
        # macOS/Linux browser-dev mode launches the worker with cinterenv/bin/python.
        # Do NOT set or inherit PYTHONHOME here. A venv Python with PYTHONHOME
        # pointed at the CinterForge source root cannot find the stdlib encodings
        # package and dies before worker_main.py starts.
        env.pop("PYTHONHOME", None)
        py_root = ""
        scripts_root = os.path.join(base_app_dir, "cinterenv", "bin")

        site_packages = os.environ.get("CINTERFORGE_SITE_PACKAGES") or ""
        if not site_packages:
            lib_root = os.path.join(base_app_dir, "cinterenv", "lib")
            try:
                candidates = []
                if os.path.isdir(lib_root):
                    for name in os.listdir(lib_root):
                        sp = os.path.join(lib_root, name, "site-packages")
                        if name.startswith("python") and os.path.isdir(sp):
                            candidates.append(sp)
                site_packages = candidates[0] if candidates else os.path.join(lib_root, f"python{sys.version_info.major}.{sys.version_info.minor}", "site-packages")
            except Exception:
                site_packages = os.path.join(lib_root, f"python{sys.version_info.major}.{sys.version_info.minor}", "site-packages")

        env["PYTHONPATH"] = app_root + os.pathsep + site_packages
        env["CINTERFORGE_PYTHON_APP"] = app_root
        env["CINTERFORGE_SITE_PACKAGES"] = site_packages

        old_path = env.get("PATH", "")
        env["PATH"] = scripts_root + (os.pathsep + old_path if old_path else "")

    env["PYTHONNOUSERSITE"] = "1"
    env["HOPE_PARENT_PID"] = str(os.getpid())
    env["CINTERFORGE_WORKER_CHILD"] = "1"

    print_log(f"[worker] base_dir={base_app_dir}")
    print_log(f"[worker] worker_py={worker_py} exists={os.path.exists(worker_py)}")
    print_log(f"[worker] log_path={log_path}")
    print_log(f"[worker] selected worker python={py} exists={os.path.exists(py)}")
    print_log(f"[worker] PYTHONHOME={env.get('PYTHONHOME')}")
    print_log(f"[worker] PYTHONPATH={env.get('PYTHONPATH')}")
    print_log(f"[worker] spawning claimed job_id={job_id}")

    args = [py, worker_py, "--parent-pid", str(os.getpid()), "--job-id", job_id]

    try:
        popen_kwargs = {
            "cwd": base_app_dir,
            "env": env,
            "stdin": DEVNULL,
            "stdout": log,
            "stderr": log,
            "start_new_session": False,
            "close_fds": (not sys.platform.startswith("win")),
        }

        if sys.platform.startswith("win"):
            # Belt-and-suspenders: pythonw.exe should not create a console, but
            # if a fallback python.exe is ever used, keep the app silent.
            try:
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE
                popen_kwargs["startupinfo"] = startupinfo
                popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            except Exception as win_spawn_cfg_err:
                print_log(f"[worker] warning: could not configure hidden Windows spawn: {win_spawn_cfg_err}")

        _worker_proc = subprocess.Popen(args, **popen_kwargs)
    except Exception as e:
        err = repr(e)
        print_log(f"[worker] Popen failed for job_id={job_id}: {err}")
        _mark_claimed_job_spawn_failed(job_id, err)
        try:
            log.close()
        except Exception:
            pass
        return

    time.sleep(0.5)
    rc = _worker_proc.poll()
    print_log(f"[worker] pid={_worker_proc.pid} poll={rc} job_id={job_id} (None means running)")
    if rc is not None:
        _mark_claimed_job_spawn_failed(job_id, f"worker exited immediately rc={rc}")

def stop_ai_worker():
    global _worker_proc
    if _worker_proc is None:
        return
    try:
        if _worker_proc.poll() is None:
            _worker_proc.terminate()
            # Optional: wait a bit then kill
            try:
                _worker_proc.wait(timeout=2.0)
            except Exception:
                _worker_proc.kill()
    finally:
        _worker_proc = None


# Do not create a separate logging system here. print_log already writes to Progress.
def start_http_server(*, native_token=None):
    global gCinter
    print_log("[release-startup] starting desktop HTTP listener")
    gCinter.web_server = start_http_in_thread(gCinter, native_token=native_token)
    print_log("[release-startup] desktop HTTP listener ready")

def start_http_server_progress(*, native_token=None):
  global gCinter
  gCinter.progress_server=start_http_progress_in_thread(gCinter, native_token=native_token) 

def start_http_server_files(*, native_token=None):
  global gCinter
  gCinter.file_server=start_http_files_in_thread(gCinter, native_token=native_token) 


def main(args):
  print_log("[release-startup] main entered")
  global gCinter
  # Never attach this credential to CinterSession: its attributes are persisted.
  native_token = None
  owner_watch = None
  stop_event = threading.Event()
  if args.native_session:
      # Read exactly one token line without buffering past it. The launcher
      # retains its write end until shutdown; EOF is the ownership signal.
      with os.fdopen(os.dup(sys.stdin.fileno()), "rb", buffering=0) as pipe:
          native_token = read_native_token(pipe)
      owner_watch = watch_native_owner(sys.stdin.fileno(), stop_event)
  gCinter = CinterSession(HandleCinterCommand)
  gCinter.stop_event = stop_event
  gCinter.gCinterIsAwake = True

  clear_cinterforge_progress_on_launch()
  if args.startup_inventory:
      log_launch_inventory()
  else:
      print_log(f"[release-startup] runtime={__file__} python={sys.executable}; full inventory disabled")

  # Windows Release worker rule:
  #   The supervisor may spawn exactly one worker for a non-empty pending queue.
  #   It must not spawn another until the pending queue becomes empty.
  # Direct worker launch is intentionally disabled. It bypasses the pending-queue gate.
  # threading.Thread(target=start_ai_worker_once, daemon=True).start()

  gCinter.update = None
  gCinter.shutdown = None
  gCinter.serverPort = args.http_server
  if not 1 <= gCinter.serverPort <= 65535:
      raise ValueError(f"Invalid desktop HTTP port: {gCinter.serverPort}")

  print_log(f"[release-startup] starting HTTP listener port={gCinter.serverPort}")
  supervisor = None
  try:
      if stop_event.is_set():
          if owner_watch is not None:
              owner_watch.result()
          return 0
      if args.native_session:
          from cf.io.CinterFileIO import cinterforgeSyncPluginTemplatesFromInstalledDLCModels
          cinterforgeSyncPluginTemplatesFromInstalledDLCModels(force=True)
      start_http_server(native_token=native_token)
      if stop_event.is_set():
          if owner_watch is not None:
              owner_watch.result()
          return 0
      if owner_watch is not None:
          print(native_ready_line(gCinter.serverPort), flush=True)
      if not args.native_session:
          supervisor = threading.Thread(target=worker_supervisor_loop, daemon=True)
          supervisor.start()
      print("Cinter has been restored.")
      print_log("[release-startup] entering keepalive loop")
      while gCinter.gCinterIsAwake and not gCinter.stop_event.is_set():
          gCinter.web_server.check_running()
          gCinter.stop_event.wait(1)
      if owner_watch is not None and owner_watch.done():
          owner_watch.result()
  finally:
      gCinter.stop_event.set()
      # Close listeners before joining the worker supervisor and stopping the
      # worker. ExitStack runs every registered cleanup even if one fails.
      with ExitStack() as cleanup:
          cleanup.callback(stop_ai_worker)
          if supervisor is not None and supervisor.ident is not None:
              cleanup.callback(supervisor.join)
          for name in ("progress_server", "web_server", "file_server"):
              server = getattr(gCinter, name, None)
              if server is not None:
                  cleanup.callback(server.stop)

  print("Sleeping.....")
  return 0


# Iniitalize Cinter
# This is where execution begins
# We start by parsing args and then call main anbd pass in the args
parser = argparse.ArgumentParser()

rser = argparse.ArgumentParser()

parser.add_argument("-s", "--http_server", dest = "http_server", type=int, default = 20380, help="Start Cinter HTTP Server on given port")
parser.add_argument("-d", "--discord_bot", dest = "discord_bot", default = "True", help="Start Discord bot.  Must pass in app token")
parser.add_argument("-l", "--listen",dest ="listen", default = "False", help="Turn on local microphone and listen/reply")

parser.add_argument(
    "--native-session", action="store_true",
    help="Require a private native credential read from the launcher stdin pipe",
)

parser.add_argument("--startup-inventory", action="store_true",
                    help="Explicit diagnostic: recursively inspect storage before startup")

args = parser.parse_args()

# heartbeat_thread = threading.Thread(target=heartbeat, daemon = True)
# http_thread2 = threading.Thread(target=start_http_server_progress, daemon = True)
# http_thread3 = threading.Thread(target=start_http_server_files, daemon = True)

def startServer():
    print_log("[release-startup] startServer entered")
    try:
        main(args)
    except Exception:
        print_log("[release-startup] EXCEPTION in startServer")
        print_log(traceback.format_exc())
        raise
    print("Goodbye")
    sys.exit(0)

if __name__ == "__main__":
    startServer()
