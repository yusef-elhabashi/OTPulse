# Test report

Measured on 30 December 2026 on Windows 11 with Python 3.12.10 and Microsoft Edge, on a computer with a 12th generation Intel Core i5-12450HX and 16 GB of memory. **All data is simulated.** No real plant log was available, so nothing here shows how OTPulse performs on a real plant. See [Validation with a real log](REAL_LOG_VALIDATION.md).

## Automated tests

| Group | Tests | Result |
|---|---:|---|
| Unit | 225 | All passed |
| Integration | 275 | All passed |
| Browser, Microsoft Edge | 23 | All passed |
| Performance guard, run alone | 1 | Passed |

No test is skipped or expected to fail. Ruff reports nothing. The commands are in [Contributing](../CONTRIBUTING.md#before-you-propose-a-change).

The tests for the detection, first-out and candidate rules were checked themselves: 23 deliberate defects were put into the code one at a time, and each of them made at least one test fail.

## Scenarios

All eleven scenarios give the expected result. Details are in [Scenario results](SCENARIO_RESULTS.md). Two runs with the same seed give byte-identical files.

## Many seeds

The sample files use seed 42. `scripts/validate_seeds.py` repeats the check of the potential root cause candidates with other seeds. The table shows the number of **wrong** results, before and after the second round of fixes. Seeds 1 to 200 were used to develop the rules. Seeds 201 to 1000 were kept back and run once, after the rules were final.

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

No false candidate is left. In five of the 10,400 runs that were kept back, the incident is found but another alarm is named first:

| Scenario | Seed | What is wrong |
|---|---:|---|
| SC-07 | 337, 775 | FT-101.PV LO is named instead of V-101.POS DEV |
| SC-09 | 608 | P-101.SEAL LEAK, an everyday alarm shortly before the trip, leads the incident |
| SC-10 | 263 | M-101.WIND HI leads the incident in the same way |
| SC-10 | 836 | P-101.SEAL LEAK leads the incident in the same way |

These were not used to change the rules, because the kept back seeds would then prove nothing any more.

## Performance

Medians and single runs of `scripts/measure_performance.py`. The full numbers are in `docs/performance_results.json`.

| Plant weeks | Records | Alarm events | Preview | Import and analysis | Analysis alone | PDF | Excel | Peak memory at import | Database |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1,485 | 522 | 0.05 s | 0.2 s | 0.02 s | 0.2 s | 0.4 s | 208 MB | 1 MB |
| 10 | 14,980 | 5,263 | 0.47 s | 2.5 s | 0.25 s | 0.4 s | 1.7 s | 279 MB | 9 MB |
| 50 | 75,099 | 26,386 | 2.62 s | 13.9 s | 1.35 s | 1.5 s | 7.5 s | 807 MB | 46 MB |
| 100 | 150,355 | 52,824 | 5.03 s | 29.5 s | 2.89 s | 2.9 s | 15.1 s | 1,466 MB | 92 MB |

Seconds from a click until a dashboard page has finished drawing, with all data selected:

| Plant weeks | Alarm Center | Event Timeline | Equipment | Intelligence Center | Analytics | Overview |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 0.17 | 0.20 | 0.31 | 0.44 | 0.29 | 0.24 |
| 10 | 0.19 | 0.21 | 0.29 | 0.46 | 0.25 | 0.24 |
| 50 | 0.18 | 0.21 | 0.35 | 0.51 | 0.25 | 0.31 |
| 100 | 0.19 | 0.22 | 0.31 | 0.53 | 0.26 | 0.40 |

### Compared with the code before the fixes

Old and new code in turn on this computer, five runs each, median, 10 plant weeks:

| Step | Before both rounds | Now |
|---|---:|---:|
| Preview | 0.505 s | 0.477 s |
| Import and analysis | 2.547 s | 2.528 s |
| Analysis alone | 0.260 s | 0.254 s |

The measurement of 20 December (`docs/performance_before_fixes.json`) is slower by up to a factor of three, because the computer was in another state. Only runs made in turn can be compared.

## Files and secrets

All files under version control were searched for private keys, access tokens, e-mail addresses and paths of user folders. Nothing was found. The passwords in the tests belong to temporary accounts that exist only during a test. Databases, logs, exports and backups are excluded by `.gitignore`.

## Not covered

- Real plant data, and with it the accuracy of the first-out, the ranking and the thresholds
- OPC UA against a real PLC
- Other browsers than Microsoft Edge, and other systems than Windows 11
