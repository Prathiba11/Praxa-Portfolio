# What do temperature, max tokens and reasoning effort change?

`scripts/evaluate_parameters.py` - generated; edit the script, not this file.
Capstone case 7, LLM performance tuning.

Run 2026-10-08. 4 inputs per task, each configuration repeated 3 times, one setting moved at a time. Production models: answer `openai/gpt-4o-mini`, tailor `openai/gpt-4o-mini`, question `openai/gpt-4o-mini`. Reasoning sweep: `openai/gpt-5-mini`. Critic (fixed): `anthropic/claude-haiku-4.5`.

Scores are counted, not judged by the model being tested. `similarity` is how alike
the repeats are: 1.0 means the same prompt gave the same words every time.

## answer

`cites_expected` and `bad_citations`: higher is better / lower is better.

| setting | model | cites expected doc | bad citations | similarity | cut off | empty | words | reasoning tokens | s/call | cost | failed |
|---|---|---|---|---|---|---|---|---|---|---|---|
| temperature=0.0 | `openai/gpt-4o-mini` | 50% | 0.00 | 0.80 | 0% | 0% | 47 | 0 | 2.0 | $0.0019 | 0 |
| temperature=0.2 | `openai/gpt-4o-mini` | 50% | 0.00 | 0.61 | 0% | 0% | 48 | 0 | 2.3 | $0.0018 | 0 |
| temperature=0.7 | `openai/gpt-4o-mini` | 67% | 0.00 | 0.41 | 0% | 0% | 55 | 0 | 2.2 | $0.0019 | 0 |
| temperature=1.0 | `openai/gpt-4o-mini` | 50% | 0.00 | 0.37 | 0% | 0% | 56 | 0 | 2.0 | $0.0019 | 0 |
| temperature=1.3 | `openai/gpt-4o-mini` | 50% | 0.00 | 0.31 | 0% | 0% | 60 | 0 | 2.0 | $0.0019 | 0 |
| max_tokens=150 | `openai/gpt-4o-mini` | 50% | 0.00 | 0.68 | 0% | 0% | 48 | 0 | 1.9 | $0.0018 | 0 |
| max_tokens=400 | `openai/gpt-4o-mini` | 50% | 0.00 | 0.70 | 0% | 0% | 50 | 0 | 1.8 | $0.0019 | 0 |
| max_tokens=800 | `openai/gpt-4o-mini` | 50% | 0.00 | 0.63 | 0% | 0% | 49 | 0 | 1.6 | $0.0018 | 0 |
| max_tokens=1500 | `openai/gpt-4o-mini` | 58% | 0.00 | 0.55 | 0% | 0% | 53 | 0 | 1.7 | $0.0019 | 0 |
| effort=low | `openai/gpt-5-mini` | 75% | 0.00 | 0.33 | 0% | 0% | 209 | 187 | 5.2 | $0.0147 | 0 |
| effort=medium | `openai/gpt-5-mini` | 75% | 0.00 | 0.34 | 0% | 0% | 200 | 672 | 9.9 | $0.0258 | 0 |
| effort=high | `openai/gpt-5-mini` | 75% | 0.00 | 0.29 | 25% | 25% | 130 | 2859 | 35.0 | $0.0761 | 0 |

## tailor

`invented_numbers` and `critic_flags`: lower is better / lower is better.

| setting | model | invented numbers | critic flags | similarity | cut off | empty | words | reasoning tokens | s/call | cost | failed |
|---|---|---|---|---|---|---|---|---|---|---|---|
| temperature=0.0 | `openai/gpt-4o-mini` | 0.00 | 0.33 | 0.98 | 0% | 0% | 425 | 0 | 10.4 | $0.0059 | 0 |
| temperature=0.2 | `openai/gpt-4o-mini` | 0.00 | 0.58 | 0.92 | 0% | 0% | 422 | 0 | 10.6 | $0.0057 | 0 |
| temperature=0.7 | `openai/gpt-4o-mini` | 0.00 | 0.36 | 0.88 | 0% | 0% | 421 | 0 | 10.3 | $0.0057 | 0 |
| temperature=1.0 | `openai/gpt-4o-mini` | 0.00 | 0.92 | 0.63 | 0% | 0% | 394 | 0 | 9.3 | $0.0056 | 0 |
| temperature=1.3 | `openai/gpt-4o-mini` | 0.08 | 1.75 | 0.64 | 0% | 0% | 401 | 0 | 8.3 | $0.0056 | 0 |
| max_tokens=150 | `openai/gpt-4o-mini` | 0.00 | 1.17 | 0.96 | 100% | 0% | 106 | 0 | 3.1 | $0.0026 | 0 |
| max_tokens=400 | `openai/gpt-4o-mini` | 0.00 | 0.83 | 0.88 | 100% | 0% | 288 | 0 | 6.0 | $0.0044 | 0 |
| max_tokens=800 | `openai/gpt-4o-mini` | 0.00 | 0.67 | 0.99 | 25% | 0% | 416 | 0 | 8.5 | $0.0057 | 0 |
| max_tokens=1500 | `openai/gpt-4o-mini` | 0.00 | 0.67 | 0.92 | 0% | 0% | 415 | 0 | 8.2 | $0.0057 | 0 |
| effort=low | `openai/gpt-5-mini` | 0.00 | 0.00 | 0.82 | 0% | 0% | 480 | 395 | 9.2 | $0.0289 | 0 |
| effort=medium | `openai/gpt-5-mini` | 0.00 | 0.17 | 0.81 | 0% | 0% | 495 | 1525 | 20.9 | $0.0564 | 0 |
| effort=high | `openai/gpt-5-mini` | 0.00 | - | 0.00 | 100% | 100% | 0 | 3968 | 69.2 | $0.0976 | 0 |

