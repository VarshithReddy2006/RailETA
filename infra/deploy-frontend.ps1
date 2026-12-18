# Deploys the B4 frontend build to AWS Amplify Hosting (ap-southeast-2).
# Canonical steps: docs/deployment.md
# Requires AWS CLI v2 credentials for the hackathon account (e.g. -Profile raileta).
# Does not deploy infra/template.yaml and does not print credentials.
# Builds against the live AWS API by default (UseMock=false). Pass -UseMock true for a
# mock-data build. Override the API with -ApiBaseUrl or $env:RAILETA_API_BASE_URL.

param(
    [string]$Profile = $env:AWS_PROFILE,
    [string]$AppId = "d2ltip3dgfto05",
    [string]$BranchName = "main",
    [string]$ApiBaseUrl = $(if ($env:RAILETA_API_BASE_URL) { $env:RAILETA_API_BASE_URL } else { "https://3l38hqdeqk.execute-api.ap-southeast-2.amazonaws.com" }),
    [ValidateSet("true", "false")][string]$UseMock = "false"
)

$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $false
$env:AWS_PAGER = ""
if (-not [string]::IsNullOrWhiteSpace($Profile)) {
    $env:AWS_PROFILE = $Profile
}

$Region = "ap-southeast-2"
$Root = Split-Path -Parent $PSScriptRoot
$Frontend = Join-Path $Root "frontend"
$Dist = Join-Path $Frontend "dist"

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$File,
        [Parameter(Mandatory = $true)][string[]]$CommandArgs
    )
    & $File @CommandArgs
    if ($LASTEXITCODE -ne 0) {
        throw "$File failed with exit code $LASTEXITCODE"
    }
}

function Get-AwsJson {
    param([Parameter(Mandatory = $true)][string[]]$CommandArgs)
    $raw = & aws @CommandArgs | Out-String
    if ($LASTEXITCODE -ne 0) {
        throw "aws failed with exit code $LASTEXITCODE"
    }
    return $raw | ConvertFrom-Json
}

if (-not (Get-Command aws -ErrorAction SilentlyContinue)) {
    throw "AWS CLI v2 is not on PATH."
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    throw "npm is not on PATH."
}

Write-Host "Checking AWS identity in $Region."
& aws sts get-caller-identity --query Account --output text --region $Region | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "AWS credentials are not valid for $Region."
}

# Assigning $null to an $env: variable removes it, so unset variables are restored as unset.
$prevApiBaseUrl = $env:VITE_API_BASE_URL
$prevUseMock = $env:VITE_USE_MOCK
Push-Location $Frontend
try {
    if (-not (Test-Path -LiteralPath (Join-Path $Frontend "package-lock.json"))) {
        throw "frontend/package-lock.json is missing. Run npm install in frontend/ and keep the lockfile."
    }
    $env:VITE_API_BASE_URL = $ApiBaseUrl
    $env:VITE_USE_MOCK = $UseMock
    Write-Host "Building frontend with VITE_USE_MOCK=$UseMock and VITE_API_BASE_URL=$ApiBaseUrl"
    Invoke-Checked -File "npm" -CommandArgs @("ci")
    Invoke-Checked -File "npx" -CommandArgs @("tsc", "--noEmit")
    Invoke-Checked -File "npm" -CommandArgs @("run", "build")
} finally {
    $env:VITE_API_BASE_URL = $prevApiBaseUrl
    $env:VITE_USE_MOCK = $prevUseMock
    Pop-Location
}

$IndexHtml = Join-Path $Dist "index.html"
if (-not (Test-Path -LiteralPath $IndexHtml)) {
    throw "frontend/dist/index.html was not produced."
}

$zipPath = Join-Path $env:TEMP "raileta-frontend-dist.zip"
Remove-Item $zipPath -Force -ErrorAction SilentlyContinue
# bsdtar writes forward-slash zip entries. Pass explicit top-level names so entries
# do not get a leading "./" prefix (which causes 404s on Amplify Hosting).
$distEntries = @(Get-ChildItem -LiteralPath $Dist -Name)
Invoke-Checked -File "tar" -CommandArgs (@("-a", "-c", "-f", $zipPath, "-C", $Dist) + $distEntries)

try {
    $dep = Get-AwsJson -CommandArgs @(
        "amplify", "create-deployment",
        "--app-id", $AppId,
        "--branch-name", $BranchName,
        "--region", $Region,
        "--output", "json"
    )
    Invoke-RestMethod -Method Put -Uri $dep.zipUploadUrl -InFile $zipPath -ContentType "application/zip" | Out-Null

    Invoke-Checked -File "aws" -CommandArgs @(
        "amplify", "start-deployment",
        "--app-id", $AppId,
        "--branch-name", $BranchName,
        "--job-id", $dep.jobId,
        "--region", $Region,
        "--output", "json"
    )
} finally {
    Remove-Item $zipPath -Force -ErrorAction SilentlyContinue
}

$deadline = (Get-Date).AddMinutes(5)
$done = $false
while ((Get-Date) -lt $deadline) {
    $job = Get-AwsJson -CommandArgs @(
        "amplify", "get-job",
        "--app-id", $AppId,
        "--branch-name", $BranchName,
        "--job-id", $dep.jobId,
        "--region", $Region,
        "--output", "json"
    )
    $status = $job.job.summary.status
    Write-Host "Amplify job $($dep.jobId): $status"
    if ($status -eq "SUCCEED") {
        $done = $true
        break
    }
    if ($status -in @("FAILED", "CANCELLED")) {
        throw "Amplify deployment $status"
    }
    Start-Sleep -Seconds 5
}

if (-not $done) {
    throw "Amplify deployment did not finish within 5 minutes."
}

$app = Get-AwsJson -CommandArgs @(
    "amplify", "get-app",
    "--app-id", $AppId,
    "--region", $Region,
    "--output", "json"
)
$SiteUrl = "https://$BranchName.$($app.app.defaultDomain)"

$response = Invoke-WebRequest -Uri $SiteUrl -UseBasicParsing -TimeoutSec 30
if ($response.StatusCode -ne 200 -or $response.Content -notmatch "RailETA") {
    throw "SiteUrl $SiteUrl returned $($response.StatusCode) without RailETA."
}

$assetMatch = [regex]::Match($response.Content, '(?:src|href)="(/assets/[^"]+)"')
if ($assetMatch.Success) {
    $assetUrl = "$SiteUrl$($assetMatch.Groups[1].Value)"
    $asset = Invoke-WebRequest -Uri $assetUrl -UseBasicParsing -TimeoutSec 30
    if ($asset.StatusCode -ne 200 -or $asset.Headers["Content-Type"] -match "text/html") {
        throw "Asset $assetUrl was not served as a static file (zip paths may be wrong)."
    }
}

Write-Host "SiteUrl: $SiteUrl"
