# Test Strategy and ISTQB Foundations

Personal reference summary. These are the ISTQB Foundation concepts and strategy
vocabulary that QA and test automation interviews assume you can use fluently.

## Why testing exists

Testing reduces the risk of failure in operation by finding defects and by
giving stakeholders information about quality. It cannot prove software is
correct. Separate the terms: a person makes an **error** (mistake), which
produces a **defect** (fault, bug) in the work product, which may cause a
**failure** when executed.

- **Verification** — are we building the product right (against the spec)?
- **Validation** — are we building the right product (for the user's need)?

## The seven testing principles

1. **Testing shows the presence of defects, not their absence.**
2. **Exhaustive testing is impossible** — prioritise using risk and techniques.
3. **Early testing saves time and money** — defects found in requirements or
   design are cheaper to fix than those found in production.
4. **Defects cluster together** — a small number of modules usually hold most
   defects.
5. **Tests wear out** (formerly the "pesticide paradox") — repeating the same
   tests stops finding new defects; review and refresh them.
6. **Testing is context dependent** — a medical device needs more rigour than
   a marketing site.
7. **Absence-of-defects fallacy** — a bug-free system that does not meet user
   needs is still a failure.

Interviewers often ask for "a few principles and an example of each". A strong
answer ties each principle to a decision you actually made.

## Test levels

- **Component (unit) testing** — individual units in isolation, usually by
  developers, often with mocks or stubs.
- **Component integration testing** — interfaces between units.
- **System testing** — the whole system against functional and non-functional
  requirements, in a production-like environment.
- **Acceptance testing** — user acceptance (UAT), operational acceptance,
  contractual and regulatory acceptance, alpha and beta testing.

## Test types

- **Functional** — what the system does.
- **Non-functional** — how well it does it: performance, usability, security,
  reliability, compatibility (ISO/IEC 25010 is the usual quality model).
- **Confirmation testing (re-testing)** — checks that a fixed defect is fixed.
- **Regression testing** — checks that a change has not broken something else.
  The prime candidate for automation.

## Static vs dynamic testing

- **Static testing** — examining work products without executing them: reviews
  of requirements, code reviews, static analysis and linting. Finds ambiguity,
  missing requirements and coding standard breaches early.
- **Dynamic testing** — executing the software and observing behaviour.

## Black-box test design techniques

- **Equivalence partitioning** — divide inputs into classes expected to behave
  the same; test one value per class, including invalid classes. For an age
  field accepting 18–65: below 18, 18–65, above 65, and non-numeric.
- **Boundary value analysis** — defects gather at edges. Two-value BVA tests the
  boundary and its nearest neighbour (17, 18, 65, 66); three-value BVA adds the
  value on the other side (17, 18, 19, 64, 65, 66).
- **Decision table testing** — for combinations of conditions leading to
  different actions. Each column is a rule; full tables have 2^n columns for n
  binary conditions and are then collapsed where conditions do not matter.
- **State transition testing** — for systems whose behaviour depends on history
  (login lockout, order status). Model states, events and transitions; cover
  valid transitions and attempt invalid ones.

Experience-based techniques complement these: **error guessing** and
**exploratory testing**.

## White-box coverage

- **Statement coverage** — percentage of executable statements exercised.
- **Branch (decision) coverage** — percentage of branch outcomes exercised, true
  and false. 100% branch coverage implies 100% statement coverage, not the
  reverse.
- Stronger criteria exist, such as MC/DC, used in safety-critical domains.

Coverage measures what the tests touched, not whether they checked anything. A
test with no assertions can reach 100% statement coverage.

## Risk-based testing

Risk = likelihood x impact. Identify product risks (what could go wrong for
users) and project risks (staffing, schedule, environments), score them, and let
the score drive what you test first, how deeply and with which techniques. It is
the honest answer to "exhaustive testing is impossible": you are explicit about
what you chose not to test and why.

## Planning artefacts

- **Test strategy / approach** — the general method: levels, types, techniques,
  automation share, environments, tools.
- **Test plan** — scope, objectives, schedule, resources, risks.
- **Entry criteria** — preconditions to start: environment available, test data
  ready, build passes smoke tests, requirements testable.
- **Exit criteria** — when to stop: planned tests executed, coverage reached, no
  open critical defects, residual risk accepted by stakeholders.

## Pyramid, trophy and shift-left

- **Test pyramid** — many fast unit tests, fewer integration tests, few slow
  end-to-end UI tests. Cheap feedback at the bottom, confidence at the top.
- **Testing trophy** — a rule of thumb from the front-end community: static
  analysis at the base, then unit, with the largest share in integration tests,
  and a small end-to-end cap. It argues integration tests give the best
  confidence per cost for UI-heavy apps.
- **Shift-left** — test earlier: testable requirements, reviews, unit tests in
  the pull request. **Shift-right** — test in production with monitoring,
  feature flags, canaries.

## Common interview questions

- **"How would you test a login page?"** Strong answers structure it: functional
  (valid, invalid, lockout via state transition), boundaries on field lengths,
  security (injection, brute force, error messages that leak whether a user
  exists), usability and accessibility, performance under concurrent logins.
- **"When do you stop testing?"** Exit criteria and accepted risk, not "when we
  find no more bugs".

## Typical mistakes

- Reciting definitions without a project example.
- Treating coverage percentage as a quality measure.
- Saying everything should be automated.
- Confusing re-testing with regression testing.
