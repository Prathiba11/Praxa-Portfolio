# Deployment: PRAXA on Google Cloud Run

PRAXA runs as one container on **Google Cloud Run** in `europe-west1`
(Belgium), next to its Supabase database in `eu-west-1` (Ireland). Supabase
holds the data and the sign-in; Cloud Run runs the Python server, the React
pages and the retrieval models, at a public address.

## Why Cloud Run, and not the alternatives

| Option | Why not, or why |
|---|---|
| **Cloud Run** (chosen) | Runs the Docker image this repository already builds. Scales to zero, so an idle demo costs nothing; the free tier covers demo traffic. EU region next to the database. Code stays private. |
| Hugging Face Spaces | Free, 16 GB of memory - but a Space may only connect out on ports 80, 443 and 8080 ("Any requests going to other ports will be blocked", Hugging Face Spaces docs). Postgres listens on 5432, so the app could not reach its database. |
| Render free, and similar | 512 MB of memory. The embedder and the cross-encoder need 2-3 GB. |
| A laptop | Reachable only while it is on, and only by its owner. |

## What the deployed container is

- **The image** is the repository's `Dockerfile`, built by Cloud Build
  (`deploy/cloudbuild.yaml`) with two build arguments switched on:
  `PREFETCH_MODELS` bakes in the embedding model and the cross-encoder, and
  `BAKE_INDEX` builds the shared library's search index into it - the career
  guides and the seven expert packs' notes. No CV is in the image: with sign-in
  on, ingest leaves every CV out, and CVs live in each account's rows.
- **2 CPUs, 4 GiB**, one worker process, at most 10 requests at once per
  instance and **at most 2 instances** - so a traffic spike cannot run up a bill.
- **Scales to zero.** No instance runs while nobody uses it. The first visitor
  after a quiet spell waits 30-60 seconds while the models load (CPU boost is
  on to shorten it). `-MinInstances 1` keeps one warm, for a demo day, at a few
  euros a day.
- **Settings** are plain environment variables; **secrets** (the OpenRouter key,
  the database URL with its password, and any optional keys) are in Secret
  Manager and reach the container as environment variables at start-up. None of
  them is in the image, and the build upload leaves `backend/.env` out
  (`.gcloudignore`).
- **Fixed on Cloud Run, whatever `.env` says:** `CC_AUTH_REQUIRED=true`,
  `CC_STORAGE=supabase`, `CC_HF_OFFLINE=true` (the models are in the image),
  `CC_WARM_MODELS=true`, `CC_LOG_JSON=true`.

The container's own disk is temporary - every new instance starts from the
image. Nothing an account keeps is written there: records, CVs, documents and
the daily allowance are all in Supabase. The usage log (`usage.jsonl`) is
per instance and lost on restart, which is why the monthly ceiling also reads
the database's count of every account's spending (`storage/allowance.py`).

## Deploying, step by step

Everything below is done once, except step 4, which is how every later
version goes out too.

### 1. Google Cloud

1. Sign in at https://console.cloud.google.com and start the free trial (it
   asks for a card; nothing is charged unless you upgrade the account).
2. Create a project, e.g. `praxa`. Note its **project id** - Google may add a
   number to it (`praxa-473512`).
3. Install the gcloud CLI (https://cloud.google.com/sdk/docs/install), then in
   PowerShell:

   ```powershell
   gcloud auth login
   gcloud projects list
   ```

4. **A budget alert**, so a surprise is an e-mail and not a bill: Billing ->
   Budgets & alerts -> Create budget, 10 EUR, alerts at 50%, 90% and 100%.

### 2. OpenRouter

Set a monthly limit on the key at https://openrouter.ai/settings/keys (10 USD).
It is the last of the three spending layers and the only one no bug in this
code can get past.

### 3. Supabase e-mail (defect W29)

Supabase's built-in e-mail service only delivers to the project's own team,
two messages an hour, so nobody else could confirm an account. Use Gmail:

1. Turn on 2-Step Verification for the Google account
   (https://myaccount.google.com/security).
2. Create an app password at https://myaccount.google.com/apppasswords - name
   it `PRAXA Supabase`. Google shows 16 letters once; copy them.
3. Supabase -> Authentication -> Emails -> SMTP settings -> enable custom SMTP:

   | Field | Value |
   |---|---|
   | Sender email | your Gmail address |
   | Sender name | `PRAXA` |
   | Host | `smtp.gmail.com` |
   | Port | `465` |
   | Username | your Gmail address |
   | Password | the 16-letter app password (no spaces) |

4. Supabase -> Authentication -> Rate limits: e-mails per hour, 30 is plenty.

Gmail sends a few hundred messages a day from a personal account - far beyond a
demo's needs. The app password can be revoked at any time on the same page.

### 3b. Spoken interview answers (optional)

Put a Gemini key in `backend/.env` as `GEMINI_API_KEY` (free at
https://aistudio.google.com/apikey) and run `python scripts/check_voice.py`
from `backend/`. The deploy script then stores it in Secret Manager like the
others. Without it the Interview page simply offers typing. The browser never
sees the key - only a one-use token per question (`docs/security.md`, T14).

### 4. Build and deploy

From the repository root:

```powershell
.\deploy\cloudrun.ps1 -Project <project-id>
```

The script prints each step. The build takes 15-25 minutes; at the end it
prints the address and checks `/api/health` and `/api/health/database`.

`-SkipBuild` redeploys the last image (for a settings change only);
`-MinInstances 1` keeps one instance warm.

The script also sets up the **morning run of the daily job agent**: a Cloud
Scheduler job, `praxa-daily-agent`, that calls the app at 06:00, 07:00 and 08:00
(Berlin time) with a random key it creates once in Secret Manager
(`CC_AGENT_KEY`). Each call runs the accounts the last one did not reach.
Cloud Scheduler's free tier covers three jobs a month per billing account.
To run it by hand: Cloud Scheduler -> `praxa-daily-agent` -> Force run.

### 5. After the first deployment

1. **Supabase -> Authentication -> URL Configuration.** Site URL: the Cloud Run
   address. Redirect URLs: add `<address>/**`, and keep
   `http://localhost:8000/**` for local work. Without this, confirmation and
   reset links send people to localhost.
2. **Keep-alive.** `gh variable set PRAXA_URL --body <address>` - the scheduled
   workflow `.github/workflows/keep-alive.yml` then asks the database to
   answer every three days, so the free Supabase project never pauses.
3. **Try it from a phone**, signed out: the landing page, register with a
   second e-mail address, confirm, sign in, upload a CV.

## Cost, roughly

| Item | Cost |
|---|---|
| Cloud Run, scaled to zero | Free tier: 180,000 vCPU-seconds and 360,000 GiB-seconds a month - about 25 instance-hours at 2 CPUs / 4 GiB. A demo uses a fraction. |
| Cloud Build | The larger build machine is billed per minute; a build is well under 1 USD, from the trial credit. |
| Artifact Registry | 0.5 GB free; each image is about 2-3 GB, so delete old ones (Artifact Registry -> praxa -> app) or pay cents a month. |
| Secret Manager | A handful of secrets: effectively free. |
| Supabase | Free plan. |
| OpenRouter | The model calls themselves - capped by the key's own limit. |

## Rolling back

Cloud Run keeps every revision. Cloud Run -> praxa -> Revisions -> pick the
previous one -> Manage traffic -> 100%. Or:

```powershell
gcloud run services update-traffic praxa --region europe-west1 --to-revisions <revision>=100
```
