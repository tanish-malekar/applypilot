"""Fill, verify, pause, remember, and submit against copies of each ATS's form markup."""

import threading
from pathlib import Path

import fakeredis
import pytest

from job_agents.apply_workflow import ApplyWorkflow
from job_agents.ats.session import ApplySession
from job_agents.models import Applicant, Job
from job_agents.takeover import Relay
from job_agents.workflow import Workflow

FORMS = Path(__file__).parent / "forms"
pytestmark = pytest.mark.browser


def served(source, query="", before_close=None):
    """A real persistent Chromium session whose network is replaced by a local form."""

    class FixtureSession(ApplySession):
        def __init__(self, profile_dir):
            super().__init__(profile_dir)
            page = (FORMS / f"{source}.html").read_text()
            page = page.replace("window.location.search", repr(query))

            def answer(route):
                if (
                    route.request.resource_type == "document"
                    and "hcaptcha" not in route.request.url
                ):
                    route.fulfill(body=page, content_type="text/html; charset=utf-8")
                else:
                    route.fulfill(body="<p>human check</p>", content_type="text/html")

            self.context.route("**/*", answer)

    return FixtureSession


@pytest.fixture
def person():
    return Applicant(
        id="user:1",
        name="Test Applicant",
        email="test@example.com",
        phone="+1 555 010 0199",
        country="United States",
        location="Boston, MA",
        linkedin="https://linkedin.example/in/test",
        work_authorized=True,
        needs_sponsorship=False,
        current_company="Example Co",
        skills=["Python"],
    )


def job(source):
    return Job(
        id=f"{source}-acme-1",
        title="Engineer",
        company="acme",
        description="Python",
        source=source,
        board="acme",
        external_id="1",
    )


def build(tmp_path, source, **options):
    base = Workflow(tmp_path)
    return base, ApplyWorkflow(
        base.store,
        base.checkpointer,
        tmp_path,
        session_factory=served(source, options.pop("query", "")),
        dry_run=options.pop("dry_run", False),
        **options,
    )


def test_unknown_questions_pause_then_are_remembered(tmp_path, person):
    base, agents = build(tmp_path, "greenhouse")
    args = ("user:1", person.model_dump(mode="json"), job("greenhouse").model_dump(mode="json"))
    paused = agents.start("run-1", *args)
    assert paused["status"] == "needs_information", paused["trace"]
    questions = paused["pending"][0]["questions"]
    assert [q["prompt"] for q in questions] == ["Why do you want to join Acme?"]

    done = agents.resume("run-1", {"answers": {questions[0]["id"]: "I like the product."}})
    assert done["status"] == "submitted", done["trace"]
    assert done["verification"]["passed"]
    filled = {f["label"]: f["value"] for f in done["fields"]}
    assert filled["First Name"] == "Test" and filled["Last Name"] == "Applicant"
    assert filled["Are you authorized to work in the country for which you applied?"] == "Yes"
    assert "Gender" not in filled

    again = agents.start("run-2", *args)
    assert again["status"] == "submitted", again["trace"]
    base.close()


@pytest.mark.parametrize(
    "source,expected",
    [("lever", "How did you hear about us?"), ("ashby", None)],
)
def test_other_layouts(tmp_path, person, source, expected):
    base, agents = build(tmp_path, source)
    result = agents.start(
        "run-1", "user:1", person.model_dump(mode="json"), job(source).model_dump(mode="json")
    )
    if expected:
        question = result["pending"][0]["questions"][0]
        assert question["prompt"] == expected and question["options"] == ["Job board", "Friend"]
        result = agents.resume("run-1", {"answers": {question["id"]: "Job board"}})
    assert result["status"] == "submitted", result["trace"]
    filled = {f["label"]: f["value"] for f in result["fields"]}
    assert "No" in filled.values()
    base.close()


def test_dry_run_never_clicks_submit(tmp_path, person):
    base, agents = build(tmp_path, "ashby", dry_run=True)
    result = agents.start(
        "run-1", "user:1", person.model_dump(mode="json"), job("ashby").model_dump(mode="json")
    )
    assert result["status"] == "ready_not_submitted", result["trace"]
    assert base.store.begin_attempt("run-1")
    base.close()


def test_a_run_is_never_submitted_twice(tmp_path, person):
    base, agents = build(tmp_path, "ashby")
    base.store.begin_attempt("run-1")
    result = agents.start(
        "run-1", "user:1", person.model_dump(mode="json"), job("ashby").model_dump(mode="json")
    )
    assert result["status"] == "unconfirmed", result["trace"]
    base.close()


def test_captcha_is_handed_to_the_user(tmp_path, person, monkeypatch):
    monkeypatch.setenv("TAKEOVER_SECONDS", "20")
    relay = Relay(fakeredis.FakeRedis())
    base, agents = build(tmp_path, "lever", query="captcha", relay=relay)
    saved = base.store.save_run
    seen = threading.Event()

    def watch(run_id, result):
        saved(run_id, result)
        if result.get("status") == "needs_user":
            seen.set()

    base.store.save_run = watch
    original = agents._hand_over

    def human(state, session, kind, finished=None):
        # Stand in for the person: the challenge is solved through the relayed live view.
        session.page.evaluate("solved = true")
        box = session.page.get_by_role("button", name="Submit application").bounding_box()
        session.page.evaluate("document.getElementById('human').style.display = 'none'")
        relay.push_input(
            state["run_id"],
            {
                "type": "click",
                "x": (box["x"] + box["width"] / 2) / 1100,
                "y": (box["y"] + box["height"] / 2) / 800,
            },
        )
        return original(state, session, kind, finished)

    agents._hand_over = human
    paused = agents.start(
        "run-1", "user:1", person.model_dump(mode="json"), job("lever").model_dump(mode="json")
    )
    question = paused["pending"][0]["questions"][0]
    result = agents.resume("run-1", {"answers": {question["id"]: "Friend"}})
    assert seen.is_set()
    assert result["status"] == "submitted", result["trace"]
    base.close()
