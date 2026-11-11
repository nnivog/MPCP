---
title: MPCP
emoji: 📊
colorFrom: blue
colorTo: indigo
sdk: docker
pinned: false
---

# MPCP - Managing Point Checking Point System

KPI tracking system for Sipradi departments: managing points (MPs), checking points (CPs),
monthly performance results on the Nepali (BS) fiscal year, dashboards and reports.

Version 3.1 includes the Phase 0 (security) and Phase 1 (data integrity) corrections described in
`PHASE_0_AND_PHASE_1_IMPLEMENTATION_PLAN.md`. Scores are shown as **provisional** until the scoring
policy is approved (Phase 2).

## Quickstart (local, demo data)

Copy and paste; Windows (Git Bash or PowerShell) and Linux.

```bash
pip install -r requirements.txt -r requirements-dev.txt
python tools/seed_demo.py --data-dir ./demo-data          # two synthetic departments
MPCP_DATA_DIR=./demo-data python app.py                     # PowerShell: $env:MPCP_DATA_DIR="./demo-data"; python app.py
```

Open http://127.0.0.1:7860 and sign in as `admin_demo` / `DemoAdmin-2083` (other demo users are printed by
`seed_demo.py`). Run the tests with `pytest`.

## First run on real data

```bash
python tools/migrate.py --dry-run          # copies only: shows every change and any duplicate rows
python tools/backup.py                     # an extra manual backup (startup also backs up before migrating)
python app.py                              # migrates, then serves on http://127.0.0.1:7860
```

If no master_admin exists, startup stops with `no_admin` and prints the fix:

```bash
python tools/create_admin.py --username admin --password-stdin     # type the password, then Enter
```

Every account still on the old factory password, and every existing master_admin, must change its
password at first sign-in. The session signing key is rotated once, so everyone signs in again.

## Configuration

All settings come from environment variables (`config.py`). See `.env.example`.

| Variable | Default | Local | Hosted (HF Space) | Effect |
|---|---|---|---|---|
| `MPCP_DATA_DIR` | `./data` | `./data` | `/data` (required in a container) | Databases, key, backups, reports, logs |
| `MPCP_SECRET_KEY` (or `SECRET_KEY`) | generated into `DATA_DIR/secret.key` | unset | Space secret | Session signing key |
| `MPCP_SECURE_COOKIES` | `0` | `0` | `1` | `Secure` cookie flag |
| `MPCP_COOKIE_SAMESITE` | `Lax` | `Lax` | `None` | `None` lets the app work inside the huggingface.co page (forces Secure) |
| `MPCP_SESSION_HOURS` | `12` | `12` | `12` | Session lifetime |
| `MPCP_ADMIN_INITIAL_PASSWORD` | unset | unset | optional | Creates `admin` on an empty install (must change at first sign-in) |
| `MPCP_ALLOW_NO_ADMIN` | `0` | `0` | `0` | Start even with no master_admin |
| `MPCP_TRUSTED_PROXIES` | `0` | `0` | `1` | Proxy hops trusted for the client IP |
| `MPCP_LOGIN_MAX_ATTEMPTS` | `5` | `5` | `5` | Failures per username before a lock |
| `MPCP_LOGIN_LOCK_MINUTES` | `15` | `15` | `15` | Lock length (locks always expire) |
| `MPCP_LOGIN_IP_MAX_ATTEMPTS` | `50` | `50` | `50` | Failures per client IP per lock window (office NAT) |
| `MPCP_BUSY_TIMEOUT_MS` | `5000` | `5000` | `5000` | Wait for a DB lock before `busy` (HTTP 503) |
| `MPCP_BACKUP_KEEP` | `30` | `30` | `30` | Routine backups kept (pinned ones are extra) |
| `MPCP_RESTORE_MAX_MB` | `50` | `50` | `50` | Largest file accepted by a staged restore |
| `MPCP_AUTO_MIGRATE` | `1` | `1` | `1` | `0`: refuse to start while migrations are pending |
| `MPCP_HOST` / `MPCP_PORT` | `127.0.0.1` / `7860` | same | `0.0.0.0` / `7860` | Listen address |

## Tools

Every tool accepts `--data-dir`, `--json`, `--help`; exits 0 on success, 1 on an operational failure,
2 on a usage error; destructive actions need `--yes` and never prompt.

| Tool | Purpose |
|---|---|
| `tools/backup.py [--list]` | Online backup of every DB with a checksum manifest |
| `tools/restore.py --list` / `<id> [--dry-run] --yes` | Restore (the app must be stopped) |
| `tools/migrate.py --status` / `--dry-run [DIR]` / `--apply` | Migrations |
| `tools/unlock_user.py USERNAME` | Clear a login lock |
| `tools/create_admin.py --username U --password-stdin` | Create a master_admin |
| `tools/seed_demo.py` | Synthetic demo data in an empty data directory |

## Documentation

- `docs/errors.md`: every error code, its meaning and fix
- `docs/capabilities.md`: roles, capabilities and the CSV report columns
- `MPCP_DEPLOYMENT_GUIDE.md`: operator runbook (backup, restore, migration, unlock, admin)
- `MPCP_TEST_RESULTS.md`: the latest gate results
