# Security Policy

This application can store student identity, attendance, uploaded photos, and
financial records. Treat security reports and sample data accordingly.

## Supported versions

Security fixes are applied to the latest code on the `main` branch until formal
versioned releases are published. Older snapshots are not guaranteed to receive
updates.

## Report a vulnerability privately

Do **not** open a public issue for a suspected vulnerability.

1. Use GitHub's private vulnerability reporting feature for this repository when it is enabled.
2. Otherwise, contact **Krishnakumar G** privately through the contact method on the repository owner's GitHub profile.
3. Do not include real student records, database copies, uploaded photos,
   credentials, secrets, payment details, or backups in the report.

Include only the information needed to reproduce the problem safely:

- affected page, command, or component;
- impact and realistic attack conditions;
- minimal reproduction steps using synthetic data;
- relevant configuration with secrets removed; and
- a suggested remediation, if known.

The maintainer will acknowledge the report when possible, validate its scope,
coordinate a fix, and disclose it publicly only after users have a reasonable
opportunity to update. No fixed response-time SLA is promised for this personal
project.

## Public security discussions

After a fix is available, a normal GitHub issue may be used for hardening ideas
that do not expose an active vulnerability. Questions about deployment and safe
configuration may also be discussed publicly when they contain no private data.

## Deployment responsibility

The checked-in controls do not make every installation secure automatically.
Deployment owners are responsible for:

- a unique protected production secret and `DEBUG=False`;
- explicit allowed hosts;
- HTTPS through a reviewed reverse proxy;
- restricted server, database, media, and backup access;
- individual user accounts and regular role reviews;
- operating-system and dependency updates;
- firewall and network segmentation appropriate to the institute;
- monitored, encrypted off-server backups and restore drills; and
- compliance with applicable privacy, retention, and financial-record rules.

Read [Configuration](docs/CONFIGURATION.md),
[Windows deployment](docs/WINDOWS_DEPLOYMENT.md), and
[Backup and restore](docs/BACKUP_AND_RESTORE.md) before using real data.

## Security-sensitive project boundaries

- Waitress does not provide TLS termination.
- SQLite is a local file controlled by the server's operating-system accounts.
- Audit and payment immutability are application/database workflow controls, not a cryptographic ledger.
- Uploaded media must remain routed through Django; do not expose `media/` as a public web directory.
- The repository contains no default account credentials and must never contain an operational database or backup.
