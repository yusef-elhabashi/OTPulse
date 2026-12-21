# Sample data

**Every file here is simulated.** The plant is a fictional water treatment plant, and nothing describes a real incident. The column `Data Origin` says `SIMULATED` in every row.

Each file is the log of one scenario with seed 42, starting on 5 January 2026 (UTC). [Scenario results](../docs/SCENARIO_RESULTS.md) describes what each contains and what OTPulse finds in it.

To import one, open **Data Imports**, choose the file and follow the steps. Name the data source so that it is recognisable as simulated, for example "Simulated sample: Pump failure": files are labelled as imported, not as simulated.

To create your own:

```powershell
.venv\Scripts\python.exe -m otpulse sample pump_failure my_log.csv --seed 7
```
