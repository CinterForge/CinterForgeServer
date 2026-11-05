# CinterServer/cinter/scheduling/worker_main.py
import os, sys, time, json, traceback, socket
from pathlib import Path
from datetime import datetime
import os, time, signal, sys


def _parent_alive(ppid: int) -> bool:
    if ppid <= 1:
        return False

    if sys.platform.startswith("win"):
        try:
            import ctypes
            from ctypes import wintypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            SYNCHRONIZE = 0x00100000

            OpenProcess = ctypes.windll.kernel32.OpenProcess
            OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            OpenProcess.restype = wintypes.HANDLE

            GetExitCodeProcess = ctypes.windll.kernel32.GetExitCodeProcess
            GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            GetExitCodeProcess.restype = wintypes.BOOL

            CloseHandle = ctypes.windll.kernel32.CloseHandle
            CloseHandle.argtypes = [wintypes.HANDLE]
            CloseHandle.restype = wintypes.BOOL

            h = OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, ppid)
            if not h:
                return False

            try:
                code = wintypes.DWORD()
                if not GetExitCodeProcess(h, ctypes.byref(code)):
                    return False
                STILL_ACTIVE = 259
                return code.value == STILL_ACTIVE
            finally:
                CloseHandle(h)
        except Exception:
            # If anything goes sideways, fail CLOSED (treat as dead) or fail OPEN.
            # For your case, I recommend fail OPEN so you don't unexpectedly quit.
            return True

    # POSIX
    try:
        os.kill(ppid, 0)
        return True
    except OSError:
        return False

PARENT_PID = int(os.environ.get("HOPE_PARENT_PID", "0") or "0")

# --- DO NOT use print_log until it's imported ---
print("[worker] booting...", flush=True)

# Ensure worker runs in the same packaged app root selected by the native launcher.
# Windows Release must not rediscover this via cwd/sys.executable; that can point
# back at CinterForge.exe and recursively launch the app instead of the worker.
base_dir = os.environ.get("CINTERFORGE_PYTHON_APP", "")
if base_dir:
    base_dir = os.path.realpath(base_dir)
else:
    base_dir = os.path.realpath(os.path.join(os.path.dirname(os.path.realpath(__file__)), "..",".."))
print("[worker] base_dir: " + base_dir, flush=True)

os.chdir(base_dir)
# Make sure repo root is importable regardless of launch cwd
if base_dir not in sys.path:
    sys.path.insert(0, base_dir)

# Also set PYTHONPATH for any subprocesses spawned later
os.environ["PYTHONPATH"] = base_dir + os.pathsep + os.environ.get("PYTHONPATH", "")

# Force sys.executable to the real worker interpreter so multiprocessing/subprocess
# never relaunches CinterForge.exe. Prefer the native launcher contract.
def _default_worker_python() -> str:
    # Packaged workers keep cinterenv inside python/app. Source-tree workers use
    # CinterForge/Builds/cinterenv so the repository contains no environment tree.
    source_repo = os.path.realpath(os.path.join(base_dir, "..", ".."))
    source_builds = os.path.join(source_repo, "Builds", "cinterenv")
    packaged_env = os.path.join(base_dir, "cinterenv")
    env_root = source_builds if os.path.isdir(source_builds) else packaged_env
    if sys.platform.startswith("win"):
        return os.path.join(env_root, "Scripts", "pythonw.exe")
    return os.path.join(env_root, "bin", "python")

venv_py = os.environ.get("CINTERFORGE_WORKER_PYTHON", "") or _default_worker_python()
venv_py = os.path.realpath(venv_py)
if not os.path.exists(venv_py):
    raise FileNotFoundError("worker python not found: " + venv_py)

sys.executable = venv_py
if hasattr(sys, "_base_executable"):
    sys._base_executable = venv_py
os.environ["PYTHONEXECUTABLE"] = venv_py

import multiprocessing as mp
try:
    mp.set_executable(venv_py)
except Exception as e:
    print("[worker] mp.set_executable failed:", repr(e), flush=True)

print("[worker] PYTHONPATH: " + os.environ["PYTHONPATH"], flush=True)

# Now safe to import project logging
from cinter.io.CinterLog import print_log
from cinter.scheduling import api as jobs_api

from cinter.io.CinterSession import CinterSession
from cinter.CinterDispatcher import HandleCinterCommand

import threading, signal

print("[worker] PYTHONEXECUTABLE: " + os.environ["PYTHONEXECUTABLE"], flush=True)

