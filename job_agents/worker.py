"""Run one queued application in one user's isolated browser profile."""

import hashlib
import os
import sys
from pathlib import Path

from job_agents.apply_workflow import ApplyWorkflow
from job_agents.queue import JobQueue, connect
from job_agents.takeover import Relay
from job_agents.workflow import Workflow


def profile_name(owner: str) -> str:
    return hashlib.sha256(owner.encode()).hexdigest()[:32]


def profile_dir(directory: Path, owner: str) -> Path:
    override = os.environ.get("PROFILE_DIR")
    return Path(override) if override else directory / "profiles" / profile_name(owner)


def mark_failed(store, run_id: str, reason: str):
    saved = store.get_run(run_id)
    if not saved or saved.get("status") in {"submitted", "unconfirmed", "failed"}:
        return
    saved |= {"status": "failed", "pending": []}
    saved["trace"] = saved.get("trace", []) + [
        {
            "agent": "queue",
            "message": reason,
            "at": __import__("datetime").datetime.now().isoformat(),
        }
    ]
    store.save_run(run_id, saved)


def execute(task: dict, base: Workflow, directory: Path, queue: JobQueue, **options):
    """Returns after the run finishes or pauses for the user. Releases the user's queue slot."""
    run_id, submitted = task["run_id"], False
    try:
        workflow = ApplyWorkflow(
            base.store,
            base.checkpointer,
            directory,
            profile_dir=profile_dir(directory, task["owner"]),
            relay=Relay(queue.redis),
            **options,
        )
        saved = base.store.get_run(run_id) or {}
        base.store.save_run(run_id, saved | {"status": "running", "pending": []})
        if task["action"] == "resume":
            result = workflow.resume(run_id, task["answer"])
        else:
            result = workflow.start(run_id, task["owner"], task["applicant"], task["job"])
        submitted = bool(result.get("submit_attempted"))
        return result
    except Exception as exc:
        mark_failed(base.store, run_id, f"{type(exc).__name__}: {exc}")
        raise
    finally:
        queue.done(task, submitted)


def main():
    queue = JobQueue(connect())
    task = queue.get(sys.argv[1] if len(sys.argv) > 1 else os.environ["TASK_ID"])
    if not task:
        raise SystemExit("Unknown task")
    directory = Path(os.environ.get("JOB_AGENTS_DATA_DIR", "runtime"))
    base = Workflow(directory)
    try:
        execute(task, base, directory, queue)
    finally:
        base.close()


if __name__ == "__main__":
    main()
