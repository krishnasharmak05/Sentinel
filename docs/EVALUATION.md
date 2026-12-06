# Sentinel Evaluation Record

This record captures the current synthetic evaluation against the configured
OpenAI-compatible semantic provider. It is fixture evidence, not a production
accuracy or capacity claim.

## Run

```text
uv run scripts/evaluate_synthetic.py
```

The run used 9 synthetic conversations, SQLite persistence, the deterministic
policy bundle in `config/policies/bundle.yaml`, semantic analysis enabled, and
the configured provider/model from `.env`. No real customer data was used.

## Results

| Metric | Result |
|---|---:|
| Deterministic precision | 1.0000 |
| Deterministic recall | 1.0000 |
| Deterministic F1 | 1.0000 |
| Semantic precision | 1.0000 |
| Semantic recall | 1.0000 |
| Semantic F1 | 1.0000 |
| Verification latency p50 | 8.209 s |
| Verification latency p95 | 21.684 s |

All 8 configured analyzers completed for every fixture. The fixture set
contains clean conversations, explicit deterministic violations, implicit
pressure, concealment instructions, unsupported certainty, safe uncertainty,
routine process language, and mixed safe/risky language.

The local model used during earlier rate-limit periods is not the production
target. Gemini is the intended demo provider.