def _start_parent_watchdog(expected_parent_pid: int, poll_s: float = 0.5):
    def _watch():
        while True:
            # Windows: os.getppid() can be unstable; just check parent existence.
            if sys.platform.startswith("win"):
                if not _parent_alive(expected_parent_pid):
                    os._exit(0)
            else:
                # POSIX: reparenting happens; getppid logic is OK-ish.
                ppid = os.getppid()
                if ppid == 1 or ppid != expected_parent_pid:
                    os._exit(0)
            time.sleep(poll_s)

    t = threading.Thread(target=_watch, daemon=True)
    t.start()


def _parse_parent_pid():
    if "--parent-pid" in sys.argv:
        i = sys.argv.index("--parent-pid")
        if i + 1 < len(sys.argv):
            return int(sys.argv[i+1])
    return None


def _parse_job_id():
    if "--job-id" in sys.argv:
        i = sys.argv.index("--job-id")
        if i + 1 < len(sys.argv):
            return sys.argv[i+1]
    return None



def asyncio_run(coro_factory):
    import asyncio
    # Accept either a coroutine object or a zero-arg callable that creates one.
    # If asyncio.run() raises from inside the job, do not try to await the same
    # coroutine again; that masks the real failure with "cannot reuse already awaited coroutine".
    if callable(coro_factory):
        return asyncio.run(coro_factory())
    return asyncio.run(coro_factory)



def _job_root() -> Path:
    return jobs_api._root()   # must match server

def _read_json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))

def _atomic_write_json(p: Path, obj: dict):
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)

def _append_event(jdir: Path, obj: dict):
    with open(jdir / "events.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")

def _set_status(jdir: Path, **updates):
    sp = jdir / "status.json"
    st = _read_json(sp)
    st.update(updates)
    _atomic_write_json(sp, st)

def _is_cancelled(jdir: Path) -> bool:
    try:
        return bool(_read_json(jdir / "status.json").get("cancel_requested"))
    except Exception:
        return True

def _claim_next_ticket(pending: Path, running: Path) -> str | None:
    tickets = sorted(pending.glob("*.job"), key=lambda p: p.stat().st_mtime)
    if not tickets:
        return None
    t = tickets[0]
    try:
        os.replace(t, running / t.name)
        return t.stem
    except FileNotFoundError:
        return None

class _FormValue:
    def __init__(self, value):
        self.value = value

def _build_form_from_payload(payload: dict) -> dict:
    form = {}

    def set_form(k, v):
        form[k] = _FormValue("" if v is None else str(v))

    # payload may already include dict form
    fp = payload.get("form")
    if isinstance(fp, dict) and fp:
        for k, v in fp.items():
            set_form(k, v)
        return form

    # or payload has commandString "/image?{...json...}"
    cs = payload.get("commandString", "") or ""
    if cs.startswith("/image?"):
        import urllib.parse
        raw = urllib.parse.unquote_plus(cs[len("/image?"):])
        data = json.loads(raw)
        for k, v in data.items():
            set_form(k, v)
        return form

    raise ValueError("image job missing payload.form and missing /image?commandString")

def _run_image_job(meta: dict, jdir: Path) -> dict:
    from cinter.ai.CinterDraw import generate_image
    from datetime import datetime
    payload = meta.get("payload", {}) or {}
    cinter = CinterSession(HandleCinterCommand)
    

    cinter.discord_command = False
    cinter.discord_context = None
    cinter.httpRequest = None
    cinter.bridge = None

    cinter.commandString = payload.get("commandString", "") or ""
    cinter.form = _build_form_from_payload(payload)

    cinter.machineName = payload.get("machineName", cinter.machineName)
    cinter.prompt = cinter.form.get("prompt_text", _FormValue("")).value

    cinter.current_number = 1
    cinter.progress_job_dir = str(jdir)

    _set_status(jdir, progress=0.02, message="Starting image generation")

    out_path = asyncio_run(lambda: generate_image(cinter))

    artifacts = jdir / "artifacts"
    artifacts.mkdir(exist_ok=True)
    (artifacts / "image_path.txt").write_text(str(out_path), encoding="utf-8")
    _set_status(jdir, progress=0.98, message="Image generated")

    return {"ok": True, "image_path": str(out_path)}

def _recover_running_tickets(root: Path):
    running = root / "queue" / "running"
    done = root / "queue" / "done"
    pending = root / "queue" / "pending"
    error = root / "queue" / "error"

    if not running.exists():
        return

    for t in running.glob("*.job"):
        job_id = t.stem
        jdir = root / job_id

        # read status to decide where it belongs
        try:
            st = _read_json(jdir / "status.json")
            state = st.get("state")
        except Exception:
            state = None

        if state == "done":
            os.replace(t, done / t.name)
        elif state == "error":
            os.replace(t, error / t.name)
        else:
            # unknown / mid-flight: either requeue or error
            os.replace(t, pending / t.name)


