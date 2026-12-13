"""Per-ATS facts: where the form lives and how a finished submission looks."""

import re
from urllib.parse import urlencode

from job_agents.ingestion import ATS, BOARD, POSTING
from job_agents.models import Job

HOSTS = {
    "greenhouse": "job-boards.greenhouse.io",
    "lever": "jobs.lever.co",
    "ashby": "jobs.ashbyhq.com",
}
CONFIRMATION = re.compile(
    r"thank(s| you)[^.\n]{0,40}(applying|application|interest)"
    r"|application (has been |was )?(successfully )?(submitted|received|sent)",
    re.I,
)
CONFIRMATION_URL = re.compile(r"/(confirmation|thanks)\b", re.I)


def apply_url(job: Job) -> str:
    """Build the form URL from validated identifiers; never navigate to a caller-supplied URL."""
    if job.source not in ATS or not job.board or not job.external_id:
        raise ValueError("This job has no supported application form.")
    if not BOARD.fullmatch(job.board) or not POSTING.fullmatch(job.external_id):
        raise ValueError("Invalid job board or posting identifier.")
    if job.source == "greenhouse":
        query = urlencode({"for": job.board, "token": job.external_id})
        return f"https://{HOSTS['greenhouse']}/embed/job_app?{query}"
    suffix = "apply" if job.source == "lever" else "application"
    return f"https://{HOSTS[job.source]}/{job.board}/{job.external_id}/{suffix}"
