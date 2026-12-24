model: gemini-3.1-flash-lite

| pipeline | task | n | success | p50 ms | p90 ms | mean ms |
|---|---|---|---|---|---|---|
| concurrent | all | 10 | 9/10 | 1098 | 1251 | 804 |
| concurrent | click | 4 | 4/4 | 62 | 83 | 58 |
| concurrent | color | 6 | 5/6 | 1113 | 1251 | 1301 |
