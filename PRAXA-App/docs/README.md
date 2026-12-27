# The documentation, and what each part is for

Each document answers a different question, and each states what it cannot
claim as well as what it can — the limits are part of the design, not omissions
from it.

File paths in these documents - `career_copilot/...`, `tests/...`,
`scripts/...`, `kb/...`, `data/...` - are relative to `backend/`, where the
Python application lives. The React client is `frontend/` at the root.

## When a document and the code disagree, the code wins

Prose drifts; code is what runs. Each topic below has one file that is the
authority for it. A document that describes the topic explains the authority -
it does not replace it - and where a document quotes a number from code,
`backend/tests/unit/test_docs_agree_with_code.py` checks that it still matches.

| Question | Authority |
|---|---|
| Every setting, its default and its environment variable | `backend/career_copilot/core/config.py`, mirrored in `backend/.env.example` |
| Which tools each mode may call | `backend/career_copilot/tools/registry.py` (`_ALLOWLIST`) |
| How untrusted text is put into a prompt | `backend/career_copilot/core/prompting.py` |
| Retrieval constants (`RRF_K`, `MAX_CANDIDATES`) | `backend/career_copilot/rag/retrieve.py`, `backend/career_copilot/rag/rerank.py` |
| How many tool rounds a turn may take | `backend/career_copilot/agent/loop.py` (`MAX_TOOL_STEPS`) |
| When an interview follows up, moves on or ends | `backend/career_copilot/interview/engine.py` |
| How much is remembered, and how much is recalled into a turn | `backend/career_copilot/storage/memory.py` (`MAX_TOTAL`), `backend/career_copilot/memory/recall.py` (`MAX_PROMPT_FACTS`) |
| Which job sites are refused | `backend/career_copilot/jobs/paste.py` |
| The models offered on the Settings page | `backend/career_copilot/api/routes/settings.py` |
| The database schema | `backend/career_copilot/storage/models.py` |
| The HTTP contract | `backend/career_copilot/api/schemas.py`, served live at `/api/docs` |
| The evaluation questions | `backend/tests/eval/golden_set.json` |
| What counts as passing | `.github/workflows/ci.yml` |
| Dependencies | `backend/pyproject.toml`, `frontend/package.json` |
| Everything else | the code it is about |

## Start here

| Document | The question it answers |
|---|---|
| [Career-Copilot-requirements-checklist.docx](Career-Copilot-requirements-checklist.docx) | Which requirements are met, which are not, and where each one lives. |
| [Career-Copilot-walkthrough.pptx](Career-Copilot-walkthrough.pptx) | The 30-minute version: what it does, how it is built, and what the numbers say. |
| [capstone-plan.md](capstone-plan.md) | What the capstone adds, in which order, and what has been decided. |

## How it works

| Document | The question it answers |
|---|---|
| [retrieval.md](retrieval.md) | How does a question become evidence, and when does the system go back for more? |
| [memory.md](memory.md) | What does it keep between sessions, and how does the user get rid of it? |
| [api.md](api.md) | What does the HTTP layer expose, and what does a failure look like halfway through a stream? |

## Whether to trust it

| Document | The question it answers |
|---|---|
| [security.md](security.md) | What can go wrong, how likely is it, what stops it, and what is accepted? |
| [ethics.md](ethics.md) | Who can be hurt by it, where their data goes, what they can delete, and what is not done yet? |
| [evaluation.md](evaluation.md) | Does the retrieval grading loop actually improve anything? |
| [evaluation-critic.md](evaluation-critic.md) | Does a critic from another model family catch more invented claims in a tailored CV? |
| [evaluation-classifier.md](evaluation-classifier.md) | Does the small neural network sort postings better than the keyword rule? |
| [evaluation-parameters.md](evaluation-parameters.md) | What do temperature, max tokens and reasoning effort change in an answer, a tailored CV and an interview question? (capstone case 7) |
| [case-6-advanced-topics.md](case-6-advanced-topics.md) | Capstone case 6: the six advanced topics the capstone took further, what each taught, and the plan for what comes next |
| [tracing.md](tracing.md) | How do you see inside a turn after it has happened? |
| [weaknesses.md](weaknesses.md) | The defect register: what is wrong, where it lives, and which test proves the fix. |

## Where things are

| Document | The question it answers |
|---|---|
| [reference.md](reference.md) | Where does everything live, what does each script do, what does each setting change? |
| [deployment.md](deployment.md) | Where does it run, how does a new version go out, and what does it cost? |
| [project-history.md](project-history.md) | Why is it built this way, and what went wrong on the way? |
| [../CLAUDE.md](../CLAUDE.md) | The one-page brief to give an AI assistant (or a new developer) before they touch the code. |

## Reading orders

**To understand the system**, read `retrieval.md` then `api.md`. The first is
the loop that turns a question into evidence; the second is how that loop's
progress reaches a browser while it is still running.

**To review the engineering judgement**, read `security.md` and
`evaluation.md`. The threat analysis maps every threat to a control and the
test that proves the control works, and retains five risks with reasons —
including R8, an injection the red-team suite caught succeeding. The
evaluation reports a measurement *and* the measured noise floor that bounds
what it can claim.

**To check the privacy story**, read `memory.md` and section 7 of
`security.md`. Between them they cover what is stored, what is masked, what
reaches the model provider, and what is deliberately accepted.

## The three claims worth checking hardest

Each of these is somewhere the system could look better than it is, so each is
written to be checkable rather than believed.

**"Retrieval is a loop."** The grader fails open — if it cannot be reached, the
answer is written from whatever came back. That means a grader which never runs
is indistinguishable from one that always approves. `scripts/check_models.py`
is the check; the story of it being broken for a week is in `retrieval.md`.

**"The grading loop improves retrieval."** Now demonstrated, narrowly. On 47
questions over 24 documents hit@5 moves 89% to 91% at document level and 66% to
68% at section level, with a measured 0% noise floor. One question is a genuine
rescue: the single search missed it entirely and the re-query found it at rank
1. Two more were reranked. Three questions carry the gain, on a corpus where the
same code rescued nothing when it was smaller — so the honest reading is that a
harder corpus gives the loop more to fix, not that the feature improved.
`evaluation.md` carries the per-question detail, including three questions
counted as misses because the golden set asks them ambiguously.

**"Memory is safe."** It is bounded, masked, visible and deletable, and framed
in the prompt as preference rather than evidence. It still has a residual
injection path — the extractor reads the assistant's reply, and that reply can
have been influenced by retrieved text. That is retained risk R6 in
`security.md`, with the reasoning for accepting it.
