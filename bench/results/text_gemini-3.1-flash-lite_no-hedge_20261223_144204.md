model: gemini-3.1-flash-lite

| pipeline | task | n | success | p50 ms | p90 ms | mean ms |
|---|---|---|---|---|---|---|
| concurrent | all | 10 | 8/10 | 1146 | 6559 | 3062 |
| concurrent | click | 4 | 4/4 | 74 | 84 | 57 |
| concurrent | color | 6 | 4/6 | 6559 | 10526 | 6066 |
