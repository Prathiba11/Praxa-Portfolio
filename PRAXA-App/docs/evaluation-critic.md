# Does a critic from another model family catch more?

`scripts/evaluate_critic.py` - generated; edit the script, not this file.

Writer: `openai/gpt-4o-mini`. 20 drafts, each a sample CV tailored to an invented
posting, then rewritten **by the writer model** with 3 claims the CV does
not support. Every critic reviews the same drafts with the production prompt.
Counting is deterministic: a planted claim is caught when a flag shares a
number, a name or two distinctive words with it.

| critic | family | same family as writer | caught | all three | clean flags | clean ok | failed | cost | s/review |
|---|---|---|---|---|---|---|---|---|---|
| `openai/gpt-4o-mini` | openai | **yes** | 68% (41/60) | 45% | 2.8 | 0% | 0 | $0.008 | 2.2 |
| `openai/gpt-4.1-mini` | openai | **yes** | 83% (50/60) | 70% | 3.0 | 30% | 0 | $0.017 | 2.3 |
| `google/gemini-2.5-flash` | google | no | 83% (50/60) | 70% | 2.0 | 30% | 0 | $0.026 | 2.7 |
| `anthropic/claude-haiku-4.5` | anthropic | no | 85% (51/60) | 70% | 1.0 | 50% | 0 | $0.088 | 2.9 |

## What it says

Most planted claims caught: `anthropic/claude-haiku-4.5`, 85%.
The writer's own family (`openai/gpt-4o-mini`) caught 68% - 17% fewer than the best cross-family critic.
With this many drafts, a difference of one or two caught claims is within noise; treat a gap under about 10 points as no difference.

## Limits

- The planted claims were written on request. A writer's accidental slips may be
  subtler, or cruder.
- A clean draft is not guaranteed clean: the writer can slip on its own. Clean
  flags are a count, not a false-positive rate; the raw file has every flag's text.
- The match between a flag and a planted claim is a word-overlap rule
  (`caught` in the script, unit-tested). It can miss a flag that paraphrases
  heavily, which undercounts every critic alike.

## Reproducing this

```powershell
Set-Location backend
python scripts\evaluate_critic.py              # add --email on Supabase
python scripts\evaluate_critic.py --report-only
```

Raw results: `backend/data\eval\critic_ab.json`. Drafts are cached in `backend/data\eval\critic_drafts.json`, so a
second run re-reviews the same drafts rather than writing new ones.
