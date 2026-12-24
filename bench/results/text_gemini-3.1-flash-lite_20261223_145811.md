model: gemini-3.1-flash-lite

| pipeline | task | n | success | p50 ms | p90 ms | mean ms |
|---|---|---|---|---|---|---|
| baseline | all | 24 | 19/24 | 2357 | 3528 | 2659 |
| baseline | click | 10 | 10/10 | 2357 | 2922 | 2576 |
| baseline | color | 6 | 4/6 | 2459 | 3528 | 2579 |
| baseline | key | 2 | 2/2 | 2172 | 2332 | 2252 |
| baseline | moving | 4 | 1/4 | 5841 | 5841 | 5841 |
| baseline | text | 2 | 2/2 | 1969 | 2217 | 2093 |
| concurrent | all | 24 | 23/24 | 103 | 2943 | 914 |
| concurrent | click | 10 | 10/10 | 85 | 138 | 93 |
| concurrent | color | 6 | 6/6 | 1145 | 2119 | 1661 |
| concurrent | key | 2 | 2/2 | 2 | 3 | 2 |
| concurrent | moving | 4 | 3/4 | 3114 | 4105 | 3366 |
| concurrent | text | 2 | 2/2 | 5 | 19 | 12 |
