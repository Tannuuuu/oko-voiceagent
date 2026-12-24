model: gemini-3.1-flash-lite

| pipeline | task | n | success | p50 ms | p90 ms | mean ms |
|---|---|---|---|---|---|---|
| concurrent | all | 10 | 9/10 | 1982 | 2378 | 1349 |
| concurrent | click | 4 | 4/4 | 52 | 95 | 53 |
| concurrent | color | 6 | 5/6 | 2140 | 3409 | 2385 |
