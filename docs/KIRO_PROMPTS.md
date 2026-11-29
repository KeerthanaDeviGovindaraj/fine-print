# Kiro spec prompts

Run these in order, one spec per feature. Before letting Kiro generate design and tasks, review and edit each `requirements.md`.

## 1. Data collection

```
Create a spec for data-collection scripts in Python under scripts/collect/. 1) Loaders for SciFact, PUBHEALTH and HealthVer that download from their official sources, record each file's license, and normalize claims to one schema: claim_id, claim_text, source_dataset, source_url, original_label, license. 2) A Google Fact Check Tools API client that searches health terms (supplement, cure, detox, sleep, testosterone) and stores claim text, verdict, publisher and URL, not article text. 3) An NIH DSLD API client that fetches product labels and stores ingredient, amount and unit. 4) A Reddit Data API client (OAuth app) for user research that pulls posts from a configurable subreddit list matching phrases like "is this legit" and "does X work", storing text, subreddit and date, with usernames dropped. Requirements: API keys only from environment variables; rate limiting and retries; idempotent runs that skip existing records; JSONL output under data/raw/ (gitignored); a sampling script that draws a stratified 160-claim benchmark candidate set; pytest tests using recorded fixtures with no network access.
```

## 2. Ingestion

```
Create a spec for the ingestion pipeline under scripts/ingest/. Inputs: PMC open-access XML (commercial-use subset only) and NIH Office of Dietary Supplements fact sheets. Chunk by section. Each chunk stores source_id, doi, pub_date, license, section, and extracted study details: population (human/animal/cell, group description), dose and unit, design (RCT, observational, review), sample size, funding statement. Store chunks in PostgreSQL with a pgvector embedding column and a tsvector column. Requirements: deterministic chunk IDs so benchmark labels stay stable across re-ingestion; idempotent re-runs; pytest fixtures with small sample documents and no network access.
```

## 3. Retrieval

```
Create a spec for retrieval under backend/app/retrieval/. Implement keyword search (Postgres full-text), vector search (pgvector), hybrid fusion (reciprocal rank fusion), and cross-encoder reranking, each behind one interface returning ranked chunk IDs with scores. Add an evaluation command that reports recall@5 and MRR per variant on benchmark/dev. Requirements: configurable top-k; a trace span per stage; tests with a seeded test database.
```

## 4. Claim extraction

```
Create a spec for claim extraction under backend/app/extraction/. Input: pasted text up to 5,000 characters. Output: a list of checkable health claims, each with the exact source span. Skip opinions, jokes and non-health statements. Use the LLM interface with a versioned prompt. Requirements: structured output validated with Pydantic; a test set of 30 inputs with expected claims; no network in unit tests (fake LLM).
```

## 5. Verdicts and citation checks

```
Create a spec for verdict generation and citation checking under backend/app/verdict/ and backend/app/checks/. For each claim and its reranked evidence, the LLM returns a verdict (Supported, Mixed, Weak, No good evidence, Can't assess) and an explanation where every sentence cites a chunk ID. An NLI model then checks each sentence against its cited chunk and removes unsupported sentences. Return "Can't assess" below a configurable threshold on retrieval score and citation pass rate. Stream results per claim over server-sent events. Requirements: fake LLM and fake NLI in unit tests; metrics for unsupported-sentence rate.
```

## 6. Misleading-pattern checks

```
Create a spec for misleading-pattern checks under backend/app/checks/patterns/. Checks: wrong population (study in animals, cells, or a group unlike the user), dose mismatch (compare a dose in the claim or a DSLD product label with the study dose, normalizing units), weak design (small sample, no control, correlation presented as cause), retracted study (look up DOIs in Crossref Retraction Watch data), funding conflict (disclosed funding from a company selling the product). Each check returns a flag, a short reason and the evidence used. Requirements: each check independently testable; precision and recall reported on benchmark/dev.
```

## 7. Evaluation harness

```
Create a spec for the evaluation harness under eval/. Run the full pipeline on benchmark/dev or benchmark/test and report: recall@5, MRR, verdict accuracy, pattern precision and recall, unsupported-sentence rate, correct declines, p95 latency and cost per check, separately for the dataset and real-world slices. Output a markdown report and a JSON summary. Add a GitHub Actions job that runs a 40-claim subset on pull requests and fails if verdict accuracy or citation pass rate drops more than 2 points against the main branch baseline.
```

## Later specs (weeks 3–4)

Web app, events and feature flags, Chrome extension, claim cache, video input, AWS deploy. Write these prompts when you reach them, using the same pattern: location, inputs, outputs, requirements, tests.
