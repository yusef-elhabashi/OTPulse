# Detection logic

Every rule, threshold and formula that OTPulse uses. The defaults are common rules of thumb. They are a starting point for your plant, not compliance limits. All of them can be changed under **Settings**.

## Terms

- **Activation:** an alarm becomes active. One activation starts one alarm event.
- **Alarm:** one tag with one condition, such as `P-101.VIB HI`.
- **End of the data:** the newest record of a data source. "Now" always means this moment, so an old log gives the same result every time.
- **Clear not recorded:** the log shows a new activation without a clear before it. The duration is then unknown and left out of every calculation.

## Detection rules

| Pattern | Default rule | Evidence |
|---|---|---|
| Alarm flood | Starts when 10 alarms activate within 10 minutes. Ends when the window holds fewer than 5 | Every activation in the flood |
| Chattering | 3 activations of one alarm within 60 s, with a recorded clear between them | Every activation, with its duration |
| Standing | One event active for 24 h or longer. Open alarms are judged at the end of the data | The event |
| Repeated | 5 occurrences of one alarm within 60 min. Activations within 60 s of the previous one count as one occurrence | Every activation |
| Burst | 6 activations of at least 4 different alarms in the same 60 s window | Every activation |
| Threshold rule | A limit that you define | Every event over the limit |

Notes:

- Windows include both ends. Overlapping windows that meet a rule are merged into one finding.
- Floods use two thresholds, so one busy period is not reported as several.
- Floods can be evaluated for each area separately.
- The severity of a finding is the most urgent priority among its alarms. For a threshold rule, you set it.
- Each finding stores its measurements and the thresholds used. Later changes to the settings do not alter what an old finding was judged by; a new analysis replaces it.

### What a flood finding contains

The raw number of activations decides what is a flood. One chattering alarm can cause a flood on its own, so each finding also states:

| Value | Meaning |
|---|---|
| First-out | The earliest genuine alarm, one that is neither chattering nor standing, if it had a part in the flood. It leads the evidence list |
| First other alarm | Shown when there is no first-out: the earliest genuine alarm, and how long after the start it came |
| Different alarms | Number of different alarms |
| Without chattering alarms | Activations that remain when alarms that chatter during the flood are left out |
| Counted once per alarm and window | Each alarm counts once per 10 minutes. Change the time under **Settings**; 0 counts every activation |

A genuine alarm had a part in the flood when one of these is true:

- It activated before the flood threshold was reached, or at that moment.
- The genuine alarms reach the threshold by themselves. They are then a flood of their own, even when it began in the middle of a chattering episode, and its first alarm is the first-out.

Otherwise chattering or standing alarms alone caused the flood, and the finding says that there is no first-out. An everyday alarm that happens to come minutes later is not the start of anything.

An alarm is left out when it chatters at any time during the flood, including its activations just before or after the chattering. The search uses the chattering and standing limits even when those findings are switched off.

### Classification of standing alarms

| Classification | When |
|---|---|
| Maintenance or suppressed | A record of the alarm event says yes to suppressed, bypassed, maintenance or out of service |
| Operational | The log answers at least one of the four with no, and none with yes |
| Unknown | The log does not say |

The four columns are optional in an import. Yes, true, 1, x, on and the name of the state count as yes; no, false, 0, off and "in service" count as no. Any other word gives a warning and counts as not stated. An empty cell also means not stated.

Duration and priority are never used for the classification. "Operational" only repeats that the log denies a suppression. It does not show whether the process or the sensor is at fault.

### Measurements for threshold rules

| Measurement | Meaning |
|---|---|
| Alarm count | Activations within a window |
| Active at the same time | Alarms active at one moment |
| Alarm duration | Minutes from activation to clear, or until the end of the data |
| Acknowledgement time | Minutes from activation to acknowledgement. Used only when the log contains acknowledgements |

A rule can be limited to a priority, area, equipment or part of a tag name.

## Correlation

Correlation shows which alarms belong together. It does not show why.