def _move_ticket_or_bust(jdir: Path, src: Path, dst: Path, note: str):
    try:
        os.replace(src, dst)
    except Exception as e:
        # Make it visible in status and result
        _set_status(jdir, state="error", finished_ts=time.time(),
                    message=f"Ticket move failed: {note}", error=repr(e))
        _atomic_write_json(jdir / "result.json", {"error": "ticket_move_failed", "note": note, "detail": repr(e)})
        raise

def _execute_claimed_job(root: Path, job_id: str):
    """Execute one job whose ticket has already been moved to queue/running.

    Windows Release parent now claims pending->running before spawning this
    worker. This worker must not requeue that ticket or try to claim pending
    again for the explicit --job-id path.
    """
    pending = root / "queue" / "pending"
    running = root / "queue" / "running"
    done = root / "queue" / "done"
    error = root / "queue" / "error"
    canceled = root / "queue" / "canceled"
    for d in [pending, running, done, error, canceled]:
        d.mkdir(parents=True, exist_ok=True)

    ticket_name = f"{job_id}.job"
    running_ticket = running / ticket_name
    pending_ticket = pending / ticket_name

    # Backward-compatible recovery: if a developer launches worker_main.py
    # manually with --job-id before the parent claim, claim it here once.
    if not running_ticket.exists() and pending_ticket.exists():
        os.replace(pending_ticket, running_ticket)

    jdir = root / job_id
    print_log(f"[worker] executing claimed job_id={job_id}")
    print_log(f"[worker] running_ticket={running_ticket} exists={running_ticket.exists()}")

    if not running_ticket.exists():
        raise FileNotFoundError(f"claimed running ticket missing: {running_ticket}")

    meta = _read_json(jdir / "meta.json")

    _set_status(jdir, state="running", started_ts=time.time(), progress=0.0, message="Starting")
    _append_event(jdir, {"ts": time.time(), "type": "started"})

    try:
        if _is_cancelled(jdir):
            _set_status(jdir, state="canceled", finished_ts=time.time(), message="Canceled before start")
            os.replace(running_ticket, canceled / ticket_name)
            _append_event(jdir, {"ts": time.time(), "type": "canceled"})
            return

        task = meta.get("task")
        if task == "image":
            result = _run_image_job(meta, jdir)
        else:
            raise ValueError(f"Unknown task: {task}")

        _atomic_write_json(jdir / "result.json", result)
        _set_status(jdir, state="done", finished_ts=time.time(), progress=1.0, message="Done")
        _move_ticket_or_bust(jdir, running_ticket, done / ticket_name, "running->done")
        _append_event(jdir, {"ts": time.time(), "type": "done"})

    except Exception as e:
        tb = traceback.format_exc()
        _atomic_write_json(jdir / "result.json", {"error": repr(e), "traceback": tb})
        _set_status(jdir, state="error", finished_ts=time.time(), message="Error", error=repr(e))
        try:
            os.replace(running_ticket, error / ticket_name)
        except FileNotFoundError:
            pass
        _append_event(jdir, {"ts": time.time(), "type": "error", "error": repr(e)})
        raise


def worker_once(job_id: str):
    root = _job_root()
    print_log("[worker] job_root=" + str(root))
    _execute_claimed_job(root, job_id)


def worker_forever(poll_interval: float = 0.10, max_jobs: int = 0):
    root = _job_root()
    print_log("[worker] job_root=" + str(root))

    pending = root / "queue" / "pending"
    running = root / "queue" / "running"
    done = root / "queue" / "done"
    error = root / "queue" / "error"
    canceled = root / "queue" / "canceled"
    for d in [pending, running, done, error, canceled]:
        d.mkdir(parents=True, exist_ok=True)

    _recover_running_tickets(root)

    jobs_done = 0

    while True:
        if PARENT_PID and not _parent_alive(PARENT_PID):
            print("[worker] parent is gone; exiting", flush=True)
            return

        job_id = _claim_next_ticket(pending, running)
        if not job_id:
            time.sleep(poll_interval)
            continue

        _execute_claimed_job(root, job_id)

        jobs_done += 1
        if max_jobs and jobs_done >= max_jobs:
            print("[worker] max_jobs reached; exiting for respawn", flush=True)
            return

if __name__ == "__main__":
    
    print("main!", flush=True)
    ppid = _parse_parent_pid()
    if ppid is not None:
        _start_parent_watchdog(ppid)

    job_id = _parse_job_id()
    if job_id:
        print("watchdog started - running claimed job " + job_id, flush=True)
        worker_once(job_id)
    else:
        print("watchdog started - waiting forever", flush=True)
        worker_forever(max_jobs=0)