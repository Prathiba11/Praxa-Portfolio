# Layout, scripts and configuration

The lookup material: where things live, what each script does, and every
environment variable. Split out of the root README so that file can be
read start to finish.

## Project layout

```
backend/             the Python application - every backend command runs from here
  career_copilot/
    core/            config, errors, logging, LLM client, usage, security, conversation memory
    rag/             loaders, chunkers, embeddings, store, query analysis, translation,
                     retrieval, reranking, pipeline
    agent/           the tool-calling loop
    tools/           typed tools + the per-mode allowlist
    jobs/            job sources, normalisation, dedupe, classification, sync
    interview/       personas, rubric, question generation, state machine, session
    documents/       ATS-safe Word export
    storage/         SQLAlchemy models and repositories, including remembered facts
    memory/          what a finished turn is worth keeping, and how it is recalled
    api/             FastAPI app, routes, schemas, one error envelope
    audio/           speech-to-text adapter (local or hosted)
  kb/                the knowledge base: guides, domain references, sample CVs
  data/              runtime state: index, database, real CVs (gitignored)
  scripts/           ingest, fetch jobs, profile, compare retrieval, evaluate, diagnose
  tests/             unit, integration, functional, live (red team), eval
  pyproject.toml     dependencies, and the ruff, mypy and pytest settings
  .env               your keys (gitignored; copy from .env.example)
frontend/            React client (Vite, TypeScript, Tailwind); built into frontend/dist
docs/                the requirements checklist, plus retrieval, memory, the API,
                     tracing, security, evaluation, weaknesses
```

## Scripts

Run every script from `backend/`, for example `python scripts/ingest.py`.

| Script | What it does |
|---|---|
| `verify_setup.py` | Checks your `.env`, the API key and the model round-trip before anything else. Run this first if something is not working. |
| `ingest.py` | Loads the shared library in `kb/` (guides, domain notes), chunks, embeds and writes the Chroma index. With sign-in off it adds `data/kb/resumes/` (or the sample CVs), as before accounts; with sign-in on, CVs belong to accounts and are never in this index. Run `--reset` once after upgrading, to drop CVs an older index still holds. |
| `search.py` | Query the index from the terminal, without the UI or an LLM call. |
| `agent_demo.py` | Run one agent turn with `--trace`, to see the tool calls and timings. With Supabase, `--email` says whose data it works on. |
| `fetch_jobs.py` | Pull postings from the job APIs into the database. With Supabase, `--email` says whose account they go to. |
| `compare_retrieval.py` | The A/B harness behind the reranking table above. Like `evaluate_grading.py` and `profile_turn.py`, it takes `--email` on Supabase to say whose CVs it searches; for numbers comparable with the earlier evaluations, run it with `CC_STORAGE=sqlite` and `CC_AUTH_REQUIRED=false`. |
| `profile_turn.py` | Stage-by-stage latency, cold and warm. |
| `migrate_interviews.py` | Additive schema changes to the interview tables. Idempotent. |
| `generate_personas.py` | The four seated figures on the Interview page - three interviewers and the candidate's chair. Run once; the WEBPs are committed alongside the background art, so a clone has them without a key. Invented people, no likeness of anyone; the page falls back to initials if they are missing. |
| `check_models.py` | One token to every configured model. Run it after changing any model id — grading and memory fail open, so a wrong id is silent. |
| `build_classifier_data.py` | Phase 6, step 1: fetches ~400 real postings from the three boards, labels each with a pack or "none" using a model (~$0.06), writes `data/eval/classifier/labelled.jsonl` and a 40-row `spotcheck.csv` for a person to check. Not committed. |
| `train_classifier.py` | Phase 6, step 3: embeds the postings, trains the small network (one hidden layer, PyTorch), measures it against the keyword rule on 25% held back, and saves it switched on only if it beats the rule by 2+ points of macro-F1. Writes `career_copilot/jobs/classifier_net.npz` and `docs/evaluation-classifier.md`. No cost. |
| `evaluate_critic.py` | Measures the document critic: the writer drafts CVs from the invented sample CVs, then plants three unsupported claims in each itself; every candidate critic reviews the same drafts, and the script counts how many planted claims each flags and how often it flags clean drafts. Up to `--max-usd` (0.50). Writes `docs/evaluation-critic.md`. |
| `evaluate_parameters.py` | Capstone case 7: runs the production prompts for three tasks (a cited answer, a tailored CV, an interview question) while moving one setting at a time - temperature, max tokens, reasoning effort on a reasoning model - each repeated three times, and scores every reply by counting (cut off, citations, invented numbers, one question, how alike the repeats are; the critic is the one fixed model). Up to `--max-usd` (3.00). Writes `data/eval/parameters/runs.csv` (every call), `summary.csv` and `docs/evaluation-parameters.md`. |
| `check_voice.py` | Proves spoken answers work with the Gemini key: issues a one-use token, connects with it, hears the question read aloud, and connects with a *tampered* instruction to prove the token's settings are locked. Free on the free tier. |
| `check_supabase.py` | Proves the three `SUPABASE_*` settings work: which are set (never their values), whether the API accepts the publishable key, whether the project publishes the public keys sign-in tokens are verified with, whether the database answers through the session pooler, and - creating PRAXA's tables if they are missing - that row-level security keeps one account's rows from another (a probe row in a rolled-back transaction). |
| `../deploy/cloudrun.ps1` | Builds the image on Cloud Build and deploys it to Cloud Run, with the secrets from `.env` in Secret Manager. `-Project <id>`; `-SkipBuild`; `-MinInstances 1`. See `deployment.md`. |
| `import_local_data.py` | Copies the local SQLite file's jobs, applications, interviews, remembered facts and ratings, and the CV files in `data/kb/resumes/`, into one Supabase account: `--email you@example.com`. Safe to run again; `--dry-run` only counts. |
| `evaluate_grading.py` | The grading A/B above. `--limit N` for a smoke test, `--report-only` to rewrite the report from saved results. |
| `diagnose_latency.py` | Locates a connection stall: three ways of spending the same gap, so "idle" and "busy" can be told apart. `--connect` times raw TCP by address family, free. |
| `generate_art.py` | Regenerates the background textures through the same OpenRouter key the app uses. Run once, by hand; the results are committed, so the interface makes no network call to draw itself. `--list` shows which of your models return images. Costs about a cent per piece. |