| Method | Alarms are grouped when | At least |
|---|---|---|
| Shared equipment | On one asset, or on assets with the same parent; at most 120 s between two activations | 2 different alarms |
| Shared area | In one area; at most 120 s between two activations | 3 different alarms on 2 assets |
| Time proximity | In one area; at most 30 s between two activations. Left out when an area group has the same alarms | 3 different alarms on 2 assets |
| Recurring sequence | The same alarm follows another within 120 s | 3 times, in 60 % of cases, and twice as often as chance |
| Potential root cause candidate | The first alarm of an equipment group, or of one occurrence of a recurring sequence | See [below](#potential-root-cause-candidates) |

A group spans at most 10 minutes and holds at most 10 different alarms. A longer or larger upset is split, and the finding says so. Each alarm counts once per group. Every finding names the method that grouped it: equipment, area, time or sequence.

### Strength

Strength = 0.4 × closeness + 0.3 × relation + 0.3 × recurrence. It is a score from 0 to 1, **not a probability of cause**.

| Part | Value |
|---|---|
| Closeness | 1 − mean gap ÷ longest allowed gap |
| Relation | Same equipment 1.0; connected equipment 0.8; same area 0.5; otherwise 0 |
| Recurrence | Share of the first alarm's activations that its most consistent follower followed. 0 with fewer than 3 activations |

Chance is the share of time that lies within 120 s before an activation of the follower.

### Potential root cause candidates

The first alarm of a group is named only when all of this holds:

1. The alarms are related: the same asset, its parent or siblings, or a recurring sequence. A shared area or moment is not enough.
2. The group has at least 3 different alarms. An isolated pair is therefore never named.
3. The strength is at least 0.5, and the first alarm came before the second.
4. The group is not the later part of a split group. Its first alarm would not be the first of the upset.
5. The group is more than a coincidence. Either its first alarm starts a [recurring sequence](#correlation) that continues in the group, or coincidence would produce such a group less than once in 100 weeks. See [below](#how-coincidence-is-judged).
6. The group stands out. From 120 s before it to 120 s after it, at most half of the different alarms are on unrelated equipment. During a plant-wide upset, alarms of one asset follow each other by coincidence.

The first alarm of the group leads. When a later alarm starts a recurring sequence, and the group ranks higher without the alarms before it, that later alarm leads. The earlier ones stay in the evidence, marked "Earlier, no established relation".

Candidates are ranked by strength × number of alarms that followed. A pair, which is possible only when you lower the minimum to 2, always ranks below larger groups. Each alarm event belongs to one candidate at most.

These limits prefer silence to a false cause. A real cause with only one related follow-up alarm is not named. The group itself stays visible.

### How coincidence is judged

Three alarms on one pump within two minutes mean a lot on a quiet pump, and nothing on one that raises alarms all day or in the middle of a plant-wide upset. So the group is compared with what chance would give:

1. **Usual rate:** all other activations of the same equipment ÷ length of the log. One activation is added, so equipment without other alarms is not treated as impossible.
2. **Rate at that moment:** the share of all alarms in *other* areas that are active around the group, per second, times the number of alarms of the equipment. The higher of two periods counts: 120 s before to 120 s after the group, and the 10 minutes before it. An upset that begins later does not count, because it can be a consequence.
3. **Chance:** the Poisson probability that at least as many further alarms follow the first one within the same time at both rates together.
4. **Per week:** chance × activations per week in the log. The result does not depend on the length of the log.

The candidate stores the number of weeks, and its explanation states it up to 10,000. The estimate does not support larger numbers. The limit is under **Settings**, Correlation, "Weeks between chance groups"; 0 switches the check off. The calculation assumes that alarms arrive independently, so it is a filter and not a proof.

### Limits of the method

- The first alarm can be a symptom. Scan times, filters and different clocks change the order.
- A cause without its own alarm is invisible.
- An everyday alarm on the same equipment shortly before an incident can lead the group when the real first alarm does not start a recurring sequence. In simulated data this happened in 5 of 10,400 runs.
- During a large flood, unrelated alarms share an area or time group because they are close in time. Such groups never name a candidate.

## Key figures

| Figure | Formula |
|---|---|
| Total, critical | Events activated in the period |
| Active | Events without a clear at the end of the period |
| Average rate | Events ÷ hours with data. Needs at least one hour of data |
| Average per 10 minutes | Events ÷ ten-minute units with data |
| Peak in 10 minutes | Most activations in any 10 minutes |
| Flood frequency | Floods ÷ days with data. Needs at least one day |
| Time in flood | Time inside floods ÷ time with data; overlaps count once |
| Chattering alarms | Different alarms with at least one chattering episode |
| Duration | Mean, median and 95th percentile of activation to clear |
| Acknowledgement time | Mean, median and 95th percentile of activation to acknowledgement |

When the data is not sufficient, the figure reads "Insufficient Data". It is never replaced by zero or an estimate.

## Equipment score

The score from 0 to 100 compares equipment within one period:

- 40 points for the number of alarms
- 30 points for priority (Critical 4, High 3, Medium 2, Low 1)
- 30 points for chattering, standing and repeated findings

Each part is relative to the highest value of any asset. The score orders attention. It does not measure condition or risk.
