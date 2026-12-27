# System Design and Scaling

Personal reference summary. System design interviews assume a shared vocabulary
of building blocks and, above all, the habit of stating trade-offs rather than
naming technologies.

## A method for the design interview

The interviewer is assessing how you reason, not whether you reach a "correct"
diagram. A structure that works:

1. **Clarify requirements.** Functional (what it does) and non-functional
   (latency, availability, consistency, scale, cost). Ask who the users are.
2. **Estimate scale.** Requests per second, read/write ratio, data size growth.
   Rough orders of magnitude are enough; say they are estimates.
3. **Define the API and data model.** The main endpoints and entities.
4. **Sketch the high-level design.** Clients, load balancer, services, storage,
   caches, queues.
5. **Deep-dive the hard parts.** The bottleneck, the consistency question, the
   hot key.
6. **Discuss failure, observability and evolution.** What breaks first, how you
   would know, what you would change at ten times the load.

The most common mistake is jumping to step 4 without steps 1 and 2.

## Scaling building blocks

### Vertical versus horizontal

- **Vertical scaling** — a bigger machine. Simple, no code changes, hard ceiling
  and a single point of failure.
- **Horizontal scaling** — more machines. Requires stateless services or shared
  state elsewhere, but scales further and tolerates node loss.

### Load balancing

Distributes requests across instances and removes unhealthy ones via **health
checks**.

- **Layer 4** — routes on IP and port; fast, protocol-agnostic.
- **Layer 7** — routes on HTTP content (path, headers); enables path-based
  routing, TLS termination, header manipulation.
- Algorithms: round robin, least connections, consistent hashing (keeps a key
  on the same node, useful for caches).

Sticky sessions are a workaround for stateful services; prefer moving session
state into a shared store.

### Caching

- **Cache-aside** — the application checks the cache, falls back to the
  database, then populates the cache. The most common pattern.
- **Write-through** — writes go to cache and database together; fresher, slower
  writes.
- **Write-back** — writes go to cache first and are flushed later; fast but risks
  loss.
- Layers: browser, CDN, application cache (Redis, Memcached), database buffer.

The hard part is **invalidation**. Use TTLs as a safety net, and watch for the
**thundering herd** (many requests miss at once and hit the database) —
mitigated by request coalescing or staggered expiry.

## Data storage

### SQL versus NoSQL

- **Relational (PostgreSQL, MySQL)** — schemas, joins, ACID transactions. The
  right default when data is relational and correctness matters.
- **Key-value (Redis, DynamoDB)** — very fast lookups by key, limited queries.
- **Document (MongoDB)** — flexible nested records, good when access is
  per-document.
- **Wide-column (Cassandra)** — high write throughput, queries designed around
  the partition key.
- **Graph** — relationship-heavy queries.

A strong answer starts from access patterns, not fashion: "what queries do we
run, how often, and what consistency do they need?"

### Indexing

An index (typically a B-tree) makes lookups on a column fast at the cost of
slower writes and extra storage. Composite indexes follow the leftmost-prefix
rule: an index on `(a, b)` helps queries on `a` or `a` and `b`, not on `b`
alone. Read the query plan (`EXPLAIN`) rather than guessing.

### Replication and sharding

- **Replication** — copies of the same data. A primary takes writes, replicas
  serve reads. Asynchronous replication means **replication lag**: a user may
  not see their own write on a replica.
- **Sharding (partitioning)** — splits data across nodes by a **shard key**.
  Scales writes and storage, but cross-shard joins and transactions become hard,
  and a poor key creates **hot partitions**.

### CAP and consistency

The **CAP theorem**: when a network partition occurs, a distributed system must
choose between **consistency** (every read sees the latest write) and
**availability** (every request gets a response). Partitions are not optional,
so the real choice is C or A during one. **PACELC** extends it: else, in normal
operation, you trade **latency** against **consistency**.

- **Strong consistency** — reads reflect the latest write.
- **Eventual consistency** — replicas converge over time.
- **Read-your-writes** — a practical middle ground users notice.

## Asynchronous and event-driven design

A **message queue** (RabbitMQ, SQS) or **log** (Kafka) decouples producers from
consumers, absorbs traffic spikes and lets slow work happen in the background.

- **Delivery semantics** — at-most-once, at-least-once (the common default), and
  "exactly-once", which in practice means at-least-once plus idempotent
  consumers.
- **Dead-letter queue** — where messages go after repeated failure, so one bad
  message does not block the rest.
- **Outbox pattern** — write the event to a table in the same transaction as the
  data change, then publish it, avoiding the dual-write problem.

## Rate limiting and resilience

- **Token bucket** — allows bursts up to bucket size, refills at a steady rate.
- **Fixed window / sliding window** — count requests per time window; sliding
  avoids boundary spikes.
- **Timeouts** on every network call, **retries with exponential backoff and
  jitter**, and **circuit breakers** to stop hammering a failing dependency.
- **Graceful degradation** — serve stale or partial data rather than an error.

## Observability basics

Metrics for trends and alerts, logs for detail, traces for latency across
services, joined by a correlation ID. For request-driven services the **RED**
method (rate, errors, duration) is a well-known starting set; for resources, the
**USE** method (utilisation, saturation, errors).

## Typical mistakes

- Naming products instead of explaining why
- Ignoring the read/write ratio
- Adding sharding or microservices before they are needed
- Forgetting failure modes, retries and how to detect problems
