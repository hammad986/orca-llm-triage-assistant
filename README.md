# ORCA AI Layer — offline take-home implementation

Python 3.10+; standard library only. No credentials, network, external API, or installation needed. This is an assignment prototype, not a production safeguarding system.

## Run

From the extracted directory:

```sh
python -m unittest -v
python orca.py eval
python orca.py eval --seed 44 --out reliability_output
python orca.py triage --case-id DEMO-01 --note "Client reports immediate danger" --version v2
```

On Windows, use `py` instead of `python` if needed. Eval writes a JSON report and per-prompt JSONL audits. The triage command prints the record and appends to `audit.jsonl`. Eval replaces its own output files; use separate output directories to retain runs. `orca.py` holds the provider, client, validator, triage policy, dataset and CLI; `test_orca.py` contains focused unit tests. The included evaluation outputs and test transcript are from actual local executions.

## Provider and retry settings

| Provider | Failure | Malformed | Input $/1M | Output $/1M |
|---|---:|---:|---:|---:|
| orca-primary | 0.15 | 0.05 | 3.00 | 15.00 |
| orca-fallback | 0.02 | 0.25 | 0.50 | 1.50 |

Primary: two total attempts by default, exponential backoff starting at 20 ms between transient failures; then one fallback attempt. A malformed or prohibited response receives exactly one corrective completion round, with the same routing policy. Maximum six provider attempts per case with default settings. Exhaustion of both providers immediately returns no response to the triage layer. Each response (even malformed) is charged simulated token cost; transient errors have zero *reported* tokens because Appendix B provides no usage on errors. Real billing may differ. Usage is attributable to `triage:v1` or `triage:v2` and to each provider. Seed pairs are 42/43 by default and 44/45 in the supplemental reliability run; streams are independently seeded and reset identically for each prompt version.

## Output and safeguards

The fake provider returns four required fields; the application supplies case ID and human-review policy. Optional model-supplied ID/review values must have the correct type; input ID is authoritative. The validator rejects malformed JSON, duplicate keys, invalid tier, unknown flags, non-string/empty steps and invalid confidence (including booleans and non-finite values). Model flags permit only `needs_review`; the application may add `fallback_provider`, `safe_failure`, `validation_retry` or `language_guardrail`.

Disallowed terms are detected case-insensitively after whitespace normalization; the entire response is rejected and corrected once, rather than releasing offending advice. A prior language violation triggers mandatory review even after successful correction. High/Critical cases, fallback-served cases and model review requests require review. Critical is always reviewed and routine model advice is replaced with immediate human escalation steps. On unrecoverable failure, a Critical routing record with confidence 0, `safe_failure` and mandatory review explicitly states that no reliable automated assessment is available. This is a conservative routing sentinel, not a clinical or evidence-based Critical classification.

Each valid intake invocation writes a UTC timestamp, ID, all attempts and raw outputs, validation statuses, final record and provider, retry status, interventions and cost. Invalid/empty CLI intake arguments are rejected before model invocation. Raw outputs are sensitive in deployment: restrict access, retention and exposure; the JSONL implementation here is local, synchronous and not intended for concurrent production writes.

## Evaluation interpretation

The harness evaluates the ten unchanged Appendix A notes. Agreement is exact gold agreement with abstentions counted incorrect (rather than crediting the conservative routing sentinel). Critical FNR is gold Critical routed to a lower tier divided by the number of gold Critical cases; separately count Critical abstentions and overtriage so the sentinel cannot disguise missing model predictions. The gate rejects higher Critical FNR or Critical abstention counts, but passing this regression gate is not deployment approval. Cost includes all returned responses and divides by all ten cases. Fallback attempts and final service counts are separate; per-provider cost and tokens reconcile with totals.

V1 asks directly for classification; V2 prioritizes safety evidence and uncertainty. Appendix B intentionally ignores prompt semantics in classification; paired seeds therefore show identical predictions and failure paths, not a fabricated gain. Token cost differs. The default seed does not exercise fallback; a separate disclosed seed-44 reliability scenario does. Scripted-provider tests exercise malformed output, prohibited language, critical override, fallback and total exhaustion without changing the fake provider contract. The supplemental seed was chosen to demonstrate fallback, not to estimate production frequency.

Known limitations: the keyword model under-triages note 2 (gold High) and note 8 (gold Medium), and makes other tier errors. The tiny synthetic set (two Critical examples) cannot establish safety. The literal guardrail is not a comprehensive medical-language detector. Confidence is supplied by the simulator, not calibrated. No claim of production readiness is made.

---

*Founder of [PaperPlanePDF.me](https://paperplanepdf.me), an advanced PDF editor. Use it for free without signing in; some advanced features require an account, with 10 free OCR/AI uses per day.*
