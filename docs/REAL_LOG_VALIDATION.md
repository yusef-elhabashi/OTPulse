# Validation with a real log

**This has not been done.** Every result in this project comes from simulated data. The simulator and the rules were written by the same people, so good results there do not show how OTPulse performs on a real plant. This page describes how to find out.

## The log

Ask the plant operator for permission first, and agree on who may see the data. Names of tags, equipment and operators can be replaced, as long as the same name always gets the same replacement.

| Column | Needed for |
|---|---|
| Time of each state change, with seconds and time zone | Everything. Milliseconds help with the order of alarms |
| Tag and condition | Everything |
| State: active, acknowledged, cleared | Chattering, standing, durations |
| Priority | Import |
| Equipment, parent equipment, area | Correlation and candidates |
| Suppressed, bypassed, maintenance, out of service | Classification of standing alarms |

At least four weeks are useful, with at least 20 incidents whose cause is known. Never put the log into this repository.

## The labels

An engineer who knows the plant writes them **before** seeing any OTPulse result, from the shift book, maintenance orders and trends:

| Label | Example |
|---|---|
| Start and end of the incident | 14:02:10 to 14:09:00 |
| First alarm of the incident | P-101.SUCT LO |
| Alarms that belong to it | Five alarms |
| Cause, and how it is known | Blocked strainer, maintenance order |
| Quiet periods without any incident | Three calm days |

A second engineer should label some of the incidents independently. Where the two disagree, OTPulse cannot be right or wrong.

## The comparison

Use the default settings. If you change them, do it on one part of the log and judge the result on another part.

| Figure | Definition |
|---|---|
| Incidents found | Labelled incidents with a candidate ÷ all labelled incidents |
| Right first alarm | Candidates that name the labelled first alarm ÷ incidents found |
| Ranked first | Incidents whose candidate has rank 1 on that day ÷ incidents found |
| False candidates | Candidates outside every labelled incident, per week |
| Right first-out | Floods with the labelled first alarm, or rightly none ÷ all floods |
| Standing alarms | Classifications that match the maintenance records ÷ all that are not "unknown" |

Report the numbers with the size of the sample. With 20 incidents, 18 right ones mean roughly 70 % to 97 %, not 90 %.

## What to watch for

- Clocks of different systems that do not agree change the order of alarms.
- Scan times and filters delay some alarms more than others.
- Real alarms do not arrive independently, as [the judgement of coincidence](DETECTION_LOGIC.md#how-coincidence-is-judged) assumes. Expect more false candidates than in the simulation.
