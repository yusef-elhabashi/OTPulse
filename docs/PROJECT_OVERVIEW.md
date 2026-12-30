# Project overview

## Purpose

OTPulse helps engineers review how well the alarms of a plant work. It reads the alarm log of a SCADA system, finds problem patterns, links related events and explains each result with the events that support it.

## Industrial problem

Alarms exist to make an operator act. This fails when

- so many alarms arrive together that nobody can read them (alarm flood),
- one alarm switches on and off every few seconds (chattering),
- an alarm stays active for days until nobody notices it (standing),
- several alarms describe one upset, and it is unclear which came first.

The log contains the information, but a list of thousands of rows does not show it.

## Architecture

```mermaid
flowchart LR
  F[CSV, Excel, JSON logs] --> I[Ingestion<br>map, check, convert to UTC]
  S[Plant simulator] --> A
  O[OPC UA adapter<br>optional, reads only] --> A
  I --> A[Alarm events<br>state machine]
  A --> D[(SQLite)]
  D --> X[Detection and correlation]
  X --> D
  D --> K[Analytics]
  K --> U[Dashboard, nine pages]
  K --> R[PDF, Excel, CSV reports]
```

- `otpulse.application` is the only entry point for the dashboard and the command line. It checks permissions and writes the audit trail.
- Algorithms are pure functions. They get events and thresholds and return findings, so they can be tested without a database.
- Imported, simulated and OPC UA data are kept in separate data sources and are never mixed.
- "Now" is the end of the data, not today. An old log gives the same result every time.

## Technology

| Part | Used |
|---|---|
| Language | Python 3.12 |
| Dashboard | Streamlit on Uvicorn and Starlette, Plotly |
| Data | SQLite, SQLAlchemy, Alembic, pandas, NumPy |
| Files | openpyxl, defusedxml, ReportLab |
| Security | Argon2id (argon2-cffi), server-side sessions |
| Optional | asyncua for OPC UA |
| Tests | pytest, Playwright with Microsoft Edge, Ruff |

All packages are pinned with hashes in `requirements`.

## Functions

Import with preview, alarm history, event timeline, detection, correlation, equipment ranking, performance figures, reports, simulator, accounts with roles, audit trail, backups. See the [README](../README.md) for the list by page.

## Algorithms

| Pattern | Default rule |
|---|---|
| Alarm flood | Starts at 10 activations in 10 minutes, ends below 5 |
| Chattering | 3 activations of one alarm in 60 seconds, with a clear in between |
| Standing | Active for 24 hours without a break |
| Repeated | 5 returns in 60 minutes; activations within 60 seconds count once |
| Burst | 6 activations of at least 4 different alarms in 60 seconds |
| Threshold rule | Limits that engineers define |

Correlation groups alarms by closeness in time, shared equipment, shared area and recurring order. The strength from 0 to 1 is a weighted sum, not a probability. A potential root cause candidate needs several alarms on related equipment or in a repeated sequence, and must be more than a coincidence at the rate at which alarms arrive. Candidates are ranked by strength and number of alarms. Details are in [Detection logic](DETECTION_LOGIC.md).

## Testing methodology

1. **Unit tests** check each algorithm with positive, negative and boundary cases.
2. **Integration tests** use a real SQLite file for imports, permissions, reports, migrations and parallel access.
3. **Browser tests** drive the running application in Microsoft Edge and compare its figures with SQL queries on the database file.
4. **Scenario validation** imports eleven simulated logs and compares the findings with what is expected: detections, the first-out of every flood, the classification of standing alarms, and the top-ranked candidate, or that there is none.
5. **Many seeds:** the candidates are checked on 1,000 variants of every scenario. 800 of them were kept back until the rules were final.
6. **Measurements** cover growing datasets up to 100 simulated plant weeks.

Results are in the [test report](FINAL_TEST_REPORT.md).

## Practical applications

- Finding the few alarms that cause most of the load, before an alarm rationalization
- Reviewing an upset after the fact: what came first, what followed
- Comparing alarm load before and after a change
- Training: simulated scenarios show what each pattern looks like

## Known limitations

- It analyses logs after the fact. It is not a live alarm display and not a safety system.
- The detection thresholds are rules of thumb. Tune them to your plant.
- It was tested with simulated data only. No real plant log was available. [How to check it with one](REAL_LOG_VALIDATION.md).
- A standing alarm can be told apart from a suppressed one only when the log contains that information. OTPulse does not detect a failed sensor.
- One computer with SQLite. Several people can use it through the browser, but only one process may serve the database.
- The server listens on this computer only. Use in a network needs a reverse proxy with TLS.
- OPC UA supports unencrypted connections only and reads values on request. It was tested against a test server, not a real PLC.
- Tested on Windows 11 with Python 3.12 and Microsoft Edge.
