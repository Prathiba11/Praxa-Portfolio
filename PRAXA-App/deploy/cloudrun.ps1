<#
.SYNOPSIS
    Build PRAXA on Google Cloud and deploy it to Cloud Run.

.DESCRIPTION
    Run from the repository root, in Windows PowerShell or PowerShell 7:

        .\deploy\cloudrun.ps1 -Project praxa-123456

    Safe to run again: every step checks before it creates. A second run
    builds a new image and replaces the running one.

    What it does, in order:
      1. Switches on the Google services it needs (Cloud Run, Cloud Build,
         Artifact Registry, Secret Manager).
      2. Creates the image repository `praxa` in the region, if missing.
      3. Copies the secrets from backend\.env into Secret Manager - the keys
         never go into the image or into the service's plain settings. A
         secret is given a new version only when its value changed.
      4. Lets the service's account read those secrets.
      5. Builds the image on Google's machines (deploy\cloudbuild.yaml), with
         the models and the shared search index baked in. 15-25 minutes.
      6. Deploys it: 2 CPUs, 4 GiB, scales to zero when idle, at most 2
         instances so a traffic spike cannot run up a bill.
      7. Prints the address and checks that the server and the database answer.
      8. Sets up the morning run of the daily job agent: a Cloud Scheduler job
         that calls the app three times between 06:00 and 08:00 (Berlin time)
         with a random key the script creates once and keeps in Secret Manager.

    Nothing secret is printed. The .env file is read, never uploaded:
    .gcloudignore keeps it out of the build upload.

.PARAMETER Project
    The Google Cloud project id (gcloud projects list shows it).

.PARAMETER SkipBuild
    Redeploy the most recent image instead of building a new one - for a
    settings change only.

.PARAMETER MinInstances
    0 (default) costs nothing while idle; the first visitor after a quiet
    spell waits 30-60 seconds. 1 keeps one instance warm - for a demo day.
#>
param(
    [Parameter(Mandatory = $true)][string]$Project,
    [string]$Region = "europe-west1",
    [string]$Service = "praxa",
    [switch]$SkipBuild,
    [ValidateRange(0, 2)][int]$MinInstances = 0
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$EnvFile = Join-Path $Root "backend\.env"
$Repository = "$Region-docker.pkg.dev/$Project/praxa"

# Secrets: read from .env, stored in Secret Manager. The first two are required.
$RequiredSecrets = @("OPENROUTER_API_KEY", "SUPABASE_DB_URL")
$OptionalSecrets = @("LANGSMITH_API_KEY", "MISTRAL_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY")

# Plain settings copied from .env when present. Nothing secret is in this list.
$CopiedSettings = @(
    "SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY",
    "CC_MODEL", "CC_FALLBACK_MODEL", "CC_GRADER_MODEL",
    "CC_DAILY_MODEL_CALLS", "CC_MONTHLY_BUDGET_USD", "CC_SESSION_BUDGET_USD",
    "CC_ECONOMY_AT_PERCENT", "CC_ECONOMY_MODEL", "CC_OPERATOR_EMAILS",
    "CC_TRACING_ENABLED", "LANGSMITH_PROJECT", "LANGSMITH_ENDPOINT", "CC_TRACE_REDACT_PII",
    "CC_LIVE_MODEL",
    "CC_WRITER_MODEL", "CC_CRITIC_MODEL", "CC_SCORER_MODEL", "CC_INTERVIEW_MODEL"
)

# Settings that are always these values on Cloud Run, whatever .env says.
$FixedSettings = [ordered]@{
    "CC_AUTH_REQUIRED" = "true"   # sign-in on every page and route
    "CC_STORAGE"       = "supabase"
    "CC_HF_OFFLINE"    = "true"   # the models are in the image; never ask the Hub
    "CC_WARM_MODELS"   = "true"
    "CC_LOG_JSON"      = "true"   # Cloud Logging reads JSON lines
}

function Write-Step([string]$Text) {
    Write-Host ""
    Write-Host "== $Text" -ForegroundColor Cyan
}

# gcloud writes progress to stderr. Windows PowerShell 5.1 turns redirected
# stderr into error records, which "Stop" would make fatal - so every call runs
# with "Continue" and is judged by its exit code instead.
function Invoke-GCloud {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$GArgs)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & gcloud @GArgs
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previous
    }
    if ($code -ne 0) { throw "gcloud $($GArgs[0..1] -join ' ') failed (exit code $code) - see the message above." }
}

function Test-GCloud {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$GArgs)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & gcloud @GArgs *> $null
        return ($LASTEXITCODE -eq 0)
    }
    finally {
        $ErrorActionPreference = $previous
    }
}

