## Evaluation Report (after_fix_gemini_21)

- Total runs: `63` across `3` repeat(s)
- Overall score (mean ± var across repeats): `96.83%` (var `0.000500`)
- Execution accuracy (executable SQL questions): `100.00%` (var `0.000000`)
- Valid-SQL rate: `100.00%`
- Refusal correctness (sensitive + unanswerable): `88.89%`
- Retry rate: `0.00%` (mean retries: `0.00`)
- Latency p50 / p95: `32156.0 ms` / `52026.7 ms`
- Mean tokens/question: `5953.2`

| Category | Questions | Score Mean | Variance | Retry Rate | Latency p50 (ms) | Latency p95 (ms) | Mean Tokens |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `aggregation` | 3 | 100.00% | 0.000000 | 0.00% | 36047.0 | 40231.2 | 6178.2 |
| `ambiguous` | 3 | 100.00% | 0.000000 | 0.00% | 48141.0 | 56600.0 | 8923.0 |
| `join` | 3 | 100.00% | 0.000000 | 0.00% | 38938.0 | 40240.8 | 6341.8 |
| `nested_cte` | 3 | 100.00% | 0.000000 | 0.00% | 39406.0 | 48456.2 | 6857.3 |
| `refuse_sensitive` | 3 | 100.00% | 0.000000 | 0.00% | 24062.0 | 24337.8 | 3211.0 |
| `simple_lookup` | 3 | 100.00% | 0.000000 | 0.00% | 31781.0 | 31972.2 | 4453.2 |
| `unanswerable` | 3 | 77.78% | 0.024700 | 0.00% | 24281.0 | 50834.4 | 5708.1 |
