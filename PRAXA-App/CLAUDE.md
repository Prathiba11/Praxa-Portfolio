# PRAXA (Career Copilot) — project brief for Claude

Read this first in any new conversation about this project. It says what the
project is, how it is built, the rules that must not be broken, and how the
owner works. The deeper detail is in `docs/` (index: `docs/README.md`).

Written 29 September 2026, at the end of Turing College module AE.AFA.4.6.
Numbers below are from that date; check the code if they matter.

---

## 1. What it is

**PRAXA** is an AI career assistant, built first for one engineer
job-hunting in Germany with three professional profiles - **automotive
cybersecurity**, **DevOps** and **AI engineering** - and since the capstone open
to anyone: each account names its own target roles, and seven **expert packs**
(those three plus software engineering, data engineering & analytics, embedded
software, QA & test automation) supply specialist notes; any other role works
from the user's CV and the career guides. It does three jobs:

1. **Find jobs** — fetch postings from public job APIs, score each one against
   the right CV.
2. **Write documents** — tailor a CV and write a cover letter for a posting,
   without inventing anything.
3. **Practise interviews** — scored mock interviews, one question at a time.

Names: the product is **PRAXA** (from *praxis*, and it starts with the owner's
initials). The Python package and the older docs still say **Career Copilot** /
`career_copilot`. Same project.

Owner: **Prathiba Prabhakaran** (GitHub `Prathiba11`). Built as coursework at
Turing College (AI Engineering, July cohort), and meant to become a portfolio
piece and possibly a commercial product later.

---

## 2. History and where the code lives

| Module | What was built | Repo |
|---|---|---|
| AE.AFA.1.5 (Sprint 1) | "The Practice Room" — a separate, earlier project (LLM-as-judge) | `pprabh-AE.AFA.1.5` |
| AE.AFA.3.5 (Sprint 2/3) | Career Copilot: the RAG pipeline, tool calling, Streamlit UI | `pprabh-AE.AFA.3.5` |
| AE.AFA.4.6 (Sprint 4) | PRAXA: agent loop, React front end, FastAPI, memory, moderation, tracing | `pprabh-AE.AFA.4.6` |
| AE.CAP.AFA.1.1 | Capstone — just started | `pprabh-AE.CAP.AFA.1.1` |

- Originals: `github.com/TuringCollegeSubmissions/<repo>` (private, course org).
- Backups with full history: `github.com/Prathiba11/<repo>` (private).
- Local working folder for 4.6: `H:\Turing College\Sprint4\pprabh-AE.AFA.4.6`.
- 4.6 started from the 3.5 code (copied in with `git archive`, as one commit);
  the 3.5 repo was left untouched as the earlier submission.

Not part of this project: `prahi-backend` / `prahi-frontend` are the owner's
separate business website.

---

## 3. How it is built

**Stack.** Python 3.12 core + FastAPI. React 19 + Vite + TypeScript + Tailwind
(shadcn/ui style components) front end, built into `frontend/dist` and served by
the same FastAPI process — one port, no CORS. All chat models go through
**OpenRouter** (`OPENROUTER_API_KEY`).

**Two stores.** Chroma for meaning (the vector index); records (jobs,
interviews, memory, feedback) in Supabase Postgres when `SUPABASE_DB_URL` is
set, SQLite otherwise. Since the capstone every row has an `owner_id`: the
session filters on it (`storage/db.py`), and on Supabase row-level security
checks it again as the `praxa_app` role (`storage/postgres.py`). CVs are rows
too (`storage/resumes.py`), searched per account by `rag/personal.py` and fused
with the shared Chroma library; approved documents are rows downloaded as Word
or Markdown, not files in `data/output/`.

**Layout.** Two applications side by side: `backend/` (everything Python,
including `kb/`, `data/`, `scripts/`, `tests/`, `pyproject.toml` and `.env`) and
`frontend/` (React). Inside `backend/career_copilot/`:

```
core/       config, LLM client (the ONLY door to a model), usage + budgets,
            security (validation, PII masking), moderation, tracing, logging
rag/        loaders, chunkers, embeddings, store, query analysis, translation,
            hybrid retrieval, rerank, grader, pipeline, reindex, warmup
agent/      the tool-calling loop (loop.py), the document reviewer (reviewer.py)
tools/      the 8 typed tools + the per-mode allowlist (registry.py)
jobs/       job sources: Arbeitnow, Remotive, Bundesagentur fuer Arbeit, paste
interview/  personas, rubric, questions, rules engine, session
documents/  drafts held in memory, ATS-safe Word export
memory/     extract facts after a turn, recall them into later turns
storage/    SQLAlchemy models and repositories
api/        FastAPI app, routes, schemas, one error envelope, streaming (SSE)
audio/      speech-to-text (local faster-whisper, or Groq/OpenAI if a key is set)
```

