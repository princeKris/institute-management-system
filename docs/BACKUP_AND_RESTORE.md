# Backup and Restore Guide

The project includes consistent SQLite and media backups plus non-destructive
restore verification. This tooling is specific to the Version 1 SQLite storage
model.

## Create a backup

```powershell
.\.venv\Scripts\python.exe manage.py backup_institute --output C:\InstituteBackups
```

The command uses SQLite's online backup API instead of making an unsafe ordinary
copy of a database that may be receiving writes. It creates a timestamped
directory containing:

```text
institute_backup_YYYYMMDD_HHMMSS_microseconds/
├── db.sqlite3
├── media/
└── manifest.json
```

The manifest records SHA-256 checksums, SQLite tables and row counts, and a full
media-file inventory. The command refuses to place its output inside
`MEDIA_ROOT`, where recursive backup could occur.

## Backup policy

- Run the command daily from Task Scheduler under an account that can read the
  database/media and write only the approved backup location.
- Copy only completed timestamped directories containing `manifest.json` to an
  encrypted external disk or access-controlled off-server location.
- Keep deletion and rotation in a separate reviewed job. The application does
  not delete backups.
- A practical starting retention policy is 7 daily, 4 weekly, and 12 monthly
  copies, adjusted to the institute's legal and operational requirements.
- Check job results and free space every day.
- Perform a restore drill at least monthly and after meaningful upgrades.

Do not use Explorer or `Copy-Item` to copy a live `db.sqlite3`. Do not store the
only backup on the application server.

## Non-destructive verification

The default verifier copies the backup into a temporary isolated directory,
validates the source and copied restore, then removes only its temporary copy:

```powershell
.\.venv\Scripts\python.exe manage.py verify_institute_backup "C:\InstituteBackups\institute_backup_YYYYMMDD_HHMMSS_microseconds"
```

To retain a drill for administrator inspection, provide a **new path that does
not already exist**:

```powershell
.\.venv\Scripts\python.exe manage.py verify_institute_backup `
  "C:\InstituteBackups\institute_backup_YYYYMMDD_HHMMSS_microseconds" `
  --restore-to "D:\InstituteRestoreDrills\drill_YYYYMMDD"
```

The verifier never changes the configured live database or media directory. It
refuses an existing destination or a restore location inside the source backup.
It checks:

- manifest structure and contained paths;
- database and media sizes and SHA-256 checksums;
- SQLite integrity, table set, and row counts; and
- the complete media inventory.

Record the date, backup name, operator, result, and reviewed business totals in
the institute's recovery log.

## Recovery after server failure

1. Keep clients offline and stop Waitress and IIS.
2. Preserve the failed server disk/current data as incident evidence when it is readable.
3. Verify the selected backup and retain the drill at a new path.
4. Build a **fresh application directory or replacement server** from the same
   application release, pinned dependencies, and protected environment settings.
5. Copy the drill's verified `db.sqlite3` and `media/` into that fresh, offline
   instance only. Never point a drill at the live paths.
6. On loopback or an isolated network, run `manage.py check`, inspect migrations,
   sign in, reconcile representative branch/student/enrollment/payment totals,
   and check sample photos.
7. Create a new backup of the recovered instance.
8. Only then switch the stable server name/IP, start production services, and
   allow clients to reconnect.

## Guarded offline live restore

The Tkinter [Server Control Panel](SERVER_CONTROL_PANEL.md) exposes a separately
confirmed offline recovery action for a verified version 2 backup. It requires
the shared server lock, matching migration history, a mandatory verified cold
safety backup, same-volume staging, no SQLite sidecars, a typed confirmation,
session invalidation, post-swap validation, and ordinary-failure rollback.

The equivalent administrator command is:

```powershell
.\.venv\Scripts\python.exe manage.py restore_institute_backup `
  "C:\InstituteBackups\institute_backup_YYYYMMDD_HHMMSS_microseconds" `
  --safety-output "C:\InstituteBackups" `
  --confirm "RESTORE LIVE DATA"
```

Run it only after stopping Waitress, IIS/proxy traffic, scheduled jobs, workers,
and every other process that can access the project. Database and media swaps
cannot be one filesystem transaction, so a power loss during the swap window
may still require manual recovery from the safety backup. Reconcile business
totals and representative protected photos before restoring client traffic.

## Test the backup tooling

```powershell
.\.venv\Scripts\python.exe manage.py test core.test_backup
```

An untested backup is not a recovery plan. Keep at least one verified copy away
from the server and document who is authorized to restore it.