function Get-GCloudOutput {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$GArgs)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $out = & gcloud @GArgs 2> $null
        if ($LASTEXITCODE -ne 0) { return $null }
        return (($out | Out-String).TrimEnd("`r", "`n"))
    }
    finally {
        $ErrorActionPreference = $previous
    }
}

function Read-DotEnv([string]$Path) {
    $values = @{}
    foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8) {
        $text = $line.Trim()
        if ($text -eq "" -or $text.StartsWith("#")) { continue }
        $at = $text.IndexOf("=")
        if ($at -lt 1) { continue }
        $name = $text.Substring(0, $at).Trim()
        $value = $text.Substring($at + 1).Trim()
        if ($value.Length -ge 2 -and (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'")))) {
            $value = $value.Substring(1, $value.Length - 2)
        }
        $values[$name] = $value
    }
    return $values
}

function Set-Secret([string]$Name, [string]$Value, [string]$Account) {
    if (-not (Test-GCloud secrets describe $Name --project $Project)) {
        Invoke-GCloud secrets create $Name --replication-policy=automatic --project $Project
    }
    $current = Get-GCloudOutput secrets versions access latest --secret $Name --project $Project
    if ($current -ne $Value) {
        # A file, not a pipe: PowerShell adds a line break to piped text, and a
        # password with a newline on the end is a different password.
        $file = [System.IO.Path]::GetTempFileName()
        try {
            [System.IO.File]::WriteAllText($file, $Value)
            Invoke-GCloud secrets versions add $Name "--data-file=$file" --project $Project
        }
        finally {
            Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
        }
        Write-Host "   $Name - stored (new version)"
    }
    else {
        Write-Host "   $Name - unchanged"
    }
    Invoke-GCloud secrets add-iam-policy-binding $Name "--member=serviceAccount:$Account" "--role=roles/secretmanager.secretAccessor" --project $Project --quiet --format=none
}

# ------------------------------------------------------------------ checks

if (-not (Get-Command gcloud -ErrorAction SilentlyContinue)) {
    throw "gcloud is not installed or not on PATH - see https://cloud.google.com/sdk/docs/install"
}
if (-not (Test-Path -LiteralPath $EnvFile)) {
    throw "No backend\.env - the secrets are read from it."
}
$DotEnv = Read-DotEnv $EnvFile
foreach ($name in $RequiredSecrets + @("SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "CC_MODEL")) {
    if (-not $DotEnv.ContainsKey($name) -or [string]::IsNullOrWhiteSpace($DotEnv[$name])) {
        throw "backend\.env has no value for $name - the deployed app needs it."
    }
}

Write-Step "Project $Project, region $Region"
Invoke-GCloud config set project $Project --quiet

Write-Step "Switching on the Google services PRAXA needs"
Invoke-GCloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com cloudscheduler.googleapis.com --project $Project

Write-Step "Image repository"
if (Test-GCloud artifacts repositories describe praxa --location $Region --project $Project) {
    Write-Host "   praxa - already there"
}
else {
    Invoke-GCloud artifacts repositories create praxa --repository-format=docker --location $Region --description "PRAXA images" --project $Project
}

$ProjectNumber = Get-GCloudOutput projects describe $Project --format "value(projectNumber)"
if (-not $ProjectNumber) { throw "Could not read the project number of $Project." }
$RuntimeAccount = "$ProjectNumber-compute@developer.gserviceaccount.com"

Write-Step "Secrets (values are never printed)"
$SecretRefs = @()
foreach ($name in $RequiredSecrets + $OptionalSecrets) {
    if ($DotEnv.ContainsKey($name) -and -not [string]::IsNullOrWhiteSpace($DotEnv[$name])) {
        Set-Secret $name $DotEnv[$name] $RuntimeAccount
        $SecretRefs += "$name=${name}:latest"
    }
}

# The scheduler's key for the daily job agent. Not in .env: nobody types it.
# Created once, at random, and kept in Secret Manager; later runs reuse it.
$AgentKeyName = "CC_AGENT_KEY"
$AgentKey = Get-GCloudOutput secrets versions access latest --secret $AgentKeyName --project $Project
if (-not $AgentKey) {
    $bytes = New-Object byte[] 32
    $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($bytes) } finally { $generator.Dispose() }
    $AgentKey = -join ($bytes | ForEach-Object { $_.ToString("x2") })
}
Set-Secret $AgentKeyName $AgentKey $RuntimeAccount
$SecretRefs += "$AgentKeyName=${AgentKeyName}:latest"

# ------------------------------------------------------------------ build

