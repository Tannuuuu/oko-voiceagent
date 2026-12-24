model: gemini-3.1-flash-lite

| pipeline | task | n | success | p50 ms | p90 ms | mean ms |
|---|---|---|---|---|---|---|
| concurrent | all | 10 | 8/10 | 926 | 2238 | 1023 |
| concurrent | click | 4 | 4/4 | 80 | 82 | 67 |
| concurrent | color | 6 | 4/6 | 2003 | 2610 | 1787 |
