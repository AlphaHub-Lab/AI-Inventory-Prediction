# Local Qwen + RAG Evaluation

**Run date:** 2026-12-12  
**Checkpoint:** `Qwen/Qwen2.5-3B-Instruct`  
**Runtime:** local-only inference on an NVIDIA GeForce RTX 5060 Laptop GPU  
**Database:** disposable SQLite fixture; the hosted database was not used

## Results

The held-out `data/chatbot_benchmark.csv` set contains 40 questions. The benchmark ran through the local chatbot answer path with `CHATBOT_MODEL_LOCAL_ONLY=true`; policy questions used business-scoped knowledge chunks from the fixture.

| Metric | Result |
| --- | ---: |
| Cases | 40 |
| Intent accuracy | 100% |
| Tool call success | 90% |
| Tool/citation grounding proxy | 90% |
| Mean end-to-end response latency | 1,545 ms |
| Numeric guardrail fallbacks | 4 |

The model loaded from `.hf_cache` without downloading weights during the run. A separate authenticated API check confirmed that the local model response cited the signed-in business's `Stationery Return Policy` and did not expose another business's policy text. The temporary SQLite database and raw benchmark JSON output were removed after evaluation.

## How to read the metrics

- Intent accuracy compares the router's detected intent with the intent label embedded in each benchmark row.
- Tool success counts a non-empty tool result. A tool returning no data is counted as unsuccessful, even when an empty result is correct for the fixture.
- The grounding proxy counts whether a response has tool data or retrieved citations. Its complement is **not** a semantic unsupported-claim rate and must not be reported as one.
- Four generations contained numeric facts not present in the validated result or retrieved text. The numeric guard rejected those generations and returned the deterministic, validated response instead.
- Mean latency includes the model's cold load on the first question and reflects this machine and this fixture. It is not a production SLA.

This is an integration smoke evaluation, not a measure of live inventory accuracy or production chatbot quality. The fixture contains only a small amount of seeded test data. A production evaluation needs representative, tenant-approved conversations, real database coverage, expected tool outputs, and a semantic groundedness review.
