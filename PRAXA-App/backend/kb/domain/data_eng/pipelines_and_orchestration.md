# Data Pipelines and Orchestration

Personal reference summary. These are the pipeline patterns, orchestration
concepts and processing engines that data engineering interviews assume.

## ETL versus ELT

- **ETL — Extract, Transform, Load.** Data is cleaned and reshaped before it lands
  in the target. The historical default when warehouse compute was scarce and
  expensive.
- **ELT — Extract, Load, Transform.** Raw data is loaded first, then transformed
  inside the warehouse with SQL. The common pattern with cloud warehouses, where
  storage is cheap and compute scales on demand.

The trade-off worth stating: ELT keeps the raw data, so a transformation bug can
be fixed and re-run without re-extracting from the source. ETL can be the right
choice when data must be filtered or masked before it is stored at all — for
example, removing personal data that should never reach the warehouse.

## Batch versus streaming

- **Batch** — process a bounded set of data on a schedule (hourly, daily). Simple
  to reason about, easy to re-run, cheap. Latency is the schedule interval.
- **Streaming** — process events continuously as they arrive. Low latency, but
  harder: out-of-order events, late data, state management, exactly-once
  semantics.

A strong answer asks what latency the business actually needs. Many "real-time"
requirements turn out to be satisfied by a fifteen-minute batch, at a fraction of
the operational cost.

### Streaming vocabulary

- **Event time vs processing time** — when it happened versus when the system saw
  it. Aggregations should normally use event time.
- **Windowing** — tumbling (fixed, non-overlapping), sliding (overlapping) and
  session windows (grouped by gaps in activity).
- **Watermark** — the system's estimate of how far event time has progressed;
  determines when a window is closed and how late data is handled.

## Pipeline design principles

**Idempotent.** Running the same job twice for the same input produces the same
result, not duplicated rows. Achieved by overwriting a partition, using MERGE or
upsert on a key, or deleting the target slice before inserting.

**Backfillable.** A job is parameterised by the logical date or interval it
processes, not by "now". That makes it possible to re-run last March after a bug
fix without touching code.

**Deterministic and incremental.** Process only new or changed data where
possible, using a high-water mark (a timestamp or ID) or change data capture.

**Fail loudly.** A pipeline that silently loads zero rows is worse than one that
crashes. Row-count and freshness checks belong in the pipeline itself.

- **CDC — Change Data Capture.** Reading inserts, updates and deletes from a
  source database's transaction log (Debezium is a well-known tool) rather than
  repeatedly querying whole tables.

## Orchestration with Apache Airflow

- **DAG** — a Directed Acyclic Graph of tasks, defined in Python. Directed because
  dependencies have a direction; acyclic because there are no loops.
- **Task / operator** — a unit of work. Operators are templates (BashOperator,
  PythonOperator, provider operators for cloud services).
- **Scheduler** — decides which task instances are due and queues them.
- **Executor** — runs them (Local, Celery, Kubernetes executors).
- **Logical date** — the start of the data interval a run covers (formerly called
  execution date). A daily run for 1 March typically starts after 1 March ends.
  This confuses almost everyone once.
- **Catchup** — whether the scheduler creates runs for missed past intervals.
- **Retries** — configured per task, with a delay; only safe if the task is
  idempotent.
- **SLAs and alerting** — notify when a task or DAG has not finished by an
  expected time. Callbacks on failure route to chat or paging.
- **XCom** — small metadata passed between tasks. Not for moving datasets; large
  data belongs in storage, with the path passed along.

### Common Airflow mistakes

- Heavy computation or database calls at the top level of the DAG file, which the
  scheduler parses repeatedly.
- Tasks that use the current time instead of the logical date, breaking
  backfills.

## Apache Kafka basics

- **Topic** — a named, append-only log of events.
- **Partition** — a topic is split into partitions for parallelism. Ordering is
  guaranteed only within a partition, so events that must stay ordered share a
  key.
- **Producer / consumer** — write to and read from topics.
- **Consumer group** — consumers sharing the work; each partition is read by one
  consumer in the group at a time.
- **Offset** — a consumer's position in a partition. Committing offsets after
  processing gives at-least-once delivery; consumers must then handle duplicates.
- **Retention** — events are kept for a configured time or size, not deleted on
  read, so consumers can replay.

Delivery semantics: at-most-once, at-least-once, exactly-once. Exactly-once is
achievable within Kafka using idempotent producers and transactions, but end to
end it depends on the sink as well. A safe interview line: design consumers to be
idempotent regardless.

## Apache Spark basics

- **Driver and executors** — the driver plans the job; executors run tasks on
  partitions of the data in parallel.
- **Lazy evaluation** — transformations (select, filter, join) build a plan;
  nothing runs until an action (count, write, collect).
- **Narrow vs wide transformations** — narrow ones (filter, map) work within a
  partition; wide ones (groupBy, join, distinct) need a **shuffle**, which moves
  data across the network and is usually the expensive part.
- **Partitions** — too few waste parallelism; too many create scheduling overhead
  and many small output files.
- **Data skew** — one key holding most of the rows makes one task run far longer
  than the rest. Remedies include salting keys or using adaptive query execution.
- **Broadcast join** — send a small table to every executor to avoid shuffling the
  large one.

## Interview questions and strong answers

- **"How would you make this pipeline re-runnable?"** Parameterise by interval,
  write by overwriting partitions or merging on keys, and test by running twice.
- **"A daily job failed for three days. What now?"** Fix the cause, then backfill
  the missed intervals in order, checking downstream consumers and dependent
  dashboards.
