# Delivery, Debugging and Teamwork

Personal reference summary. Backend and full-stack interviews assume you know
how code gets from a laptop to production, how you find a fault under pressure,
and how you work inside a team.

## Git and branching workflows

### Everyday Git worth explaining clearly

- **Merge** — combines histories with a merge commit; preserves what happened.
- **Rebase** — replays commits onto a new base; linear history, but rewrites
  commits. Do not rebase branches others have already pulled.
- **Squash merge** — one commit per pull request on the main branch.
- **`git bisect`** — binary search through history to find the commit that
  introduced a bug.
- **`git revert`** — creates an inverse commit; the safe way to undo on a shared
  branch, unlike `reset`.

### Trunk-based development versus feature branches

- **Trunk-based development** — everyone integrates into the main branch at
  least daily, using short-lived branches or none. Unfinished work hides behind
  **feature flags**. Associated with higher delivery performance in the DORA
  research.
- **Feature branches** — each feature lives on its own branch until done.
  Familiar and easy to review, but long-lived branches drift and produce painful
  merges.
- **GitFlow** — develop, release and hotfix branches. Suits versioned, scheduled
  releases (installed software); usually too heavy for continuously deployed
  web services.

A strong answer ties the choice to release model and team size rather than
declaring one correct.

## Continuous integration basics

- Every push runs build, lint, type checks and tests automatically.
- The main branch is always releasable; a red build is fixed or reverted first.
- Fast feedback: cheap checks first, slow suites later or in parallel.
- Pull requests require a passing pipeline and review before merge.

**Continuous delivery** means every passing change is releasable on demand;
**continuous deployment** means it is released automatically. Release
strategies: **blue-green** (switch traffic between two environments),
**canary** (send a small share of traffic to the new version first) and
**rolling** updates.

## Debugging a production incident

A repeatable method, which is what interviewers want to hear:

1. **Assess impact.** Who is affected, how badly, since when. Declare an
   incident and name a coordinator if it is serious.
2. **Mitigate first.** Roll back the last deployment, disable a feature flag,
   scale out, or fail over. Restoring service comes before understanding it.
3. **Gather evidence.** What changed recently — deploys, configuration,
   traffic, dependencies? Check dashboards, error rates and recent logs.
4. **Form and test hypotheses.** One change at a time; note what you ruled out.
5. **Fix the root cause** with a test that reproduces it.
6. **Write a blameless postmortem** with timeline, impact, contributing causes
   and owned action items.

Typical mistake: debugging live for an hour when a rollback would have restored
service in minutes.

### Logs, metrics and traces

- **Logs** — discrete events. Structured (JSON) with levels, timestamps and a
  **correlation ID** so one request can be followed across services. Never log
  secrets or personal data unnecessarily.
- **Metrics** — numeric time series for alerting and trends: request rate,
  error rate, latency percentiles, saturation.
- **Traces** — one request's path across services with per-hop timing. The tool
  for "where is the latency?". OpenTelemetry is the widely adopted vendor-neutral
  standard.

### Local debugging habits

Reproduce reliably first, shrink the failing case, read the actual error and
stack trace, use a debugger rather than scattered prints, and check
assumptions about inputs.

## On-call

- Alerts should be **actionable** and based on user-facing symptoms, not every
  internal metric.
- **Runbooks** for known problems; clear escalation paths.
- Sustainable rotations with handover notes. Alert fatigue is itself a risk.
- After a page, improve something: tune the alert, automate the fix, or record
  the gap.

## Estimation and planning

- Break work into small pieces; uncertainty grows with size.
- **Story points** express relative effort and complexity, not hours. Use them
  for a team's own planning, not to compare teams.
- Give ranges and state assumptions and risks. Re-estimate when you learn more.
- Surface slippage early; late surprises damage trust far more than an honest
  revised estimate.

## Agile and Scrum basics

Agile is a set of values from the 2001 Agile Manifesto: individuals and
interactions, working software, customer collaboration, responding to change.
**Scrum** is one framework, defined in the Scrum Guide:

- **Accountabilities** — Product Owner (maximises value, owns the backlog),
  Scrum Master (team effectiveness and the process), Developers (build the
  increment).
- **Events** — the Sprint (one month or less), Sprint Planning, Daily Scrum,
  Sprint Review, Sprint Retrospective.
- **Artefacts** — Product Backlog, Sprint Backlog, Increment, each with a
  commitment (Product Goal, Sprint Goal, Definition of Done).

**Kanban** — a continuous flow with work-in-progress limits instead of fixed
sprints; common for operations and support teams.

## Behavioural answers for backend roles

Use **STAR**: Situation, Task, Action, Result. Keep the situation short, spend
most of the answer on *your* actions, and end with a concrete, honest result.

Stories worth preparing:

- A production incident you handled — what you mitigated and what changed after
- A technical disagreement — how you used data or a prototype to resolve it
- A performance problem you diagnosed — how you measured before and after
- A time you improved a process — pipelines, tests, reviews
- A mistake you made — what you learned and what safeguard you added

Typical mistakes: saying "we" throughout, no measurable result, and stories with
no conflict or difficulty.

## German market notes

- Common titles: **Softwareentwickler/in**, **Backend-Entwickler/in**,
  **Full-Stack-Entwickler/in**, **Softwareingenieur/in**; English titles such
  as "Backend Engineer" are widespread, especially in start-ups.
- Job advertisements usually add **(m/w/d)** to the title, indicating the role
  is open to all genders.
- Many tech companies work in English; German skills widen the options,
  particularly at larger and more traditional employers.
