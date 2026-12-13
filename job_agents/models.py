from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Position(Model):
    title: str = ""
    company: str = ""
    dates: str = ""
    bullets: list[str] = Field(default_factory=list)


class Education(Model):
    school: str = ""
    degree: str = ""
    dates: str = ""


class Applicant(Model):
    id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1)
    email: str = Field(pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    degree: Literal["high_school", "bachelors", "masters", "phd"] | None = None
    graduation_date: date | None = None
    experience_years: float | None = Field(default=None, ge=0)
    location: str | None = None
    work_authorized: bool | None = None
    needs_sponsorship: bool | None = None
    has_clearance: bool | None = None
    skills: list[str] = Field(default_factory=list)
    accomplishments: list[str] = Field(default_factory=list)
    application_answers: dict[str, str] = Field(default_factory=dict)
    phone: str | None = None
    country: str | None = None
    linkedin: str | None = None
    github: str | None = None
    website: str | None = None
    current_company: str | None = None
    experience: list[Position] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)


class ProfileAnswers(Model):
    degree: Literal["high_school", "bachelors", "masters", "phd"] | None = None
    graduation_date: date | None = None
    experience_years: float | None = Field(default=None, ge=0)
    location: str | None = None
    work_authorized: bool | None = None
    needs_sponsorship: bool | None = None
    has_clearance: bool | None = None


class ApplicationQuestion(Model):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    prompt: str = Field(min_length=1, max_length=1000)
    fact_id: str | None = None


class Job(Model):
    id: str = Field(min_length=1)
    title: str
    company: str
    description: str
    skills: list[str] = Field(default_factory=list)
    source: str = "fixture"
    source_url: str | None = None
    board: str | None = None
    external_id: str | None = None
    source_location: str | None = None
    extraction_notes: list[str] = Field(default_factory=list)
    requirement_evidence: dict[str, list[str]] = Field(default_factory=dict)
    questions: list[ApplicationQuestion] = Field(default_factory=list, max_length=30)
    form_layout: Literal["standard", "alternate"] = "standard"
    min_degree: Literal["high_school", "bachelors", "masters", "phd"] | None = None
    graduation_start: date | None = None
    graduation_end: date | None = None
    min_experience_years: float | None = Field(default=None, ge=0)
    allowed_locations: list[str] = Field(default_factory=list)
    requires_work_authorization: bool = True
    offers_sponsorship: bool | None = None
    requires_clearance: bool = False

    @field_validator("questions")
    @classmethod
    def unique_questions(cls, questions):
        if len({q.id for q in questions}) != len(questions):
            raise ValueError("Application question IDs must be unique.")
        return questions


class RunRequest(Model):
    applicant: Applicant
    job: Job


class ApplyRequest(Model):
    source: Literal["greenhouse", "lever", "ashby"]
    board: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}$")
    external_id: str = Field(pattern=r"^[a-zA-Z0-9-]{1,80}$")


class TakeoverInput(Model):
    type: Literal["click", "text", "key", "scroll"]
    x: float | None = Field(default=None, ge=0, le=1)
    y: float | None = Field(default=None, ge=0, le=1)
    text: str | None = Field(default=None, max_length=200)
    key: Literal["Enter", "Tab", "Backspace", "Escape"] | None = None
    dy: float | None = Field(default=None, ge=-800, le=800)


class ReviewDecision(Model):
    approved: bool


class ConstraintResult(Model):
    name: str
    status: Literal["pass", "fail", "unknown", "not_applicable"]
    evidence: str
    missing_profile_field: str | None = None


class Eligibility(Model):
    status: Literal["eligible", "ineligible", "needs_information"]
    checks: list[ConstraintResult]


class ContentSelection(Model):
    fact_ids: list[str] = Field(min_length=1, max_length=12)


class GroundedDocument(Model):
    text: str
    fact_ids: list[str]


class QuestionAnswer(Model):
    id: str
    prompt: str
    answer: str | None
    fact_ids: list[str] = Field(default_factory=list)
    provenance: Literal["profile", "human", "unresolved"]


class QuestionResponses(Model):
    answers: dict[str, str]


class ResumeRewrite(Model):
    fact_id: str
    text: str = Field(min_length=1, max_length=2000)


class PreparedContent(Model):
    text: str
    fact_ids: list[str]
    facts: dict[str, str]
    mode: Literal["deterministic", "ollama", "groq", "sft"]
    rewrites: list[ResumeRewrite] = Field(default_factory=list)
    resume: GroundedDocument | None = None
    cover_letter: GroundedDocument | None = None
    answers: list[QuestionAnswer] = Field(default_factory=list)
