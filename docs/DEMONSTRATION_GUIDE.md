# Demonstration guide

A tour of about ten minutes. All data is simulated. Say so at the beginning.

## Prepare

Install and start OTPulse as described in the [README](../README.md), and create the administrator account. To keep the demonstration apart from your own data, start it on an empty folder. Run both commands in the same PowerShell window:

```powershell
$env:OTPULSE_HOME = "$env:TEMP\otpulse-demo"
```

```powershell
.\start-otpulse.cmd --port 8511
```

## Tour

| Step | Do this | Point out |
|---|---|---|
| 1 | On the empty Overview, select **Simulate a plant week** | The amber "Simulated data" label stays visible everywhere |
| 2 | **Overview** | 522 alarm events, four floods. Every figure comes from the database |
| 3 | **Alarm Center:** search `P-101`, set Priority to Critical, tick a row | Each state transition with time, operator and import number |
| 4 | **Event Timeline** | Opens at the busiest six hours. The T-301 lane shows chattering |
| 5 | **Data Imports:** upload `sample_data\simulated_pump_failure.csv` | Nothing is stored before the check. Name the source "Simulated sample: Pump failure", because an imported file is labelled as imported |
| 6 | **Settings, Simulator:** scenario Alarm flood, live speed 1800, **Start live**, then open **Overview** | The page follows the simulation without a click |
| 7 | **Intelligence Center, Alarm floods** | Measured values next to the thresholds. The first-out leads the list of events, even when a chattering alarm started earlier. The flood of 10 January has none, because chattering alone caused it |
| 8 | Choose the pump failure source in the top bar, then **Event correlation**, **Potential root cause candidate** | One candidate: low suction pressure came first in the pump trip. It is a place to start looking, not a confirmed cause |
| 9 | Choose the plant week, then **Equipment, Comparison** and **Analytics** | Ranking, trends, time of day. "Insufficient Data" instead of estimates |
| 10 | **Reports:** create a PDF and open it | The same figures as the Overview |
| 11 | Stop with `Ctrl+C`, start again | Data, settings and the open session are still there |

## Questions that usually come up

**Does it connect to a PLC?** Only through the optional OPC UA adapter, which reads values on request. It cannot write.

**Is the first alarm the cause?** Not necessarily. OTPulse shows order, distance in time and shared equipment. The judgement stays with the engineer.

**Was it used on a real plant?** No. All results in this project come from simulated data.

## Scenarios

`sample_data` holds one file per scenario. [Scenario results](SCENARIO_RESULTS.md) lists equipment, initial conditions, expected and detected findings and evidence for each. To check them again:

```powershell
.venv\Scripts\python.exe scripts\validate_scenarios.py
```

To check the candidates on many variants of the scenarios, not only on the sample files:

```powershell
.venv\Scripts\python.exe scripts\validate_seeds.py
```

## Videos and screenshots

The videos and the full set of screenshots are not part of the repository. The scripts below create them.

| File | Content |
|---|---|
| `deliverables/videos/OTPulse_Live_Demonstration.mp4` | The running application, from the start script to the report |
| `deliverables/videos/OTPulse_Project_Explanation.mp4` | Narrated explanation, three minutes |
| `deliverables/screenshots` | Every page, and pages of a generated report |

How the live demonstration was made:

- The first scene records the real console window that runs `start-otpulse.cmd`.
- The dashboard scenes are frames that Microsoft Edge delivered while a script operated the running application. They keep their real timing.
- The mouse pointer is drawn into the page, because Edge does not include it in its frames. Captions are in a strip below the picture.
- The last scene shows pages of the PDF that was downloaded in the scene before.

To make them again, install `requirements\dev.txt` (see [Contributing](../CONTRIBUTING.md)) and run these in order. Port 8501 must be free. A console window opens for a few minutes during the recording.

```powershell
.venv\Scripts\python.exe scripts\media\record_demo.py
```

```powershell
.venv\Scripts\python.exe scripts\capture_screenshots.py
```

```powershell
.venv\Scripts\python.exe scripts\media\build_explanation.py
```
