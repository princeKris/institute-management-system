# Windows Deployment Runbook

This runbook covers the checked-in Version 1 deployment model: one designated
Windows server, Waitress, WhiteNoise, SQLite on a local disk, and browser clients
on a trusted LAN. `runserver` is for development only.

## Recommended topology

```mermaid
flowchart LR
    Client[LAN browser] -->|HTTPS| Proxy[IIS or reviewed TLS proxy]
    Proxy -->|loopback HTTP| Waitress[Waitress + Django]
    Waitress --> SQLite[(SQLite on local disk)]
    Waitress --> Media[Protected media directory]
    Waitress --> Static[WhiteNoise static assets]
```

If IIS and Waitress run on the same PC, bind Waitress to `127.0.0.1` and expose
only the proxy port. Direct LAN HTTP is possible after an explicit risk review,
but it exposes passwords and student data to anyone able to observe the network.

## Before deployment

1. Use a dedicated, non-administrator Windows service account.
2. Give it only the project, database, media, log, and backup permissions it needs.
3. Keep the application and SQLite database on the server's local disk, not a
   shared or network-synchronized folder.
4. Use a stable IP address or DHCP reservation.
5. Configure protected production environment variables as described in
   [Configuration](CONFIGURATION.md).

## Prepare the application

From the project directory:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py bootstrap_institute --branch-code MAIN --branch-name "Main Centre"
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py collectstatic --noinput
.\.venv\Scripts\python.exe manage.py check --deploy
```

Run these commands under the production configuration. Do not place the secret
in a command argument or committed file.

## Start Waitress

The checked-in launcher validates the virtual environment, collected static
manifest, production mode, debug setting, secret length, and allowed hosts. It
then runs Django's deployment checks and starts Waitress.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\deploy\windows\start-institute.ps1 -ListenAddress 127.0.0.1
```

Optional parameters are `-ListenAddress`, `-Port`, and `-Threads`. The safer
default is `127.0.0.1`; `0.0.0.0` is intended only for an explicitly reviewed
direct-LAN setup. Eight threads are used by default. The launcher uses the same
shared server/recovery lock as the Tkinter panel and refuses unresolved recovery
workspaces or unapplied migrations.

For attended local operations, launch the Tkinter control panel:

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\deploy\windows\start-control-panel.ps1
```

The panel can supervise one owned process, but it is not a Windows service and
must stay open. Read [Server Control Panel](SERVER_CONTROL_PANEL.md).

Create a Windows service or Task Scheduler entry under the dedicated service
account so the launcher starts after reboot and restarts after failure. Verify
the process after an actual reboot.

## Reverse proxy and firewall

- Terminate HTTPS at IIS or another trusted proxy.
- Route application traffic and **all `/media/` requests** to Django. Profile
  photos require login, model permission, and branch checks.
- Never expose `media/` as a public IIS directory.
- Let WhiteNoise serve the collected `/static/` assets through Django/WSGI.
- Configure the proxy to overwrite `X-Forwarded-Proto` before enabling
  `INSTITUTE_TRUST_X_FORWARDED_PROTO`. Set
  `INSTITUTE_WAITRESS_TRUSTED_PROXY` to that proxy's exact source address
  (`127.0.0.1` for same-machine IIS); never trust `*`.
- Open only the public proxy port in Windows Firewall and restrict its remote
  scope to the institute LAN.

After review, an administrator can scope HTTPS to the local subnet:

```powershell
New-NetFirewallRule -DisplayName "Institute IMS HTTPS" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 443 -RemoteAddress LocalSubnet
```

Adjust the rule for the approved proxy port and network. Keep Windows Firewall
enabled.

## Acceptance smoke test

From a separate client PC:

1. Open the public HTTPS URL and sign in with an individual account.
2. Confirm the responsive layout and static assets load.
3. Open an authorized student photo and confirm an unauthorized account cannot.
4. Create and then deactivate a disposable sample record.
5. Exercise an approved attendance or fee workflow with synthetic data.
6. Sign out and confirm the session cannot be reused.
7. Restart the server and verify the service returns automatically.
8. Run and verify an off-server backup.

## Ongoing operations

- Use individual accounts and review role/group membership whenever duties change.
- Deactivate departed users immediately.
- Review audit logs for attendance, fee, and account corrections.
- Monitor disk capacity, Task Scheduler results, application availability, and
  backup verification results.
- Apply dependency and operating-system security updates through a reviewed change process.
- Perform a restore drill at least monthly and after significant upgrades.

SQLite is appropriate for the initial small single-server installation. Monitor
write contention and move to a server database before concurrency, high
availability, or scaling requirements exceed that design.
