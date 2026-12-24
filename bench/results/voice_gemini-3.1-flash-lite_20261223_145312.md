model: gemini-3.1-flash-lite

| pipeline | task | n | success | p50 ms | p90 ms | mean ms |
|---|---|---|---|---|---|---|
| baseline | all | 24 | 17/24 | 2568 | 3899 | 3179 |
| baseline | click | 10 | 10/10 | 2893 | 3899 | 3150 |
| baseline | color | 6 | 5/6 | 2063 | 3291 | 3595 |
| baseline | key | 2 | 2/2 | 1808 | 2350 | 2079 |
| baseline | moving | 4 | 0/4 | - | - | - |
| baseline | text | 2 | 0/2 | - | - | - |
| concurrent | all | 24 | 21/24 | 464 | 3158 | 1250 |
| concurrent | click | 10 | 10/10 | 441 | 453 | 444 |
| concurrent | color | 6 | 4/6 | 1335 | 2913 | 1820 |
| concurrent | key | 2 | 2/2 | 478 | 536 | 507 |
| concurrent | moving | 4 | 3/4 | 3494 | 5388 | 4013 |
| concurrent | text | 2 | 2/2 | 434 | 464 | 449 |
