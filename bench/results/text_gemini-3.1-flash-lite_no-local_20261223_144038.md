model: gemini-3.1-flash-lite

| pipeline | task | n | success | p50 ms | p90 ms | mean ms |
|---|---|---|---|---|---|---|
| concurrent | all | 10 | 9/10 | 1189 | 3194 | 1819 |
| concurrent | click | 4 | 4/4 | 1189 | 3370 | 1669 |
| concurrent | color | 6 | 5/6 | 1413 | 2646 | 1919 |
