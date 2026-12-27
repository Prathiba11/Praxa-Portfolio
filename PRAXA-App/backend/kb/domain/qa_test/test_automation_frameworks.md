# Test Automation Frameworks

Personal reference summary. UI automation interviews assume you can compare the
main browser tools, design a maintainable suite and explain why tests go flaky.

## The three tools usually compared

- **Selenium WebDriver** — the long-established option. Drives real browsers
  through browser-specific drivers using the W3C WebDriver protocol. Bindings
  for Java, Python, C#, JavaScript and others. **Selenium Grid** runs tests
  across many browsers and machines. Mature and flexible, but you assemble the
  framework yourself: runner, waits, reporting.
- **Playwright** — from Microsoft. Supports Chromium, Firefox and WebKit from
  one API, in TypeScript/JavaScript, Python, Java and .NET. Built-in
  auto-waiting, browser contexts for isolation, network interception, tracing
  and a test runner with parallelism.
- **Cypress** — JavaScript/TypeScript only, runs inside the browser alongside
  the application. Very good developer experience with time-travel debugging and
  automatic waiting. Historically limited around multiple tabs and cross-origin
  flows, though recent versions relaxed some of this.

### How to choose

There is no universally best tool; the honest answer depends on context:

- Team language — a Java shop may prefer Selenium or Playwright for Java.
- Browser coverage needed — Safari-class engines point towards Playwright
  (WebKit) or Selenium with real Safari.
- Existing investment — rewriting a working Selenium suite rarely pays for itself
  without a concrete pain point.
- Mobile — **Appium** extends the WebDriver model to native and hybrid apps.

## Framework design

### Page Object Model

Each page or component is a class that holds its locators and exposes
user-level actions (`login(user, password)`) rather than raw clicks. Tests read
as intent, and when the UI changes you fix one class, not fifty tests.

- Keep assertions in tests, not in page objects (a common team convention).
- Prefer **component objects** for repeated widgets such as navigation bars.
- Avoid giant "god" page objects; split by component.

The **Screenplay pattern** is an alternative that models actors, tasks and
questions; useful for large suites, heavier to learn.

### Locators

Order of preference, as a rule of thumb:

1. **Dedicated test attributes** (`data-testid`) agreed with developers.
2. **Accessible roles and labels** — Playwright's `getByRole`, Testing Library
   queries. These also nudge the app towards accessibility.
3. **Stable IDs** and names.
4. **CSS selectors** on meaningful structure.
5. **XPath**, especially absolute XPath, last — brittle and hard to read.

Never locate by auto-generated class names or by position in a list unless the
position is the thing under test.

### Layers of a typical framework

- Test runner (JUnit, TestNG, pytest, Playwright Test, Mocha)
- Page or component objects
- Test data builders and fixtures
- Configuration per environment, without hard-coded URLs or credentials
- Reporting (Allure, HTML reports, JUnit XML for CI)
- Utilities for API setup, so UI tests do not create data through the UI

## Waiting strategies

- **Implicit wait** (Selenium) — a global timeout for finding elements. Simple,
  but mixing implicit and explicit waits can cause unpredictable timeouts.
- **Explicit wait** — wait for a specific condition: element visible, clickable,
  text present, network idle.
- **Auto-waiting** — Playwright and Cypress wait for actionability before
  interacting.
- **Fixed sleeps** (`Thread.sleep`, `time.sleep`) — the anti-pattern. Too short
  makes tests flaky; too long makes suites slow. Both happen.

## Flaky tests

A **flaky test** passes and fails on the same code. It erodes trust: once people
learn to rerun red builds, real failures get ignored.

Common causes and fixes:

- **Timing and async behaviour** — replace sleeps with condition-based waits.
- **Shared or leaked test data** — each test creates its own data and cleans up,
  or uses unique identifiers.
- **Order dependence** — tests that only pass after another test ran; run in
  random order to expose them.
- **Environment instability** — slow or shared staging, third-party services;
  stub external dependencies where the test does not need them.
- **Brittle locators** — move to test IDs or roles.
- **Animations and rendering** — disable animations in test mode.
- **Concurrency** — parallel tests competing for the same account or record.

Automatic retries can hide flakiness. Use them sparingly, report retried passes
separately, and track flaky tests as defects with an owner.

## Test data management

- **Builders and factories** create valid objects with sensible defaults; tests
  override only what matters.
- **Seed via API or database**, not via the UI, to keep UI tests short.
- **Isolation** — unique data per test or per worker for parallel runs.
- **Synthetic over production data** — copying production data raises privacy
  and data-protection concerns (GDPR in the EU); mask or generate instead.
- **Reset strategy** — containers or snapshots per run where possible.

## BDD and Gherkin

**Behaviour-driven development** uses shared examples to agree behaviour between
business, development and testing before code is written. **Gherkin** is the
`Given / When / Then` syntax read by tools such as Cucumber, SpecFlow
(and its community fork Reqnroll) and behave.

- The value is the conversation and shared examples, not the syntax.
- Write scenarios declaratively ("Given a registered customer") rather than as
  click-by-click scripts.
- If nobody outside QA reads the feature files, BDD tooling is overhead.

## Common interview questions

- **"What would you automate first?"** Stable, high-value, frequently run
  regression paths: smoke tests and critical user journeys. Not volatile
  features or one-off checks.
- **"How do you handle a flaky test?"** Reproduce, find the cause category,
  fix or quarantine with an owner, never silently retry forever.
- **"Selenium or Playwright?"** Compare on context, not hype.

## Typical mistakes

- Automating through the UI what an API or unit test could cover.
- Recording scripts with record-and-playback and calling it a framework.
- Hard-coded waits, data and environment URLs.
- Measuring success by number of automated test cases.