---

## Configuration

Every setting is in `.env` (see `.env.example`). The ones worth knowing:

| Variable | Purpose |
|---|---|
| `OPENROUTER_API_KEY` | Required. All chat models are routed through OpenRouter. |
| `CC_MODEL` | Which chat model to use. Any OpenRouter model id works. |
| `CC_CHROMA_DIR`, `CC_DB_PATH` | Where the search index and the local database live. |
| `CC_STORAGE` | Where records live: `auto` (default - Supabase when `SUPABASE_DB_URL` is set, the local file otherwise), `sqlite` or `supabase`. The test suite always forces `sqlite`. |
| `CC_AUTH_REQUIRED` | Sign-in on every route but two (default on). Off means one local user and no accounts. |
| `CC_TEST_DATABASE_URL` | Tests only: a throwaway Postgres (superuser) for `tests/postgres/`. Unset, those tests skip. A Supabase address is refused. |
| `CC_RERANK_ENABLED`, `CC_RERANK_TOP_K`, `CC_RERANK_MODEL` | Reranking behaviour. |
| `CC_SESSION_BUDGET_USD`, `CC_MONTHLY_BUDGET_USD` | Spend ceilings, enforced before every call. |
| `CC_DAILY_MODEL_CALLS` | Free model calls per account per day with sign-in on (default 150, about thirty questions). The operator page can override it without a redeploy (`storage/limits.py`). |
| `CC_ECONOMY_AT_PERCENT`, `CC_ECONOMY_MODEL` | Economy mode: once an account has used this share of its day (default 70%), its calls use the cheaper model (default `google/gemini-2.5-flash-lite`) until the allowance resets. 100 switches it off. The critic and the evaluation scripts always keep their model. Overridable on the operator page. |
| `CC_FALLBACK_MODEL` | Answers when the chosen model fails - an outage, a timeout, a model id the provider stopped serving: the call is tried once more on this model (`core/llm.py`). Empty: no second try. Never used for the critic or inside an evaluation run. |
| `CC_OPERATOR_EMAILS` | Comma-separated e-mail addresses of the people who run the service. Only they see the operator page and may change the model settings, which apply to every account. They also have no daily allowance and no economy mode - their calls are counted, and the monthly ceiling still applies. Empty with sign-in on: nobody may. |
| `CC_GRADER_MODEL` | The grader and the memory extractor. Classification, not writing — but check any change with `check_models.py`. |
| `CC_GRADING_ENABLED`, `CC_MAX_RETRIEVAL_ROUNDS` | The retrieval loop. Off and `1` are the evaluation's baseline. |
| `CC_MEMORY_ENABLED` | Long-term memory. Off skips extraction and injects nothing. |
| `CC_WARM_MODELS` | Load the embedder and reranker at startup instead of inside the first question. |
| `CC_HF_OFFLINE` | Load both from the local cache and never ask the Hugging Face Hub. Turn on after the first run. |
| `CC_FORCE_IPV4`, `CC_HTTP_KEEPALIVE_SECONDS` | Connection behaviour. See weakness 15. |
| `GROQ_API_KEY` / `OPENAI_API_KEY` | Optional. Enables fast hosted speech-to-text (`audio/stt.py`, not used by the React pages). Read through `core/config.py` like every other setting (W31). |
| `MISTRAL_API_KEY` | Optional. Turns on the model-based moderation check (`core/moderation.py`). Read from `.env` since W31 was fixed. |
| `CC_WRITER_MODEL`, `CC_CRITIC_MODEL`, `CC_SCORER_MODEL`, `CC_INTERVIEW_MODEL` | One model per role (`core/roles.py`): writer of CVs and letters, the critic that checks them, the job scorer, the interviewer. Empty means `CC_MODEL`. The critic defaults to `anthropic/claude-haiku-4.5`, a different family from the default writer, and falls back to the writer's model if it cannot be reached (the review then says so). Shown read-only on the Settings page. |
| `CC_JOB_CLASSIFIER` | `network` (default): the trained job classifier first, the keyword rule when it is unsure - and the rule alone when no network was trained or it was saved switched off. `rules`: the keyword rule only. |
| `CC_AGENT_DAILY_SCORES` | Postings the daily job agent scores per account per day (default 10, at most 25), from its own budget - not the account's allowance. Their cost still counts towards the monthly ceiling. |
| `CC_AGENT_KEY` | The key Cloud Scheduler sends to start the morning run. Created by `deploy/cloudrun.ps1`; leave empty locally. Empty: the scheduled route refuses every call and only Run now works. |
| `GEMINI_API_KEY` | Optional. Turns on spoken interview answers (Gemini Live, `audio/live.py`). From https://aistudio.google.com/apikey; never sent to the browser. Empty: the Interview page offers typing only. |
| `CC_LIVE_MODEL` | The Live model for the interviewer's voice (default `gemini-3.8-live`). Check a change with `check_voice.py`. |
| `CC_LIVE_BASE_URL` | Tests only: points the voice at a stand-in server instead of Google. |

OpenRouter routes chat models only — it has no audio endpoint — which is why
speech-to-text has its own adapter with a local default.
