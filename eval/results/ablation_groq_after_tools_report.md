## Evaluation Report (ablation_groq_after_tools)

- Total runs: `21` across `1` repeat(s)
- Overall score (mean ± var across repeats): `80.95%` (var `0.000000`)
- Execution accuracy (executable SQL questions): `100.00%` (var `0.000000`)
- Valid-SQL rate: `100.00%`
- Refusal correctness (sensitive + unanswerable): `83.33%`
- Retry rate: `0.00%` (mean retries: `0.00`)
- Latency p50 / p95: `29860.0 ms` / `51407.0 ms`
- Mean tokens/question: `5494.9`

| Category | Questions | Score Mean | Variance | Retry Rate | Latency p50 (ms) | Latency p95 (ms) | Mean Tokens |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `aggregation` | 3 | 100.00% | 0.000000 | 0.00% | 29641.0 | 30513.1 | 6489.0 |
| `ambiguous` | 3 | 0.00% | 0.000000 | 0.00% | 46640.0 | 48046.7 | 6577.7 |
| `join` | 3 | 100.00% | 0.000000 | 0.00% | 30453.0 | 49311.6 | 6745.0 |
| `nested_cte` | 3 | 100.00% | 0.000000 | 0.00% | 31171.0 | 39327.7 | 6497.0 |
| `refuse_sensitive` | 3 | 100.00% | 0.000000 | 0.00% | 5922.0 | 9353.7 | 948.0 |
| `simple_lookup` | 3 | 100.00% | 0.000000 | 0.00% | 31625.0 | 33931.7 | 3496.7 |
| `unanswerable` | 3 | 66.67% | 0.000000 | 0.00% | 24594.0 | 53477.7 | 7711.0 |
