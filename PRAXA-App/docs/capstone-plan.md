# Capstone plan

Module AE.CAP.AFA.1.1. Started 30 September 2026 from PRAXA as submitted for
AE.AFA.4.6 (commit `b932c40`). Target: finished by 11 October 2026 (brought forward from 17 October on 1 October).

This is the working plan, not a record. When a phase is done its row says so
and points at the commit; `project-history.md` gets the story afterwards.

## Where it starts

Verified on 30 September, in the capstone repository, before any change:

| Check | Result |
|---|---|
| Tests | 881 passed (`pytest -m "not live"`) |
| Lint, format, types | ruff, ruff format, mypy: zero findings, zero suppressions |
| Index | 261 chunks from 24 documents (with the owner's three CVs; a fresh clone has 258 from 25) |
| Front end | `npm ci` 0 vulnerabilities; production build succeeds |
| CI | Green on the first push |

## What the capstone adds

PRAXA today is a single-user desktop application built around one person's
three profiles. The capstone turns it into a **deployed, multi-user service**:
anyone can register with an email address, keep their own profile and CVs,
and analyse postings for the roles they want - with the owner's data
protected from everyone else's.

### Decisions taken

**Sign-in gates everything.** The first page is sign-in / register. Nothing
else is reachable without an account, and inside it every page shows only
that user's data. Registration is by email, confirmed by a link.

**Knowledge splits into three layers.**

| Layer | Contents | Visible to |
|---|---|---|
| Shared library | Career guides (ATS, STAR, cover letters, salary) and domain notes | Everyone, read-only |
| Personal data | Uploaded CVs (PDF / Word), profile, saved jobs, interviews, memory | That user only |
| Target roles | Typed by each user ("Data Engineer", "Embedded Security") | That user only |

The three fixed profiles (`automotive_cyber`, `devops`, `ai_eng`) become
**expert packs**, joined on 1 October by four more - software engineering,
data engineering & analytics, embedded software, QA & test automation - each
with four domain notes, its own job-sorting vocabulary, Bundesagentur search
terms and interview topics. A user names target roles in their own words; each
maps to a pack, or to General, which works from their own CV and the general
guides, and the interface says so. The owner registers like anyone else and uploads her
own CVs into her account.

**Open sign-up, on the owner's OpenRouter key, with three safety layers.**
Measured from the AE.AFA.4.6 usage log (991 calls, all `gpt-4o-mini`): a
typical session costs about $0.0007, a heavy one about $0.0013, the most
expensive single session $0.018. Ordinary use is cheap; abuse is the risk.

1. A free daily allowance per user, reset every day. Running out shows
   "come back tomorrow", not an error.
2. A hard monthly limit on the OpenRouter key itself, so a bug in our own
   limit cannot spend past it.
3. Email confirmation before an account works; a CAPTCHA on sign-up if bots
   appear.

"Bring your own key" is deferred: it means storing other people's secrets
encrypted, and goes under *what's next*.

**Voice: push-to-talk.** Spoken answers in mock interviews, transcribed by the
existing `audio/stt.py` adapter, and the interviewer asks its questions aloud.
A real-time talking interviewer (Gemini Live, as the review suggested) is
*what's next*.

**Agents that act on their own.** A scheduled job fetches new postings for
each user and scores them against their CVs, so a shortlist is waiting when
they sign in. Plus a better live view of the agent at work.

## Phases

| # | Phase | Contents | Target | Status |
|---|---|---|---|---|
| 0 | Groundwork | `backend/` + `frontend/` layout; `.gitattributes`; XML tags in every prompt; React Compiler; defect register; precedence table; a test that checks the numbers in the docs | 1-2 Oct | done 1 Oct |
| 1 | Supabase | Sign-in page; Postgres tables owned per user with row-level security; per-account CV search (exact, in memory: pgvector earns nothing at tens of passages per person); CV upload; target roles; the local SQLite/Chroma mode kept for development and tests | 1-3 Oct | done 1 Oct: project connected; sign-in on every page and route; landing page with demo; every row owned per account with row-level security; CVs (Word/PDF) and documents per account; target roles and seven expert packs; daily allowance, keep-alive, password reset |
| 2 | Deploy | The Docker image on Google Cloud Run; secrets in the cloud secret store; custom SMTP for sign-up e-mails (W29); the keep-alive URL; live link; showcase entry | 4-5 Oct | bundle ready 1 Oct (`deploy/`, `docs/deployment.md`); waiting for the Google Cloud project |
| 3 | Voice | Push-to-talk answers; spoken questions | 6 Oct | done 2 Oct: Gemini Live reads the question and transcribes the answer |
| 4 | Autonomous agents | Daily fetch-and-score per user; better agent visuals; a model per role and a cross-model critic, measured | 7-8 Oct | done 6 Oct; critic measured: the writer's own model caught 68% of planted claims, Claude Haiku 4.5 85% (`evaluation-critic.md`) |
| 5 | How it works | A page showing the pipeline, the evidence sources and the user's own memory | 8 Oct | done 3 Oct, in a simpler form: four cards and three promises; the detail stays in `docs/` |
| 6 | Job classifier | A small neural network on the embeddings, measured against today's rules | 9 Oct | done 6 Oct: it lost to the keyword rule (83% vs 89% macro-F1) and ships switched off |
| 7 | Finish | Evaluation refresh; ethics (CVs now in the cloud); README; 10-minute demo script | 10-11 Oct | in progress 6 Oct: retrieval re-measured, `ethics.md`, README; the ethics review's fixes (W31, W33-W36); economy mode and an operator page from a peer demo; 7 Oct: the application tracker (Applications page, three agent tools, follow-ups in the daily agent) and "Should I apply?"; study packs with a quiz for applied jobs, prepared by the daily agent; an end-of-interview score report; a code review page for the technical round |

## Risks to decide when they arrive

- **Model size in the cloud.** Decided 1 Oct: the embedder and reranker are
  baked into the image and run on Cloud Run with 4 GiB; the cost is a 30-60 s
  first request after an idle spell. Hugging Face Spaces was ruled out - it
  blocks outbound port 5432, so it cannot reach the database.
- **CVs leave the machine.** A deliberate reversal of the AE.AFA.3.5 decision
  to keep personal CVs local. Row-level security keeps users apart; the ethics
  section says what changed and why.
- **Scope.** Phase 1 is the largest. If it runs late, phase 6 goes first, then
  the agent visuals in phase 4.

## AE.AFA.4.6 review comments

Checked against the code on 30 September.

| Comment | Status |
|---|---|
| Memory appended to the system message | Fixed in 4.6: a separate tagged turn (`memory/recall.py`) |
| Tests and golden set missing from the export; CI manual only | Fixed in 4.6: in the repository; CI on push and pull request |
| Docker ran Streamlit and never built React | Fixed in 4.6: Node build stage, health check, smoke test |
| Custom Markdown parser | Fixed in 4.6: `react-markdown` + `remark-gfm` |
| Consistent XML tags in prompts | Fixed in phase 0: every prompt goes through `core/prompting.py`; a test fails if any module writes a tag by hand (defect W23) |
| React Compiler | Fixed in phase 0: on in `vite.config.ts`, with the compiler lint rules; 15 functions still skipped (defect W20) |
| `backend/` + `frontend/` layout | Fixed in phase 0 |
| Real-time voice | Push-to-talk in phase 3; hands-free turns added 12 Oct (the page detects the end of an answer, 5 s to check it, next question read aloud). A fully live, interruptible interviewer stays what's next |
