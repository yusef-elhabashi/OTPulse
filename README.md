# OTPulse

**Industrial SCADA alarm intelligence and analytics.** OTPulse reads alarm logs from a SCADA system, finds alarm floods, chattering, standing and other problem patterns, links related events, and shows the evidence behind every result. It runs on one Windows computer and needs no cloud service.


## What it does

| Area | Functions |
|---|---|
| Import | CSV, Excel and JSON logs; column mapping; preview with rejected rows and reasons; duplicates are skipped |
| Alarm Center | Search, filters, full history of every alarm event, CSV export |
| Detection | Floods, chattering, standing, repeated and burst patterns, and your own threshold rules |
| Correlation | Related alarms by time, equipment, area and recurring order; potential root cause candidates |
| Analytics | Alarm performance figures, trends, equipment ranking, comparison of periods |
| Reports | PDF, Excel and CSV from the same calculations as the dashboard |
| Simulator | Ten repeatable scenarios of a fictional water treatment plant, always labelled as simulated |
| Security | Local accounts with three roles, Argon2id password hashes, audit trail, no default account |

OTPulse only analyses. It never writes to a plant, sends commands or suppresses alarms. A correlation is a hint about where to look, not a confirmed cause. Its figures do not establish conformity with ISA-18.2 or IEC 62682.

## Install and start on Windows 11

You need [Python 3.12](https://www.python.org/downloads/) and an internet connection for the first installation.

1. Copy or clone this folder to your computer.
2. Open the folder in PowerShell and install. This creates a `.venv` folder here and changes no global Python packages.

```powershell
.\install.cmd
```

3. Start OTPulse. The dashboard opens in your browser at <http://localhost:8501>.

```powershell
.\start-otpulse.cmd
```

4. On the first start, create the administrator account. There is no default account.
5. Select **Simulate a plant week**, or import a file from `sample_data`.

Press `Ctrl+C` in the console window to stop. Your data stays in `data\otpulse.db`.

If the port is taken, choose another one:

```powershell
.\start-otpulse.cmd --port 8511
```

## Command line

Run these in the project folder.

| Command | Purpose |
|---|---|
| `.venv\Scripts\python.exe -m otpulse import <file> --source <name>` | Import a log |
| `.venv\Scripts\python.exe -m otpulse simulate <scenario>` | Store a simulated scenario |
| `.venv\Scripts\python.exe -m otpulse sample <scenario> <out.csv>` | Write a simulated log |
| `.venv\Scripts\python.exe -m otpulse backup` | Back up the database |
| `.venv\Scripts\python.exe -m otpulse restore <file>` | Restore a backup; stop OTPulse first |

Commands that work directly on the database are for the person who administers this computer. They do not ask for an OTPulse password.

## Documentation

| Document | Content |
|---|---|
| [Project overview](docs/PROJECT_OVERVIEW.md) | Purpose, architecture, algorithms, limits |
| [Demonstration guide](docs/DEMONSTRATION_GUIDE.md) | A guided tour and how to rebuild the videos |
| [Detection logic](docs/DETECTION_LOGIC.md) | Every rule, threshold and formula |
| [Security](docs/SECURITY.md) | Accounts, roles, data protection |
| [Scenario results](docs/SCENARIO_RESULTS.md) | Expected and detected results of all scenarios |
| [Audit report](docs/FINAL_AUDIT_REPORT.md) | Defects found and fixed |
| [Contributing](CONTRIBUTING.md) | Development setup and rules |

## License

[MIT](LICENSE)
