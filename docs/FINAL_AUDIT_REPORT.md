# Final audit report

OTPulse 1.0.0, audited on 20 December 2026 on Windows 11 with Python 3.12.10 and Microsoft Edge.

## Result

| Severity | Found | Fixed | Open |
|---|---:|---:|---:|
| Critical | 2 | 2 | 0 |
| High | 5 | 5 | 0 |
| Medium | 7 | 7 | 0 |
| Low | 11 | 11 | 0 |

Six further limits are accepted and listed [below](#accepted-limits).

The design is sound: algorithms are separate from storage and display, permissions are checked in one place, and results keep their evidence. The main weakness was that the dashboard had no tests. Two of its nine pages crashed, and nothing had noticed.

## What was reviewed

| Area | How |
|---|---|
| Ingestion, alarm events, detection, correlation, analytics | Code review; tests with positive, negative and boundary cases |
| Database, migrations, backup | Tests on real SQLite files; migration check |
| Dashboard | All nine pages operated in Edge; figures compared with SQL queries |
| Reports | PDF, Excel and CSV created, opened and compared |
| Accounts and security | Code review; tests for roles, lockout, sessions, hosts and cross-site forms |
| Simulator | Ten scenarios with fixed seeds |
| Installation | `install.cmd` run in a fresh copy, in a folder with a space in its name |
| Performance | Datasets from 1 to 100 simulated plant weeks |

## Critical and high

### OTP-01 Two pages crashed (Critical, fixed)

- **Module:** `ui/components/charts.py`
- **Description:** Event Timeline and Intelligence Center showed an error instead of their content. A chart setting was passed twice.
- **Reproduce:** Open Event Timeline with any data: `TypeError: update_layout() got multiple values for keyword argument 'barcornerradius'`.
- **Correction:** Pass the setting once. Covered by unit and browser tests.

### OTP-02 Circular equipment blocked the database (Critical, fixed)

- **Module:** `alarms/assets.py`, `application.py`
- **Description:** A log in which two assets name each other as parent was stored. Editing such equipment then never finished, and kept the write lock, so no other change was possible.
- **Reproduce:** Import a file where A has parent B and B has parent A. Then edit A.
- **Correction:** Loops are refused during import, and the search for ancestors stops at assets it has already seen.

### OTP-03 False bursts (High, fixed)

- **Module:** `detection/findings.py`, `detection/burst.py`
- **Description:** A burst needs several different alarms in one window. The different alarms were counted over the whole episode, so one chattering alarm with a few others nearby was reported as a burst.
- **Reproduce:** One alarm activates every 10 s for minutes, with three other alarms far apart.
- **Correction:** Both conditions must hold in the same window.

### OTP-04 Clears imported as new alarms (High, fixed)

- **Module:** `ingestion/normalizer.py`
- **Description:** In a log with a state column and an acknowledge time, rows with the state CLEARED became activations. Alarm counts were too high and durations were missing.
- **Reproduce:** Import a file with the columns Timestamp, Tag, State and Ack time.
- **Correction:** A state column decides what a row means.

### OTP-05 Live simulation hid its own controls (High, fixed)

- **Module:** `ui/shell.py`
- **Description:** Starting a live simulation sent Settings back to its first tab. Pause and Stop were out of sight.
- **Reproduce:** Settings, Simulator, Start live.
- **Correction:** The page structure no longer changes when a simulation starts. Covered by a browser test.

### OTP-06 Overview unusable with a long history (High, fixed)

- **Module:** `ui/components/charts.py`
- **Description:** With "All data", the Overview took 12.7 s for 50 plant weeks, and more than 45 s for 100. Flood markers were added one by one, which Plotly does in quadratic time.
- **Reproduce:** Import 50 simulated plant weeks, choose "All data", open Overview.
- **Correction:** All markers are added in one step. Drawing 200 floods fell from 11.8 s to 0.2 s. Covered by a test. Current page times are in the [test report](FINAL_TEST_REPORT.md#performance).

### OTP-07 Import time grew too fast (High, fixed)

- **Module:** `alarms/store.py`, `intelligence/service.py`
- **Description:** Reading back the ids of new events took quadratic time. Five times as many rows needed nine times as long.
- **Reproduce:** Import 75,099 rows: 49.5 s, of which most was spent in one insert.
- **Correction:** Rows are inserted in blocks of 1,000. Current import times are in the [test report](FINAL_TEST_REPORT.md#performance).

## Medium

| ID | Module | Problem and how to reproduce it | Correction |
|---|---|---|---|
| OTP-08 | `ui/shell.py` | Sign out opened a second browser tab. The dashboard with alarm data stayed visible in the first one | The link stays in the same tab. Browser test |
| OTP-09 | `ingestion/service.py` | A data source name with more than 120 characters ended in an unhandled database error | Checked first, with a clear message. Test |
| OTP-10 | `ingestion/normalizer.py` | Values such as `1,234.5` were misread or dropped | Separators are recognised; ambiguous numbers give a warning. Test |
| OTP-11 | `ui/server.py` | With the port in use, OTPulse reported that it was running, and would open the other program's page | The port is checked first; clear message and exit code 1 |
| OTP-12 | `ui/pages/timeline.py` | The search for the busiest window compared every start with every event | Binary search. Test |
| OTP-13 | Documentation | README was a stub; three documents that the code refers to did not exist; no sample data and no start scripts | Written. Installation tested in a fresh copy |
| OTP-14 | Tests | The dashboard had no tests (0 % coverage) | Unit, web and browser tests added |

## Low

| ID | Module | Problem | Correction |
|---|---|---|---|
| OTP-15 | `alarms/assets.py` | An unused area "UNASSIGNED" appeared after some imports | Created only when needed. Test |
| OTP-16 | `ui/shell.py` | A custom period was carried over to another data source with other dates | Kept for each source. Not covered by its own test |
| OTP-17 | `tests/integration/test_opcua.py` | OPC UA tests failed on a busy computer | Longer wait for the test server |
| OTP-18 | `db/backup.py` | Backups left `-wal` and `-shm` files behind | Single file. Test |
| OTP-19 | `cli.py` | `sample --start` with an invalid date showed a traceback | Message and exit code 2. Test |
| OTP-20 | `ui/components/tables.py` | Durations had six decimals; import previews showed microseconds | Formatted |
| OTP-21 | `ui/components/charts.py` | Short activations were almost invisible in the timeline; flood markers sat at the start of the hour instead of at the flood | Outline removed; exact position |
| OTP-22 | `ui/pages/reports.py` | A finished report could still be downloaded after choosing other data | Offered only for the data it was made from. Browser test |
| OTP-23 | `ui/assets/style.css` | "Intelligence Center" was cut off in the navigation; lists were indented wrongly | Layout corrected |
| OTP-24 | `correlation/engine.py`, `ui/pages/settings.py` | Wording such as "1 related alarms" and "1 minutes" | Corrected |
| OTP-25 | `tests/e2e/live_app.py` | Three lint errors | Corrected |

## Accepted limits

| Limit | Assessment |
|---|---|
| Sign-out is a link (GET) | Low risk: the cookie is SameSite=Strict |
| The password change form has no lockout | Low risk: it needs a signed-in session, and failures are in the audit trail |
| An import overwrites changes made by hand to the parent of an asset, if the file names another parent | The log is treated as the newer information |
| If OTPulse is killed during a live simulation, its import entry has no end time | The stored events are complete and consistent |
| OPC UA supports only unencrypted connections | The adapter is optional and reads only |
| No validation with real plant data | None was available. All results come from simulated data |

In the browser console, harmless 404 messages for `/_stcore/health` and `/_stcore/host-config` can appear below a page address. Streamlit then uses the correct address.

## Secrets and data

Tracked and new files were searched for passwords, keys, tokens, e-mail addresses and local user paths. The result is in the [test report](FINAL_TEST_REPORT.md#files-and-secrets).
