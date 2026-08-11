# GitHub Publishing Checklist

This repository is prepared for publication, but the local machine must have
Git installed and available in PowerShell before the first push.

## 1. Review the public content

Before staging anything:

- read `README.md`, `LICENSE`, `SECURITY.md`, and `CONTRIBUTING.md`;
- confirm that **Krishnakumar G** is the preferred public author name;
- confirm that the MIT License is the intended release license;
- review the Markdown and Word project specifications for private information;
- use only synthetic data in future screenshots.

Never publish:

```text
.env
.venv/
db.sqlite3
media/
backups/
staticfiles/
__pycache__/
.agents/
.codex/
```

Those paths are ignored, but they should still be checked before the first commit.

## 2. Install and configure Git

Install Git for Windows, reopen PowerShell, and verify:

```powershell
git --version
git config --global user.name "Krishnakumar G"
git config --global user.email "YOUR_GITHUB_EMAIL"
```

Use a GitHub-verified or GitHub `noreply` address if you do not want a personal
email exposed in commit metadata.

## 3. Initialize and inspect the repository

From this project directory:

```powershell
git init -b main
git status --ignored
git check-ignore -v db.sqlite3 .venv media backups staticfiles
git add .
git status
```

Stop if any database, uploaded photo, backup, secret file, virtual environment,
or generated static directory is staged. Review the complete staged diff:

```powershell
git diff --cached --stat
git diff --cached
```

Binary files such as `.docx` appear only in the summary; review them separately.

## 4. Create the first commit

```powershell
git commit -m "Initial release of the Institute Management System"
```

## 5. Create the GitHub repository

On GitHub, create a repository such as `institute-management-system`.

- Add a concise description: `Enrollment-first Django ERP for flexible computer-training institutes.`
- Do not ask GitHub to create another README, `.gitignore`, or license because the local project already has them.
- Suggested topics: `django`, `python`, `institute-management`, `student-management`, `attendance`, `fee-management`, `sqlite`, `waitress`, `education-technology`.
- Enable Issues, Actions, Dependabot alerts, and private vulnerability reporting.

Then connect and push, replacing the placeholder URL:

```powershell
git remote add origin https://github.com/YOUR_USERNAME/institute-management-system.git
git push -u origin main
```

## 6. Verify the published repository

- Confirm the README, Mermaid diagrams, and badges render correctly.
- Confirm the MIT license is detected.
- Open the Actions tab and wait for the Django CI matrix to pass.
- Confirm Dependabot recognizes both Python and GitHub Actions dependencies.
- Search the public file list for `db.sqlite3`, `.env`, photos, backups, and personal data.
- Add repository social-preview artwork only after it accurately represents the application.
- Create a `v1.0.0` release only when you are ready to support that version label.

## Recommended screenshots

Use a disposable local database populated only with synthetic names, phone
numbers, fees, and photos. Strong showcase screens are:

1. the operations dashboard;
2. an aggregated student profile;
3. today's expected and live attendance;
4. individual course progress;
5. a fee account and synthetic printable receipt; and
6. a report or audit-event detail.

Never reuse the operational `db.sqlite3` or real institute uploads to create
public screenshots.
