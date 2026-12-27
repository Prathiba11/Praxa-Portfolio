# Data Quality, Governance and Analytics

Personal reference summary. These are the quality, governance and analysis
concepts that data engineering and data analyst interviews assume, plus how to
structure examples from past work.

## Data quality dimensions

- **Accuracy** — values reflect reality.
- **Completeness** — required data is present; no missing rows or NULL fields
  where values are expected.
- **Consistency** — the same fact agrees across systems and tables.
- **Timeliness / freshness** — data is available when needed and recent enough.
- **Validity** — values conform to format, type and allowed ranges.
- **Uniqueness** — no unintended duplicates.

## Testing and contracts

- **Schema tests** — not null, unique, accepted values, referential integrity. dbt
  tests and Great Expectations are well-known tools.
- **Volume and distribution checks** — row counts within an expected range,
  sudden shifts in the share of a category.
- **Reconciliation** — totals in the warehouse match the source system.
- **Data contract** — an agreed specification between a data producer and its
  consumers: schema, semantics, freshness and ownership, ideally checked
  automatically so a breaking change fails at the producer rather than in a
  dashboard weeks later.

Decide what happens on failure: block the pipeline (for critical tables), quarantine
bad rows, or warn. A test nobody acts on is noise.

## Lineage and observability

- **Lineage** — which upstream sources and transformations feed a table or report.
  Used for impact analysis ("what breaks if this column changes?") and root-cause
  analysis ("why is this number wrong?"). dbt generates model-level lineage;
  catalogue tools extend it to column level and across systems.
- **Data observability** — monitoring freshness, volume, schema changes and
  distributions continuously, so problems are found before stakeholders report
  them.

A useful principle: every critical table has a named owner and a documented
definition.

## Personal data: GDPR / DSGVO basics

The EU General Data Protection Regulation (in German, DSGVO) applies to
processing personal data of people in the EU.

- **Personal data** — any information relating to an identified or identifiable
  person, including indirect identifiers such as IDs, IP addresses and device
  identifiers.
- **Special categories** — health, religion, ethnic origin and others, with
  stricter conditions.
- **Principles** — lawfulness, fairness and transparency; purpose limitation; data
  minimisation; accuracy; storage limitation; integrity and confidentiality;
  accountability.
- **Lawful basis** — processing needs one, such as consent, contract or
  legitimate interest.
- **Data subject rights** — access, rectification, erasure, restriction,
  portability and objection.
- **Pseudonymisation** — replacing identifiers so data cannot be attributed
  without separate additional information. Pseudonymised data is still personal
  data. **Anonymisation**, if genuinely irreversible, takes data out of scope.

Engineering consequences: collect only what is needed, apply retention periods,
restrict access by role, mask or hash identifiers in analytics layers, and design
pipelines so a deletion request can be honoured across raw, modelled and backup
data. Erasure is much easier when personal data sits in few, known places.

## Analytics: defining metrics

A metric needs a precise definition, or two teams will report different numbers
for the same name.

- **What counts** — which events, which users (are internal or test accounts
  excluded?).
- **Time window and timezone** — "daily active users" in UTC or local time.
- **Numerator and denominator** for rates — conversion of sessions or of users?
- **Grain and deduplication rules.**

## A/B test basics

- **Hypothesis and primary metric** decided before the test starts.
- **Randomisation unit** — usually the user, so one person does not see both
  variants.
- **Sample size** — calculated in advance from the baseline rate, the minimum
  effect worth detecting, significance level (commonly 5%) and power (commonly
  80%). These defaults are conventions, not laws.
- **p-value** — the probability of a result at least this extreme if there were
  no real difference. It is not the probability that the variant is better.
- **Confidence interval** — the range of effect sizes consistent with the data;
  more informative than a yes/no.

Common mistakes:

- **Peeking** — checking repeatedly and stopping at the first significant result
  inflates false positives, unless a sequential testing method is used.
- **Multiple comparisons** — testing many metrics or segments makes some
  "significant" by chance.
- **Sample ratio mismatch** — if the split is not close to the planned ratio,
  assignment is broken and the result is not trustworthy.

Statistical significance is not practical significance; a tiny effect can be
significant with enough users and still not be worth shipping.

## Dashboards: Power BI and Tableau

- **Power BI** — Microsoft's BI tool; data modelled in a semantic model with
  relationships, calculations written in **DAX**, data shaped with Power Query.
  Import mode copies data in; DirectQuery queries the source live.
- **Tableau** — strong visual exploration; calculated fields, extracts versus live
  connections.

Both perform best on a clean star schema. Good dashboard practice: one clear
question per dashboard, the most important number at top left, consistent
definitions linked to documentation, and no charts nobody uses.

## Communicating findings

Lead with the answer and the recommended action, then the evidence, then the
caveats. Quantify uncertainty honestly, distinguish correlation from causation,
and tailor detail to the audience — an executive needs the decision, an analyst
needs the method.

## STAR-style examples for data roles

- **Situation** — the business context and the data problem (stale reports,
  conflicting numbers, slow pipeline).
- **Task** — what you were responsible for.
- **Action** — what you did, technically specific: the model you designed, the
  tests you added, the query you rewrote, and why.
- **Result** — the measurable outcome, using real numbers you can defend, plus
  what you would do differently.

Interviewers probe the action: be ready to explain rejected trade-offs and how
you validated the data was correct.
