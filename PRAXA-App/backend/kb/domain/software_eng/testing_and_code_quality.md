# Testing and Code Quality

Personal reference summary. Backend interviews assume you can explain what to
test at which level, why coverage is not quality, and how you keep a codebase
changeable over time.

## The test pyramid

Popularised by Mike Cohn. Many fast, cheap tests at the bottom; few slow,
expensive ones at the top.

- **Unit tests** — one function or class in isolation. Milliseconds each, run
  on every save. Catch logic errors.
- **Integration tests** — several components together, often with a real
  database or message broker (for example in a container). Catch wiring,
  serialisation and query errors that unit tests cannot.
- **End-to-end (E2E) tests** — the whole system through its real interface, a
  browser or public API. Highest confidence per test, slowest and most brittle.

The inverted pyramid, or **ice-cream cone**, is the anti-pattern: mostly manual
or E2E tests, a slow pipeline and flaky results. An alternative shape, the
**testing trophy**, weights integration tests more heavily; the useful point
either way is to choose deliberately.

### Other test types worth naming

- **Contract tests** — verify that a provider and a consumer agree on an API
  (Pact is a common tool). Useful between microservices.
- **Property-based tests** — generate many inputs and check an invariant holds
  (Hypothesis in Python).
- **Regression tests** — written for a fixed bug so it cannot return silently.
- **Smoke tests** — a minimal check that a deployment is alive.

## What makes a good test

- **Fast, isolated, repeatable** — no order dependence, no shared state, no
  reliance on the current time or network unless that is the point.
- **Tests behaviour, not implementation.** A refactor that does not change
  behaviour should not break tests.
- **Arrange–Act–Assert** (or Given–When–Then) — a clear structure per test.
- **One reason to fail.** The test name should say what broke.
- **Deterministic.** A **flaky test** — one that passes and fails without a code
  change — erodes trust until people ignore red builds. Fix or quarantine it.

## Test-driven development

**TDD**, associated with Kent Beck, follows **red–green–refactor**: write a
failing test, write the simplest code that passes, then clean up with the test
as a safety net. Benefits: testable design and a tight feedback loop. Limits:
awkward for exploratory or UI-heavy work. A strong interview answer is honest
about when you use it rather than claiming you always do.

## Test doubles and mocking pitfalls

- **Stub** — returns canned answers.
- **Mock** — also verifies how it was called.
- **Fake** — a working lightweight implementation, such as an in-memory
  repository.
- **Spy** — records calls on a real object.

Pitfalls:

- **Over-mocking** — tests pass while the real integration is broken, because
  everything interesting was replaced.
- **Mocking what you do not own** — mocking a third-party library ties tests to
  your assumptions about it. Wrap it behind your own interface and mock that.
- **Asserting on call order and internals** — makes refactoring painful.

Rule of thumb: mock at system boundaries (network, clock, external services);
use real objects inside.

## Coverage and its limits

**Line coverage** says which lines ran, not whether the result was checked. A
test without assertions can reach 100%. **Branch coverage** is more informative.
**Mutation testing** deliberately introduces small bugs and checks whether tests
catch them — a better measure of test strength, at higher cost.

Coverage is useful for finding untested areas and dangerous as a target. A
minimum threshold in CI stops erosion; chasing a high number produces
low-value tests.

## Static analysis

- **Linters** (Ruff, ESLint) — style and likely bugs.
- **Formatters** (Black, Prettier) — end formatting debates entirely.
- **Type checkers** (mypy, TypeScript) — catch a class of errors before runtime.
- **Security scanners** — SAST for code patterns, dependency scanning for known
  vulnerabilities.

Run them in CI and in pre-commit hooks. Suppressing warnings inline hides debt;
fix the cause or change the rule deliberately for the whole project.

## Clean code and design principles

### SOLID

Collected by Robert C. Martin.

- **S — Single Responsibility** — a module has one reason to change.
- **O — Open/Closed** — open for extension, closed for modification.
- **L — Liskov Substitution** — a subtype must be usable wherever its base type
  is, without surprises.
- **I — Interface Segregation** — small, focused interfaces over one large one.
- **D — Dependency Inversion** — depend on abstractions; inject concrete
  dependencies. This is what makes unit testing practical.

### Other principles

- **DRY** — avoid duplicating knowledge, not just text. Premature abstraction
  is worse than a little duplication.
- **KISS** and **YAGNI** — do not build for requirements you do not have.
- **Meaningful names, small functions, explicit errors** — readability is the
  main cost driver over a codebase's life.

## Refactoring

Martin Fowler defines **refactoring** as changing internal structure without
changing observable behaviour. It needs tests first. Common moves: extract
function, rename, introduce parameter object, replace conditional with
polymorphism. **Code smells** — long functions, large classes, feature envy,
shotgun surgery — signal where to start. Refactor in small, separately
committed steps, not as one large rewrite.

## Code review practice

- **Small pull requests** review faster and better; large ones get skimmed.
- Review for correctness, design, tests and readability; leave formatting to
  tools.
- Comment on the code, not the person. Distinguish blocking issues from
  suggestions ("nit:").
- Authors explain *why* in the description and self-review first.

## Common interview questions

- *"How would you test this service?"* Unit tests for logic, integration tests
  against a real database, a few E2E tests on critical paths, contract tests
  for consumers.
- *"Is 100% coverage good?"* Not on its own — assertions and branch behaviour
  matter.
- *"How do you handle a flaky test?"* Reproduce, find the shared state or
  timing dependency, fix it; quarantine only temporarily.
