# Release next to the running version, or roll back. Nothing is switched over unless every check passes.
#   Release:   .\scripts\release.ps1 -Database propintel_v3
#   Roll back: .\scripts\release.ps1 -RollbackTo <old revision name>
# Needs gcloud (signed in, project set) and, for a release, PROPINTEL_ADMIN_DSN for the database server.
param(
    [string]$Database,
    [string]$RollbackTo,
    [string]$Service = "propintel",
    [string]$Region = "us-central1"
)
$ErrorActionPreference = "Stop"
function Assert-Ok($what) { if ($LASTEXITCODE -ne 0) { throw "$what failed. Traffic was not changed." } }

if ($RollbackTo) {
    gcloud run services update-traffic $Service --region $Region --to-revisions "$RollbackTo=100"
    if ($LASTEXITCODE -ne 0) { throw "Rollback failed. Check the traffic with: gcloud run services describe $Service --region $Region" }
    return
}
if (-not $Database) { throw "Give a new database name, for example -Database propintel_v3." }
if (-not $env:PROPINTEL_ADMIN_DSN) { throw "Set PROPINTEL_ADMIN_DSN first." }
if (git status --porcelain) { throw "Commit or remove local changes first." }

$service_now = gcloud run services describe $Service --region $Region --format=json | ConvertFrom-Json
Assert-Ok "Reading the current service"
$live = ($service_now.status.traffic | Where-Object percent -eq 100).revisionName
if (-not $live) { throw "Expected one revision with all the traffic. Nothing was changed." }
# Ask the revision that has the traffic. The service's own settings can name a later one that was rolled back.
$running = gcloud run revisions describe $live --region $Region --format=json | ConvertFrom-Json
Assert-Ok "Reading the running revision"
$used = ($running.spec.containers[0].env | Where-Object name -eq "PROPINTEL_DB_NAME").value
if (-not $used) { throw "The running release has no PROPINTEL_DB_NAME, so its AI spending can't be carried over." }
if ($used -eq $Database) { throw "The running release already uses $Database. Choose a new name." }

# 1. Load the data into a new database and carry over AI spending and proposed actions, so the caps still hold. The running release keeps its own.
$env:PROPINTEL_DB_NAME = $Database
try { python -m data.seed --reset-demo --create-database --keep-ai-records-from $used } finally { Remove-Item Env:PROPINTEL_DB_NAME }
Assert-Ok "Loading the data"

# 2. Deploy without traffic and check it on its own address.
$tag = "rc-" + (git rev-parse --short=7 HEAD)
gcloud run deploy $Service --source . --region $Region --no-traffic --tag $tag --update-env-vars "PROPINTEL_DB_NAME=$Database" --quiet
Assert-Ok "Deploying"
$after = gcloud run services describe $Service --region $Region --format=json | ConvertFrom-Json
Assert-Ok "Reading the new revision"
$new = $after.status.traffic | Where-Object tag -eq $tag
foreach ($path in "/health", "/api/catalog", "/api/watchlist", "/api/triage/summary", "/api/actions", "/api/ai-health") {
    Invoke-RestMethod "$($new.url)$path" -TimeoutSec 60 | Out-Null  # any error stops the script here
    Write-Host "OK $path"
}

# 3. Copy the AI spending and proposed actions once more, to include what happened in the meantime. Then move the traffic.
$env:PROPINTEL_DB_NAME = $Database
try { python -m data.seed --keep-ai-records-from $used } finally { Remove-Item Env:PROPINTEL_DB_NAME }
Assert-Ok "Copying the AI spending and proposed actions"
gcloud run services update-traffic $Service --region $Region --to-revisions "$($new.revisionName)=100"
if ($LASTEXITCODE -ne 0) { throw "Moving traffic failed. Check it with: gcloud run services describe $Service --region $Region" }
Write-Host "Released $($new.revisionName). To roll back:"
Write-Host ".\scripts\release.ps1 -RollbackTo $live"
