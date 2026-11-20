# Generate local-only secrets without printing values or replacing existing files.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$projectDirectory = Split-Path -Parent $PSScriptRoot
$secretDirectory = Join-Path $projectDirectory 'secrets'
$secretNames = @('postgres-password', 'airflow-db-url', 'fernet-key', 'jwt-secret', 'airflow-passwords.json')

function New-RandomBytes([int]$Count) {
    $bytes = New-Object byte[] $Count
    $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($bytes) } finally { $generator.Dispose() }
    return ,$bytes
}

function Write-NewSecret([string]$Name, [string]$Value) {
    $path = Join-Path $secretDirectory $Name
    $bytes = [Text.Encoding]::UTF8.GetBytes($Value)
    $stream = [IO.File]::Open($path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try { $stream.Write($bytes, 0, $bytes.Length) } finally { $stream.Dispose() }
}

if (-not (Test-Path -LiteralPath $secretDirectory)) {
    New-Item -ItemType Directory -Path $secretDirectory | Out-Null
}
$existing = @($secretNames | Where-Object { Test-Path -LiteralPath (Join-Path $secretDirectory $_) })
if ($existing.Count -ne 0 -and $existing.Count -ne $secretNames.Count) {
    throw 'Partial secret set found. Nothing was replaced. Review the local files before continuing.'
}
if ($existing.Count -eq 0) {
    $databasePassword = [BitConverter]::ToString((New-RandomBytes 24)).Replace('-', '').ToLowerInvariant()
    $loginPassword = [BitConverter]::ToString((New-RandomBytes 20)).Replace('-', '').ToLowerInvariant()
    $fernetKey = [Convert]::ToBase64String((New-RandomBytes 32)).Replace('+', '-').Replace('/', '_')
    $jwtSecret = [Convert]::ToBase64String((New-RandomBytes 48)).Replace('+', '-').Replace('/', '_')
    Write-NewSecret 'postgres-password' $databasePassword
    Write-NewSecret 'airflow-db-url' "postgresql+psycopg2://airflow:${databasePassword}@postgres:5432/airflow"
    Write-NewSecret 'fernet-key' $fernetKey
    Write-NewSecret 'jwt-secret' $jwtSecret
    Write-NewSecret 'airflow-passwords.json' (@{student = $loginPassword} | ConvertTo-Json -Compress)
    Write-Host 'Created local secrets. Values were not printed. Keep the secrets directory private.'
} else {
    foreach ($name in $secretNames) {
        if ((Get-Item -LiteralPath (Join-Path $secretDirectory $name)).Length -eq 0) {
            throw 'An existing secret file is empty. Nothing was replaced.'
        }
    }
    Write-Host 'Existing local secrets retained unchanged.'
}

# SimpleAuthManager writes its password file. Keep its mutable runtime copy in
# a separate persistent directory; never make /run/secrets writable or reseed it.
$authDirectory = Join-Path $secretDirectory 'airflow-auth'
if (-not (Test-Path -LiteralPath $authDirectory)) {
    New-Item -ItemType Directory -Path $authDirectory | Out-Null
}
$authPath = Join-Path $authDirectory 'airflow-passwords.json'
if (-not (Test-Path -LiteralPath $authPath)) {
    [IO.File]::Copy((Join-Path $secretDirectory 'airflow-passwords.json'), $authPath, $false)
    Write-Host 'Seeded the persistent Airflow authentication file; original credentials were retained.'
} else {
    Write-Host 'Existing persistent Airflow authentication file retained unchanged.'
}

$configurationPath = Join-Path $projectDirectory '.env.compose'
if (-not (Test-Path -LiteralPath $configurationPath)) {
    [IO.File]::Copy((Join-Path $projectDirectory '.env.compose.example'), $configurationPath, $false)
    Write-Host 'Created .env.compose from the nonsecret example.'
} else {
    Write-Host 'Existing .env.compose retained unchanged.'
}
$dagDirectory = Join-Path $projectDirectory 'dags'
if (-not (Test-Path -LiteralPath $dagDirectory)) {
    New-Item -ItemType Directory -Path $dagDirectory | Out-Null
}
Write-Host 'Airflow UI username: student. View its password privately in secrets/airflow-passwords.json; do not capture credentials.'
