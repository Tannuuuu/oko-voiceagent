model: gemini-3.1-flash-lite

| pipeline | task | n | success | p50 ms | p90 ms | mean ms |
|---|---|---|---|---|---|---|
| baseline | all | 24 | 17/24 | 1617 | 3659 | 2543 |
| baseline | click | 10 | 8/10 | 1801 | 2986 | 2761 |
| baseline | color | 6 | 5/6 | 1584 | 1681 | 2702 |
| baseline | key | 2 | 1/2 | 1217 | 1217 | 1217 |
| baseline | moving | 4 | 1/4 | 1666 | 3659 | 2662 |
| baseline | text | 2 | 2/2 | 1468 | 2001 | 1734 |
| concurrent | all | 24 | 20/24 | 40 | 1740 | 666 |
| concurrent | click | 10 | 10/10 | 32 | 64 | 39 |
| concurrent | color | 6 | 5/6 | 1582 | 1740 | 1620 |
| concurrent | key | 2 | 2/2 | 2 | 2 | 2 |
| concurrent | moving | 4 | 1/4 | 3856 | 3856 | 3856 |
| concurrent | text | 2 | 2/2 | 3 | 9 | 6 |
