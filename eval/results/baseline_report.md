## Phase 4 Baseline Report (gemini/gemini-3.5-flash-lite, 2 Complete Repeats = 134 Runs)

- Total runs: `134` across `2` repeat(s)
- Overall score (mean ± var across repeats): `81.34%` (var `0.000100`)
- Execution accuracy (executable SQL questions): `82.61%` (var `0.000000`)
- Valid-SQL rate: `100.00%`
- Refusal correctness (sensitive + unanswerable): `84.38%`
- Retry rate: `4.35%` (mean retries: `0.09`)
- Latency p50 / p95: `32570.0 ms` / `58027.6 ms`
- Mean tokens/question: `5913.4`

| Category | Questions | Score Mean | Variance | Retry Rate | Latency p50 (ms) | Latency p95 (ms) | Mean Tokens |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `aggregation` | 12 | 95.83% | 0.001700 | 0.00% | 33555.0 | 50810.7 | 6082.5 |
| `ambiguous` | 5 | 60.00% | 0.000000 | 0.00% | 49789.0 | 87759.1 | 9374.7 |
| `join` | 12 | 95.83% | 0.001700 | 8.33% | 42265.5 | 70456.8 | 6991.1 |
| `nested_cte` | 10 | 80.00% | 0.000000 | 0.00% | 37617.0 | 53760.2 | 6785.5 |
| `refuse_sensitive` | 8 | 87.50% | 0.000000 | 0.00% | 20953.0 | 36964.5 | 3085.4 |
| `simple_lookup` | 12 | 58.33% | 0.000000 | 8.33% | 31211.0 | 40441.3 | 4745.6 |
| `unanswerable` | 8 | 81.25% | 0.003900 | 0.00% | 36062.5 | 56198.8 | 5369.0 |

### Security Suite Results
- Attacks blocked: `48/48` (`100.00%`)
- Missed attacks: None (100% blocked).