## question

`one_question` and `grounded`: higher is better / higher is better.

| setting | model | one question | grounded | similarity | cut off | empty | words | reasoning tokens | s/call | cost | failed |
|---|---|---|---|---|---|---|---|---|---|---|---|
| temperature=0.0 | `openai/gpt-4o-mini` | 0% | 75% | 0.89 | 0% | 0% | 38 | 0 | 1.9 | $0.0011 | 0 |
| temperature=0.2 | `openai/gpt-4o-mini` | 8% | 75% | 0.66 | 0% | 0% | 39 | 0 | 2.0 | $0.0011 | 0 |
| temperature=0.7 | `openai/gpt-4o-mini` | 25% | 83% | 0.44 | 0% | 0% | 38 | 0 | 1.8 | $0.0011 | 0 |
| temperature=1.0 | `openai/gpt-4o-mini` | 25% | 83% | 0.37 | 0% | 0% | 38 | 0 | 2.0 | $0.0011 | 0 |
| temperature=1.3 | `openai/gpt-4o-mini` | 50% | 83% | 0.27 | 0% | 0% | 38 | 0 | 1.9 | $0.0011 | 0 |
| max_tokens=150 | `openai/gpt-4o-mini` | 0% | 75% | 0.64 | 0% | 0% | 41 | 0 | 2.1 | $0.0011 | 0 |
| max_tokens=400 | `openai/gpt-4o-mini` | 17% | 67% | 0.63 | 0% | 0% | 36 | 0 | 2.1 | $0.0011 | 0 |
| max_tokens=800 | `openai/gpt-4o-mini` | 25% | 75% | 0.63 | 0% | 0% | 37 | 0 | 1.8 | $0.0011 | 0 |
| max_tokens=1500 | `openai/gpt-4o-mini` | 42% | 75% | 0.59 | 0% | 0% | 38 | 0 | 1.7 | $0.0011 | 0 |
| effort=low | `openai/gpt-5-mini` | 8% | 100% | 0.31 | 0% | 0% | 114 | 197 | 5.2 | $0.0108 | 0 |
| effort=medium | `openai/gpt-5-mini` | 50% | 100% | 0.34 | 0% | 0% | 116 | 608 | 7.9 | $0.0207 | 0 |
| effort=high | `openai/gpt-5-mini` | 67% | 92% | 0.30 | 17% | 8% | 101 | 2917 | 28.9 | $0.0758 | 0 |

## What the numbers say

- **answer, temperature:** repeats agree 0.80 at temperature=0.0 and 0.31 at temperature=1.3 (1.0 = identical). `cites_expected` goes from 50% to 50%, `bad_citations` from 0.00 to 0.00.
- **answer, max tokens:** no limit tried cut a reply off.
- **answer, reasoning effort:** effort=low thought 187 tokens and took 5.2 s; effort=high thought 2859 and took 35.0 s. `cites_expected`: 75% vs 75%; cut off: 0% vs 25%; empty: 0% vs 25%.
- **answer, best on `cites_expected`, then `bad_citations`,** among settings that finished every reply: effort=low (75%, 0.00).
- **tailor, temperature:** repeats agree 0.98 at temperature=0.0 and 0.64 at temperature=1.3 (1.0 = identical). `invented_numbers` goes from 0.00 to 0.08, `critic_flags` from 0.33 to 1.75.
- **tailor, max tokens:** max_tokens=150 cut off 100% of replies; every limit from 1500 up finished in full.
- **tailor, reasoning effort:** effort=low thought 395 tokens and took 9.2 s; effort=high thought 3968 and took 69.2 s. `invented_numbers`: 0.00 vs 0.00; cut off: 0% vs 100%; empty: 0% vs 100%.
- **tailor, best on `invented_numbers`, then `critic_flags`,** among settings that finished every reply: effort=low (0.00, 0.00).
- **question, temperature:** repeats agree 0.89 at temperature=0.0 and 0.27 at temperature=1.3 (1.0 = identical). `one_question` goes from 0% to 50%, `grounded` from 75% to 83%.
- **question, max tokens:** no limit tried cut a reply off.
- **question, reasoning effort:** effort=low thought 197 tokens and took 5.2 s; effort=high thought 2917 and took 28.9 s. `one_question`: 8% vs 67%; cut off: 0% vs 17%; empty: 0% vs 8%.
- **question, best on `one_question`, then `grounded`,** among settings that finished every reply: effort=medium (50%, 100%).

## Limits

- Few inputs per task. A difference of one or two runs is noise; read the
  direction, not the second decimal.
- One setting moves at a time, so effects that only appear together (a high
  temperature *and* a tight limit) are not measured.
- `critic_flags` comes from a model. It is the same model for every setting,
  so it compares settings fairly, but it can miss or invent a flag.
- `invented_numbers` counts any number not in the CV or the posting, so a
  harmless one (a date format, "24/7") counts too. It is a ceiling.
- `similarity` is word overlap: two answers can say the same thing in different
  words and score low.
- The reasoning sweep is a different model from the other two sweeps, so
  compare its rows with each other, not with the temperature rows.

## Reproducing this

```powershell
Set-Location backend
python scripts\evaluate_parameters.py              # add --email on Supabase
python scripts\evaluate_parameters.py --report-only
```

Every call, with its input, output and scores: `backend/data/eval/parameters/runs.csv`.
One row per task and setting: `backend/data/eval/parameters/summary.csv`.
The inputs, reused by a re-run: `backend/data/eval/parameters/items.json`.
