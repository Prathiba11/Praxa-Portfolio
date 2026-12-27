# The HTTP layer

One FastAPI process serves the API under `/api` and the built React bundle at
everything else. That is the whole deployment: one command, one port, one URL.

## Who may call it

Two routes are public: `/api/health` and `/api/auth/config` (what the browser
needs to sign someone in). A third has no sign-in but its own key:
`POST /api/agent/scheduled-run`, which Google Cloud Scheduler calls with the
`X-Praxa-Agent-Key` header (`CC_AGENT_KEY`); without a configured key it refuses
everything. Every other route needs
`Authorization: Bearer <Supabase access token>`, checked in `api/auth.py`
against the project's public signing keys; anything else is a `401` with code
`unauthenticated`. The rule is applied where the routers are mounted in
`api/app.py`, and `tests/api/test_auth.py` walks every route to prove nothing
was mounted without it. `CC_AUTH_REQUIRED=false` turns it off for local work.

The token also decides **whose data** the request reaches: the user it names
becomes the owner of every row the request reads or writes (`storage/owner.py`).
Another account's job, fact, draft or chat thread answers `404`, exactly as one
that does not exist.

A few routes change what applies to **every** account - the model settings, the
spending limits - or read across accounts: the operator page. Those also need
the signed-in e-mail address to be in `CC_OPERATOR_EMAILS` (`api/operator.py`);
anyone else gets `403` with code `forbidden`, and a request with no sign-in is
still a `401`. With sign-in off, the one local user is the operator.

## Running it

Development — two processes, because Vite's hot reload is worth it:

```bash
cd backend && uvicorn career_copilot.api.app:create_app --factory --reload --port 8000
cd frontend && npm run dev          # http://localhost:5173, proxies /api to 8000
```

Production — one process:

```bash
cd frontend && npm run build        # writes frontend/dist
cd backend && uvicorn career_copilot.api.app:create_app --factory --port 8000
```

Then open <http://localhost:8000>. Interactive API docs are at `/api/docs`.

There is no module-level `app`, hence `--factory`. Building one at import time
would read the settings - and so fail on a missing key - before anything had
asked for a server, which is how a test suite ends up requiring a `.env`.

A checkout with no `frontend/dist` still serves the API and answers `/` with a
note saying how to build the bundle. The evaluation harness and the tests need
the API and have no use for the HTML.

## Why there is no CORS configuration

Same origin by construction. The client calls `/api`, always: no base-URL
setting to get wrong, no preflight, no allowlist to widen by accident. In
development the Vite proxy preserves the same property.

## Endpoints

