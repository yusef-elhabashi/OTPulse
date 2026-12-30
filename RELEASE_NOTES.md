# Release notes

## Unreleased

### Changed

- A flood names its first-out: the first alarm that is neither chattering nor standing. It must come before the flood threshold is reached, or start a flood of its own. Otherwise the finding says that there is none, and lists the first other alarm separately. It also counts different alarms, activations without chattering alarms, and each alarm once per window (Settings, Detection)
- Standing alarms are classified as operational, maintenance or suppressed, or unknown. The classification comes only from new optional import columns: suppressed, bypassed, maintenance, out of service
- Potential root cause candidates need at least 3 alarms on related equipment or in a repeated sequence, and must stand out from the unrelated alarms around them. They are ranked by strength and number of alarms. The limits are under Settings, Correlation
- A candidate must be more than a coincidence: it starts a recurring sequence, or chance would produce such a group less than once in 100 weeks at the rate at which alarms arrive. Each candidate says why it is named
- When a later alarm of the group starts a recurring sequence and explains the group better, it leads the candidate. The earlier alarm stays in the evidence, marked as such
- Time groups stay within one area, and no group holds more than 10 alarms
- Every correlation says how it was grouped
- New scenario: standing alarm under maintenance

### Before and after

Every number is simulated: eleven scenarios, seed 42. Each cell reads "before → after". Equipment, area, time and sequence are the numbers of correlations by method.

| ID | Detections | Equipment | Area | Time | Sequence | Candidates | Incident rank | First alarm of the top candidate | Alarm named first in each flood |
|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| SC-01 | 0 → 0 | 2 → 2 | 0 → 0 | 0 → 0 | 0 → 0 | 2 → 0 | no incident | P-101.SUCT LO → none | no flood |
| SC-02 | 1 → 1 | 6 → 6 | 1 → 1 | 0 → 0 | 1 → 1 | 5 → 1 | 5 → 1 | P-101.SUCT LO → P-101.SUCT LO | no flood |
| SC-03 | 1 → 1 | 1 → 1 | 1 → 1 | 0 → 1 | 0 → 0 | 0 → 0 | no incident | none → none | no flood |
| SC-04 | 7 → 7 | 12 → 12 | 6 → 7 | 4 → 4 | 0 → 0 | 6 → 0 | no incident | P-101.SUCT LO → none | T-301.LVL LO → T-301.LVL LO |
| SC-05 | 4 → 4 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 | no incident | none → none | T-301.LVL HI → none; T-301.LVL HI → none |
| SC-06 | 1 → 1 | 2 → 2 | 1 → 1 | 0 → 0 | 0 → 0 | 1 → 0 | no incident | V-201.POS DEV → none | no flood |
| SC-07 | 0 → 0 | 3 → 3 | 3 → 3 | 0 → 1 | 1 → 1 | 3 → 3 | 1 → 1 | V-101.POS DEV → V-101.POS DEV | no flood |
| SC-08 | 2 → 2 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 | no incident | none → none | no flood |
| SC-09 | 3 → 3 | 7 → 7 | 3 → 3 | 0 → 1 | 1 → 1 | 5 → 1 | 4 → 1 | P-101.SUCT LO → P-101.SUCT LO | P-101.SUCT LO → P-101.SUCT LO |
| SC-10 | 23 → 23 | 34 → 34 | 13 → 14 | 9 → 6 | 0 → 0 | 18 → 1 | 10 → 1 | P-101.SUCT LO → P-101.SUCT LO | T-301.LVL HI → V-301.POS DEV; P-102.SUCT LO → P-102.SUCT LO; PT-401.PV LO → none; P-101.SUCT LO → P-101.SUCT LO |
| SC-11 | new → 3 | new → 0 | new → 0 | new → 0 | new → 0 | new → 0 | no incident | new → none | no flood |

- No detection changed: type, subject, start and end are the same in all ten earlier scenarios. SC-11 is new
- The incident rank is the place of the candidate that holds every alarm of the incident. Before, candidates were listed by strength alone
- Both floods in SC-05 and the one of 10 January in SC-10 were caused by one chattering alarm alone, so they have no first-out. P-101.VIB HI came 602 s and V-201.TRAVEL TMO 750 s after the start, long after the threshold was reached. They are listed as first other alarm
- In SC-03 the strength of the five-alarm equipment group is 0.443, and that of the six-alarm area group is 0.379. An earlier report mixed up the two

`docs/baseline_before_fixes.json` holds the state before and says how it was recovered. `scripts/compare_baseline.py` prints this table again. `docs/baseline_round2.json` holds the state between the first and the second round of fixes.

### Known behaviour with other seeds

Wrong candidates in simulated data, before and after the second round of fixes. Seeds 201 to 1000 were kept back until the rules were final:

| Scenario | Seeds 1 to 200 | Seeds 201 to 1000 |
|---|---:|---:|
| SC-01 Normal operation | 0 → 0 | 0 → 0 |
| SC-02 Pump failure | 2 → 0 | 0 → 0 |
| SC-03 Motor overload | 0 → 0 | 0 → 0 |
| SC-04 Alarm flood | 5 → 0 | 12 → 0 |
| SC-05 Chattering alarm | 0 → 0 | 0 → 0 |
| SC-06 High temperature | 2 → 0 | 7 → 0 |
| SC-07 Low flow | 0 → 0 | 2 → 2 |
| SC-08 Standing alarm | 0 → 0 | 0 → 0 |
| SC-09 Related events | 0 → 0 | 2 → 1 |
| SC-10 Plant week | 1 → 0 | 2 → 2 |
| SC-11 Maintenance | 0 → 0 | 0 → 0 |
| Calm day, 5 alarms per hour | 1 → 0 | 4 → 0 |
| Calm day, 10 alarms per hour | 12 → 0 | 26 → 0 |
| **All** | **23 → 0** of 2,600 | **55 → 5** of 10,400 |

No false candidate is left. In 5 of the 10,400 runs that were kept back, the incident is found but another alarm is named first. The [test report](docs/FINAL_TEST_REPORT.md#many-seeds) lists them.

### Performance

Old and new code in turn on one computer, five runs each, median, 10 simulated plant weeks (14,980 records):

| Step | Before both rounds | Now |
|---|---:|---:|
| Preview | 0.505 s | 0.477 s |
| Import and analysis | 2.547 s | 2.528 s |
| Analysis alone | 0.260 s | 0.254 s |

The first round of fixes had made the import about 6 % and the preview about 9 % slower, and used 126 MB more memory at 100 weeks. The second round removed this. The [test report](docs/FINAL_TEST_REPORT.md#performance) has the full measurement.

### Fixed

- Links to a test report, a narration script and screenshots that did not exist. A test now checks every link

### When you upgrade

- Run the analysis again: older results do not say why a candidate was named
- The database gets eight new columns. A backup is made first
- Stored results stay as they are until you run the analysis again
- Alarms that are already stored keep the classification "unknown". Importing the same file again does not add the new columns to them, because its records are skipped as duplicates. Import it as a new data source instead

## 1.0.0

First release.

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
