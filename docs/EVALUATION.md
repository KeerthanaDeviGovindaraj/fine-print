# Evaluation

Accuracy is measured three ways: a benchmark, an expert review, and regression gates in CI.

## Benchmark

About 200 claims in two slices, always reported separately:

| Slice | Size | Source |
|---|---|---|
| Dataset claims | ~160 | Sampled from SciFact, PUBHEALTH, HealthVer and the Google Fact Check Tools API |
| Real-world claims | ~40 | Copied by hand from public posts and product pages; claim text, source type and date only |

About 30 claims the corpus cannot answer are included to test declining. Data are split into **dev** (tuning) and **test** (held out, never tuned on). Format and data card: [../benchmark/README.md](../benchmark/README.md).

## Metrics

| Metric | What it measures |
|---|---|
| Recall@5, MRR | Did retrieval find the gold evidence? |
| Verdict accuracy | Correct verdict label |
| Pattern precision / recall | Correct misleading-pattern flags |
| Unsupported-sentence rate | Explanation sentences not backed by their citation |
| Correct declines | "Can't assess" on unanswerable claims |
| p95 latency, cost per check | Production readiness |

## Ablations

Each variant is run on the test set and reported in the README: keyword only → vector only → hybrid → hybrid + rerank → + citation checks → + pattern checks.

## Expert review

A public health or nutrition reviewer labels 50 claims blind. Report the agreement rate and list the disagreements.

## CI gates

- A fast 40-claim subset runs on every pull request.
- The full set runs nightly.
- A pull request fails if verdict accuracy or citation pass rate drops by more than 2 points against `main`.