| Method | Path | What it does |
|---|---|---|
| `GET` | `/api/health` | Liveness, version, and whether tracing is on. No model call. |
| `GET` | `/api/usage` | Spend for a thread (`?threadId=`) and month-to-date. |
| `POST` | `/api/chat/stream` | One agent turn, streamed as server-sent events. |
| `GET` | `/api/jobs` | Saved postings, filtered by profile, place, company, status, text or fit. With no profile given, only the user's own tracks. |
| `GET` | `/api/jobs/funnel` | How many postings sit at each application status. |
| `GET` | `/api/jobs/{id}` | One posting, with its full description and history. |
| `POST` | `/api/jobs/{id}/status` | Move an application through the funnel. |
| `DELETE` | `/api/jobs/{id}` | Delete one saved posting. Interviews and documents made for it are kept. |
| `POST` | `/api/jobs/paste` | Save a posting pasted in by hand. |
| `POST` | `/api/jobs/{id}/score` | Score one posting against the CV for its track. **Calls a model.** |
| `GET` | `/api/applications` | The application tracker: every tracked posting with its dates, next step, notes, documents, the follow-up due and the decision; today's date and the priorities. |
| `POST` | `/api/applications` | Add an application made elsewhere, by hand: `title` and `company` required; `location`, `url`, `description` (the posting text), `status` (default `applied`), `appliedOn` (default today), `note`. No model call. Saved like a pasted posting with source `manual`; the same role at the same company already saved, with no text given, is tracked as it is, never overwritten. |
| `PATCH` | `/api/applications/{jobId}` | Edit one row: `status`, `note`, `appliedOn`, `nextStep`, `followUpOn` (ISO dates). Only the fields sent change; an empty string clears one. |
| `DELETE` | `/api/applications/{jobId}` | Take a posting off the tracker. The posting stays saved. |
| `POST` | `/api/applications/{jobId}/decide` | "Should I apply?" for one posting. **Calls a model** the first time - to read the posting's facts and, if never scored, its fit - then decides from what is stored (`?refresh=true` reads the posting again). |
| `GET` | `/api/applications/{jobId}/study` | The stored study pack: topics, what to read, and the quiz questions **without their answers**. |
| `POST` | `/api/applications/{jobId}/study` | Build or rebuild the study pack. **Calls a model** twice: the topics, then the quiz. |
| `POST` | `/api/applications/{jobId}/study/answers` | Mark one go at the quiz (`{"answers": [0, 2, null]}`); returns the right answers and explanations, keeps the best score. |
| `POST` | `/api/code-review` | Review a snippet (`{"code": "...", "language": "python"}`, up to 300 lines) for security, performance and readability. Secrets are masked first; nothing is stored. **Calls a model.** |
| `GET` | `/api/applications/priorities` | What matters to the user: weights 0-3, musts, German level, cities, ways of working, minimum salary, levels. |
| `PUT` | `/api/applications/priorities` | Save them. Every decision is recomputed from them, free. |
| `GET` | `/api/memory` | Everything remembered, most recently mentioned first. |
| `POST` | `/api/memory` | Record a fact the user stated outright (`origin: stated`). |
| `DELETE` | `/api/memory/{id}` | Forget one fact. |
| `DELETE` | `/api/memory` | Forget everything; returns how many rows went. |
| `GET` | `/api/roles` | The user's target roles, the tracks they add up to, and every expert pack. |
| `GET` | `/api/roles/suggest` | Which pack a role title points to (`?title=`). |
| `POST` | `/api/roles` | Add a target role; the pack is suggested from the title unless given. |
| `DELETE` | `/api/roles/{id}` | Remove a target role. |
| `GET` | `/api/resumes` | The user's CV slots: one per track, then the General shelf. |
| `POST` | `/api/resumes` | Upload a CV - Markdown or text, or Word or PDF as base64. |
| `DELETE` | `/api/resumes/{profile}`, `/api/resumes/general/{id}` | Remove a CV. |
| `GET` | `/api/documents/saved` | Approved documents kept in the account. |
| `GET` | `/api/documents/saved/{id}/download` | One of them as Word (default) or Markdown (`?format=md`). |
| `GET` | `/api/agent` | The daily job agent: on or off, today's run and the last one, whether Run now is offered. |
| `PUT` | `/api/agent/settings` | Switch the daily job agent on or off for this account. |
| `POST` | `/api/agent/run` | Run now: today's run for this account, once a day. **Calls a model** (up to `CC_AGENT_DAILY_SCORES` times, from the agent's own budget). Uses the account's priorities with what is known for free: a posting that clearly breaks a must is not scored; each match carries `flags`, what known about it goes against the priorities. A run that stopped at the check (switched off, no target role, no CV) does not count as today's run: Run now is offered again (`canRunNow`) and restarts in the same row. |
| `POST` | `/api/agent/scheduled-run` | The morning run for every account that is due. Scheduler only - see above. |
| `POST` | `/api/interview/sessions` | Start a practice interview: `profile`, `persona`, `difficulty`, `questions`, and optionally `jobId` - a saved posting, whose text every question is then built from (404 if it is not one of the account's). |
| `POST` | `/api/interview/sessions/{id}/voice` | A one-use Gemini Live token for answering the question on screen out loud. |
| `DELETE` | `/api/interview/sessions` | Delete every practised interview; returns how many went. |
| `GET` | `/api/account` | Who is signed in, and whether they are the operator. |
| `GET` | `/api/account/export` | Everything the account owns, as one JSON file (GDPR Art. 20). |
| `DELETE` | `/api/account` | Erase everything the account owns, then its sign-in (Art. 17). Body `{"confirm": "DELETE"}`. |
| `POST` | `/api/settings` | Change the answer model, temperature or answer length for the server. **Operator only.** |
| `GET` | `/api/operator/overview` | Spending today and this month, per account by pseudonym, and the limits in force. **Operator only.** |
| `GET` | `/api/operator/feedback` | Ratings of the last 30 days across accounts, by mode and model, with the latest unhelpful answers. **Operator only.** |
| `PUT` | `/api/operator/limits` | Change the daily allowance and economy mode for every account; a field left out goes back to the setting. **Operator only.** |

Among these, only `/api/chat/stream`, the Score button, "Should I apply?" (until the
posting's facts are stored), building a study pack, a code review and the two agent runs call a model. Everything else is SQL and
serialisation (CV upload also runs the embedding model, which is local or an
embedding API, never a chat model). The test suite refuses at the model client, so a page endpoint
that acquired an LLM call fails its own tests rather than quietly spending
money — an agent capability that leaks into a page is a cost the user never
asked for and a code path the trace panel cannot show.

Requests and responses are camelCase, because the consumer is a browser. Python
stays snake_case and Pydantic's alias generator bridges the two.

## The stream

A turn takes seconds and spends most of them retrieving. Streaming is not about
the text arriving a word at a time - it is about the agent's decisions being
visible **while they are being made**, because a trace shown after the fact is
indistinguishable from a trace invented after the fact.

Frames, in order:

| `type` | When | Carries |
|---|---|---|
| `status` | Each phase change | `phase`: moderating, thinking, searching, grading, requerying, answering |
| `tool` | Around each tool call | `name`, `state`: started, finished, error |
| `retrieval` | Each retrieve-grade-requery round | `round`, `verdict`, `query`, `sources` |
| `token` | The answer | `text` |
| `citations` | With the answer | the passages it drew on |
| `done` | Success | `messageId`, and what this turn cost |
| `error` | Failure after the 200 | `code`, `message`, `correlationId` |
| `end` | Always last | nothing |

The answer arrives as **many** `token` frames, one per fragment, because
`core.llm.stream_chat` streams from the provider. A turn that also calls a tool
streams from the same request, so the server reassembles the tool call from
fragments keyed by `index` before running it; the client sees only the `tool`
frames and then the text. Usage is requested with the stream
(`stream_options={"include_usage": True}`), so the ledger counts a streamed
turn exactly as it counts a plain one.

`retrieval` is emitted once per round of the retrieve-grade-requery loop — see
`docs/retrieval.md`. A second event with the same question but a different
`query` is the pipeline deciding its own first search was not good enough.

`citations` is declared and rendered but not yet emitted: structured citations
come out of the retrieval pipeline, and the tool that calls it currently hands
the agent formatted text. The shape is agreed here rather than discovered twice.

`end` exists so that a stream cut short by a dead server is distinguishable
from one that finished. Without it both look like a closed connection.

### Failures mid-stream

The status line said `200` before the first byte was written, so there is no
status left to fail with. A failure after that point becomes an `error` frame
carrying the same `code` an ordinary error response would have carried, and the
stream then closes normally. A `POST /api/chat/stream` that reaches the agent
is therefore always a `200`; only a malformed request is a `422`.

### Disconnects

If the client goes away, the turn keeps running to completion. It cannot be
cancelled mid-tool without leaving half-written state, and it must still be
billed - the money was spent whether or not anyone was listening.

## Error envelope

Every non-2xx response under `/api` has the same body:

```json
{ "code": "budget_exhausted", "message": "The spending limit for this session has been reached.", "correlationId": "177ff529" }
```

The UI branches on `code`, never on the status or the message text: "your
spending limit is reached" and "the model provider is down" both look like a
failed request, and a user who cannot tell them apart will retry the wrong one -
and pay for the retry.

`detail`, the full technical description, is logged and never sent.
`correlationId` is sent, so a screenshot of an error can be found in the log.

| `code` | Status | Meaning |
|---|---|---|
| `unauthenticated` | 401 | No valid sign-in. |
| `forbidden` | 403 | Signed in, but this is the operator's to do. |
| `daily_limit` | 429 | The account's daily allowance is used up. |
| `budget_exhausted` | 429 | A spend ceiling is reached. |
| `rate_limited` | 429 | The provider asked us to slow down. |
| `moderation_blocked` | 400 | Refused on security grounds. |
| `invalid_request` | 400 / 422 | The request is malformed. |
| `insufficient_evidence` | 502 | Retrieval could not support an answer. |
| `tool_not_permitted` | 400 | The tool is not in this mode's allowlist. |
| `not_found` | 404 | No such endpoint. |
| `upstream_unavailable` | 503 | The model provider is down. |
| `internal_error` | 500 | A bug. Quote the correlation id. |

Pydantic's own 422 body - a list of error dicts under `detail` - is logged and
replaced with this envelope. It is useful while developing and useless to a
client that branches on `code`.

## Threads, sessions and the budget

The client mints a `threadId` and sends one message; the server holds the
recent history. That store is a bounded dictionary in the serving process: 16
messages per thread, 32 threads, least-recently-used evicted. **Restarting the
server forgets every conversation.** That is the honest cost of not having a
conversation store yet, and long-term memory - facts that survive a restart,
extracted on purpose - is a different thing arriving in its own phase.

The thread id is also the usage session id, which has a consequence worth
stating plainly: **a client that rotates its thread id resets its own session
ceiling.** The monthly ceiling cannot be evaded that way, and it is what
actually protects the card. `GET /api/usage` reports both, and
`budgetRemainingUsd` is the smaller of the two headrooms - the number that will
stop the next turn.

One turn runs at a time per thread. Two would interleave their messages and
make the before/after usage snapshot meaningless.

`unpricedCalls` is the honesty field. A cost total assembled partly from calls
whose price nobody knows is an understatement, and showing the total without
showing that is worse than showing nothing.

## Concurrency

`run_agent` is synchronous and spends its time waiting on the network. Called
directly from the event loop it would block every other request, so it runs in
a worker thread and reports progress back through an `asyncio.Queue` written
with `call_soon_threadsafe`. The queue is the only thing crossing the boundary.

## Testing

`tests/api/` runs against `TestClient`, with the agent stubbed. What is under
test is the wire - which frames arrive, in what order, in what spelling, and
what happens when a turn fails after the 200 has gone out. Whether the model
answers well is the evaluation suite's question, not this one's.

`tests/api/test_static_serving.py` builds the app with a bundle present, which
the rest do not. That distinction is not decoration: with no `frontend/dist`
the static mount does not exist, so a fallback rule that swallows `/api` paths
passes every other test and then fails the first time anybody builds the
frontend. It was found exactly that way, by curling a running server.
