model: gemini-3.1-flash-lite

| pipeline | task | n | success | p50 ms | p90 ms | mean ms |
|---|---|---|---|---|---|---|
| baseline | all | 24 | 15/24 | 2193 | 3465 | 2850 |
| baseline | click | 10 | 8/10 | 2278 | 2364 | 2208 |
| baseline | color | 6 | 4/6 | 2240 | 11207 | 4443 |
| baseline | key | 2 | 2/2 | 1970 | 3465 | 2718 |
| baseline | moving | 4 | 0/4 | - | - | - |
| baseline | text | 2 | 1/2 | 1886 | 1886 | 1886 |
| concurrent | all | 24 | 21/24 | 442 | 3205 | 1338 |
| concurrent | click | 10 | 10/10 | 440 | 452 | 443 |
| concurrent | color | 6 | 6/6 | 2049 | 2611 | 2559 |
| concurrent | key | 2 | 2/2 | 423 | 423 | 423 |
| concurrent | moving | 4 | 1/4 | 3205 | 4743 | 3974 |
| concurrent | text | 2 | 2/2 | 427 | 431 | 429 |
