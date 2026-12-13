import time

import fakeredis
import pytest
from fastapi.testclient import TestClient

from job_agents.api import create_app
from job_agents.dispatcher import KubernetesExecutor
from job_agents.ingestion import parse_job_url
from job_agents.queue import JobQueue


def queue(**options):
    return JobQueue(fakeredis.FakeRedis(), gap=(100, 100), **options)


def test_one_job_per_user_and_a_gap_between_submissions():
    jobs = queue()
    now = time.time()
    jobs.push("a", {"run_id": "1"})
    jobs.push("a", {"run_id": "2"})
    jobs.push("b", {"run_id": "3"})
    first, second = jobs.claim(now + 1), jobs.claim(now + 1)
    assert {first["run_id"], second["run_id"]} == {"1", "3"}
    assert jobs.claim(now + 1) is None  # user a already has a browser open

    jobs.done(first, submitted=True, now=now + 1)
    jobs.done(second, submitted=False, now=now + 1)
    assert jobs.claim(now + 50) is None
    assert jobs.claim(now + 102)["run_id"] == "2"


def test_the_gap_survives_an_empty_queue():
    jobs = queue()
    now = time.time()
    jobs.push("a", {"run_id": "1"})
    jobs.done(jobs.claim(now + 1), submitted=True, now=now + 1)
    jobs.push("a", {"run_id": "2"})
    assert jobs.claim(now + 10) is None
    assert jobs.claim(now + 102)["run_id"] == "2"


def test_site_concurrency_is_capped():
    jobs = queue(per_site=1)
    now = time.time()
    jobs.push("a", {"run_id": "1", "site": "lever"})
    jobs.push("b", {"run_id": "2", "site": "lever"})
    first = jobs.claim(now + 1)
    assert jobs.claim(now + 1) is None
    jobs.done(first, submitted=False, now=now + 1)
    assert jobs.claim(now + 2)


def test_worker_job_mounts_only_the_owners_profile(monkeypatch):
    monkeypatch.setenv("WORKER_IMAGE", "image:1")
    executor = KubernetesExecutor(None, None, client=object())
    one = executor.manifest({"id": "t1", "owner": "user:1"})["spec"]
    two = executor.manifest({"id": "t2", "owner": "user:2"})["spec"]
    mount = lambda spec: spec["template"]["spec"]["containers"][0]["volumeMounts"][0]  # noqa: E731
    assert mount(one)["subPath"] != mount(two)["subPath"]
    assert one["backoffLimit"] == 0
    assert one["template"]["spec"]["automountServiceAccountToken"] is False


def test_job_links_are_restricted_to_known_hosts():
    assert parse_job_url("https://jobs.lever.co/acme/ab-1/apply") == ("lever", "acme", "ab-1")
    assert parse_job_url("https://job-boards.greenhouse.io/acme/jobs/42")[2] == "42"
    assert parse_job_url("https://jobs.ashbyhq.com/Acme/x-1/application")[1] == "Acme"
    for url in [
        "https://evil.example/acme/ab-1",
        "http://jobs.lever.co/acme/ab-1",
        "https://evilgreenhouse.io.example/acme/jobs/1",
        "https://jobs.lever.co/../x",
    ]:
        with pytest.raises(ValueError):
            parse_job_url(url)


def fake_job(source, board, posting):
    return {
        "id": f"{source}-{board}-{posting}",
        "title": "Engineer",
        "company": board,
        "description": "Python",
        "source": source,
        "board": board,
        "external_id": posting,
    }


def test_real_applications_need_an_account_and_are_not_duplicated(tmp_path, monkeypatch):
    monkeypatch.setattr("job_agents.api.fetch_job", fake_job)
    monkeypatch.setenv("EXECUTOR", "none")
    monkeypatch.delenv("ALLOW_LOCAL_APPLY", raising=False)
    body = {"source": "lever", "board": "acme", "external_id": "1"}
    with TestClient(create_app(tmp_path)) as client:
        assert client.post("/api/apply", json=body).status_code == 403
        monkeypatch.setenv("ALLOW_LOCAL_APPLY", "1")
        assert client.post("/api/apply", json=body).status_code == 422  # no saved profile
        profile = {"id": "default", "name": "Test Applicant", "email": "test@example.com"}
        assert client.post("/api/profile", json=profile).status_code == 200
        run = client.post("/api/apply", json=body).json()
        assert run["status"] == "queued"
        assert client.post("/api/apply", json=body).status_code == 409
        assert client.get(f"/api/runs/{run['run_id']}").json()["status"] == "queued"
        assert client.post(f"/api/runs/{run['run_id']}/resume", json={}).status_code == 409
        assert (
            client.post(f"/api/runs/{run['run_id']}/takeover/input", json={"type": "key"})
        ).status_code == 409
        client.cookies.clear()
        assert client.get(f"/api/runs/{run['run_id']}").status_code == 404
