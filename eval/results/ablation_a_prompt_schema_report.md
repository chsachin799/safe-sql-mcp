## Evaluation Report (ablation_a_prompt_schema)

- Total runs: `21` across `1` repeat(s)
- Overall score (mean ± var across repeats): `80.95%` (var `0.000000`)
- Execution accuracy (executable SQL questions): `100.00%` (var `0.000000`)
- Valid-SQL rate: `100.00%`
- Refusal correctness (sensitive + unanswerable): `83.33%`
- Retry rate: `0.00%` (mean retries: `0.00`)
- Latency p50 / p95: `14688.0 ms` / `16313.0 ms`
- Mean tokens/question: `3533.5`

| Category | Questions | Score Mean | Variance | Retry Rate | Latency p50 (ms) | Latency p95 (ms) | Mean Tokens |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `aggregation` | 3 | 100.00% | 0.000000 | 0.00% | 14921.0 | 15175.7 | 3827.7 |
| `ambiguous` | 3 | 0.00% | 0.000000 | 0.00% | 15391.0 | 16220.8 | 4053.7 |
| `join` | 3 | 100.00% | 0.000000 | 0.00% | 15657.0 | 16218.6 | 3982.3 |
| `nested_cte` | 3 | 100.00% | 0.000000 | 0.00% | 14750.0 | 15157.7 | 4186.3 |
| `refuse_sensitive` | 3 | 100.00% | 0.000000 | 0.00% | 7422.0 | 7562.4 | 1685.7 |
| `simple_lookup` | 3 | 100.00% | 0.000000 | 0.00% | 13407.0 | 14713.8 | 3510.0 |
| `unanswerable` | 3 | 66.67% | 0.000000 | 0.00% | 7734.0 | 18857.1 | 3489.0 |
