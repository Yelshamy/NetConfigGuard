# NetConfigGuard

Automated network configuration backup and change detection for multi-vendor environments.
Polls routers, switches, and firewalls via SSH, versions every config in Git, diffs each pull
against the previous snapshot, and alerts you the moment something unexpected changes.

---

## Table of contents

1. [Why this exists](#why-this-exists)
2. [Architecture overview](#architecture-overview)
3. [Tech stack](#tech-stack)
4. [Data model](#data-model)
5. [Quick start](#quick-start)
6. [Configuration](#configuration)
7. [Usage](#usage)
8. [REST API reference](#rest-api-reference)
9. [Web UI](#web-ui)
10. [Alerting](#alerting)
11. [Supported vendors](#supported-vendors)
12. [Development roadmap](#development-roadmap)
13. [Contributing](#contributing)

---

## Why this exists

Network engineers spend hours manually comparing configs after an outage to find what changed
and when. NetConfigGuard automates that entirely:

- Backs up every device on a schedule — no manual intervention needed
- Stores full config history in Git — roll back or compare any two points in time
- Detects and diffs changes within seconds of collection
- Sends a unified diff alert before anyone notices the network behaving oddly

Built with open-source tools only. Runs on a single Linux server or a Raspberry Pi 4.
Supports 50–500 devices without any infrastructure changes.

---

## Architecture overview

```
┌─────────────────┐     SSH / Netmiko     ┌──────────────────────────────────────────┐
│  Network devices│ ──────────────────►  │               Core services               │
│                 │                       │                                           │
│  • Cisco IOS    │                       │  Scheduler  ──►  Collector  ──►  Git store│
│  • Juniper JunOS│                       │                      │                    │
│  • pfSense      │                       │                      ▼                    │
│  • Linux hosts  │                       │               Diff engine                 │
└─────────────────┘                       │                      │                    │
                                          │               Alert engine                │
                                          │                      │                    │
                                          │              Web UI / REST API            │
                                          └──────────────────────────────────────────┘
                                                         │            │
                                                    SQLite/PG    Slack/Email
```

### How a collection cycle works

1. **Scheduler** fires a job for each device according to its configured poll interval.
2. **Collector** opens an SSH session via Netmiko and runs the vendor-appropriate command
   (`show running-config`, `show configuration`, etc.).
3. The raw config is written to `configs/<hostname>/running.cfg` and committed to the local
   Git repository. Each commit message includes the device name and timestamp.
4. **Diff engine** compares the new commit to `HEAD~1` using `difflib`. If the diff is
   non-empty, a `change_event` row is written to the database.
5. **Alert engine** reads new change events and dispatches notifications via email and/or
   a Slack webhook, including the full unified diff in the message body.
6. **Web UI** serves a Flask application at `http://localhost:5000` — device list,
   per-device snapshot history, and side-by-side diff viewer.

---

## Tech stack

| Layer            | Library / Tool      | Version  | Reason                                        |
|------------------|---------------------|----------|-----------------------------------------------|
| SSH collection   | Netmiko             | ≥ 4.3    | Multi-vendor SSH abstraction, actively maintained |
| Scheduling       | APScheduler         | ≥ 3.10   | In-process scheduler, no Redis or Celery needed |
| Config versioning| GitPython           | ≥ 3.1    | Full Git history and diffs with a Python API  |
| ORM              | SQLAlchemy          | ≥ 2.0    | DB-agnostic — swap SQLite for Postgres in one line |
| Database         | SQLite (dev) / Postgres (prod) | — | SQLite needs zero setup; Postgres handles high concurrency |
| Web framework    | Flask               | ≥ 3.0    | Lightweight, well-documented, easy to extend  |
| Alerting         | smtplib + requests  | stdlib   | No extra dependencies                         |
| Config file      | python-dotenv       | ≥ 1.0    | Keeps secrets out of source control           |

---

## Data model

### `devices` table

Holds every managed device. Credentials are stored AES-encrypted (see [Configuration](#configuration)).

| Column          | Type    | Description                                      |
|-----------------|---------|--------------------------------------------------|
| id              | INTEGER | Primary key                                      |
| hostname        | TEXT    | Unique device name (used as folder name in Git)  |
| ip_address      | TEXT    | Management IP                                    |
| vendor          | TEXT    | `cisco_ios`, `juniper_junos`, `linux`, etc.      |
| username        | TEXT    | SSH username                                     |
| password_enc    | BLOB    | AES-encrypted SSH password                       |
| port            | INTEGER | SSH port (default 22)                            |
| poll_interval   | INTEGER | Seconds between collections (default 1800)       |
| enabled         | BOOLEAN | Set to false to pause collection for this device |
| created_at      | DATETIME|                                                  |

### `snapshots` table

One row per successful config pull.

| Column          | Type    | Description                                      |
|-----------------|---------|--------------------------------------------------|
| id              | INTEGER | Primary key                                      |
| device_id       | INTEGER | FK → devices.id                                  |
| collected_at    | DATETIME| When the config was pulled                       |
| git_commit_hash | TEXT    | SHA of the Git commit for this snapshot          |
| lines_total     | INTEGER | Total lines in config                            |
| lines_changed   | INTEGER | Lines added + removed vs previous snapshot       |
| collection_time_ms | INTEGER | How long the SSH session took                 |

### `change_events` table

One row per snapshot that differed from its predecessor.

| Column          | Type    | Description                                      |
|-----------------|---------|--------------------------------------------------|
| id              | INTEGER | Primary key                                      |
| snapshot_id     | INTEGER | FK → snapshots.id                                |
| diff_text       | TEXT    | Full unified diff                                |
| severity        | TEXT    | `minor` (<10 lines), `moderate`, `major` (>50)  |
| alerted_at      | DATETIME| Null until alert is dispatched                   |
| alert_channel   | TEXT    | `email`, `slack`, or `both`                      |
| acknowledged_by | TEXT    | Username who acknowledged (null = unacknowledged)|
| acknowledged_at | DATETIME|                                                  |

---

## Quick start

### Prerequisites

- Python 3.11+
- Git
- SSH access to at least one network device
- (Optional) GNS3 or EVE-NG lab for testing without real hardware

### 1. Clone and install

```bash
git clone https://github.com/yourusername/netconfigguard.git
cd netconfigguard
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Set up environment

```bash
cp .env.example .env
```

Edit `.env` — the minimum required values:

```env
SECRET_KEY=change-me-to-a-random-string
DATABASE_URL=sqlite:///netconfigguard.db
CONFIG_REPO_PATH=./configs
ENCRYPTION_KEY=generate-with-python-scripts/gen_key.py
```

### 3. Initialize the database and Git repo

```bash
python manage.py init-db
python manage.py init-repo
```

### 4. Add your first device

```bash
python manage.py add-device \
  --hostname core-sw-01 \
  --ip 192.168.1.1 \
  --vendor cisco_ios \
  --username admin \
  --poll-interval 1800
```

You will be prompted for the SSH password — it is never stored in plain text.

### 5. Run a manual collection to test

```bash
python manage.py collect --device core-sw-01
```

Expected output:

```
[2025-06-08 10:14:02] Connecting to core-sw-01 (192.168.1.1)...
[2025-06-08 10:14:04] Config collected — 342 lines
[2025-06-08 10:14:04] Committed as a3f9b21
[2025-06-08 10:14:04] No changes detected (first snapshot)
```

### 6. Start the scheduler and web UI

```bash
python run.py
```

The web UI is available at `http://localhost:5000`.

---

## Configuration

All configuration lives in `.env`. Never commit this file.

### Core settings

| Variable            | Default              | Description                                   |
|---------------------|----------------------|-----------------------------------------------|
| `SECRET_KEY`        | —                    | Flask secret key — use a long random string   |
| `DATABASE_URL`      | `sqlite:///ncg.db`   | SQLAlchemy connection string                  |
| `CONFIG_REPO_PATH`  | `./configs`          | Path to the Git repository for config storage |
| `ENCRYPTION_KEY`    | —                    | Fernet key for encrypting device passwords    |
| `FLASK_ENV`         | `production`         | Set to `development` to enable debug mode     |
| `PORT`              | `5000`               | Web UI port                                   |

### Scheduler settings

| Variable                  | Default | Description                                      |
|---------------------------|---------|--------------------------------------------------|
| `SCHEDULER_MAX_WORKERS`   | `10`    | Max parallel SSH sessions                        |
| `SCHEDULER_MISFIRE_GRACE` | `300`   | Seconds a job can be late before being skipped   |
| `DEFAULT_POLL_INTERVAL`   | `1800`  | Default seconds between collections (30 min)     |

### Alert settings

| Variable             | Default | Description                                       |
|----------------------|---------|---------------------------------------------------|
| `ALERT_EMAIL_ENABLED`| `false` | Enable email alerts                               |
| `SMTP_HOST`          | —       | SMTP server hostname                              |
| `SMTP_PORT`          | `587`   | SMTP port                                         |
| `SMTP_USER`          | —       | SMTP username                                     |
| `SMTP_PASSWORD`      | —       | SMTP password                                     |
| `ALERT_FROM`         | —       | Sender address                                    |
| `ALERT_TO`           | —       | Recipient address (comma-separated for multiple)  |
| `SLACK_WEBHOOK_URL`  | —       | Slack incoming webhook URL                        |
| `ALERT_MIN_LINES`    | `1`     | Minimum changed lines to trigger an alert         |

---

## Usage

### CLI — manage.py commands

```bash
# Add a device
python manage.py add-device --hostname <name> --ip <ip> --vendor <vendor> --username <user>

# List all devices
python manage.py list-devices

# Disable/enable a device
python manage.py disable-device --hostname <name>
python manage.py enable-device  --hostname <name>

# Trigger a manual collection for one device
python manage.py collect --device <name>

# Trigger collection for all enabled devices
python manage.py collect --all

# View the last diff for a device
python manage.py show-diff --device <name>

# View diff between two specific snapshots
python manage.py show-diff --device <name> --snapshot-a <id> --snapshot-b <id>

# List unacknowledged change events
python manage.py list-changes --unacknowledged
```

### Generating an encryption key

```bash
python scripts/gen_key.py
# Outputs a Fernet key — paste it into .env as ENCRYPTION_KEY
```

---

## REST API reference

The API is served under `/api/v1`. All responses are JSON.

### Devices

#### `GET /api/v1/devices`

Returns all registered devices.

```json
[
  {
    "id": 1,
    "hostname": "core-sw-01",
    "ip_address": "192.168.1.1",
    "vendor": "cisco_ios",
    "poll_interval": 1800,
    "enabled": true,
    "last_collected_at": "2025-06-08T10:14:04Z",
    "snapshot_count": 48
  }
]
```

#### `POST /api/v1/devices`

Register a new device. Password is passed in the request body and immediately encrypted.

```json
{
  "hostname": "edge-router-01",
  "ip_address": "10.0.0.1",
  "vendor": "cisco_ios",
  "username": "admin",
  "password": "s3cr3t",
  "port": 22,
  "poll_interval": 900
}
```

#### `DELETE /api/v1/devices/<hostname>`

Remove a device. Does not delete its config history from Git.

---

### Snapshots

#### `GET /api/v1/devices/<hostname>/snapshots`

Returns snapshot history for a device, newest first.

```json
[
  {
    "id": 48,
    "collected_at": "2025-06-08T10:14:04Z",
    "git_commit_hash": "a3f9b21",
    "lines_total": 342,
    "lines_changed": 0,
    "collection_time_ms": 1823
  }
]
```

#### `GET /api/v1/devices/<hostname>/snapshots/<id>/config`

Returns the raw config text for a specific snapshot.

---

### Change events

#### `GET /api/v1/changes`

Returns change events. Supports query params: `?unacknowledged=true`, `?device=<hostname>`, `?severity=major`.

```json
[
  {
    "id": 12,
    "device": "core-sw-01",
    "snapshot_id": 47,
    "collected_at": "2025-06-08T09:44:01Z",
    "severity": "moderate",
    "lines_changed": 14,
    "diff_preview": "@@ -101,6 +101,8 @@\n+ip route 0.0.0.0 0.0.0.0 10.0.0.2\n+ip route 10.20.0.0...",
    "acknowledged": false
  }
]
```

#### `POST /api/v1/changes/<id>/acknowledge`

Mark a change event as acknowledged.

```json
{ "acknowledged_by": "sabry" }
```

---

## Web UI

The Flask UI provides:

- **Dashboard** — Summary of all devices, last collection time, and unacknowledged change count.
- **Device list** — Status, poll interval, last snapshot, total snapshots per device.
- **Snapshot history** — Per-device timeline of all backups with change indicators.
- **Diff viewer** — Side-by-side or unified diff between any two snapshots. Lines added
  highlighted green, removed highlighted red.
- **Change events** — Feed of all detected changes with severity badges and acknowledgement.
- **Device management** — Add, edit, enable/disable devices via forms (no CLI needed).

---

## Alerting

When the diff engine detects a change larger than `ALERT_MIN_LINES`, the alert engine
dispatches a notification within the same collection cycle.

### Email alert format

```
Subject: [NetConfigGuard] Config change detected on core-sw-01

Device:    core-sw-01 (192.168.1.1)
Detected:  2025-06-08 09:44:01 UTC
Severity:  moderate (14 lines changed)
Snapshot:  #47 (commit a3f9b21)

--- Diff ---
@@ -101,6 +101,8 @@
 ip route 192.168.10.0 255.255.255.0 Null0
+ip route 0.0.0.0 0.0.0.0 10.0.0.2
+ip route 10.20.0.0 255.255.0.0 10.0.0.2
 !
 line con 0

View full diff: http://localhost:5000/changes/12
```

### Slack alert format

The Slack message uses Block Kit with the device name, severity badge, and a code block
containing the first 20 lines of the diff. A "View in NetConfigGuard" button links to the
web UI.

---

## Supported vendors

Netmiko supports 80+ device types. The following are tested and documented in this project:

| Vendor           | Netmiko device type   | Config command              |
|------------------|-----------------------|-----------------------------|
| Cisco IOS        | `cisco_ios`           | `show running-config`       |
| Cisco IOS-XE     | `cisco_xe`            | `show running-config`       |
| Cisco IOS-XR     | `cisco_xr`            | `show running-config`       |
| Cisco NX-OS      | `cisco_nxos`          | `show running-config`       |
| Juniper JunOS    | `juniper_junos`       | `show configuration`        |
| Arista EOS       | `arista_eos`          | `show running-config`       |
| pfSense (Linux)  | `linux`               | `cat /cf/conf/config.xml`   |
| Generic Linux    | `linux`               | `iptables-save` + interfaces|

To add a new vendor, subclass `BaseCollector` in `collectors/base.py` and register it in
`collectors/__init__.py`. See `collectors/cisco_ios.py` as a reference.

---

## Development roadmap

### v0.1 — MVP (build this first)

- [x] Netmiko SSH collection for Cisco IOS
- [x] Git-based config store
- [x] Unified diff on each pull
- [x] Console output on change detected
- [x] SQLite database with devices + snapshots tables
- [ ] APScheduler polling loop
- [ ] Flask web UI (device list + snapshot history)
- [ ] Basic diff viewer in the UI

### v0.2 — Alerting & multi-vendor

- [ ] Email alerting via SMTP
- [ ] Slack webhook alerting
- [ ] Juniper JunOS support
- [ ] Arista EOS support
- [ ] Change severity classification
- [ ] Acknowledgement workflow in UI

### v0.3 — Hardening & scale

- [ ] AES password encryption
- [ ] Postgres support (DATABASE_URL swap)
- [ ] REST API with auth tokens
- [ ] Role-based UI access (admin vs read-only)
- [ ] Rate limiting on SSH sessions
- [ ] Docker Compose deployment

### v0.4 — Nice to have

- [ ] Config compliance checks (flag if ACL is missing, Telnet is enabled, etc.)
- [ ] Baseline comparison (compare current config to a "golden" template)
- [ ] Scheduled reports (weekly change summary email)
- [ ] Prometheus metrics endpoint

---

## Contributing

### Project structure

```
netconfigguard/
├── collectors/          # Vendor-specific SSH collectors
│   ├── base.py          # BaseCollector abstract class
│   ├── cisco_ios.py
│   └── juniper_junos.py
├── core/
│   ├── scheduler.py     # APScheduler setup
│   ├── diff_engine.py   # Config diffing logic
│   └── alert_engine.py  # Email + Slack dispatch
├── models/              # SQLAlchemy models
│   ├── device.py
│   ├── snapshot.py
│   └── change_event.py
├── web/                 # Flask application
│   ├── app.py
│   ├── api/             # REST API blueprints
│   └── templates/       # Jinja2 HTML templates
├── scripts/
│   └── gen_key.py       # Encryption key generator
├── manage.py            # CLI entry point
├── run.py               # Start scheduler + web UI
├── requirements.txt
└── .env.example
```

### Running tests

```bash
pytest tests/ -v
```

Tests use a GNS3 mock or the `FakeNetmiko` fixture in `tests/fixtures.py` — no real
devices needed to run the test suite.

### Code style

```bash
ruff check .
ruff format .
```

---

## License

MIT — free to use, modify, and include in your portfolio.
