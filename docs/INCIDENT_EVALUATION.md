# Incident-Level Evaluation

## What is measured

`GET /api/evaluation/events` calculates event-level precision, recall and F1 from human-reviewed `true_positive`, `false_positive`, and `missed_incident` records. It also reports missed incident count, detection delay where incident reference/evidence includes a comparable event timestamp, duplicate alert count in a five-minute service/host/metric window, false alerts per service-day over observed telemetry coverage, reviewed-event count, and coverage limits. Uncertain and under-investigation reviews are not treated as labels.

Event-level results are distinct from point/observation-level measures. The endpoint reports observation-level FPR, FNR and PR-AUC as unavailable: the feedback table is sparse, selected, and not an exhaustive timestamp-level ground truth. Do not derive or claim them from only reviewed detections. No event-level conclusion about generalization is warranted from the single known positive anomaly episode in the historical evaluation.

## Correlation

Rule/robust-score candidates from CPU, memory, disk, network, and API metrics can be grouped into one advisory `correlated_telemetry` incident per service and time window. Evidence is merged without discarding the original detector details. The incident has no inferred root cause. Grouping and five-minute duplicate-alert counting are pragmatic heuristics, not a validated incident identity algorithm; overlapping or unrelated events can be merged, and one event can still be split across windows.

## Limitations

- Human-selected feedback is subject to review/selection bias and must not be presented as population-level accuracy.
- A `missed_incident` does not require a prediction. Its incident reference and timestamp depend on supplied evidence; missing times make detection delay unavailable.
- False-alerts-per-service-day uses available telemetry's observed date span and assumes that span represents monitored exposure. Gaps and uneven collection reduce reliability.
- The database currently lacks a first-class canonical incident episode/ground-truth table and a workflow for adjudicating overlapping service incidents.
- Evaluation is advisory. Establish a blinded, independently adjudicated event corpus and stable event matching rules before using these figures for deployment decisions.
