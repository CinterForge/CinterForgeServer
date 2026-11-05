import os, uuid, time, traceback
from typing import Any, Callable, Dict, Optional

from cinter.scheduling.api import atomic_write_json, read_json, append_jsonl, now


class DiskQueueScheduler:
    def __init__(self, root: str):
        self.root = root
        self.jobs_dir = os.path.join(root, "jobs")
        self.queue_dir = os.path.join(self.jobs_dir, "queue")
        self.pending = os.path.join(self.queue_dir, "pending")
        self.running = os.path.join(self.queue_dir, "running")
        self.done = os.path.join(self.queue_dir, "done")
        self.error = os.path.join(self.queue_dir, "error")
        self.canceled = os.path.join(self.queue_dir, "canceled")

        for d in [self.jobs_dir, self.queue_dir, self.pending, self.running, self.done, self.error, self.canceled]:
            os.makedirs(d, exist_ok=True)

        self.tasks: Dict[str, Callable[["JobContext", Any, str], Any]] = {}

    # ---------------- API ----------------
    def register(self, name: str, fn: Callable[["JobContext", Any, str], Any]) -> None:
        self.tasks[name] = fn

    def submit(self, task: str, payload: Any) -> str:
        if task not in self.tasks:
            raise KeyError(f"Task not registered: {task}")

        job_id = uuid.uuid4().hex
        jdir = self._job_dir(job_id)
        artifacts = os.path.join(jdir, "artifacts")
        os.makedirs(artifacts, exist_ok=True)

        meta = {
            "id": job_id,
            "task": task,
            "created_ts": now(),
            "payload": payload,
        }
        atomic_write_json(os.path.join(jdir, "meta.json"), meta)

        status = {
            "id": job_id,
            "task": task,
            "state": "queued",
            "created_ts": meta["created_ts"],
            "started_ts": 0.0,
            "finished_ts": 0.0,
            "progress": 0.0,
            "message": "",
            "cancel_requested": False,
            "error": None,
        }
        atomic_write_json(os.path.join(jdir, "status.json"), status)
        append_jsonl(os.path.join(jdir, "events.jsonl"), {"ts": meta["created_ts"], "type": "created"})

        # create ticket in pending (tiny file)
        ticket_path = os.path.join(self.pending, f"{job_id}.job")
        with open(ticket_path, "w", encoding="utf-8") as f:
            f.write(job_id)

        return job_id

    def get(self, job_id: str) -> dict:
        jdir = self._job_dir(job_id)
        sp = os.path.join(jdir, "status.json")
        if not os.path.exists(sp):
            return {"ok": False, "error": "job_not_found"}
        status = read_json(sp)
        rp = os.path.join(jdir, "result.json")
        if os.path.exists(rp):
            status["result"] = read_json(rp)
        status["ok"] = True
        return status

    def cancel(self, job_id: str) -> bool:
        jdir = self._job_dir(job_id)
        sp = os.path.join(jdir, "status.json")
        if not os.path.exists(sp):
            return False
        status = read_json(sp)
        status["cancel_requested"] = True
        atomic_write_json(sp, status)
        append_jsonl(os.path.join(jdir, "events.jsonl"), {"ts": now(), "type": "cancel_requested"})
        return True

    # ---------------- Worker loop ----------------
    def worker_forever(self, poll_interval: float = 0.10, max_jobs: int = 0):
        """
        max_jobs:
        0 = infinite (current behavior)
        1 = one job then exit (recommended for MPS stability)
        N = recycle after N jobs
        """
        jobs_done = 0
        while True:
            job_id = self._claim_next_job()
            if not job_id:
                time.sleep(poll_interval)
                continue

            self._execute_job(job_id)
            jobs_done += 1

            if max_jobs and jobs_done >= max_jobs:
                return  # let process exit cleanly


    # ---------------- internals ----------------
    def _job_dir(self, job_id: str) -> str:
        return os.path.join(self.jobs_dir, job_id)

    def _claim_next_job(self) -> Optional[str]:
        # oldest pending ticket
        try:
            tickets = [f for f in os.listdir(self.pending) if f.endswith(".job")]
        except FileNotFoundError:
            return None
        if not tickets:
            return None

        tickets.sort(key=lambda fn: os.path.getmtime(os.path.join(self.pending, fn)))
        fn = tickets[0]
        src = os.path.join(self.pending, fn)
        dst = os.path.join(self.running, fn)

        try:
            os.replace(src, dst)  # atomic claim
        except FileNotFoundError:
            return None

        job_id = fn[:-4]
        return job_id

    def _update_status(self, job_id: str, **updates):
        jdir = self._job_dir(job_id)
        sp = os.path.join(jdir, "status.json")
        status = read_json(sp)
        status.update(updates)
        atomic_write_json(sp, status)

    def _is_cancelled(self, job_id: str) -> bool:
        jdir = self._job_dir(job_id)
        sp = os.path.join(jdir, "status.json")
        try:
            return bool(read_json(sp).get("cancel_requested"))
        except FileNotFoundError:
            return True

    def _execute_job(self, job_id: str):
        jdir = self._job_dir(job_id)
        meta = read_json(os.path.join(jdir, "meta.json"))
        task_name = meta["task"]
        payload = meta["payload"]
        artifacts_dir = os.path.join(jdir, "artifacts")

        # if canceled before start
        if self._is_cancelled(job_id):
            self._update_status(job_id, state="canceled", finished_ts=now(), message="Canceled before start")
            self._move_ticket(job_id, self.canceled)
            append_jsonl(os.path.join(jdir, "events.jsonl"), {"ts": now(), "type": "canceled"})
            return

        self._update_status(job_id, state="running", started_ts=now(), progress=0.0, message="Starting")
        append_jsonl(os.path.join(jdir, "events.jsonl"), {"ts": now(), "type": "started"})

        ctx = JobContext(self, job_id, jdir)

        try:
            result = self.tasks[task_name](ctx, payload, artifacts_dir)

            if self._is_cancelled(job_id):
                self._update_status(job_id, state="canceled", finished_ts=now(), message="Canceled")
                self._move_ticket(job_id, self.canceled)
                append_jsonl(os.path.join(jdir, "events.jsonl"), {"ts": now(), "type": "canceled"})
                return

            atomic_write_json(os.path.join(jdir, "result.json"), {"result": result})
            self._update_status(job_id, state="done", finished_ts=now(), progress=1.0, message="Done")
            self._move_ticket(job_id, self.done)
            append_jsonl(os.path.join(jdir, "events.jsonl"), {"ts": now(), "type": "done"})

        except Exception as e:
            tb = traceback.format_exc()
            self._update_status(job_id, state="error", finished_ts=now(), message="Error", error=repr(e))
            atomic_write_json(os.path.join(jdir, "result.json"), {"error": repr(e), "traceback": tb})
            self._move_ticket(job_id, self.error)
            append_jsonl(os.path.join(jdir, "events.jsonl"), {"ts": now(), "type": "error", "error": repr(e)})

    def _move_ticket(self, job_id: str, dst_folder: str):
        fn = f"{job_id}.job"
        src = os.path.join(self.running, fn)
        dst = os.path.join(dst_folder, fn)
        try:
            os.replace(src, dst)
        except FileNotFoundError:
            pass


class JobContext:
    def __init__(self, scheduler: DiskQueueScheduler, job_id: str, job_dir: str):
        self.s = scheduler
        self.job_id = job_id
        self.job_dir = job_dir
        self._last_status_write = 0.0

    def is_cancelled(self) -> bool:
        return self.s._is_cancelled(self.job_id)

    def set_progress(self, p: float, msg: str = "", throttle_sec: float = 0.10):
        """
        Throttled status updates to reduce disk churn.
        """
        p = max(0.0, min(1.0, float(p)))
        t = now()
        if (t - self._last_status_write) >= throttle_sec or p >= 1.0:
            self.s._update_status(self.job_id, progress=p, message=msg)
            self._last_status_write = t
        append_jsonl(os.path.join(self.job_dir, "events.jsonl"), {"ts": t, "type": "progress", "p": p, "msg": msg})

    def write_partial(self, text: str):
        with open(os.path.join(self.job_dir, "partial.txt"), "w", encoding="utf-8") as f:
            f.write(text)
