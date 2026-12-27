# Data Modelling and Warehousing

Personal reference summary. These are the modelling approaches, storage formats
and warehouse tooling that analytics engineering and data engineering interviews
assume.

## Why model at all

Raw source tables are shaped for the application that writes them, not for the
questions analysts ask. Modelling turns them into structures that are easy to
query correctly, consistent across reports, and stable when sources change.

## Dimensional modelling (Kimball)

- **Fact table** — records measurable business events at a declared grain: one row
  per order line, per payment, per page view. Holds numeric measures and foreign
  keys to dimensions.
- **Dimension table** — descriptive context: customer, product, date, store. Wide,
  with many text attributes used for filtering and grouping.
- **Grain** — what exactly one row of a fact table represents. Declaring the grain
  first is the most important step; most modelling errors are grain errors.
- **Surrogate key** — a warehouse-generated key for a dimension row, independent of
  the source system's natural key. Required for tracking history.

### Types of facts and measures

- **Transaction facts** — one row per event.
- **Periodic snapshot facts** — the state at regular intervals, such as daily
  account balances.
- **Accumulating snapshot facts** — one row per process instance, updated as it
  passes milestones (order placed, shipped, delivered).
- **Additive measures** can be summed across all dimensions (revenue).
  **Semi-additive** ones cannot be summed over time (balances).
  **Non-additive** ones cannot be summed at all (ratios, percentages — recompute
  from components instead).

### Star and snowflake schemas

- **Star schema** — a fact table joined directly to denormalised dimensions. Few
  joins, easy for BI tools.
- **Snowflake schema** — dimensions normalised into sub-dimensions. Saves some
  storage, costs more joins. Usually not worth it in modern columnar warehouses.

**Conformed dimensions** are shared across fact tables (one customer dimension
used by sales and support), which is what lets metrics from different processes
be compared.

## Slowly changing dimensions

How to handle attributes that change over time, such as a customer's address.

- **Type 1** — overwrite. No history. Simple, but past reports change when they
  are re-run.
- **Type 2** — add a new row per change, with valid-from and valid-to dates and
  often a current-row flag. Full history; facts join to the version valid at the
  time of the event.
- **Type 3** — add a column for the previous value. Limited history.

A strong answer explains the business consequence: with Type 1, revenue by region
for last year moves when a customer relocates; with Type 2 it stays attributed to
the region they were in at the time. Which is right depends on the question.

## Data Vault, briefly

A modelling approach for integrating many sources with full auditability.

- **Hubs** — unique business keys.
- **Links** — relationships between hubs.
- **Satellites** — descriptive attributes with load timestamps, holding history.

Good for an auditable raw integration layer that absorbs source changes; not
designed for direct analyst querying, so dimensional marts are usually built on
top.

## Layered architecture

A common convention: **staging** (lightly cleaned copies of sources), an
**intermediate** layer (joins and business logic), and **marts** (facts and
dimensions for consumers). The "medallion" naming — bronze, silver, gold — means
roughly the same thing.

## Storage: columnar formats and the lakehouse

- **Row-oriented storage** keeps each row together; good for transactional reads
  and writes of whole records.
- **Columnar storage** keeps each column together; analytical queries read only the
  columns they need, and similar values compress well.
- **Parquet** — an open columnar file format with embedded schema, compression and
  per-column statistics (min/max) that let engines skip irrelevant row groups.
  Avro is row-oriented and common for streaming and schema evolution.
- **Data lake** — files in object storage (S3, Azure Data Lake Storage, Google
  Cloud Storage). Cheap and flexible, but raw files alone give no transactions.
- **Lakehouse** — a lake with a table format on top — **Delta Lake**, **Apache
  Iceberg** or **Apache Hudi** — adding ACID transactions, schema evolution and
  time travel, so warehouse-style workloads run on open files.

## Cloud warehouses, generically

Snowflake, BigQuery and Redshift share the essentials: columnar storage, massively
parallel query execution, SQL interfaces, and managed infrastructure. Snowflake
and BigQuery separate storage from compute so each scales independently; Redshift
has moved in that direction with its newer node types and serverless option.

Cost models differ — by compute time, by data scanned, or by provisioned capacity
— so the way to keep costs down differs too. The common thread: scan less data
by selecting only needed columns and filtering on partition or cluster keys.

## dbt (data build tool)

- **Model** — a SELECT statement in a file; dbt materialises it as a view, table,
  incremental table or ephemeral CTE.
- **ref()** — references another model; dbt builds the dependency graph from these
  and runs models in the right order.
- **source()** — declares raw input tables, enabling freshness checks and lineage.
- **Tests** — generic ones (unique, not_null, accepted_values, relationships) and
  custom SQL tests that pass when they return zero rows.
- **Incremental models** — process only new rows on each run using a filter
  inside `is_incremental()`, with a unique key for merging updates. A full refresh
  rebuilds from scratch when logic changes.
- **Snapshots** — dbt's built-in way to capture Type 2 history from mutable
  sources.

## Interview questions and typical mistakes

- **"Design a model for an online shop."** Start with business processes and
  declare the grain of each fact table before listing columns.
- **"How would you track a customer's changing segment?"** Type 2 dimension or a
  dbt snapshot, and explain the join on validity dates.
- **Mistake: mixing grains** — putting order-level shipping cost on order-line
  rows, so summing it multiplies the cost.
- **Mistake: summing non-additive measures** such as conversion rates.
