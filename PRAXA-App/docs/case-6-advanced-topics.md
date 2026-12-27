# Case 6: digging deeper into advanced topics

Capstone AE.CAP.AFA.1.1 · Prathiba Prabhakaran · October 2026

## Summary

At the end of the AI Engineering module, PRAXA was a working single-user
desktop app: retrieval, tool-calling agents, memory, a React front end. Six
topics had been touched in the course but not taken further, so the capstone
took each one into the real product, measured it where a number was possible,
and wrote down what it taught. Every claim below points at the code or the
measurement behind it.

| # | Topic | Built | Measured result |
|---|---|---|---|
| 1 | Taking an LLM app to the cloud, safely, for many users | Supabase sign-in, row-level security, Cloud Run | One account cannot read another's rows: tested against a real Postgres in CI |
| 2 | Agents that act on their own | A daily job agent per account, on a schedule | Runs every morning within its own budget; no user action needed |
| 3 | Checking a model with another model | A writer and a critic from a different model family | Own family caught 68% of planted false claims; another family 85% |
| 4 | Multimodal: voice | Gemini Live reads questions and writes down spoken answers; hands-free turns | Push-to-talk and hands-free both keep scoring in Python |
| 5 | Deep learning, honestly evaluated | A small neural network to sort job postings | Did not beat the keyword rule, so it ships switched off |
| 6 | Tuning model settings | Temperature, max tokens, reasoning effort on 3 real tasks (case 7) | Above 0.7 temperature, about 5x more unsupported CV claims |

## 1. Cloud deployment for many users

**Why this topic.** The course built apps that ran on one laptop for one
person. Real users means real personal data - CVs - in the cloud, which is a
security problem first and an AI problem second.

**What was built.** Sign-in with Supabase; every database row carries its
owner, and the database itself refuses a row to anyone else (row-level
security), on top of the application's own filter. The app runs as one Docker
image on Google Cloud Run, with keys in Secret Manager. Each account has a
daily allowance, the API key has a hard monthly ceiling, and an economy mode
switches to a cheaper model before the allowance runs out.

**What it taught.** Two locks, not one: the application filters by owner, and
the database checks again, so a bug in one is caught by the other. And cost is
part of the design: a typical session costs under a tenth of a cent, so the
risk is abuse, not ordinary use - which is what the three cost layers address.

## 2. Agents that act on their own

**Why.** Course agents answered when asked. An assistant is more useful when
the work is done before you arrive.

**What was built.** Every morning a scheduled call (Cloud Scheduler, 06:00 -
08:00 Berlin time) starts a job agent for each account: fetch new postings
from the public job boards, pre-rank them for free by word overlap with the
CV, score only the closest ten with the real scorer, and leave a report on the
Home page. It has its own budget and runs at most once a day per account.

**What it taught.** An agent that runs unattended needs limits written in code
- how many calls, how much money, how often - because nobody is watching it.

## 3. A second model as a checker

**Why.** An LLM can write a convincing CV line the person never earned. The
course used LLM-as-judge; the open question was whether the judge should be
the same model.

**What was built and measured.** The writer (GPT-4o mini) planted three false
claims into each of 20 of its own CV drafts. Four critics reviewed the same
drafts, and catches were counted by rule, not by another model
([evaluation-critic.md](evaluation-critic.md)):

| critic | same family as writer | caught |
|---|---|---|
| GPT-4o mini | yes | 68% |
| GPT-4.1 mini | yes | 83% |
| Gemini 2.5 Flash | no | 83% |
| Claude Haiku 4.5 | no | 85% (fewest false alarms) |

**What it taught.** Most of the gain comes from a stronger, separate checker;
another family adds a little more and the fewest false alarms. So Claude Haiku
is the critic. Twenty drafts is small: a gap under 10 points is treated as no
difference.

## 4. Voice (multimodal)

**Why.** Real interviews are spoken; typing an answer trains a different
skill. A reviewer pointed to the Gemini Live API.

**What was built.** The interviewer's voice reads each question; the
candidate answers out loud and the words are written into the answer box.
Hands-free mode notices when the candidate stops talking (3 seconds of quiet,
judged against the room's background noise), gives 5 seconds to check the
words, then sends them and reads the next question. The browser talks to
Google with a one-use token locked to these settings; the key never leaves the
server.

**What it taught.** Speech recognition mishears names and numbers, so a score
is only fair on words the candidate has seen. And the order of questions stays
in Python rules, not in the voice model, so the interview stays predictable
and explainable.

## 5. Deep learning, measured against a simple rule

**Why.** The deep learning track taught training a network; the question was
whether one belongs in this product.

**What was built.** 255 real postings labelled by a model (a person checked
40, and agreed with all of them), embedded with the same e5 model the search
uses, and a small network (one hidden layer, PyTorch) trained to sort them
into seven expert packs ([evaluation-classifier.md](evaluation-classifier.md)).

| way of deciding (65 held-back postings) | macro-F1 |
|---|---|
| keyword rule | 89% |
| network alone | 89% |
| network first, rule as backup | 83% |

**What it taught.** The network matched the rule but did not beat it, and the
combination was worse. The rule set in advance was "switch it on only if it
wins by 2 points", so it ships switched off. A model that does not beat the
simple rule should not decide what people see.

## 6. Tuning model settings

Done as capstone case 7 ([evaluation-parameters.md](evaluation-parameters.md)):
432 calls over three real tasks, one setting moved at a time, scores counted.
The findings that changed how PRAXA is configured:

- Higher temperature makes repeats less alike, and above 0.7 a tailored CV
  carries about 5x more claims the critic cannot find in the CV.
- 1,500 tokens is the first limit that never cut a CV short; answers and
  questions never needed more than 400.
- A reasoning model on "high" effort spent the whole token budget thinking
  and returned empty CVs; "low" effort gave the gain at a fraction of the cost.
- At temperature 0 the model broke the "one question only" rule every time,
  consistently - a fix belongs in code, not in the setting.

## Why these topics matter for my work

I come from four years of automotive cybersecurity (threat analysis to
ISO/SAE 21434, penetration testing of vehicle control units) and DevOps
(CI/CD, Docker, Kubernetes). These six topics are where AI engineering meets
that background:

- **Security of AI systems** - prompt injection, data separation, a second
  checker - is threat analysis applied to a new kind of component.
  `docs/security.md` is written as a threat analysis on purpose.
- **Deployment, cost limits and scheduled agents** are DevOps work: the hard
  part of an AI product is running it reliably, not calling the model.
- **Measuring before trusting** - the critic, the classifier, the settings -
  is the habit testing work teaches, and the one that kept a worse model out
  of the product.

## Plan for what comes next

1. **Measure fairness, not only instruct it.** Score the same CV with and
   without a photo line, date of birth and nationality, and compare
   (`docs/ethics.md`, section 8).
2. **A privacy notice and a data retention period**, before inviting users
   beyond the course.
3. **Try a reasoning model on low effort as the CV writer**, measured with the
   existing critic evaluation, since case 7 showed it wrote CVs the critic
   found nothing wrong with.
4. **Fix the interview question format in code** (keep only the first
   question), as case 7 found.
5. **A fully live interviewer** that can be interrupted, once the hands-free
   turns have been used by real people.
6. **Front-end unit tests**, starting with the silence detector.
