# PRAXA — AI Career Assistant

I built PRAXA during my AI Engineering course at Turing College in 2026. It helps with finding jobs, preparing a CV and cover letter, and practising for interviews.

**[Try PRAXA](https://praxa-302186342151.europe-west1.run.app/)**

## Why I built it

For each application, there is a job description to understand, experience to match and an interview to prepare for. I wanted to bring these steps into one application, using the information in the applicant's CV.

My cybersecurity background also influenced the project. I wanted to check which information the application uses, what its agents can do and how to review their results. For example, a generated cover letter should describe the person's experience without adding skills they do not have.

## What you can do

- Find or add a job posting and compare it with your CV.
- Generate a CV and cover letter, with a second model checking for unsupported claims.
- Practise interviews through text or voice and receive structured feedback.
- Ask questions using your CV and a library of career and technical notes.
- Keep track of applications, notes and follow-up dates.
- Review stored information and export or delete your account data.

## Technology

| Area | Implementation |
|---|---|
| Backend | Python 3.12+, FastAPI, Pydantic, SQLAlchemy |
| Frontend | React, TypeScript, Vite, Tailwind CSS |
| LLM integration | OpenAI-compatible APIs through OpenRouter; configurable models and fallback behaviour |
| Retrieval | Chroma, sentence-transformers, BM25 and cross-encoder reranking |
| Storage and authentication | Supabase/PostgreSQL for hosted accounts; SQLite for local development |
| Quality and observability | pytest, Ruff, mypy, GitHub Actions and LangSmith tracing |
| Packaging and hosting | Multi-stage Docker image; Google Cloud Run deployment scripts |

## How the parts fit together

```text
React / TypeScript interface
          |
FastAPI: authentication, request validation and API routes
          |
          +-- Tool-calling agent and server-side tool permissions
          +-- RAG pipeline: retrieve, rerank, grade evidence
          +-- Document writer and cross-model reviewer
          +-- Interview scoring and application workflows
          |
Central LLM client: model selection, usage limits and fallbacks
          |
External model APIs + Chroma + PostgreSQL / SQLite
```

FastAPI serves both the API and the built React frontend. I deployed the application on Google Cloud Run using a Docker image.

## Some choices I made

- **Review generated documents:** one model writes a document and another checks it for claims that the CV does not support. The user still needs to review the result.
- **Limit tool access:** the server decides which tools an agent can use in each mode. An interview session should not be able to rewrite a CV.
- **Use rules where they help:** interview scoring and application priorities have rules that I can test and explain.
- **Separate accounts:** data access is checked in the application and through PostgreSQL row-level security.
- **Track model usage:** model requests go through one client, where usage limits and fallbacks are handled.
- **Compare approaches:** I tested retrieval, document review and a job classifier. I kept the simpler approach when the classifier did not improve the result.

The project is still something I am learning from. Generated answers can be wrong, and the checks do not catch every problem. I have documented the [known limitations](docs/weaknesses.md).

## Run locally

Prerequisites: Python 3.12+, Node.js/npm and access to a supported model API. Model calls may incur provider charges. Embedding models are downloaded on first use.

From the project root in PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1

Set-Location frontend
npm ci
npm run build
Set-Location ..\backend

python -m pip install -e ".[dev]"
Copy-Item .env.example .env
```

Edit `backend/.env` locally and add your model-provider credentials. For development without Supabase sign-in, set `CC_AUTH_REQUIRED=false`. Use this setting only on your own machine; do not expose an unauthenticated instance publicly.

Then, from `backend/`:

```powershell
python scripts/check_models.py
python scripts/ingest.py
python -m uvicorn "career_copilot.api.app:create_app" --factory --host 127.0.0.1 --port 8000
```

Open **http://localhost:8000**. Model verification and application requests can use paid APIs. For authenticated deployment, configure Supabase and follow the [deployment documentation](docs/deployment.md).

Real CVs, local databases, credentials and installed dependencies are excluded from this portfolio. Fictional sample CVs are provided under `backend/kb/resumes_sample/`.

## Quality checks

From `backend/`, with development dependencies installed:

```powershell
ruff check .
ruff format --check .
mypy career_copilot
pytest -m "not live"
```

Some integration tests require PostgreSQL or additional configuration; consult the test configuration and CI workflow. Live tests contact external models and may incur costs. GitHub Actions runs backend checks and builds the frontend. The Docker job runs on demand; deployment is a separate step.

## Explore the code

| Folder | Contents |
|---|---|
| `backend/career_copilot/` | API, agents, retrieval, model client, storage and application workflows |
| `backend/tests/` | Automated tests |
| `backend/scripts/` | Ingestion, diagnostics and evaluation scripts |
| `frontend/` | React/TypeScript interface |
| `deploy/` | Cloud deployment configuration |
| `.github/workflows/` | GitHub Actions workflows |
| `docs/` | Design decisions, evaluation, security and known limitations |

Further reading: [retrieval](docs/retrieval.md), [security](docs/security.md), [evaluation](docs/evaluation.md), [ethics](docs/ethics.md), [known limitations](docs/weaknesses.md) and [configuration reference](docs/reference.md).

## What I learned and want to improve

PRAXA helped me connect Python, APIs, databases and a React frontend in one working application. I also learned more about testing LLM output, tracing requests and deciding when a fixed rule is more useful than another model call.

I would like to investigate two questions further: how much information each agent really needs, and how to check that it has completed every requested step. These questions came up while thinking about how to improve PRAXA.

**Prathiba Prabhakaran**  
AI Engineering capstone project, Turing College, 2026.
