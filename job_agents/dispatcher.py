"""Hand paced tasks to workers: Kubernetes Jobs in production, threads for local development."""

import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from job_agents import worker

log = logging.getLogger("applypilot.dispatcher")
SERVICE_ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")


class ThreadExecutor:
    def __init__(self, base, directory, queue, **options):
        self.base, self.directory, self.queue, self.options = base, directory, queue, options
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="apply")
        self.futures = {}

    def start(self, task):
        self.futures[task["id"]] = self.pool.submit(
            worker.execute, task, self.base, self.directory, self.queue, **self.options
        )

    def reap(self, task):
        future = self.futures.get(task["id"])
        if future is None:  # the process restarted and the thread is gone
            worker.mark_failed(self.base.store, task["run_id"], "The service restarted.")
            self.queue.done(task, False)
        elif future.done():
            if error := future.exception():
                log.error("application failed: %s", type(error).__name__)
            self.futures.pop(task["id"])


class KubernetesExecutor:
    """One Job per application; each mounts only its owner's directory of the profile volume."""

    def __init__(self, base, queue, client=None):
        self.base, self.queue = base, queue
        self.namespace = os.environ.get("POD_NAMESPACE", "applypilot")
        self.image = os.environ["WORKER_IMAGE"]
        self.client = client or httpx.Client(
            base_url="https://kubernetes.default.svc",
            verify=str(SERVICE_ACCOUNT / "ca.crt"),
            timeout=20,
        )

    def headers(self):
        return {"Authorization": "Bearer " + (SERVICE_ACCOUNT / "token").read_text()}

    def manifest(self, task):
        return {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {"name": f"apply-{task['id']}", "labels": {"app": "applypilot-worker"}},
            "spec": {
                "backoffLimit": 0,  # never retry automatically: a retry could apply twice
                "activeDeadlineSeconds": 1400,
                "ttlSecondsAfterFinished": 600,
                "template": {
                    "metadata": {"labels": {"app": "applypilot-worker"}},
                    "spec": {
                        "restartPolicy": "Never",
                        # The kubelet creates a new user's directory as root; hand it to
                        # the unprivileged browser user before the worker starts.
                        "initContainers": [
                            {
                                "name": "own-profile",
                                "image": self.image,
                                "command": ["chown", "1000:1000", "/profile"],
                                "securityContext": {
                                    "runAsUser": 0,
                                    "runAsNonRoot": False,
                                    "allowPrivilegeEscalation": False,
                                    "capabilities": {"drop": ["ALL"], "add": ["CHOWN"]},
                                },
                                "volumeMounts": [
                                    {
                                        "name": "profiles",
                                        "mountPath": "/profile",
                                        "subPath": worker.profile_name(task["owner"]),
                                    }
                                ],
                            }
                        ],
                        "automountServiceAccountToken": False,
                        "securityContext": {
                            "runAsNonRoot": True,
                            "runAsUser": 1000,
                            "fsGroup": 1000,
                        },
                        "containers": [
                            {
                                "name": "worker",
                                "image": self.image,
                                "command": ["python", "-m", "job_agents.worker", task["id"]],
                                "env": [{"name": "PROFILE_DIR", "value": "/profile"}],
                                "envFrom": [{"secretRef": {"name": "applypilot-env"}}],
                                "resources": {
                                    "requests": {"cpu": "250m", "memory": "700Mi"},
                                    "limits": {"cpu": "2", "memory": "2Gi"},
                                },
                                "securityContext": {
                                    "allowPrivilegeEscalation": False,
                                    "capabilities": {"drop": ["ALL"]},
                                },
                                "volumeMounts": [
                                    {
                                        "name": "profiles",
                                        "mountPath": "/profile",
                                        "subPath": worker.profile_name(task["owner"]),
                                    },
                                    {"name": "shm", "mountPath": "/dev/shm"},
                                ],
                            }
                        ],
                        "volumes": [
                            {
                                "name": "profiles",
                                "persistentVolumeClaim": {"claimName": "applypilot-profiles"},
                            },
                            {"name": "shm", "emptyDir": {"medium": "Memory", "sizeLimit": "512Mi"}},
                        ],
                    },
                },
            },
        }

    @property
    def jobs_url(self):
        return f"/apis/batch/v1/namespaces/{self.namespace}/jobs"

    def start(self, task):
        response = self.client.post(self.jobs_url, json=self.manifest(task), headers=self.headers())
        response.raise_for_status()

    def reap(self, task):
        response = self.client.get(f"{self.jobs_url}/apply-{task['id']}", headers=self.headers())
        if response.status_code == 404:
            status = {"failed": 1}
        else:
            response.raise_for_status()
            status = response.json().get("status", {})
        if status.get("failed"):
            worker.mark_failed(self.base.store, task["run_id"], "The browser worker stopped.")
            self.queue.done(task, True)  # it may have clicked submit, so keep the gap
        elif status.get("succeeded"):
            self.queue.done(task, False)  # a no-op when the worker already released its slot


class Dispatcher:
    def __init__(self, queue, executor, max_workers: int | None = None):
        self.queue, self.executor = queue, executor
        self.max_workers = max_workers or int(os.environ.get("MAX_WORKERS", "2"))
        self.stopped = threading.Event()

    def tick(self):
        for task in self.queue.running():
            self.executor.reap(task)
        while len(self.queue.running()) < self.max_workers:
            task = self.queue.claim()
            if not task:
                return
            try:
                self.executor.start(task)
            except Exception as exc:
                log.error("could not start worker: %s", type(exc).__name__)
                worker.mark_failed(
                    self.executor.base.store, task["run_id"], "No browser worker could be started."
                )
                self.queue.done(task, False)

    def run(self):
        while not self.stopped.is_set():
            try:
                self.tick()
            except Exception as exc:
                log.error("dispatch loop error: %s", type(exc).__name__)
            self.stopped.wait(2)


def main():
    from job_agents.queue import JobQueue, connect
    from job_agents.workflow import Workflow

    logging.basicConfig(level=logging.INFO)
    directory = Path(os.environ.get("JOB_AGENTS_DATA_DIR", "runtime"))
    base = Workflow(directory)
    queue = JobQueue(connect())
    time.sleep(1)
    Dispatcher(queue, KubernetesExecutor(base, queue)).run()


if __name__ == "__main__":
    main()