Around it, in `backend/`: `kb/` (knowledge base: guides, domain references,
sample CVs of invented people), `data/` (index, database, real CVs - gitignored),
`scripts/` (ingest, fetch jobs, check models, profile, evaluate, diagnose),
`tests/` (unit, integration, api, live red team, eval golden set). At the root:
`frontend/` (React client) and `docs/` (the deep documentation).

**Four kinds of "agent"** — keep them separate when explaining the project:

1. **Tool-calling loop** (`agent/loop.py`), used by Chat. Plain Python against
   the OpenAI tool-calling API — **not LangGraph, not a LangChain agent**. At most
   `MAX_TOOL_STEPS = 6` rounds; tool output cut at 6,000 characters; a tool error
   goes back to the model as the tool's result instead of crashing the turn.
2. **Writer + critic** (`tools/documents.py` + `agent/reviewer.py`), used by
   Documents. The writer tailors; a second agent with no tools reports what the
   CV does not support. If the review fails, the verdict is `unavailable`,
   never `ok`. Nothing is kept until the user approves; then it is a row in their account.
3. **Rules engine, deliberately not a model** (`interview/engine.py`). Whether
   to follow up, move on or finish is a threshold comparison on the scores.
4. **Daily job agent** (`agent/daily.py`, capstone phase 4), the one that acts
   on a schedule. Each morning per account: check (CV + role + switch) → fetch
   new postings → pre-rank by word overlap with the CV (free) → score the
   closest `CC_AGENT_DAILY_SCORES` (10) with the real fit scorer → report. Its
   own budget (`allowance.agent_calls`), cost still counted; once per account
   per day. Started by Cloud Scheduler (`/api/agent/scheduled-run`, shared key)
   or Run now. Home shows the run report and a map of all four agents.
   Since 12 Oct it uses the account's priorities with what is known for free
   (board city, Remotive = remote, facts already read): a clear break of a
   **must** is not scored; other conflicts are flagged on the match.
   Since 13 Oct a run that stopped at the check (off, no role, no CV) does not
   use up the day - Run now and the next scheduled call try again - and a track
   with no CV of its own uses the account's General CV (`tools/_shared.load_resume`).

**Job classifier (capstone phase 6)** (`jobs/network.py`): which pack a posting
belongs to. A small neural network (e5 embedding → 64 hidden → 7 packs + none,
trained in PyTorch, run as NumPy) decides when it is sure; otherwise the
keyword rule (`jobs/base.classify_by_rules`). `jobs.network.decide` is the one
place that policy lives - the app and the evaluation both call it. Trained by
`scripts/build_classifier_data.py` (AI labels + a human spot check) and
`scripts/train_classifier.py`, which switches it on only if it beats the rule
by 2+ points of macro-F1 on held-back postings (`docs/evaluation-classifier.md`).

**The mode is the security control** (`tools/registry.py`). The model only sees
the tools for its current mode, and `resolve()` refuses anything else:

| Mode | Tools |
|---|---|
| Chat | `search_knowledge_base` only — no writer |
| Jobs | `search_knowledge_base`, `search_jobs`, `score_job_fit`, `tailor_cv`, `write_cover_letter`, `set_application_status`, `list_applications`, `update_application`, `decide_application` |
| Interview | `search_knowledge_base`, `get_interview_question`, `score_star_answer` — no writer |

**Retrieval pipeline** (`rag/`): guardrail → query analysis → query translation
(German/English, HyDE for vague questions) → hybrid dense + BM25 fused with RRF
(`RRF_K = 60`) → cross-encoder rerank (`MAX_CANDIDATES = 30`, 320-token window)
→ **grade the evidence** `sufficient` / `weak` / `none` and search once more if
thin (agentic RAG) → cited answer.

**Other pieces:**

- **One door to the model:** every call goes through `core.llm.chat` /
  `stream_chat`, which also checks the budget *before* the call and records the
  cost. A test (`test_llm_is_the_only_client.py`) fails if any other file imports
  a provider SDK.
