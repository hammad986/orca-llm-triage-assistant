# ORCA evaluation — actual local runs

| Seed | Prompt | Agreement | Critical FN | Fallback attempted cases | Fallback served cases | Corrective retries | Total USD | USD/case |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 42 | v1 | 50% | 0/2 | 0 | 0 | 2 | 0.004308 | 0.0004308 |
| 42 | v2 | 50% | 0/2 | 0 | 0 | 2 | 0.006072 | 0.0006072 |
| 44 | v1 | 50% | 0/2 | 2 | 2 | 1 | 0.003248 | 0.0003248 |
| 44 | v2 | 50% | 0/2 | 2 | 2 | 1 | 0.004620 | 0.0004620 |

Both prompts use identical seeds for a fair comparison. No predicted-tier changes were observed. Seed 44 is a selected reliability demonstration, not a representative random sample.

## Provider breakdown

- Seed 42, v1: orca-primary: 14 attempts, 12 responses, 436 input/200 output tokens, $0.004308; orca-fallback: 0 attempts, 0 responses, 0 input/0 output tokens, $0.000000
- Seed 42, v2: orca-primary: 14 attempts, 12 responses, 1024 input/200 output tokens, $0.006072; orca-fallback: 0 attempts, 0 responses, 0 input/0 output tokens, $0.000000
- Seed 44, v1: orca-primary: 15 attempts, 9 responses, 279 input/154 output tokens, $0.003147; orca-fallback: 2 attempts, 2 responses, 94 input/36 output tokens, $0.000101
- Seed 44, v2: orca-primary: 15 attempts, 9 responses, 720 input/154 output tokens, $0.004470; orca-fallback: 2 attempts, 2 responses, 192 input/36 output tokens, $0.000150

## Default-seed case-level predictions

| Case | Gold | v1 | v2 |
|---|---|---|---|
| 01 | Low | Low | Low |
| 02 | High | Low | Low |
| 03 | Critical | Critical | Critical |
| 04 | Low | Medium | Medium |
| 05 | Medium | High | High |
| 06 | Critical | Critical | Critical |
| 07 | Low | Low | Low |
| 08 | Medium | Low | Low |
| 09 | High | High | High |
| 10 | Low | Medium | Medium |

12 tests passed. See tests_output.txt.
Critical routing sentinel abstentions are explicitly reported in report.json. Neither run is evidence of production safety.
