# Backup and Recovery

## Overview

TrustGrid uses PostgreSQL for persistent application data. Backups are stored
in `backups/`, which is excluded from Git.

## Prerequisites

- Docker Desktop is running.
- The `trustgrid-postgres` container is healthy.
- The project `.env` file is configured.
- PowerShell is running from the project root.

## Create a backup

Run:

    .\scripts\backup-postgres.ps1

The script creates a PostgreSQL custom-format dump, validates it, copies it
into `backups/`, and generates a SHA-256 checksum file.

## Verify a backup

Calculate the checksum and compare it with the `.sha256` sidecar:

    $backup = Get-ChildItem .\backups\*.dump | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    Get-FileHash $backup.FullName -Algorithm SHA256
    Get-Content "$($backup.FullName).sha256"

Validate the archive:

    docker cp $backup.FullName trustgrid-postgres:/tmp/trustgrid-verify.dump
    docker exec trustgrid-postgres pg_restore --list /tmp/trustgrid-verify.dump
    docker exec trustgrid-postgres rm -f /tmp/trustgrid-verify.dump

## Test recovery safely

Run:

    .\scripts\test-restore-postgres.ps1

The script verifies the checksum, restores into a uniquely named temporary
database, compares important table row counts, and removes the temporary
database. It does not overwrite or drop the original `trustgrid` database.

A successful test reports `RESTORE TEST PASSED`.

## Production recovery considerations

The isolated restore test verifies archive readability, restoration, and
selected table row counts. It does not prove every application workflow works.

Before production recovery:

1. Stop application writes and worker activity.
2. Preserve the existing database and available backups.
3. Verify the selected backup checksum.
4. Restore into a separate database or isolated PostgreSQL instance first.
5. Validate migrations, critical records, constraints, and application behavior.
6. Plan production database replacement as a separate, explicitly approved operation.
7. Confirm application connectivity before resuming workers.

Never run a destructive restore against production without a verified backup,
a recovery plan, and explicit authorization.

## Backup retention and storage

- Keep multiple known-good backups.
- Store copies outside the development machine.
- Restrict access because backups can contain user and operational data.
- Periodically test recovery.
- Define retention and encryption policies before production deployment.
