# OTPulse

Alarm log analytics for SCADA systems. Give it an export from an alarm system and it shows which alarms deserve attention, which ones are noise, and which ones keep arriving together.

Everything stays on one Windows computer: no cloud service, no connection to the plant. OTPulse reads logs. It never writes to a plant, sends a command or suppresses an alarm.

![Overview page with simulated data](docs/overview.png)

## What a session leaves you with

- **Findings with their evidence.** Each detected pattern stores the alarms behind it and the thresholds it was judged by, so a finding still explains itself after you change the settings later.
- **Correlation groups.** Alarms that share equipment, area, time or a recurring order are grouped, with potential root cause candidates marked as hints. A candidate is named only when it starts a recurring sequence or is too unlikely for a coincidence, and it says which. Correlation says which alarms belong together, not why.
- **Performance figures.** Alarm counts and rates, equipment rankings, trends and comparisons between periods, computed once and reused by both the dashboard and the reports.
- **Exports.** PDF, Excel and CSV that repeat the dashboard's own calculations instead of re-deriving them.

## A session, step by step

1. **Import.** CSV, Excel or JSON, with column mapping and a preview. Rejected rows are listed with the reason; duplicates are skipped rather than counted twice.
2. **Detect.** The detection layer evaluates the imported period against the pattern rules below and against any threshold rules you defined.
3. **Correlate.** Related events are grouped and ordered, so a sequence reads as one story instead of a wall of rows.
4. **Report.** The same figures, exported.

## The patterns it looks for

| Pattern | Default rule |
|---|---|
| Alarm flood | 10 alarms activating within 10 minutes; ends when the window holds fewer than 5. Names the first-out alarm, or says that chattering alone caused the flood |
| Chattering | 3 activations of one alarm within 60 seconds, each with a recorded clear between them |
| Standing | One event active for 24 hours or longer; alarms still open are judged at the end of the data. Classified as operational, or maintenance or suppressed, only when the log says so |
| Repeated | 5 occurrences of one alarm within 60 minutes |
| Burst | 6 activations of at least 4 different alarms in the same 60 second window |
| Threshold | A limit you set on count, alarms active at once, duration or acknowledgement time |

Windows include both ends, and overlapping windows that meet the same rule merge into a single finding. Floods can be evaluated per area. A finding's severity is the most urgent priority among its alarms.

## First run on Windows 11

You need Python 3.12 and an internet connection for the first installation.

```powershell
.\install.cmd
.\start-otpulse.cmd
```

The dashboard opens at <http://localhost:8501>. On the first start you create the administrator account: there is no default account and no default password. Then either select **Simulate a plant week**, or import a file from `sample_data`. Your data stays in `data\otpulse.db`.

If the port is taken, choose another one:

```powershell
.\start-otpulse.cmd --port 8511
```

Accounts have three roles: administrator, engineer and viewer. Passwords are stored as Argon2id hashes, and a role change, a password change or a deactivation ends that account's sessions at once.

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

## What it does not claim

- It does not establish conformity with ISA-18.2 or IEC 62682. The figures help you judge an alarm system; they do not certify it.
- A correlation is a hint about where to look, not a confirmed cause.
- The eleven plant scenarios are simulated, and so is every number, screenshot and sample file here. They are labelled as simulated wherever they appear.
- It has not been checked with a real plant log. [Here is how to do that](docs/REAL_LOG_VALIDATION.md).

## Documentation

| Document | Content |
|---|---|
| [Project overview](docs/PROJECT_OVERVIEW.md) | Purpose, architecture, algorithms, limits |
| [Detection logic](docs/DETECTION_LOGIC.md) | Every rule, threshold and formula |
| [Demonstration guide](docs/DEMONSTRATION_GUIDE.md) | A guided tour and how to rebuild the videos |
| [Security](docs/SECURITY.md) | Accounts, roles, data protection |
| [Scenario results](docs/SCENARIO_RESULTS.md) | Expected and detected results of all scenarios |
| [Test report](docs/FINAL_TEST_REPORT.md) | Tests, many seeds and performance measurements |
| [Validation with a real log](docs/REAL_LOG_VALIDATION.md) | What is needed to check OTPulse on a real plant |
| [Audit report](docs/FINAL_AUDIT_REPORT.md) | Defects found and fixed |
| [Release notes](RELEASE_NOTES.md) | Changes, with results before and after |
| [Contributing](CONTRIBUTING.md) | Development setup, tests and rules |

## License

[MIT](LICENSE)
