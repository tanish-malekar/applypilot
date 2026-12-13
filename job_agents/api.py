import html
import json
import os
import re
import secrets
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from job_agents import resume as resumes
from job_agents.apply_workflow import validate_answers
from job_agents.auth import Accounts
from job_agents.browser import expected_fields
from job_agents.dispatcher import Dispatcher, ThreadExecutor
from job_agents.ingestion import fetch_job, job_from_url, search
from job_agents.models import Applicant, ApplyRequest, PreparedContent, RunRequest, TakeoverInput
from job_agents.queue import JobQueue, connect
from job_agents.takeover import Relay
from job_agents.workflow import Workflow

WEB = Path(__file__).parent / "web"
APP_WEB = WEB / "app"
ACTIVE = {"queued", "running", "needs_information", "needs_user", "submitted", "unconfirmed"}
MAX_QUEUED = 25
EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def create_app(directory: Path | None = None, base_url: str | None = None):
    local_override = directory is not None
    directory = directory or Path(os.environ.get("JOB_AGENTS_DATA_DIR", "runtime"))
    base_url = base_url or os.environ.get("JOB_AGENTS_BASE_URL", "http://127.0.0.1:8000")

    @asynccontextmanager
    async def lifespan(app):
        if accounts.required and not accounts.enabled and not local_override:
            raise RuntimeError("Configure SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY together.")
        if accounts.required and not os.environ.get("DATABASE_URL") and not local_override:
            raise RuntimeError("DATABASE_URL is required for durable account storage.")
        app.state.workflow = Workflow(
            directory, base_url, content_mode=os.environ.get("CONTENT_MODE", "deterministic")
        )
        try:
            app.state.queue = JobQueue(connect())
        except RuntimeError:
            # Without Redis the sandbox still works; real applications are switched off.
            app.state.queue = None
        app.state.relay = app.state.queue and Relay(app.state.queue.redis)
        dispatcher = None
        # On Kubernetes a separate dispatcher starts worker Jobs; locally threads do the work.
        if app.state.queue and os.environ.get("EXECUTOR", "thread") == "thread":
            dispatcher = Dispatcher(
                app.state.queue,
                ThreadExecutor(app.state.workflow, directory, app.state.queue),
            )
            thread = threading.Thread(target=dispatcher.run, daemon=True)
            thread.start()
        yield
        if dispatcher:
            dispatcher.stopped.set()
            thread.join(timeout=5)
            dispatcher.executor.pool.shutdown(wait=False, cancel_futures=True)
        app.state.workflow.close()

    app = FastAPI(title="ApplyPilot", version="0.1.0", lifespan=lifespan)
    app.mount("/assets", StaticFiles(directory=APP_WEB / "assets", check_dir=False), name="assets")

    accounts = Accounts()
    admission = threading.BoundedSemaphore(2)

    @app.middleware("http")
    async def visitor_session(request: Request, call_next):
        session = request.cookies.get("visitor", "")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{32}", session):
            session = secrets.token_urlsafe(24)
        request.state.visitor = session
        request.state.account = None
        protected = request.url.path.startswith(
            ("/api/runs", "/api/profile", "/api/me", "/api/apply")
        )
        authorization = request.headers.get("authorization", "")
        if protected and (accounts.required or authorization):
            try:
                user = await accounts.verify(authorization)
                request.state.account = user
                request.state.visitor = "user:" + user["id"]
            except HTTPException as exc:
                return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        response = await call_next(request)
        response.set_cookie(
            "visitor",
            session,
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
            max_age=86400 * 30,
        )
        return response

    def require_owner(request, run_id):
        if not request.app.state.workflow.store.owns(str(run_id), request.state.visitor):
            raise HTTPException(404, "Run not found")

    def require_account(request):
        """Real applications go out under a person's name, so anonymous visitors cannot send any."""
        if not request.state.account and os.environ.get("ALLOW_LOCAL_APPLY") != "1":
            raise HTTPException(403, "Sign in to apply to real jobs.")

    def saved_run(request, run_id):
        require_owner(request, run_id)
        return request.app.state.workflow.store.get_run(str(run_id))

    def enqueue(request, run_id, job, task, front=False):
        request.app.state.queue.push(
            request.state.visitor,
            {**task, "run_id": run_id, "site": job["source"]},
            front=front,
        )

    @app.get("/privacy", response_class=HTMLResponse)
    @app.get("/auth/recovery", response_class=HTMLResponse)
    @app.get("/auth/callback", response_class=HTMLResponse)
    @app.get("/reset-password", response_class=HTMLResponse)
    @app.get("/signup", response_class=HTMLResponse)
    @app.get("/login", response_class=HTMLResponse)
    @app.get("/app", response_class=HTMLResponse)
    @app.get("/demo", response_class=HTMLResponse)
    @app.get("/practice", response_class=HTMLResponse)
    @app.get("/", response_class=HTMLResponse)
    def home():
        if not (APP_WEB / "index.html").is_file():
            raise HTTPException(
                503, "Build the React frontend: npm ci and npm run build in frontend/."
            )
        return FileResponse(APP_WEB / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/health")
    def health():
        return {"status": "ok", "dry_run": os.environ.get("APPLY_DRY_RUN") == "1"}

    @app.get("/api/auth/config")
    async def auth_config():
        config = await accounts.public_config()
        return config | {"local_apply": os.environ.get("ALLOW_LOCAL_APPLY") == "1"}

    @app.get("/api/me")
    def me(request: Request):
        return {"user": request.state.account}

    @app.get("/api/profile")
    def profile(request: Request):
        saved = request.app.state.workflow.store.get_profile(request.state.visitor)
        if saved:
            return saved
        if request.state.account:
            user = request.state.account
            return Applicant(
                id="default", name=user["name"] or user["email"].split("@")[0], email=user["email"]
            ).model_dump(mode="json")
        return json.loads((EXAMPLES / "applicant.json").read_text())

    @app.post("/api/profile")
    def save_profile(body: Applicant, request: Request):
        body.id = "default"
        data = body.model_dump(mode="json")
        request.app.state.workflow.store.save_profile(request.state.visitor, data)
        return data

    @app.get("/api/demo")
    def demo():
        return {
            "applicant": json.loads((EXAMPLES / "applicant.json").read_text()),
            "jobs": json.loads((EXAMPLES / "jobs.json").read_text()),
        }

    @app.get("/api/jobs")
    def discover(board: str = "arvaintelligence", query: str = "", source: str = "greenhouse"):
        try:
            return {"source": source, "board": board, "jobs": search(source, board, query)}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                raise HTTPException(404, "No job board with that name.") from exc
            raise HTTPException(502, "The job feed is unavailable; try again later.") from exc
        except (httpx.HTTPError, KeyError) as exc:
            raise HTTPException(502, "The job feed is unavailable; try again later.") from exc

    @app.get("/api/jobs/from-url")
    def posting(url: str):
        try:
            return job_from_url(url)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except (httpx.HTTPError, KeyError) as exc:
            raise HTTPException(404, "That posting could not be loaded.") from exc

    @app.post("/api/profile/resume")
    async def import_resume(request: Request):
        require_account(request)
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > 5_000_000:
                raise HTTPException(413, "Upload a PDF resume under 5 MB.")
        try:
            return await run_in_threadpool(resumes.parse, bytes(data))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, "Resume reading is unavailable; try again shortly.") from exc

    @app.post("/api/apply")
    def apply(body: ApplyRequest, request: Request):
        require_account(request)
        if not request.app.state.queue:
            raise HTTPException(503, "Real applications are not enabled on this server.")
        owner = request.state.visitor
        store = request.app.state.workflow.store
        saved = store.get_profile(owner)
        if not saved or not saved.get("name", "").strip():
            raise HTTPException(422, "Save your profile before applying.")
        try:
            job = fetch_job(body.source, body.board, body.external_id)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except (httpx.HTTPError, KeyError) as exc:
            raise HTTPException(502, "That posting could not be loaded.") from exc
        if any(r["status"] in ACTIVE for r in store.job_runs(owner, job["id"])):
            raise HTTPException(409, "You already have an application for this job.")
        if request.app.state.queue.position(owner) >= MAX_QUEUED:
            raise HTTPException(429, "Your queue is full. Wait for some applications to finish.")
        applicant = Applicant.model_validate(saved | {"id": owner}).model_dump(mode="json")
        run_id = str(uuid4())
        run = {
            "run_id": run_id,
            "engine": "ats",
            "status": "queued",
            "job": job,
            "applicant": applicant,
            "trace": [],
            "pending": [],
        }
        store.save_run(run_id, run)
        store.claim(run_id, owner)
        enqueue(request, run_id, job, {"action": "start", "applicant": applicant, "job": job})
        return run

    @app.post("/api/runs")
    def start(body: RunRequest, request: Request):
        if not admission.acquire(blocking=False):
            raise HTTPException(429, "Application workers are busy. Try again shortly.")
        try:
            body.applicant.id = (
                request.state.visitor
                + ":"
                + ("default" if request.state.account else body.applicant.id[:60])
            )
            run = request.app.state.workflow.start(body)
            request.app.state.workflow.store.claim(run["run_id"], request.state.visitor)
            return run
        finally:
            admission.release()

    @app.get("/api/runs")
    def runs(request: Request):
        return request.app.state.workflow.store.list_runs(request.state.visitor)

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: UUID, request: Request):
        saved = saved_run(request, run_id)
        if saved and saved.get("engine") == "ats":
            return saved
        workflow = request.app.state.workflow
        with workflow.lock:
            try:
                return workflow.snapshot(str(run_id))
            except KeyError:
                raise HTTPException(404, "Run not found") from None

    @app.post("/api/runs/{run_id}/resume")
    def resume(run_id: UUID, body: dict, request: Request):
        saved = saved_run(request, run_id)
        if saved and saved.get("engine") == "ats":
            if saved["status"] != "needs_information" or not saved.get("pending"):
                raise HTTPException(409, "This application is not waiting for answers.")
            try:
                answer = validate_answers(saved["pending"][0], body)
            except (ValueError, ValidationError) as exc:
                raise HTTPException(422, str(exc)) from exc
            saved |= {"status": "queued", "pending": []}
            request.app.state.workflow.store.save_run(str(run_id), saved)
            enqueue(
                request, str(run_id), saved["job"], {"action": "resume", "answer": answer}, True
            )
            return saved
        if not admission.acquire(blocking=False):
            raise HTTPException(429, "Application workers are busy. Try again shortly.")
        try:
            return request.app.state.workflow.resume(str(run_id), body)
        except KeyError:
            raise HTTPException(404, "Run not found") from None
        except (ValueError, ValidationError) as exc:
            raise HTTPException(422, str(exc)) from exc
        finally:
            admission.release()

    @app.get("/api/runs/{run_id}/takeover/frame")
    def takeover_frame(run_id: UUID, request: Request):
        require_owner(request, run_id)
        relay = request.app.state.relay
        frame = relay and relay.get_frame(str(run_id))
        if not frame:
            raise HTTPException(404, "No live view right now.")
        return Response(frame, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.post("/api/runs/{run_id}/takeover/input")
    def takeover_input(run_id: UUID, body: TakeoverInput, request: Request):
        saved = saved_run(request, run_id)
        if not saved or saved.get("status") != "needs_user":
            raise HTTPException(409, "This application is not waiting for you.")
        request.app.state.relay.push_input(str(run_id), body.model_dump(exclude_none=True))
        return {"ok": True}

    @app.get("/api/runs/{run_id}/screenshot")
    def screenshot(run_id: UUID, request: Request):
        require_owner(request, run_id)
        run = request.app.state.workflow.store.get_run(str(run_id))
        if not run or not run.get("browser", {}).get("screenshot"):
            raise HTTPException(404, "Screenshot not available")
        png = request.app.state.workflow.store.get_artifact(str(run_id))
        if png:
            return Response(
                png, media_type="image/png", headers={"Cache-Control": "private, no-store"}
            )
        path = Path(run["browser"]["screenshot"])
        if not path.is_file():
            raise HTTPException(404, "Screenshot not available")
        return FileResponse(
            path, media_type="image/png", headers={"Cache-Control": "private, no-store"}
        )

    @app.get("/sandbox/{run_id}", response_class=HTMLResponse)
    def sandbox(run_id: UUID, request: Request):
        state = request.app.state.workflow.graph.get_state(
            request.app.state.workflow.config(str(run_id))
        ).values
        if not state:
            raise HTTPException(404, "Run not found")
        page = (
            (WEB / "sandbox.html")
            .read_text()
            .replace("__RUN_ID__", str(run_id))
            .replace("__COMPANY__", html.escape(state["job"]["company"]))
            .replace("__TITLE__", html.escape(state["job"]["title"]))
        )

        if state["job"].get("form_layout") == "alternate":
            # Same accessible labels, different IDs and a two-column layout.
            for key in [
                "name",
                "email",
                "location",
                "work_authorized",
                "needs_sponsorship",
                "cover_letter",
                "application_answers",
                "resume",
            ]:
                page = page.replace(f'for="{key}"', f'for="alternate-{key}"').replace(
                    f'id="{key}"', f'id="alternate-{key}"'
                )
            page = page.replace(
                '<form id="application">',
                '<form id="application" style="display:grid;'
                'grid-template-columns:1fr 2fr;gap:10px">',
            )
        return page

    @app.post("/sandbox/{run_id}/submit")
    async def submit(run_id: UUID, request: Request):
        workflow = request.app.state.workflow
        state = workflow.graph.get_state(workflow.config(str(run_id))).values
        if (
            not state
            or state.get("eligibility", {}).get("status") != "eligible"
            or not state.get("verification", {}).get("passed")
            or not state.get("decision", {}).get("approved")
        ):
            raise HTTPException(409, "Workflow has not approved this sandbox application")
        payload = await request.json()
        required = expected_fields(
            Applicant.model_validate(state["applicant"]),
            PreparedContent.model_validate(state["content"]),
        )
        if payload.get("fields") != required or payload.get("resume_name") != "resume.txt":
            raise HTTPException(422, "Submitted fields differ from the approved application")
        receipt = workflow.store.submit(str(run_id), payload)
        return {"receipt_id": receipt["receipt_id"]}

    return app


app = create_app()
