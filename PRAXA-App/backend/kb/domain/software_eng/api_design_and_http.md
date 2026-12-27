# API Design and HTTP

Personal reference summary. Backend interviews assume you can design a clean HTTP
API, explain why each choice was made, and know where REST stops being the right
tool.

## REST fundamentals

REST is an architectural style, not a standard. In practice it means
**resources** identified by URLs, manipulated through a small set of HTTP
methods, with representations (usually JSON) passed back and forth.

- **Resource** — a noun, not a verb. `/orders/42`, not `/getOrder?id=42`.
- **Collection** — a plural noun: `/orders`. Nest only where ownership is real:
  `/customers/7/orders` is fine; three levels deep is usually a smell.
- **Stateless** — each request carries everything needed to process it. Session
  state on one server breaks horizontal scaling.

### Methods, safety and idempotency

Defined in RFC 9110 (HTTP Semantics).

- **Safe** — does not change server state: GET, HEAD, OPTIONS.
- **Idempotent** — repeating the request has the same effect as sending it once:
  GET, HEAD, OPTIONS, PUT, DELETE.
- **POST** — neither safe nor idempotent. Creates or triggers processing.
- **PATCH** — partial update; not idempotent by definition, though a given
  implementation can be.

Why it matters: networks retry. If a client times out on a payment POST and
retries, you can charge twice. The standard fix is an **idempotency key** — a
client-generated unique header the server stores with the result, so a repeat
returns the original response instead of acting again.

### Status codes worth knowing precisely

- **200 OK**, **201 Created** (with a `Location` header), **204 No Content**
- **301/308** permanent redirect, **302/307** temporary, **304 Not Modified**
  (conditional GET with `ETag` / `If-None-Match`)
- **400 Bad Request** — malformed input
- **401 Unauthorized** — actually means *unauthenticated*: no or invalid
  credentials
- **403 Forbidden** — authenticated but not allowed
- **404 Not Found**, **409 Conflict** (version clash, duplicate),
  **422 Unprocessable Content** (well-formed but semantically invalid)
- **429 Too Many Requests** — rate limited, ideally with `Retry-After`
- **500** server bug, **502** bad upstream response, **503** unavailable or
  overloaded, **504** upstream timeout

A common mistake is returning 200 with `{"error": ...}` in the body. Clients,
proxies and monitoring all rely on the status code.

Error bodies should be consistent. RFC 9457 (Problem Details for HTTP APIs)
defines a standard JSON shape: `type`, `title`, `status`, `detail`, `instance`.

## Design choices interviewers probe

### Versioning

- **URL path** — `/v1/orders`. Visible, easy to route, easy to cache. Most common.
- **Header** — `Accept: application/vnd.example.v2+json`. Cleaner URLs, harder to
  test in a browser.
- **No versioning, additive evolution** — add optional fields, never remove or
  repurpose. Works well internally.

The strong answer: avoid breaking changes in the first place; adding a field is
safe, renaming or changing meaning is not. Version when you must, deprecate with
a published timeline.

### Pagination

- **Offset/limit** — `?offset=40&limit=20`. Simple, allows jumping to a page.
  Slow on large tables (the database still walks skipped rows) and unstable when
  rows are inserted mid-scroll.
- **Cursor (keyset)** — `?after=<opaque token>`, where the token encodes the
  last sort key. Stable and fast with an index, but no random page access.

Always cap `limit` server-side and return the next cursor or link in the
response.

## Authentication and authorisation

- **Authentication** — who you are. **Authorisation** — what you may do.
- **OAuth 2.0** (RFC 6749) — a delegation framework: a client obtains an
  **access token** to call an API on a user's behalf. It is not, by itself, a
  login protocol.
- **Authorization Code flow with PKCE** (RFC 7636) — the recommended flow for
  web, mobile and single-page apps. The implicit flow is discouraged.
- **Client Credentials** — machine-to-machine, no user involved.
- **OpenID Connect (OIDC)** — an identity layer on top of OAuth 2.0. Adds the
  **ID token**, which tells the client who logged in.
- **JWT** (RFC 7519) — a compact, signed token format. Signed is not encrypted:
  anyone can base64-decode the payload, so never put secrets in it.

Validating a JWT means checking the signature with the expected algorithm (never
accept `alg: none`), plus `exp`, `iss` and `aud`. The classic trade-off: JWTs
are stateless and fast to verify, but hard to revoke before expiry — hence short
lifetimes plus refresh tokens.

API keys are fine for identifying a calling system, weak for identifying users.
Everything goes over TLS.

## Beyond REST

- **GraphQL** — the client asks for exactly the fields it needs from one
  endpoint. Good for varied front ends and avoiding over- and under-fetching.
  Costs: HTTP caching is harder, query cost must be limited (depth, complexity),
  and N+1 database queries need batching (the DataLoader pattern).
- **gRPC** — contract-first with Protocol Buffers over HTTP/2. Compact, fast,
  typed, supports streaming. Strong for internal service-to-service calls; weak
  for direct browser use without a proxy layer.

Rule of thumb: REST for public and general-purpose APIs, gRPC internally where
performance and strict contracts matter, GraphQL where many clients need
different shapes of the same data.

## OpenAPI

**OpenAPI** (formerly Swagger) is a machine-readable description of an HTTP API
in YAML or JSON. It drives generated documentation, client SDKs, request
validation and contract tests. **Design-first** — write the spec, review it,
then implement — catches naming and consistency problems before code exists.
Frameworks such as FastAPI generate the spec from code instead.

## Common interview questions

- *"Design an API for X."* Strong answer: identify resources, map operations to
  methods, name status codes, address pagination, auth, versioning and errors.
- *"PUT versus PATCH?"* PUT replaces the whole resource and is idempotent;
  PATCH changes part of it.
- *"How do you make a POST safe to retry?"* Idempotency keys.
- *"401 or 403?"* Unauthenticated versus not permitted.

## Typical mistakes

- Verbs in URLs and inconsistent pluralisation
- Leaking internal database IDs or stack traces in errors
- No limit on page size or request body size
- Breaking clients by renaming fields without a version or deprecation period
