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
| Time proximity | Anywhere; at most 30 s between two activations | 3 different alarms in 2 areas |
| Recurring sequence | The same alarm follows another within 120 s | 3 times, in 60 % of cases, and twice as often as chance |
| Potential root cause candidate | The first alarm of an equipment or area group | Strength 0.5 and a clear first alarm |

A group spans at most 10 minutes. A longer upset is split. Each alarm counts once per group.

### Strength

Strength = 0.4 × closeness + 0.3 × relation + 0.3 × recurrence. It is a score from 0 to 1, **not a probability of cause**.

| Part | Value |
|---|---|
| Closeness | 1 − mean gap ÷ longest allowed gap |
| Relation | Same equipment 1.0; connected equipment 0.8; same area 0.5; otherwise 0 |
| Recurrence | Share of the first alarm's activations that its most consistent follower followed. 0 with fewer than 3 activations |

Chance is the share of time that lies within 120 s before an activation of the follower.

### Limits of the method

- The first alarm can be a symptom. Scan times, filters and different clocks change the order.
- A cause without its own alarm is invisible.
- During a large flood, unrelated alarms share a group because they are close in time.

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
