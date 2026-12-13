from job_agents import answers, llm, resume
from job_agents.ats.scanner import Field
from job_agents.models import Applicant, Job

PERSON = Applicant(
    id="1",
    name="Test Applicant",
    email="test@example.com",
    country="United States",
    work_authorized=True,
    needs_sponsorship=False,
)
JOB = Job(id="1", title="Engineer", company="acme", description="x")


def ask(label, options=(), required=True, kind="select"):
    return Field("0", kind, label, required, options=[{"label": o, "ap": o} for o in options])


def resolve(item, memory=None):
    values, unknown = answers.resolve([item], PERSON, JOB, memory or {})
    return values.get(item.key), bool(unknown)


def test_legal_answers_only_apply_to_the_profile_country(monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "structured", lambda *a, **k: 1 / 0)  # never consulted
    yes_no = ["Yes", "No"]
    assert resolve(ask("Are you authorized to work in the US?", yes_no)) == ("Yes", False)
    assert resolve(ask("Are you authorized to work in Canada?", yes_no)) == (None, True)
    assert resolve(ask("What is your salary expectation?", kind="text")) == (None, True)


def test_demographics_decline_only_when_required():
    options = ["Female", "Male", "Decline to self-identify"]
    assert resolve(ask("Gender", options))[0] == "Decline to self-identify"
    assert resolve(ask("Gender", options, required=False)) == (None, False)


def test_remembered_answers_are_reused_across_employers():
    item = ask("How many years of Go do you have?", kind="text")
    memory = {answers.memory_key(item, JOB): "3"}
    other = JOB.model_copy(update={"company": "other"})
    assert answers.memory_key(item, other) == answers.memory_key(item, JOB)
    assert resolve(item, memory) == ("3", False)
    essay = ask("Why this team?", kind="textarea")
    assert answers.memory_key(essay, other) != answers.memory_key(essay, JOB)


def test_model_answers_need_evidence(monkeypatch):
    item = ask("Which degree do you hold?", kind="text")
    monkeypatch.setattr(llm, "available", lambda: True)

    def invented(*args, **kwargs):
        return answers.Suggestions(
            answers=[answers.Suggestion(id=item.key, answer="PhD", fact_ids=["made_up"])]
        )

    monkeypatch.setattr(llm, "structured", invented)
    assert resolve(item) == (None, True)


def test_rewrites_cannot_add_numbers_or_technologies():
    source = "Built a Python API serving 200 users."
    assert resume.faithful("Developed a Python API used by 200 users.", source)
    assert not resume.faithful("Built a Python API serving 2,000 users.", source)
    assert not resume.faithful("Built a Python and Kubernetes API serving 200 users.", source)


def test_pdf_import_rejects_other_files():
    try:
        resume.extract_text(b"not a pdf")
    except ValueError as exc:
        assert "PDF" in str(exc)
