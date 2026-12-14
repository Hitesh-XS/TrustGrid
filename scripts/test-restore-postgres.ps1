param(
    [string]$BackupPath
)

$ErrorActionPreference = "Stop"

$container = "trustgrid-postgres"
$dbUser = "trustgrid"
$sourceDatabase = "trustgrid"

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "Docker CLI is unavailable."
}

if (-not $BackupPath) {
    $latestBackup = Get-ChildItem (Join-Path $PSScriptRoot "..\backups\*.dump") |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1

    if (-not $latestBackup) {
        throw "No PostgreSQL backup file was found."
    }

    $BackupPath = $latestBackup.FullName
}

$BackupPath = (Resolve-Path -LiteralPath $BackupPath).Path
$hashPath = "$BackupPath.sha256"

if (-not (Test-Path -LiteralPath $hashPath)) {
    throw "Backup SHA256 file is missing: $hashPath"
}

$expectedHash = ((Get-Content -LiteralPath $hashPath -Raw).Trim() -split '\s+')[0]
$actualHash = (Get-FileHash -LiteralPath $BackupPath -Algorithm SHA256).Hash

if ($expectedHash -ne $actualHash) {
    throw "Backup checksum mismatch. Restore test aborted."
}

Write-Host "Backup checksum verified."

$testDatabase = "tg_restore_$([guid]::NewGuid().ToString('N').Substring(0, 8))"
$containerFile = "/tmp/$testDatabase.dump"
$databaseCreated = $false

$sql = @"
SELECT 'django_migrations', COUNT(*) FROM django_migrations
UNION ALL SELECT 'accounts_owner', COUNT(*) FROM accounts_owner
UNION ALL SELECT 'accounts_worker', COUNT(*) FROM accounts_worker
UNION ALL SELECT 'jobs_job', COUNT(*) FROM jobs_job
UNION ALL SELECT 'jobs_task', COUNT(*) FROM jobs_task
UNION ALL SELECT 'scheduler_taskinstance', COUNT(*) FROM scheduler_taskinstance
UNION ALL SELECT 'fraud_workerriskassessment', COUNT(*) FROM fraud_workerriskassessment
UNION ALL SELECT 'fraud_workerriskreview', COUNT(*) FROM fraud_workerriskreview
ORDER BY 1;
"@

try {
    Write-Host "Copying backup into PostgreSQL container..."

    & docker cp "$BackupPath" "${container}:$containerFile"
    if ($LASTEXITCODE -ne 0) {
        throw "Could not copy backup into PostgreSQL container."
    }

    Write-Host "Creating isolated test database: $testDatabase"

    & docker exec $container createdb -U $dbUser -T template0 $testDatabase
    if ($LASTEXITCODE -ne 0) {
        throw "Could not create isolated test database."
    }
    $databaseCreated = $true

    Write-Host "Restoring backup into isolated database..."

    & docker exec $container pg_restore -U $dbUser -d $testDatabase --no-owner --no-privileges --exit-on-error $containerFile
    if ($LASTEXITCODE -ne 0) {
        throw "PostgreSQL restore failed."
    }

    Write-Host "Comparing important table row counts..."

    $sourceCounts = & docker exec $container psql -U $dbUser -d $sourceDatabase -At -F "|" -c $sql
    if ($LASTEXITCODE -ne 0) {
        throw "Could not read source database row counts."
    }

    $restoredCounts = & docker exec $container psql -U $dbUser -d $testDatabase -At -F "|" -c $sql
    if ($LASTEXITCODE -ne 0) {
        throw "Could not read restored database row counts."
    }

    $sourceText = ($sourceCounts -join "`n").Trim()
    $restoredText = ($restoredCounts -join "`n").Trim()

    if ($sourceText -ne $restoredText) {
        Write-Host "Source database counts:"
        Write-Host $sourceText
        Write-Host "Restored database counts:"
        Write-Host $restoredText
        throw "Restored row counts do not match the source database."
    }

    Write-Host ""
    Write-Host "RESTORE TEST PASSED"
    Write-Host "Temporary database: $testDatabase"
    Write-Host "Important table row counts match the source."
    Write-Host ""
    Write-Host $restoredText
}
finally {
    if ($databaseCreated) {
        Write-Host "Removing isolated test database..."
        & docker exec $container dropdb -U $dbUser --if-exists $testDatabase
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "Could not remove temporary database: $testDatabase"
        }
    }

    & docker exec $container rm -f $containerFile 2>$null | Out-Null
}
