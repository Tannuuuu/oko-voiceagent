model: gemini-3.1-flash-lite

| pipeline | task | n | success | p50 ms | p90 ms | mean ms |
|---|---|---|---|---|---|---|
| concurrent | all | 8 | 6/8 | 450 | 1283 | 1079 |
| concurrent | click | 4 | 4/4 | 450 | 450 | 444 |
| concurrent | color | 4 | 2/4 | 1283 | 3289 | 1926 |
