# Fine Print

**Checks health claims against published research and explains how they mislead.**

Paste a caption, a product page or a video link. Fine Print pulls out each health claim, checks it against research, and returns a verdict per claim with sources, plus the specific way the claim misuses evidence.

> **Status:** in development (week 1 of 4).
> **Not medical advice.** Fine Print is an educational tool. It does not diagnose, treat, or give personal dosing advice.

## Example

> **Input:** "Magnesium glycinate fixes your sleep. Clinically proven. 200 mg a night."
>
> **Claim 1 — "Magnesium improves sleep":** *Mixed evidence.* Small trials in older adults with low magnesium show modest effects; results in healthy young adults are inconsistent. [sources]
>
> **Claim 2 — "Clinically proven at 200 mg":** *Misleading: dose mismatch.* The cited trial used a different dose and population. [sources]

*(Illustrative example; real outputs will replace this once the pipeline runs.)*

## What makes it different

| | Fine Print |
|---|---|
| **Starts from a claim, not a question** | Works on the messy text people actually see |
| **Explains how a claim misleads** | Wrong population, dose mismatch, weak design, retracted study, funding conflict |
| **Every sentence is checked** | Explanations are verified against the cited study; unsupported sentences are removed |
| **Declines when evidence is thin** | Returns "Can't assess" instead of guessing |
| **Accuracy is measured in public** | Benchmark results and an expert review are published in this repo |

## Results

Numbers are filled in as the evaluation runs. See [docs/EVALUATION.md](docs/EVALUATION.md).

| Variant | Recall@5 | Verdict accuracy | Unsupported sentences | p95 time to first verdict |
|---|---|---|---|---|
| Keyword search only | TBD | TBD | TBD | TBD |
| Hybrid + rerank | TBD | TBD | TBD | TBD |
| + citation checks | TBD | TBD | TBD | TBD |
| + pattern checks | TBD | TBD | TBD | TBD |

## Architecture

FastAPI service · PostgreSQL with pgvector · React/Next.js frontend · Chrome extension. Details and diagram: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Getting started

Setup instructions arrive with the first runnable version (week 1). Planned:

```bash
cp .env.example .env      # add your API keys
docker compose up         # Postgres + API + frontend
```

## Data collection

The collection scripts in `scripts/collect/` build the raw data for the evidence corpus and the benchmark. Output is JSONL under `data/raw/` (gitignored), with a `license_manifest.jsonl` recording each source's license and checksum. Re-running a script skips records it already has.

```bash
python3.12 -m venv .venv && source .venv/bin/activate
cd scripts && pip install -e ".[dev]"
pytest                                   # offline tests, no network

python -m collect.scifact                # SciFact
python -m collect.pubhealth              # PUBHEALTH (or --from-file PUBHEALTH.zip)
python -m collect.healthver              # HealthVer (train, dev, test)
python -m collect.dsld --query melatonin # NIH DSLD labels, no key needed
python -m collect.fact_check --term supplement --max-pages 1   # needs GOOGLE_FACT_CHECK_API_KEY
python -m collect.sampler                # stratified 160-claim benchmark candidate set
```

API keys come from environment variables only (see `.env.example`). Licenses are set by hand in `config/licenses.yaml`, topics in `config/topics.yaml` and verdict categories in `config/verdicts.yaml`; the sampler reads all three at run time, so editing them needs no re-collection. The Reddit client is disabled by default because Reddit's Data API requires manual approval ([ADR 0005](docs/decisions/0005-reddit-api-unavailable.md)); user research is done manually instead.

## Docs

| Doc | What's in it |
|---|---|
| [PRD](docs/PRD.md) | Problem, users, scope, metrics |
| [Architecture](docs/ARCHITECTURE.md) | Pipeline, data stores, stack |
| [Evaluation](docs/EVALUATION.md) | Benchmark, metrics, CI gates |
| [Data sources](docs/DATA_SOURCES.md) | Every source and its license |
| [Safety](docs/SAFETY.md) | What the product will and won't do |
| [Research](docs/research/README.md) | How user research was done and what it found |
| [Decisions](docs/decisions/) | Short records of key tradeoffs |
| [Kiro prompts](docs/KIRO_PROMPTS.md) | Spec prompts used to build each feature |

## License

Code: MIT (see [LICENSE](LICENSE)). Data from third-party sources keeps its original license; see [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md).