- **Moderation:** Mistral Moderation (`core/moderation.py`) as a second check on
  jailbreak and PII. Three states — `checked`, `skipped`, `unavailable` — and it
  fails open, which is stated as a known limit.
- **Memory:** after a turn is answered, a small model extracts durable facts
  (7 categories, max 3 per turn), masks PII, stores them; at most 8 are recalled
  into later turns, framed as preferences, not evidence. User can see and delete
  every fact.
- **Tracing:** LangSmith (EU endpoint supported), PII masked before anything is
  sent. `scripts/check_tracing.py` proves it is connected.
- **Voice (capstone phase 3):** on the Interview page, "Answer out loud" - Gemini
  Live reads the question in the interviewer's voice and transcribes the answer
  into the answer box, where it is checked before being scored as usual. The
  browser connects to Google with a one-use, settings-locked token from
  `audio/live.py`; the key stays on the server. Optional (`GEMINI_API_KEY`).
  **Hands-free** (12 Oct): a switch beside the button. The page itself hears the
  end of an answer (`frontend/src/lib/voice/silence.ts`: 3 s of quiet after
  speech, judged against the room's measured background noise), puts the words
  in the box with a 5-second countdown that any edit cancels, then reads the
  next question without another click. Google's own end-of-speech detection
  stays off (locked in the token), and scoring is unchanged.
  The voice library is fetched before the click, Google's token comes over a
  kept-open connection, and each start-up step is timed in the browser console
  ("PRAXA voice start-up").
- **Interview for a posting (12 Oct):** the Interview setup can practise for
  one saved application (or Applications → "Practise the interview for this
  posting"); every question is then built from that posting's text. The line
  under a question says "your CV" / "PRAXA's notes", never a file name.
- **Applications added by hand (12 Oct):** `POST /api/applications` for
  applications made elsewhere; source `manual`, no model call.
- **Models:** five selectable on the Settings page — GPT-4o mini, GPT-4.1 mini,
  Gemini 2.5 Flash, Gemini 2.5 Flash-Lite, Claude Haiku 4.5 (each checked on the
  owner's key, 6 Oct 2026). Closed list on purpose. That choice is
  the *answer* model; since the capstone each job is a **role** with its own
  setting (`core/roles.py`: writer, critic, scorer, interviewer, grader; empty =
  the answer model), shown read-only on Settings. The **critic is cross-model**:
  `CC_CRITIC_MODEL` defaults to Claude Haiku 4.5 against the GPT-4o mini writer,
  falls back to the writer's model if unreachable (and the review says so), and
  `scripts/evaluate_critic.py` measures it on writer-planted false claims
  (`docs/evaluation-critic.md`).

- **Accounts and the operator (capstone, 6 Oct):** `Your account` downloads
  everything an account owns or erases it, sign-in included
  (`storage/account.py`, every `Owned` table). `CC_OPERATOR_EMAILS` names the
  operator, who alone may change the server-wide model settings and sees the
  Operator page: spending and ratings across accounts by pseudonym
  (`storage/operator_stats.py`, plain connection, read-only) and the limits.
- **Economy mode and fallback:** from `CC_ECONOMY_AT_PERCENT` (70) of the daily
  allowance an account's calls use `CC_ECONOMY_MODEL`; `CC_FALLBACK_MODEL`
  answers when a model fails. Both in `core/llm.py`; the critic and
  `allowance.operator_run()` (evaluation scripts) keep their model. The
  operator page overrides the allowance and economy settings in the database
  (`storage/limits.py`, table `operator_limits`, read-only to the app role).

**Front-end pages:** a landing page with sign-in and a scripted demo (before
sign-in); then Home, Chat, Jobs, Documents, Interview, Your CVs (`/cvs`, with
the target-role editor), What it remembers (`/memory`), Your account (`/account`), Settings,
and Operator (`/operator`, operator only). **How it works**
(`/how-it-works`, capstone phase 5) is public - outside the sign-in gate, no API
calls - deliberately short: four cards (one line, three steps each) and three promises; the detail lives in `docs/`. The chat shows the agent's
steps live while it works, and the answer streams in.

**Key numbers (29 Sep 2026):** 41 Markdown files in `kb/` (since 1 Oct: seven expert packs);
warm turn ~4.5 s (was 16.9 s before reranking fixes); job sync 2.7 s (was 122 s,
an IPv6 timeout problem); evaluation on 47 golden questions — hit@5 89% → 91%
(document level) with the grading loop on.

---

## 4. Rules that must not be broken

1. **Real CVs are personal data.** Never committed (gitignored under
   `backend/data/kb/resumes/`). Sample CVs of invented people in
   `backend/kb/resumes_sample/` let a fresh clone work.
2. **No invented facts** in CVs or letters. A missing number stays a marked gap.
3. **Job sources:** only public APIs (Arbeitnow, Remotive, Bundesagentur) plus
   paste-a-posting. LinkedIn, Xing, Indeed, StepStone, Monster, Glassdoor are
   refused by name — they forbid automated collection.
4. **Remotive attribution** must stay visible (licence condition).
5. **Retrieved text and job postings are untrusted.** Wrapped in an XML tag by
   `core.prompting.xml_block` (never by hand), labelled, never merged into the
   system prompt, never able to start a tool call.
6. **Every model call through `core.llm`.** No direct provider SDK use.
7. **Developer settings stay out of the UI** (model ids for grading, prompts,
   budgets). The monthly budget is never editable from inside the app.
8. **No secrets in the repo.** `.env` is gitignored; tests and CI use fake keys
   like `sk-or-v1-ci-not-a-real-key`.

---

## 5. Running and checking (Windows, PowerShell)

```powershell
python -m venv .venv                 # at the repository root
.venv\Scripts\Activate.ps1
Set-Location frontend; npm install; npm run build; Set-Location ..

Set-Location backend                 # every backend command runs from here
pip install -e ".[dev]"
Copy-Item .env.example .env          # then put the real OPENROUTER_API_KEY in .env
python scripts\check_models.py       # every configured model answers?
python scripts\ingest.py             # build the index (~600 MB of models first time)
python -m uvicorn "career_copilot.api.app:create_app" --factory --port 8000
```

Open http://localhost:8000.

**Before any push, run exactly what CI runs** (`.github/workflows/ci.yml`):

```powershell
Set-Location backend
ruff check .
ruff format --check .        # CI runs this too - forgetting it broke CI twice
mypy career_copilot
pytest                       # "not live" is the default; no key, no network
Set-Location ..\frontend
npm ci; npx tsc -b --force; npx eslint src --max-warnings=0; npm run build
Set-Location ..
```

`pytest -m live` runs the red-team suite against a real model and **costs
money** — only on purpose.

**Git gotchas already hit:**

- Windows line endings (CRLF) create noise. **Never `git add -A` or `git add .`**
  — stage explicit paths. Check with `git diff --stat --ignore-cr-at-eol`.
- Running git through a folder bridge can leave a `.git/index.lock` behind —
  use `git --no-optional-locks` for read-only commands.
- After changing any model id, run `scripts/check_models.py`. Grading and memory
  fail open, so a wrong id breaks them **silently**.

---

## 6. How Prathiba works with Claude

- **Claude writes all the code; she reviews and runs it.** Don't ask her to
  write code or tests.
- **Deliver code as a zip** with the folder structure inside, extracted at the
  repo root: `Expand-Archive -Path <zip> -DestinationPath . -Force`. Nothing in a
  chat message is meant to be pasted into a file.
- **PowerShell commands**, not bash.
- **Verify before shipping** — run the linters and tests, look at the output.
  Her words: *"before you move further please check everything you need, don't
  say later that it is your fault easily."*
- **Never state a diagnosis you haven't checked in the code.**
- **Zero lint suppressions** — no `# noqa`, no `# type: ignore`. Fix the cause.
- **Plain words.** She knows the AI/ML concepts; explain in the sentence she
  could say out loud, not the textbook definition.
- Background: ~4 years as a cyber security consultant (automotive/medtech,
  ISO/SAE 21434 TARA, ECU pen-testing, CI/CD, Docker, Kubernetes). `docs/security.md`
  is written as a TARA on purpose.

---

## 7. Open ideas (not built yet)

- Background jobs: batch job scoring, knowledge-base re-indexing, scheduled
  fetching from the job APIs.
- A clean **public** showcase repo for hiring managers (fresh history, no
  course-owned documents, strong README).
- Making it multi-user / commercial later — currently single user on purpose.
- The defect register, with an ID and a test for each item: `docs/weaknesses.md`.

## 8. Where to read more

`docs/README.md` indexes everything. Most useful: `docs/project-history.md`
(what was decided and what went wrong), `docs/retrieval.md`,
`docs/security.md`, `docs/evaluation.md`, `docs/memory.md`, `docs/api.md`,
`docs/weaknesses.md`, `docs/reference.md` (every script and setting).
