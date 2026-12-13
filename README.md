# ApplyPilot

**Discover opportunities. Prepare grounded applications. Stay in control.**

ApplyPilot is a multi-agent job-application platform. LangGraph agents tailor your resume to a role, fill the real Greenhouse, Lever, or Ashby form with Playwright, read every field back to verify it, and submit. They stop only for a question nobody has answered yet, or a human check such as a CAPTCHA.

[Deployment guide](docs/DEPLOYMENT.md) · [Account setup](docs/ACCOUNTS_SETUP.md) · [Evaluation](docs/EVALUATION.md)

![ApplyPilot React workspace](docs/assets/applypilot-workspace.jpg)

## What you can do

- **Find live roles** on Greenhouse, Lever, or Ashby, or paste a job link.
- **Import your resume** (PDF) into an editable profile.
- **Apply** to a role. The tailored PDF resume uses only facts in your profile: a rewrite that changes a number or names a new technology is discarded in favour of your own wording.
- **Answer once.** New required questions pause the run; the answer is remembered for later forms.
- **Take over** from a live view when a site asks for a CAPTCHA or an emailed code. Nothing tries to solve or bypass the check.
- **Review what happened:** filled fields, screenshot, confirmation text, and the agent trace.
- **Try the sandbox** at `/demo`, which sends nothing to anyone.

## Architecture

```mermaid
flowchart TD
    U[React app] --> A[FastAPI]
    A --> Q[(Redis queue, one lane per user)]
    Q --> D[Dispatcher]
    D --> J[Kubernetes Job: isolated Chromium profile]
    J --> M[Memory] --> T[Resume tailor] --> N[Form navigator]
    N -->|unknown required question| H[Ask the user] --> N
    N --> V[Field verifier]
    V -->|all match| S[Submit once]
    N & S -->|CAPTCHA or email code| L[Live takeover]
    J & A --> P[(Supabase PostgreSQL)]
```

| Concern | How it works |
| --- | --- |
| Isolation | Each user has a persistent Chromium profile directory; a worker Job mounts only its own |
| Pacing | One running application per user, a random 90–240 s gap between submissions, a per-ATS cap |
| No double submits | The submit click is claimed in the database first, and Jobs are never retried |
| Grounding | Legal and demographic answers come only from the profile or from you, never from a model |
| Network | Worker pods reach the public internet, DNS, and Redis only |

## Run locally

Requires Python 3.11+ and Node.js 24.

```bash
git clone https://github.com/tanish-malekar/applypilot.git
cd applypilot
cd frontend
npm ci
npm run build
cd ..
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.lock
pip install --no-deps -e .
python -m playwright install chromium
python scripts/start-server.py
```

Open http://127.0.0.1:8000. For frontend development, keep the API running and use `npm run dev` in `frontend/`; Vite proxies API requests to the local backend. Rebuild before running or deploying the production interface. Runtime screenshots, generated resumes, applicant facts, and checkpoints are stored in ignored `runtime/`.

## Learned agents

See [SFT, DOM reinforcement learning, and paired evaluation](learning/README.md) for training commands, dataset schemas, adapter loading, and a 150-posting reporting protocol. Learned models integrate into the existing LangGraph content/application/verification stages and preserve the review interrupt. The default hosted configuration uses deterministic content and label-based browser actions.

## AI configuration

| Mode | Configuration | Behavior |
| --- | --- | --- |
| Credential-free | `CONTENT_MODE=deterministic` | Renders verified facts without an LLM call |
| Groq | `CONTENT_MODE=groq`, `GROQ_API_KEY` | Uses a hosted model to select and order relevant fact IDs |
| Ollama | `CONTENT_MODE=ollama`, `OLLAMA_MODEL` | Uses an installed local model for fact selection |

Groq defaults to `GROQ_MODEL=openai/gpt-oss-20b`. Configure credentials as environment secrets; never commit them. The hosted platform uses Groq, and its model-backed discovery-to-receipt workflow has been verified. Local Ollama requires a separately installed model.

## Validation

```bash
cd frontend && npm ci && npm run build && cd ..
ruff check .
pytest -q -m 'not browser'
python scripts/evaluate.py
# With the local server already running:
RUN_BROWSER_TESTS=1 pytest -q -m browser
python scripts/evaluate_integrated.py
applypilot demo --approve-sandbox
applypilot eligibility
```

The suite covers workflow and API behavior, account isolation and token rejection, five Chromium browser tests, and a PostgreSQL restart/resume test. Browser auth tests use an isolated provider fixture; real Google and email delivery require live provider verification. Set `PG_TEST_DATABASE_URL` to an isolated PostgreSQL database to run the persistence test. GitHub Actions provisions this database automatically. The eligibility smoke set matches all 16 labeled synthetic scenarios; this small fixture set does not establish accuracy on real job postings. [Eligibility results](docs/day1-eligibility-results.json) · [Integrated evaluation and limitations](docs/EVALUATION.md)

## Hosting and data

The hosted setup is k3s on a free Oracle Cloud VM with Supabase for accounts and storage; see the [deployment guide](docs/DEPLOYMENT.md). Locally, with no `REDIS_URL`, an in-memory queue and worker threads are used (`pip install fakeredis`). Set `ALLOW_LOCAL_APPLY=1` to use real-form applying without accounts on your own machine, and `APPLY_DRY_RUN=1` to stop before submitting.

Respect each employer's application terms and limits. ApplyPilot applies only to postings you choose.
