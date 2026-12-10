## Evaluation Report (ablation_b_no_repair)

- Total runs: `21` across `1` repeat(s)
- Overall score (mean ± var across repeats): `90.48%` (var `0.000000`)
- Execution accuracy (executable SQL questions): `100.00%` (var `0.000000`)
- Valid-SQL rate: `100.00%`
- Refusal correctness (sensitive + unanswerable): `83.33%`
- Retry rate: `0.00%` (mean retries: `0.00`)
- Latency p50 / p95: `39922.0 ms` / `55375.0 ms`
- Mean tokens/question: `5187.4`

| Category | Questions | Score Mean | Variance | Retry Rate | Latency p50 (ms) | Latency p95 (ms) | Mean Tokens |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `aggregation` | 3 | 100.00% | 0.000000 | 0.00% | 50000.0 | 50324.0 | 6367.7 |
| `ambiguous` | 3 | 66.67% | 0.000000 | 0.00% | 31891.0 | 39118.9 | 4739.3 |
| `join` | 3 | 100.00% | 0.000000 | 0.00% | 49328.0 | 50298.2 | 6570.0 |
| `nested_cte` | 3 | 100.00% | 0.000000 | 0.00% | 51046.0 | 54942.1 | 6470.0 |
| `refuse_sensitive` | 3 | 100.00% | 0.000000 | 0.00% | 18422.0 | 19547.0 | 1749.7 |
| `simple_lookup` | 3 | 100.00% | 0.000000 | 0.00% | 31719.0 | 39213.3 | 3469.3 |
| `unanswerable` | 3 | 66.67% | 0.000000 | 0.00% | 40609.0 | 60661.9 | 6946.0 |