if ($SkipBuild) {
    Write-Step "Using the most recent image"
    $Image = Get-GCloudOutput artifacts docker images list $Repository --include-tags --sort-by "~UPDATE_TIME" --limit 1 --format "value(format('{0}@{1}',package,version))"
    if (-not $Image) { throw "No image in $Repository yet - run once without -SkipBuild." }
}
else {
    $Tag = Get-Date -Format "yyyyMMdd-HHmmss"
    $Image = "$Repository/app:$Tag"
    Write-Step "Building $Image on Cloud Build (15-25 minutes)"
    Write-Host "   This window stays quiet while it builds - the build log goes to Cloud Logging."
    Write-Host "   To watch it, open the 'Logs are available at' link printed below."
    Invoke-GCloud builds submit $Root --config (Join-Path $PSScriptRoot "cloudbuild.yaml") "--substitutions=_IMAGE=$Image" --project $Project
}

# ------------------------------------------------------------------ deploy

$Settings = [ordered]@{}
foreach ($name in $CopiedSettings) {
    if ($DotEnv.ContainsKey($name) -and -not [string]::IsNullOrWhiteSpace($DotEnv[$name])) { $Settings[$name] = $DotEnv[$name] }
}
foreach ($key in $FixedSettings.Keys) { $Settings[$key] = $FixedSettings[$key] }

# A YAML file rather than --set-env-vars: a value with a comma in it would
# split the flag's list in two.
$SettingsFile = [System.IO.Path]::GetTempFileName()
try {
    $yaml = ($Settings.Keys | ForEach-Object { "{0}: '{1}'" -f $_, ($Settings[$_] -replace "'", "''") }) -join "`n"
    [System.IO.File]::WriteAllText($SettingsFile, $yaml + "`n")

    Write-Step "Deploying $Service"
    Invoke-GCloud run deploy $Service `
        --image $Image `
        --region $Region `
        --platform managed `
        --allow-unauthenticated `
        --cpu 2 `
        --memory 4Gi `
        --cpu-boost `
        --concurrency 10 `
        --timeout 300 `
        --min-instances $MinInstances `
        --max-instances 2 `
        "--env-vars-file=$SettingsFile" `
        "--set-secrets=$($SecretRefs -join ',')" `
        --project $Project `
        --quiet
}
finally {
    Remove-Item -LiteralPath $SettingsFile -Force -ErrorAction SilentlyContinue
}

$Url = Get-GCloudOutput run services describe $Service --region $Region --project $Project --format "value(status.url)"

Write-Step "Checking the deployment"
foreach ($path in @("/api/health", "/api/health/database")) {
    try {
        $response = Invoke-WebRequest -Uri "$Url$path" -UseBasicParsing -TimeoutSec 120
        Write-Host "   $path - $($response.StatusCode) $($response.Content)"
    }
    catch {
        Write-Host "   $path - FAILED: $($_.Exception.Message)" -ForegroundColor Yellow
    }
}

Write-Step "Morning run of the daily job agent (Cloud Scheduler)"
# Three calls, an hour apart: each carries on with the accounts the last one
# did not reach (agent/daily.py, run_due). The key goes in a header; the
# scheduler's own output is suppressed so it is never printed.
$JobName = "praxa-daily-agent"
$JobArgs = @(
    "--location", $Region,
    "--schedule", "0 6-8 * * *",
    "--time-zone", "Europe/Berlin",
    "--uri", "$Url/api/agent/scheduled-run",
    "--http-method", "POST",
    "--attempt-deadline", "300s",
    "--project", $Project,
    "--quiet",
    "--format=none"
)
if (Test-GCloud scheduler jobs describe $JobName --location $Region --project $Project) {
    Invoke-GCloud scheduler jobs update http $JobName @JobArgs "--update-headers=X-Praxa-Agent-Key=$AgentKey"
    Write-Host "   $JobName - updated"
}
else {
    Invoke-GCloud scheduler jobs create http $JobName @JobArgs "--headers=X-Praxa-Agent-Key=$AgentKey"
    Write-Host "   $JobName - created (06:00, 07:00 and 08:00 Berlin time)"
}

Write-Host ""
Write-Host "PRAXA is at $Url" -ForegroundColor Green
Write-Host ""
Write-Host "Still to do, once (docs\deployment.md has the details):"
Write-Host "  1. Supabase -> Authentication -> URL Configuration: Site URL $Url, and add $Url/** to Redirect URLs."
Write-Host "  2. Supabase -> Authentication -> Emails -> SMTP settings: your Gmail app password (W29)."
Write-Host "  3. The keep-alive job:  gh variable set PRAXA_URL --body $Url"
