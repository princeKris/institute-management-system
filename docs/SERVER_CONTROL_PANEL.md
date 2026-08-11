# Institute Server Control Panel

The Tkinter control panel is a local Windows operations interface for the
Institute Management System. It supervises one server process, performs local
readiness checks, streams rotating logs, catalogs backups, verifies restore
drills, and provides a separately guarded offline live-data recovery workflow.

It does **not** replace a Windows service, IIS/reverse proxy, HTTPS certificate,
off-server backup policy, or trained recovery administrator.

## Launch the panel

After creating `.venv` and installing `requirements.txt`, double-click:

```text
deploy\windows\start-control-panel.cmd
```

Or start it from PowerShell:

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\deploy\windows\start-control-panel.ps1
```

The launcher uses `.venv\Scripts\pythonw.exe`, so no extra Tkinter package is
required when the selected Python installation includes Tcl/Tk.

## Overview and server control

The Overview tab shows:

- explicit server state and explanatory text;
- owned process PID;
- local HTTP readiness result;
- process uptime;
- bind address, port, mode, and Waitress threads;
- database/media/static status; and
- newest backup and available backup-disk space.

### Development mode

Development mode calls Django's run server without the autoreloader. It is
strictly limited to `127.0.0.1`; the panel will not expose it to the LAN.

### Production mode

Production mode runs Waitress through `tools/run_institute_server.py`. Before
listening, the wrapper:

1. acquires the project-wide server/recovery lock;
2. refuses unresolved recovery workspaces;
3. runs Django system/deployment checks;
4. checks for unapplied migrations;
5. requires the collected static manifest; and
6. configures one exact trusted proxy when forwarded-proto trust is enabled.

The safer default bind address is `127.0.0.1` for a same-machine IIS proxy. The
panel shows a warning before allowing `0.0.0.0`.

“Running” means the panel owns the process and the local Django login endpoint
responded. It does not prove that another PC can connect or that HTTPS is
correctly configured.

The panel must remain open while it directly supervises a server. Closing it
offers to stop the owned process; it never silently leaves an orphan. For
unattended startup and restart-after-failure, use the documented launcher under
a reviewed Windows service wrapper or service manager.

## Logs

The Logs tab combines control operations, Django checks, and server stdout/stderr.
The view keeps a bounded tail and the local file rotates at 5 MB with five
archives:

```text
logs\control-panel.log
```

Logs can contain paths, query terms, or operational details. Protect them and
review them before sharing. The panel never uploads logs automatically.

## Backup and restore actions

### Create Data Backup

Runs the existing `backup_institute` command. The backup contains:

- a consistent SQLite database snapshot;
- copied protected media; and
- a versioned manifest with hashes, tables, row counts, and media inventory.

The panel warns when the destination is on the same drive as the live database.
A same-disk backup is useful for local recovery but is not an off-server
disaster-recovery copy.

### Verify Integrity

Runs `verify_institute_backup` against the selected directory. It checks the
source, copies it into an isolated temporary drill, validates that copy, and
removes only the temporary copy. Live data is not touched.

### Create Isolated Restore Drill

Creates a retained verified copy at a new location. This is useful for recovery
practice or inspection and still does not alter live data.

### Restore Live Data (Offline)

This is intentionally separate and heavily guarded. Before enabling it:

- the panel-managed server must be stopped;
- the selected port must have no external listener;
- the backup must have a complete version 2 manifest; and
- no previous recovery workspace may require review.

The operator must then confirm that IIS/proxy traffic, Windows services, Task
Scheduler jobs, workers, and **every process using the project** are stopped and
type `RESTORE LIVE DATA` exactly.

The external management command then:

1. acquires the same lock used by the server wrapper;
2. revalidates database/media checksums and SQLite foreign keys;
3. requires the backup and current database migration histories to match;
4. creates and verifies a mandatory cold safety backup of current live data;
5. refuses SQLite journal/WAL/SHM sidecars;
6. stages database and media on the live volume;
7. invalidates all login sessions in the staged database;
8. preserves old payloads, swaps staged payloads, and validates the installed data;
9. automatically rolls back an ordinary in-process failure; and
10. writes an external recovery receipt into the safety backup.

Database and media directory moves cannot form one filesystem transaction.
Power failure or machine reset during the short swap window may require manual
recovery from the mandatory safety backup. Keep traffic blocked until the
restored application starts, checks pass, representative business totals are
reconciled, and protected photos are sampled.

If a `.institute-restore-*` workspace remains, the server wrapper fails closed.
Do not delete it casually: review its `journal.json`, recovery log, live payload,
and safety backup first.

## System Details and maintenance

The System Details tab shows effective non-secret settings, paths, free space,
runtime versions, database/media sizes, static readiness, the shared lock owner,
and unresolved recovery workspaces.

The secret key is displayed only as `Missing`, `Invalid/short`, or `Configured`.
The panel does not edit `.env` files or expose secret values.

Maintenance buttons run:

- Django system checks;
- deployment checks, with warnings visible in the Logs tab; and
- `collectstatic --noinput` while the panel-managed server is stopped.

Database migrations are never silently applied by Start. The server wrapper
refuses unapplied migrations so an administrator can review the update first.

## Local runtime files

These files are intentionally ignored by Git:

```text
.institute-control.json        non-secret panel preferences
.institute-operation.lock      operating-system lock file
.institute-operation.json      informational current/stale lock owner
.institute-restore-*/          interrupted/failed recovery evidence
logs/                          rotating local control/server logs
```

Operational databases, media, backups, logs, recovery artifacts, and panel
preferences must never be published to GitHub.
