param(
    [string]$OutputDirectory = (Join-Path $PSScriptRoot "..\backups")
)

$ErrorActionPreference = "Stop"

$container = "trustgrid-postgres"
$database = "trustgrid"
$dbUser = "trustgrid"

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "Docker CLI is unavailable."
}

$containerFile = "/tmp/trustgrid-$([guid]::NewGuid().ToString('N')).dump"

New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
$OutputDirectory = (Resolve-Path $OutputDirectory).Path

$timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$filename = "trustgrid-$timestamp.dump"
$destination = Join-Path $OutputDirectory $filename

try {
    Write-Host "Creating PostgreSQL backup..."

    & docker exec $container pg_dump -U $dbUser -d $database -Fc -f $containerFile
    if ($LASTEXITCODE -ne 0) {
        throw "pg_dump failed."
    }

    Write-Host "Validating backup archive..."

    & docker exec $container pg_restore --list $containerFile *> $null
    if ($LASTEXITCODE -ne 0) {
        throw "Backup archive validation failed."
    }

    Write-Host "Copying backup to host..."

    & docker cp "${container}:$containerFile" "$destination"
    if ($LASTEXITCODE -ne 0) {
        throw "Could not copy backup from PostgreSQL container."
    }

    $hash = Get-FileHash -LiteralPath $destination -Algorithm SHA256
    "$($hash.Hash)  $filename" |
        Set-Content -LiteralPath "$destination.sha256" -Encoding ASCII

    Write-Host ""
    Write-Host "Backup completed successfully."
    Write-Host "File: $destination"
    Write-Host "SHA256: $($hash.Hash)"
}
finally {
    & docker exec $container rm -f $containerFile 2>$null | Out-Null
}
