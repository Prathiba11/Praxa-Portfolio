# API, Performance and Security Testing

Personal reference summary. QA interviews increasingly assume you can test below
the UI, reason about load and percentiles, and know the basics of security
testing even if you are not a penetration tester.

## API testing

Testing at the API layer is faster and more stable than through the UI, and it
reaches business logic directly. Most of a regression suite's functional checks
can live here.

### What to check on a REST endpoint

- **Status codes** — 200/201 on success, 400 for bad input, 401 unauthenticated,
  403 authenticated but not allowed, 404 not found, 409 conflict, 5xx server
  errors. Asserting only "not 500" is a weak test.
- **Response body** — values, types, required fields, schema (JSON Schema or
  OpenAPI validation).
- **Headers** — content type, caching, security headers.
- **Negative cases** — missing fields, wrong types, oversized payloads,
  boundary values, invalid tokens.
- **Idempotency** — GET, PUT and DELETE should be safe to repeat; POST
  generally is not.
- **Authorisation** — can user A read or change user B's resource by changing an
  ID? This is one of the most common real API flaws.

### Tools

- **Postman** — exploratory and collection-based API testing; collections can
  run in CI via its command-line runner.
- **REST-assured** (Java), **requests with pytest** (Python), **Playwright's
  API request context**, **SuperTest** (Node) — code-based suites that live
  alongside application code.
- Code-based suites are easier to review, version and refactor; GUI tools are
  faster to start with. Many teams use both.

### Contract testing

In microservices, end-to-end environments with every service are slow and
fragile. **Contract testing** checks that a provider and a consumer agree on the
shape of their interaction without deploying both together.

- **Consumer-driven contracts** — the consumer records its expectations (Pact is
  the best-known tool); the provider's pipeline verifies it still satisfies
  them.
- **Schema-based contracts** — an OpenAPI specification as the agreement,
  validated on both sides.
- Contract tests check compatibility, not business correctness. They complement
  functional tests rather than replacing them.

## Performance testing

### Types

- **Load test** — expected peak load; does the system meet its targets?
- **Stress test** — beyond expected load until it degrades or breaks; where is
  the limit and how does it fail?
- **Soak (endurance) test** — sustained load over hours; finds memory leaks,
  connection pool exhaustion, log or disk growth.
- **Spike test** — sudden jumps in load; tests autoscaling and queueing.
- **Scalability test** — how throughput changes as resources are added.

### Tools

- **Apache JMeter** — long-established, GUI for building plans, Java-based,
  many protocols.
- **k6** — scripts in JavaScript, command-line first, fits CI pipelines well.
- **Gatling** — code-based scenarios (Scala, Java, Kotlin), detailed HTML
  reports.
- **Locust** — Python-based, scenarios as code.

### Metrics and percentiles

- **Response time (latency)** — report percentiles: p50, p95, p99. The mean
  hides the slow tail that a meaningful share of users experience.
- **Throughput** — requests or transactions per second.
- **Error rate** under load.
- **Resource utilisation** — CPU, memory, connections, on the system under test
  and on the load generators.

Set targets before the test, phrased as "p95 under 500 ms at 200 requests per
second with error rate below 1%" (an example, not a standard). A test without
targets produces numbers nobody can judge.

### Pitfalls

- Testing against an environment unlike production in size or data volume.
- The load generator itself becoming the bottleneck.
- No think time, so virtual users behave unlike real ones.
- **Coordinated omission** — some tools under-report latency when a slow
  response delays the next request; prefer open-model (arrival-rate) load where
  it matters.
- Caches warmed by a single repeated request, giving unrealistically good
  results.

## Security testing awareness

QA engineers are not expected to be penetration testers, but they are expected to
recognise common flaws and include basic checks.

### OWASP Top 10

The **OWASP Top 10** is a regularly updated awareness list of the most critical
web application security risks. The 2021 edition lists **broken
access control**, **cryptographic failures**, **injection** (SQL, command,
and cross-site scripting), **insecure design**, **security misconfiguration**,
**vulnerable and outdated components**, **identification and authentication
failures**, **software and data integrity failures**, **security logging and
monitoring failures** and **server-side request forgery**. Later editions
rename, merge and reorder categories, so cite the edition you mean.

OWASP also publishes an **API Security Top 10**, where broken object-level
authorisation is a headline risk.

### Practical checks a tester can add

- Change IDs in URLs and payloads to access another user's data.
- Try injection-style input in fields and parameters.
- Confirm error messages do not leak stack traces or whether an account exists.
- Check session expiry, logout and token invalidation.
- Check that sensitive data is not in URLs, logs or client storage.

### Tooling categories

- **SAST** — static analysis of source code.
- **DAST** — testing the running application from outside (OWASP ZAP, Burp
  Suite).
- **SCA** — software composition analysis of third-party dependencies.
- **Secret scanning** in repositories and pipelines.

Only test systems you are authorised to test.

## Common interview questions

- **"How do you test an API with no UI?"** Spec first, then positive, negative,
  boundary, authorisation and schema checks, automated in CI.
- **"Why p95 rather than average?"** The average hides the tail.
- **"Load vs stress test?"** Expected peak against beyond-peak.
