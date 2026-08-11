# Contributing

Thank you for helping improve the Institute Management System. Contributions
should preserve its enrollment-first model, branch isolation, historical
integrity, and privacy safeguards.

## Start here

1. Read the [README](README.md), [Architecture](docs/ARCHITECTURE.md),
   [Security policy](SECURITY.md), and [Code of Conduct](CODE_OF_CONDUCT.md).
2. Search existing issues before opening a new one.
3. For a significant behavior or data-model change, open a design issue before implementation.
4. Report vulnerabilities privately as described in `SECURITY.md`.

Never post real student, staff, attendance, photo, fee, receipt, database, or
backup data. Use clearly synthetic examples in tests, issues, screenshots, and
pull requests.

## Development setup

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py bootstrap_institute --branch-code MAIN --branch-name "Main Centre"
python manage.py createsuperuser
python manage.py runserver
```

No default login or demo dataset is included.

## Branches and commits

- Create a focused branch such as `feature/schedule-calendar` or `fix/fee-scope`.
- Keep commits small enough to review and describe the intent in imperative language.
- Do not mix generated assets, local data, or unrelated formatting into a feature change.
- Update documentation and tests in the same pull request as behavior changes.

## Implementation expectations

- Follow established Django and Python conventions in the surrounding code.
- Keep authorization in both permission checks and branch-scoped query/form choices.
- Put multi-model or sensitive mutations in a domain service and use transactions where needed.
- Preserve fee, payment, attendance, progress, and audit history; use correction,
  status, or void workflows instead of hard deletion.
- Validate at the form/service layer and enforce critical invariants with model
  validation or database constraints where practical.
- Keep the UI server-rendered, responsive, keyboard-accessible, and independent of public CDNs.
- Add migrations for model changes and never edit a previously published migration casually.

## Verification

Run before opening a pull request:

```powershell
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
```

When a change affects deployment or security settings, also run the relevant
production checks in a safe environment. When it affects backup logic, run:

```powershell
python manage.py test core.test_backup
```

## Pull requests

A good pull request:

- explains the problem and the chosen behavior;
- identifies affected roles, branches, and historical records;
- includes focused automated tests;
- documents migrations and deployment/configuration changes;
- provides sanitized UI evidence when the presentation changes; and
- passes the GitHub Actions test matrix.

Maintainers may request a smaller scope, additional security/branch tests, or a
different migration strategy before merging.
