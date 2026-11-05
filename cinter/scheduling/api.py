# cinter/jobs/api.py
import os, json, time, uuid
from pathlib import Path

def _root():
    # pick something you already have: cinterforgeProgressPath() is good
    from cinter.io.CinterFileIO import cinterforgeProgressPath
    r = Path(cinterforgeProgressPath()) / "jobs"
    r.mkdir(parents=True, exist_ok=True)
    for d in ["queue/pending","queue/running","queue/done","queue/error","queue/canceled"]:
        (r / d).mkdir(parents=True, exist_ok=True)
    return r

def _atomic_write_json(path: Path, obj: dict):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)

def submit(task: str, payload: dict) -> dict:
    r = _root()
    job_id = uuid.uuid4().hex
    jdir = r / job_id
    (jdir / "artifacts").mkdir(parents=True, exist_ok=True)

    meta = {"id": job_id, "task": task, "payload": payload, "created_ts": time.time()}
    _atomic_write_json(jdir / "meta.json", meta)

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
    _atomic_write_json(jdir / "status.json", status)
    (jdir / "events.jsonl").write_text(json.dumps({"ts": meta["created_ts"], "type": "created"})+"\n", encoding="utf-8")

    # ticket
    (r / "queue" / "pending" / f"{job_id}.job").write_text(job_id, encoding="utf-8")
    return {"ok": True, "job_id": job_id, "state": "queued"}

def get(job_id: str) -> dict:
    r = _root()
    jdir = r / job_id
    sp = jdir / "status.json"
    if not sp.exists():
        return {"ok": False, "error": "job_not_found"}
    status = json.loads(sp.read_text(encoding="utf-8"))
    rp = jdir / "result.json"
    if rp.exists():
        status["result"] = json.loads(rp.read_text(encoding="utf-8"))
    status["ok"] = True
    return status

def cancel(job_id: str) -> dict:
    r = _root()
    jdir = r / job_id
    sp = jdir / "status.json"
    if not sp.exists():
        return {"ok": False, "error": "job_not_found"}
    status = json.loads(sp.read_text(encoding="utf-8"))
    status["cancel_requested"] = True
    _atomic_write_json(sp, status)
    with open(jdir / "events.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.time(), "type": "cancel_requested"}) + "\n")
    return {"ok": True}
