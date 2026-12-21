# Release notes

## 1.0.0

First release. Not yet published.

### Functions

- Import of CSV, Excel and JSON alarm logs with mapping, preview and reasons for rejected rows
- Alarm events with full state history, search, filters and export
- Detection of floods, chattering, standing, repeated and burst alarms, and custom threshold rules
- Correlation by time, equipment, area and recurring order, with potential root cause candidates
- Performance figures, trends, equipment ranking and comparison of periods
- PDF, Excel and CSV reports
- Simulator with ten scenarios, run at once or live
- Accounts with three roles, audit trail, backups
- Optional OPC UA adapter that only reads

### Fixed during the final audit

- The Event Timeline and the Intelligence Center could not be shown
- Logs with a state column and an acknowledge time lost their clears
- Equipment that named each other as parent could block the database on the next edit
- Bursts were reported when the different alarms did not occur within one window
- Signing out left the dashboard visible in the old browser tab
- Starting a live simulation jumped to another tab and hid its controls
- Numbers with thousands separators were misread or dropped

The complete list is in the [audit report](docs/FINAL_AUDIT_REPORT.md).

### Known limits

See [Project overview](docs/PROJECT_OVERVIEW.md#known-limitations).
