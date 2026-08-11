# Configuration

The application reads configuration directly from environment variables. The
checked-in `.env.example` is a reference file; Django does **not** load `.env`
files automatically.

## Environment variables

| Variable | Purpose | Development default |
|---|---|---|
| `INSTITUTE_ENVIRONMENT` | Selects `development` or fail-fast `production` behavior. | `development` |
| `INSTITUTE_SECRET_KEY` | Django cryptographic signing key. | Unsafe development-only key when debug is enabled |
| `INSTITUTE_DEBUG` | Enables Django development diagnostics. | `True` outside production |
| `INSTITUTE_ALLOWED_HOSTS` | Comma-separated hostnames and IP addresses accepted by Django. | `127.0.0.1,localhost` |
| `INSTITUTE_SESSION_TIMEOUT` | Authenticated session lifetime in seconds. | `28800` (8 hours) |
| `INSTITUTE_SECURE_SSL` | Enables HTTPS redirect, secure cookies, and HSTS settings. | `False` |
| `INSTITUTE_TRUST_X_FORWARDED_PROTO` | Trusts a reviewed reverse proxy's overwritten `X-Forwarded-Proto` header. | `False` |
| `INSTITUTE_WAITRESS_TRUSTED_PROXY` | Exact reverse-proxy IP trusted by Waitress when forwarded-proto trust is enabled. | Empty |
| `INSTITUTE_HSTS_SECONDS` | HSTS lifetime after HTTPS works correctly. | `0` without HTTPS |
| `INSTITUTE_HSTS_PRELOAD` | Opts into browser preload requirements. | `False` |

## Development example

No environment variables are required for loopback development. To set them
explicitly in the current PowerShell process:

```powershell
$env:INSTITUTE_ENVIRONMENT = "development"
$env:INSTITUTE_DEBUG = "True"
$env:INSTITUTE_ALLOWED_HOSTS = "127.0.0.1,localhost"
python manage.py runserver
```

The fallback development secret must never be used with real data or a public
deployment.

## Production example

Generate a unique secret in a prepared virtual environment:

```powershell
.\.venv\Scripts\python.exe -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Store the result in protected machine- or service-account environment settings,
not in source files, shell history, Task Scheduler arguments, or a committed
`.env` file.

```powershell
$env:INSTITUTE_ENVIRONMENT = "production"
$env:INSTITUTE_SECRET_KEY = "replace-with-a-unique-secret-of-at-least-50-characters"
$env:INSTITUTE_DEBUG = "False"
$env:INSTITUTE_ALLOWED_HOSTS = "institute.example.local,192.168.1.20"
$env:INSTITUTE_SESSION_TIMEOUT = "28800"
$env:INSTITUTE_SECURE_SSL = "False"
$env:INSTITUTE_TRUST_X_FORWARDED_PROTO = "False"
$env:INSTITUTE_WAITRESS_TRUSTED_PROXY = ""
$env:INSTITUTE_HSTS_SECONDS = "0"
$env:INSTITUTE_HSTS_PRELOAD = "False"
```

Production mode refuses to start when:

- debug is enabled;
- the secret is missing or shorter than 50 characters; or
- allowed hosts are empty or contain `*`.

## HTTPS and reverse proxies

Waitress does not terminate TLS. Put IIS or another reviewed reverse proxy in
front of it when personal or financial information crosses a network.

Set `INSTITUTE_TRUST_X_FORWARDED_PROTO=True` only when the trusted proxy
overwrites `X-Forwarded-Proto` and clients cannot inject that header directly.
When enabled, set `INSTITUTE_WAITRESS_TRUSTED_PROXY` to the proxy's exact source
address, such as `127.0.0.1` for same-machine IIS. Waitress is configured to
trust only `X-Forwarded-Proto`; never use a wildcard proxy address.
Set `INSTITUTE_SECURE_SSL=True` only after Django reliably recognizes proxied
requests as HTTPS; otherwise redirect loops or unusable secure cookies can
result.

Keep `INSTITUTE_HSTS_PRELOAD=False` for internal names and IP addresses, and
until the organization has deliberately met browser preload requirements.

## Storage and locale

| Setting | Location or value |
|---|---|
| SQLite database | `db.sqlite3` in the project root |
| Uploaded photos | `media/` |
| Authored static assets | `static/` |
| Collected production assets | `staticfiles/` |
| Time zone | `Asia/Kolkata` |

The database, uploads, backups, local secrets, and collected static files are
excluded from Git. Never publish them with the source repository.

## Validate a configuration

```powershell
python manage.py check
python manage.py check --deploy
```

Run the deployment check under the same environment variables and service
account that will run the application.
