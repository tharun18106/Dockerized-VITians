# False-Positive Controls

The challenger makes alert decisions from a validation-calibrated score threshold plus explicit temporal state, not an average of incomparable detector scores.

- Conservative, balanced, and sensitive profiles use the 99th, 95th, and 90th calibration-score quantiles.
- Validation contains only normal labels; its observed FPR is reported, but precision, recall, and F1 are not considered estimable there.
- An alert activates only when at least two of the latest three observations exceed its upper threshold.
- An active alert resolves after three consecutive observations below the sensitive-profile threshold (hysteresis).
- `HIGH` additionally requires observed CPU >=85%; otherwise a persistent statistical event is `MEDIUM`. A single subthreshold deviation is `LOW`; below-threshold is `NORMAL`.
- Existing API incident deduplication updates an active `(service, kind)` incident. Rejected incidents can reopen on a new observation. No global cooldown is introduced because it could suppress a distinct event; repeated active observations remain tied to the same incident key.
- Missing model inputs use an explicit threshold fallback; CPU model scores are never applied to memory, latency, network, or request count.
- Existing NAB CPU model signals are advisory and cannot create model-only incidents unless metadata and independent precision/recall/FPR gates approve them. Direct configured threshold crossings remain eligible.
- Drift PSI and source quality are recorded; a shifted data distribution blocks model readiness rather than silently changing the threshold.

The selected robust challenger met the held-out FPR target but missed 197 of 201 labeled anomaly points. Low false-positive rate alone is not acceptable. The model stays advisory until a validation dataset has positives and fresh, representative, independently labeled periods demonstrate useful recall.
