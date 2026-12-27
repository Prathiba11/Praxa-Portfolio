# SQL and Query Performance

Personal reference summary. SQL is tested in almost every data interview, usually
live, and the questions concentrate on joins, window functions, NULL handling and
explaining why a query is slow.

## Logical order of execution

Written order is not evaluation order. Logically, a query runs:

1. FROM and JOINs
2. WHERE
3. GROUP BY
4. HAVING
5. SELECT (including window functions)
6. DISTINCT
7. ORDER BY
8. LIMIT / OFFSET

This explains common errors: a column alias defined in SELECT cannot be used in
WHERE, and a window function cannot be filtered in WHERE — wrap it in a CTE or
subquery (or use QUALIFY where the dialect supports it, as Snowflake and BigQuery
do).

## Joins

- **INNER JOIN** — only matching rows.
- **LEFT JOIN** — all rows from the left, NULLs where the right has no match.
- **FULL OUTER JOIN** — all rows from both sides.
- **CROSS JOIN** — every combination; occasionally useful for generating date
  spines.
- **Self join** — a table joined to itself, such as employees to managers.
- **Semi join / anti join** — EXISTS and NOT EXISTS: keep rows that do, or do not,
  have a match, without duplicating them.

### Join pitfalls

- **Fan-out** — joining to a table with several matching rows per key multiplies
  rows, inflating sums. Check the grain of both sides before joining.
- **Filtering a LEFT JOIN in WHERE** — a condition on the right table in WHERE
  removes the NULL rows and silently turns it into an inner join. Put the
  condition in the ON clause instead.
- **NOT IN with NULLs** — if the subquery returns any NULL, `NOT IN` returns no
  rows. Use NOT EXISTS.

## NULL semantics

NULL means unknown, and SQL uses three-valued logic: TRUE, FALSE, UNKNOWN.

- `NULL = NULL` is UNKNOWN, not TRUE. Use `IS NULL`, or `IS NOT DISTINCT FROM`
  where supported.
- WHERE keeps only rows where the condition is TRUE, so UNKNOWN rows are dropped.
- `COUNT(*)` counts rows; `COUNT(column)` counts non-NULL values.
- SUM, AVG, MIN and MAX ignore NULLs. AVG over a column with NULLs is the average
  of the known values, which may not be what the business means.
- `COALESCE(x, 0)` replaces NULL — but only do it when zero is genuinely correct.
- GROUP BY treats all NULLs as one group.

## Aggregation pitfalls

- Selecting a non-aggregated column not in GROUP BY is an error in standard SQL
  (some engines allow it and return an arbitrary value).
- **WHERE vs HAVING** — WHERE filters rows before grouping, HAVING filters groups
  after.
- **Averages of averages** — averaging per-group averages weights small groups the
  same as large ones. Recompute from sums and counts.
- **COUNT(DISTINCT)** is expensive at scale; approximate functions exist in most
  warehouses when exactness is not required.
- **Integer division** — in some dialects `1/2` is 0. Cast to a decimal type.

## Window functions

A window function computes across a set of rows related to the current row
without collapsing them, unlike GROUP BY.

`function() OVER (PARTITION BY ... ORDER BY ... frame)`

- **ROW_NUMBER** — unique sequence, ties broken arbitrarily. Standard for
  deduplication: keep `row_number = 1` per key ordered by latest timestamp.
- **RANK** — ties share a rank, gaps follow (1, 1, 3).
- **DENSE_RANK** — ties share a rank, no gaps (1, 1, 2).
- **LAG / LEAD** — previous or next row's value; used for period-over-period
  change and time between events.
- **Running totals** — `SUM(x) OVER (ORDER BY date)`.
- **Moving averages** — with a frame such as `ROWS BETWEEN 6 PRECEDING AND
  CURRENT ROW`.
- **FIRST_VALUE / LAST_VALUE** — beware the default frame: with ORDER BY, it ends
  at the current row, so LAST_VALUE returns the current row unless the frame is
  extended.

**ROWS vs RANGE** — ROWS counts physical rows; RANGE groups rows with equal
ordering values, which matters when there are ties.

## CTEs and subqueries

A **CTE** (`WITH name AS (...)`) names an intermediate result. It makes long
queries readable step by step, and in an interview it shows structured thinking.
**Recursive CTEs** walk hierarchies such as org charts or bills of materials.

Whether a CTE is materialised or inlined depends on the engine; do not assume it
is computed once.

## Classic interview problems

- Second-highest salary per department (DENSE_RANK, then filter).
- Deduplicate keeping the latest record (ROW_NUMBER).
- Month-over-month growth (LAG).
- Users active on consecutive days, or "gaps and islands" (subtract ROW_NUMBER
  from the date to find runs).
- Retention cohorts (first activity month joined to later activity).

A strong live answer: state assumptions about grain and NULLs aloud, build in
CTE steps, check with a small example, and mention edge cases such as ties.

## Query performance

### Indexes (transactional databases)

- A **B-tree index** speeds up lookups, range scans and sorting on the indexed
  columns.
- **Composite indexes** follow the leftmost-prefix rule: an index on (a, b) helps
  filters on a, or a and b, but generally not b alone.
- A **covering index** contains every column the query needs, avoiding a lookup
  into the table.
- Indexes cost write performance and storage; index for the actual query
  patterns.
- Wrapping an indexed column in a function (`WHERE LOWER(email) = ...`) usually
  prevents the index being used, unless an expression index exists.

### Query plans

`EXPLAIN` shows the plan the optimiser chose; `EXPLAIN ANALYZE` (PostgreSQL)
runs the query and reports actual timings and row counts. Look for full table
scans on large tables, estimated row counts far from actual ones (stale
statistics), and expensive sorts or hash joins spilling to disk.

### Warehouses: partitioning and clustering

Columnar warehouses generally do not use B-tree indexes in the same way. Instead:

- **Partitioning** — split a table by a column, usually a date, so queries
  filtering on it skip whole partitions (partition pruning).
- **Clustering / sort keys** — co-locate rows with similar values so the engine
  can skip blocks using min/max metadata.
- **Select only needed columns.** `SELECT *` reads every column and, in
  scan-priced warehouses, costs more.
- Filter early, aggregate before joining where possible, and avoid joining on
  expressions.

Rule of thumb: partition on the column almost every query filters by, and keep
partitions large enough that there are not thousands of tiny ones.
