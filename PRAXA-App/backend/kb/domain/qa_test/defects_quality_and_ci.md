# Defects, Quality Metrics and Testing in CI/CD

Personal reference summary. QA interviews assume you can write a bug report a
developer can act on, handle quality metrics critically and run tests usefully
inside a delivery pipeline.

## Defect lifecycle

A typical flow, with names varying by tool (Jira, Azure DevOps, others):

- **New** — reported, not yet reviewed
- **Triaged / Open** — confirmed, severity and priority set, assigned
- **In progress** — being fixed
- **Fixed / Resolved** — fix delivered to a test environment
- **Re-test** — tester confirms the fix (confirmation testing)
- **Closed** — verified, or **Reopened** if the problem persists

Side exits: **Rejected / Not a bug**, **Duplicate**, **Deferred** (accepted for
a later release) and **Cannot reproduce**. Each should carry a reason, not just
a status change.

## A good bug report

- **Title** — specific and searchable: "Checkout total ignores discount code
  when basket contains a gift card", not "Checkout broken".
- **Environment** — build or version, browser, device, test environment, user
  role.
- **Steps to reproduce** — numbered, minimal, starting from a known state.
- **Expected result** and **actual result**, stated separately.
- **Evidence** — screenshots, video, logs, request and response, trace ID.
- **Frequency** — always, intermittent (with how often), once.
- **Severity** and suggested **priority**.
- **Scope notes** — what you tried that did *not* reproduce it narrows the
  cause.

One defect per report. Neutral, factual tone: describe behaviour, not the
developer.

## Severity vs priority

- **Severity** — the impact on the system or user. Usually set by the tester.
- **Priority** — the urgency of fixing it. Usually set by the product owner or
  triage group.

The classic interview pairs:

- **High severity, low priority** — a crash in a rarely used admin export with
  a workaround, scheduled after a release.
- **Low severity, high priority** — a misspelt company name on the home page,
  trivial technically but visible and embarrassing.

## Quality metrics and their misuse

Useful when used for trends and questions, harmful when used as targets.

- **Defect density** — defects per size unit (per module, per thousand lines).
  Points at defect clusters; misleading across different codebases.
- **Defect detection percentage** — share of defects found before release
  versus after. A measure of escaped defects.
- **Escaped defects** — found in production; review their cause.
- **Test pass rate** — meaningless if failing tests are skipped or retried.
- **Code coverage** — shows what is untested; high coverage does not prove good
  tests.
- **Mean time to detect and repair** — links testing to operations.
- **Flaky test rate** and **pipeline duration** — health of the suite itself.

Misuse to name in interviews:

- **Counting bugs per tester** as performance — encourages trivial reports and
  damages collaboration.
- **Coverage targets** — produce assertion-free tests that hit the number.
- **Number of test cases** — rewards splitting tests, not finding problems.

This is Goodhart's law in practice: a measure that becomes a target stops
being a good measure.

## Testing in CI/CD

### Pipeline placement

- **On every commit / pull request** — linting, static analysis, unit tests,
  fast integration and API tests.
- **On merge to main** — broader integration, contract verification, a smoke
  set of end-to-end tests.
- **Scheduled or pre-release** — full end-to-end regression, performance and
  security scans.
- **After deployment** — smoke tests against the deployed environment, then
  monitoring.

Order by speed so cheap checks fail fast.

### Speed

- **Parallelism** — shard tests across workers or machines; requires
  independent tests and isolated data.
- **Test impact analysis** — run only tests affected by the change, with a full
  run on a schedule as a safety net.
- **Containers** for dependencies (databases, queues) give reproducible
  environments per run.

### Flaky test quarantine

Move a known flaky test out of the blocking path into a quarantine job, create a
ticket with an owner, and fix or delete it within an agreed time. Quarantine
without an owner becomes a graveyard of ignored tests.

### Reporting

- Publish results in a machine-readable format (JUnit XML is widely supported)
  so the CI system shows failures per test.
- Attach artefacts on failure: screenshots, videos, traces, logs.
- Track trends across runs: duration, failure rate, flaky tests.
- A red build should tell the reader what failed and where to look in one click.

## Exploratory testing

Simultaneous learning, test design and execution, guided by a **charter**
("Explore the refund flow with partial refunds to find calculation errors") in a
time-boxed **session**, with notes on what was covered, found and questioned.
**Session-based test management** makes it accountable. It finds what scripted
tests miss and complements automation rather than competing with it.

## Career-changer angle

Moving into QA from development, operations or security is common. Frame the
transfer explicitly:

- Development — reading code, writing maintainable automation, unit-test design.
- Operations or DevOps — pipelines, containers, environments, observability.
- Security — adversarial thinking, risk assessment, negative testing.
- Regulated industries — traceability from requirement to test to evidence.

Gaps to close deliberately: ISTQB vocabulary (the Foundation certificate is a
common entry signal in Europe, as a rule of thumb), one UI tool in depth, and
one API tool.

## STAR structure for QA examples

- **Situation** — product, team, the quality problem.
- **Task** — your responsibility.
- **Action** — what *you* did: technique chosen, tool built, risk raised, and
  why.
- **Result** — a concrete outcome, measured if you genuinely have the number;
  otherwise describe the observable change.

Prepare stories for: a critical bug you found, a disagreement over a release,
reducing flaky tests or pipeline time, and testing with unclear requirements.

## Typical mistakes

- Vague bug titles and missing reproduction steps.
- Treating severity and priority as the same field.
- Quoting metrics without saying what decision they informed.
- Describing team achievements without your own part in them.
