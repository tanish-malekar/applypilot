"""Agents that apply on a real ATS form: tailor, navigate, verify each field, submit."""

import operator
import os
import time
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import tracing_context

from job_agents import answers as answering
from job_agents import resume
from job_agents.ats.scanner import scan
from job_agents.ats.session import ApplySession
from job_agents.ats.sites import apply_url
from job_agents.models import Applicant, Job, ProfileAnswers, QuestionResponses
from job_agents.workflow import event

TAKEOVER_SECONDS = 600
MAX_PASSES = 4


class ApplyState(TypedDict, total=False):
    run_id: str
    owner: str
    applicant: dict
    job: dict
    status: str
    tailored: dict
    cover_letter: str
    fields: list[dict]
    unanswered: list[dict]
    asked: int
    browser: dict
    verification: dict
    receipt: str
    submit_attempted: bool
    trace: Annotated[list[dict], operator.add]


class ApplyWorkflow:
    def __init__(
        self,
        store,
        checkpointer,
        directory: Path,
        profile_dir: Path | None = None,
        relay=None,
        session_factory=ApplySession,
        dry_run: bool | None = None,
    ):
        self.store = store
        self.directory = directory
        self.profile_dir = profile_dir or directory / "profile"
        self.relay = relay
        self.session_factory = session_factory
        self.dry_run = os.environ.get("APPLY_DRY_RUN") == "1" if dry_run is None else dry_run
        self.session = None
        self.graph = self.build().compile(checkpointer=checkpointer)

    def build(self):
        graph = StateGraph(ApplyState)
        for name in ["memory", "tailor", "navigator", "ask", "verifier", "submitter"]:
            graph.add_node(name, getattr(self, name))
        graph.add_edge(START, "memory")
        graph.add_edge("memory", "tailor")
        graph.add_edge("tailor", "navigator")
        graph.add_conditional_edges(
            "navigator",
            lambda s: (
                END if s["status"] == "failed" else ("ask" if s["unanswered"] else "verifier")
            ),
        )
        graph.add_edge("ask", "navigator")
        graph.add_conditional_edges(
            "verifier", lambda s: "submitter" if s["verification"]["passed"] else END
        )
        graph.add_edge("submitter", END)
        return graph

    # Agents

    def memory(self, state):
        profile = dict(state["applicant"])
        saved = self.store.recall(state["owner"])
        for name, value in saved.items():
            if name in ProfileAnswers.model_fields and profile.get(name) is None:
                profile[name] = value
        return {
            "applicant": Applicant.model_validate(profile).model_dump(mode="json"),
            "trace": event("memory", f"Loaded {len(saved.get('answers', {}))} remembered answers."),
        }

    def tailor(self, state):
        applicant = Applicant.model_validate(state["applicant"])
        job = Job.model_validate(state["job"])
        tailored = resume.tailor(applicant, job)
        highlights = "\n".join(f"- {t}" for t in list(tailored["bullets"].values())[:3])
        letter = f"Dear hiring team,\n\nI am applying for the {job.title} role."
        if highlights:
            letter += f" Relevant experience:\n{highlights}"
        letter += f"\n\nThank you for your consideration.\n{applicant.name}"
        how = "tailored by the model" if tailored["mode"] == "llm" else "kept verbatim"
        return {
            "tailored": tailored,
            "cover_letter": letter,
            "trace": event("tailor", f"Resume prepared; bullet wording {how}."),
        }

    def navigator(self, state):
        applicant = Applicant.model_validate(state["applicant"])
        job = Job.model_validate(state["job"])
        saved = self.store.recall(state["owner"]).get("answers", {})
        try:
            session = self._session()
            session.open(apply_url(job))
            if not self._clear_challenge(state, session):
                raise ValueError("The human check was not completed in time.")
            pdf = self.directory / "artifacts" / state["run_id"]
            pdf.mkdir(parents=True, exist_ok=True)
            pdf = pdf / resume.resume_filename(applicant)
            resume.write_pdf(session.context, applicant, state["tailored"], pdf)
            if not session.upload_resume(pdf):
                raise ValueError("The form has no resume upload field.")

            filled, unanswered = {}, []
            # Some forms reveal follow-up questions only after an earlier answer.
            for _ in range(MAX_PASSES):
                fields = [f for f in session.fields() if f.kind != "file" and f.key not in filled]
                if not fields:
                    break
                values, unanswered = answering.resolve(
                    fields, applicant, job, saved, state["cover_letter"]
                )
                if unanswered or not values:
                    break
                for item in fields:
                    if item.key in values:
                        session.fill(item, values[item.key])
                        filled[item.key] = {"label": item.label, "value": values[item.key]}
                session.page.wait_for_timeout(400)
            self.filled = filled
            self.resume_name = pdf.name
            questions = [
                {
                    "id": item.key,
                    "prompt": item.label,
                    "kind": item.kind,
                    "options": item.choices,
                    "memory_key": answering.memory_key(item, job),
                    "suggestion": answering.draft(item.label, applicant, job)
                    if item.kind == "textarea"
                    else "",
                }
                for item in unanswered
            ]
            if questions and state.get("asked", 0) >= 3:
                raise ValueError("The form kept asking for the same answers.")
            shot = self._screenshot(state["run_id"])
            return {
                "status": "needs_information" if questions else "running",
                "unanswered": questions,
                "fields": list(filled.values()),
                "browser": {"screenshot": shot},
                "trace": event(
                    "navigator",
                    f"{len(questions)} questions need your answer."
                    if questions
                    else f"Filled {len(filled)} fields and attached {pdf.name}.",
                ),
            }
        except Exception as exc:
            return self._failed("navigator", exc)

    def ask(self, state):
        response = interrupt(
            {
                "kind": "form_questions",
                "questions": state["unanswered"],
                "message": "Answer once; these are remembered for future applications.",
            }
        )
        values = QuestionResponses.model_validate(response).answers
        saved = self.store.recall(state["owner"]).get("answers", {})
        for question in state["unanswered"]:
            value = values[question["id"]].strip()
            saved[question["memory_key"]] = (
                value.split("\n") if question["kind"] == "checkboxes" else value
            )
        self.store.remember(state["owner"], {"answers": saved})
        return {
            "asked": state.get("asked", 0) + 1,
            "unanswered": [],
            "trace": event("memory", f"Remembered {len(values)} answers."),
        }

    def verifier(self, state):
        errors = []
        current = {item.key: item for item in scan(self.session.page)}
        for key, entry in self.filled.items():
            item = current.get(key)
            try:
                if not item or not self.session.matches(item, entry["value"]):
                    errors.append(f"Field mismatch: {entry['label']}")
            except Exception:
                errors.append(f"Could not read back: {entry['label']}")
        if not self.session.has_resume(self.resume_name):
            errors.append("Resume upload was not confirmed by the form.")
        return {
            "verification": {"passed": not errors, "errors": errors},
            "status": "running" if not errors else "verification_failed",
            "trace": event(
                "verifier",
                f"Read back {len(self.filled)} fields: all match."
                if not errors
                else "; ".join(errors),
            ),
        }

    def submitter(self, state):
        run_id = state["run_id"]
        try:
            if self.dry_run:
                return {
                    "status": "ready_not_submitted",
                    "browser": {"screenshot": self._screenshot(run_id)},
                    "trace": event("submitter", "Dry run: form verified and left unsubmitted."),
                }
            if not self.store.begin_attempt(run_id):
                return {
                    "status": "unconfirmed",
                    "submit_attempted": True,
                    "trace": event("submitter", "Already clicked once; not submitting twice."),
                }
            self.session.click_submit()
            outcome, detail = self.session.wait_for_outcome()
            if outcome == "challenge":
                outcome, detail = self._hand_over(state, self.session, detail)
            result = {"submit_attempted": True, "browser": {"screenshot": self._screenshot(run_id)}}
            if outcome == "submitted":
                return result | {
                    "status": "submitted",
                    "receipt": detail[:300],
                    "trace": event("submitter", "The employer's site confirmed the application."),
                }
            if outcome == "errors":
                self.store.clear_attempt(run_id)
                return result | {
                    "status": "failed",
                    "trace": event("submitter", "The form rejected it: " + "; ".join(detail)),
                }
            return result | {
                "status": "unconfirmed",
                "trace": event(
                    "submitter",
                    "No confirmation appeared. Check your email before applying again.",
                ),
            }
        except Exception as exc:
            return self._failed("submitter", exc)

    # Browser helpers

    def _session(self):
        if not self.session:
            self.session = self.session_factory(self.profile_dir)
        return self.session

    def _failed(self, agent, exc):
        if self.session:
            try:
                return {
                    "status": "failed",
                    "browser": {"screenshot": self._screenshot(None)},
                    "trace": event(agent, f"{type(exc).__name__}: {exc}"),
                }
            except Exception:
                pass
        return {"status": "failed", "trace": event(agent, f"{type(exc).__name__}: {exc}")}

    def _screenshot(self, run_id):
        path = self.directory / "artifacts" / (run_id or "error") / "form.png"
        self.session.screenshot(path)
        return str(path)

    def _clear_challenge(self, state, session) -> bool:
        kind = session.challenge()
        if not kind:
            return True
        outcome, _ = self._hand_over(state, session, kind, finished=lambda: not session.challenge())
        return outcome == "submitted"

    def _hand_over(self, state, session, kind, finished=None):
        """Stream the browser to the user until the site is satisfied or time runs out."""
        if not self.relay:
            return "unknown", ""
        run_id = state["run_id"]
        saved = self.store.get_run(run_id) or {}
        saved |= {"status": "needs_user", "pending": [], "takeover": {"reason": kind}}
        saved["trace"] = saved.get("trace", []) + event(
            "navigator", f"The site asked for a human ({kind.replace('_', ' ')})."
        )
        self.store.save_run(run_id, saved)
        deadline = time.monotonic() + float(os.environ.get("TAKEOVER_SECONDS", TAKEOVER_SECONDS))
        try:
            while time.monotonic() < deadline:
                for item in self.relay.pop_inputs(run_id):
                    session.apply_input(item)
                self.relay.put_frame(run_id, session.frame())
                if finished:
                    if finished():
                        return "submitted", ""
                elif evidence := session.confirmation():
                    return "submitted", evidence
                session.page.wait_for_timeout(500)
            return "unknown", ""
        finally:
            self.relay.clear(run_id)

    # Run control

    def config(self, run_id):
        return {"configurable": {"thread_id": "ats:" + run_id}, "recursion_limit": 30}

    def snapshot(self, run_id):
        snapshot = self.graph.get_state(self.config(run_id))
        if not snapshot.values:
            raise KeyError(run_id)
        result = dict(snapshot.values)
        result["engine"] = "ats"
        result["pending"] = [i.value for task in snapshot.tasks for i in task.interrupts]
        screenshot = result.get("browser", {}).get("screenshot")
        if screenshot and Path(screenshot).is_file():
            self.store.save_artifact(run_id, Path(screenshot).read_bytes())
        self.store.save_run(run_id, result)
        return result

    def _invoke(self, run_id, payload):
        try:
            with tracing_context(enabled=False):
                self.graph.invoke(payload, self.config(run_id))
            return self.snapshot(run_id)
        finally:
            if self.session:
                self.session.close()
                self.session = None

    def start(self, run_id: str, owner: str, applicant: dict, job: dict):
        return self._invoke(
            run_id,
            {
                "run_id": run_id,
                "owner": owner,
                "applicant": applicant,
                "job": job,
                "status": "running",
                "trace": [],
            },
        )

    def resume(self, run_id: str, answer: dict):
        state = self.graph.get_state(self.config(run_id))
        if not any(task.interrupts for task in state.tasks):
            raise ValueError("Run is not waiting for input.")
        return self._invoke(run_id, Command(resume=answer))


def validate_answers(pending: dict, answer: dict) -> dict:
    values = QuestionResponses.model_validate(answer).answers
    questions = {q["id"]: q for q in pending["questions"]}
    if set(values) != set(questions) or any(
        not v.strip() or len(v) > 4000 for v in values.values()
    ):
        raise ValueError("Provide one answer for each question.")
    for key, value in values.items():
        options = questions[key]["options"]
        chosen = value.strip().split("\n") if questions[key]["kind"] == "checkboxes" else [value]
        if options and any(c.strip() not in options for c in chosen):
            raise ValueError("Choose from the offered options.")
    return {"answers": values}
