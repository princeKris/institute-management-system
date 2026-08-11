[CmdletBinding()]
param(
    [string]$ListenAddress = "127.0.0.1",
    [ValidateRange(1, 65535)]
    [int]$Port = 8000,
    [ValidateRange(1, 64)]
    [int]$Threads = 8
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$serverRunner = Join-Path $projectRoot "tools\run_institute_server.py"
$staticManifest = Join-Path $projectRoot "staticfiles\staticfiles.json"

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Virtual-environment Python was not found at $python"
}
if (-not (Test-Path -LiteralPath $serverRunner -PathType Leaf)) {
    throw "The institute server runner was not found at $serverRunner"
}
if (-not (Test-Path -LiteralPath $staticManifest -PathType Leaf)) {
    throw "Collected static assets were not found. Run manage.py collectstatic --noinput."
}
if ([string]::IsNullOrWhiteSpace($env:INSTITUTE_ENVIRONMENT) -or $env:INSTITUTE_ENVIRONMENT.ToLowerInvariant() -ne "production") {
    throw "INSTITUTE_ENVIRONMENT must be production."
}
if ($env:INSTITUTE_DEBUG -notin @("False", "false", "0")) {
    throw "INSTITUTE_DEBUG must be False."
}
if ([string]::IsNullOrWhiteSpace($env:INSTITUTE_SECRET_KEY) -or $env:INSTITUTE_SECRET_KEY.Length -lt 50) {
    throw "INSTITUTE_SECRET_KEY must be a long, non-empty production secret."
}
if ([string]::IsNullOrWhiteSpace($env:INSTITUTE_ALLOWED_HOSTS) -or $env:INSTITUTE_ALLOWED_HOSTS -eq "*") {
    throw "INSTITUTE_ALLOWED_HOSTS must explicitly list the server names and IP addresses."
}

$trustForwardedProto = $env:INSTITUTE_TRUST_X_FORWARDED_PROTO -in @("True", "true", "1", "yes", "on")
if ($trustForwardedProto -and [string]::IsNullOrWhiteSpace($env:INSTITUTE_WAITRESS_TRUSTED_PROXY)) {
    throw "INSTITUTE_WAITRESS_TRUSTED_PROXY must contain the exact proxy address when forwarded-proto trust is enabled."
}
if ($env:INSTITUTE_WAITRESS_TRUSTED_PROXY -eq "*") {
    throw "INSTITUTE_WAITRESS_TRUSTED_PROXY cannot be a wildcard."
}

$serverArguments = @(
    $serverRunner,
    "--mode", "production",
    "--listen", $ListenAddress,
    "--port", $Port,
    "--threads", $Threads
)
if ($trustForwardedProto) {
    $serverArguments += @("--trusted-proxy", $env:INSTITUTE_WAITRESS_TRUSTED_PROXY)
}

Push-Location $projectRoot
try {
    & $python @serverArguments
    if ($LASTEXITCODE -ne 0) {
        throw "Institute server stopped with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}
