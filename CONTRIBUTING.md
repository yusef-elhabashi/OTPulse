# Contributing

## Set up

OTPulse needs Python 3.12 on Windows 11. From the project folder:

```powershell
py -3.12 -m venv .venv
```

```powershell
.venv\Scripts\python.exe -m pip install --require-hashes -r requirements\dev.txt
```

```powershell
.venv\Scripts\python.exe -m pip install --no-deps -e .
```

## Before you propose a change

| Check | Command |
|---|---|
| Lint | `.venv\Scripts\ruff.exe check .` |
| Format | `.venv\Scripts\ruff.exe format .` |
| Unit and integration tests | `.venv\Scripts\python.exe -m pytest tests\unit tests\integration -n 4` |
| Browser tests (Microsoft Edge) | `.venv\Scripts\python.exe -m pytest tests\e2e -n 2 --dist loadfile` |
| Performance guard, run alone | `.venv\Scripts\python.exe -m pytest -m performance` |
| Scenarios | `.venv\Scripts\python.exe scripts\validate_scenarios.py` |
| Candidates on 200 variants of every scenario | `.venv\Scripts\python.exe scripts\validate_seeds.py` |
| Detections against an earlier state | `.venv\Scripts\python.exe scripts\compare_baseline.py docs\baseline_round2.json` |

A bug fix needs a test that fails without the fix.

## Rules

- **OTPulse only reads.** No function may write to a plant, send commands or suppress alarms. A test checks the OPC UA adapter for this.
- **Every result needs evidence.** A detection or correlation stores the events, measurements and thresholds that led to it.
- **Never call a correlation a cause.** Use "potential root cause candidate".
- **No invented figures.** When data is missing, show "Insufficient Data".
- **Simulated data stays labelled** as simulated, in the dashboard, reports and files.
- **Permissions are checked in `otpulse.application`,** not only in the dashboard.
- **Never commit** databases, logs, real plant data, passwords or `.env` files.

## Structure

| Folder | Content |
|---|---|
| `src/otpulse/domain` | Enumerations and records without dependencies |
| `src/otpulse/ingestion`, `alarms` | Reading files; events and their state machine |
| `src/otpulse/detection`, `correlation`, `intelligence` | Algorithms and stored analysis runs |
| `src/otpulse/analytics`, `reporting` | Figures, trends and report files |
| `src/otpulse/simulator`, `connectivity` | Simulated plant; optional OPC UA |
| `src/otpulse/security`, `system`, `db` | Accounts, settings, database |
| `src/otpulse/application.py` | The only entry point for the dashboard and the command line |
| `src/otpulse/ui` | Web server and Streamlit dashboard |

## Database changes

Change the models, then create a migration and review it:

```powershell
.venv\Scripts\python.exe scripts\new_migration.py "what changes"
```

A test fails when models and migrations differ.
