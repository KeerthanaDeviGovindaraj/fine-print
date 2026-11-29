# Architecture

One FastAPI service runs the check pipeline. One PostgreSQL database (with pgvector) holds evidence, the claim cache and events. A background worker handles ingestion.

```mermaid
flowchart TD
    A[Web app / Chrome extension<br/>text, link, screenshot, video] --> B[Claim extraction<br/>LLM splits input into claims]
    B --> C{Claim cache<br/>near-duplicate checked before?}
    C -- hit --> G[Streamed verdict card]
    C -- miss --> D[Hybrid retrieval + reranking]
    D --> E[Verdict + explanation<br/>LLM drafts with citations]
    E --> F[Citation and pattern checks<br/>drop unsupported lines, flag misuse]
    F --> G
    G -- events --> M[Metrics dashboard<br/>funnel, A/B results]

    S[Research sources<br/>PMC OA, NIH fact sheets] --> I[Ingestion worker<br/>chunk, embed, tag study details]
    I --> P[(PostgreSQL + pgvector<br/>evidence, cache, events)]
    P -- evidence --> D
    R[Crossref Retraction Watch data] -- retractions --> F
    L[NIH DSLD labels] -- doses --> F
```

## Pipeline steps

| Step | What it does | Notes |
|---|---|---|
| Claim extraction | Splits input into individual, checkable health claims | Ignores opinions and jokes; smaller, cheaper model |
| Claim cache | Reuses verdicts for near-duplicate claims | Embedding similarity + threshold; invalidated when the corpus updates |
| Hybrid retrieval | Postgres full-text search + pgvector, fused, then a cross-encoder reranker | Report recall@5 and MRR per variant |
| Verdict | LLM writes a verdict and explanation with forced citations | Five verdict labels including "Can't assess" |
| Citation check | NLI model checks each sentence against its cited chunk | Unsupported sentences removed |
| Pattern checks | Population, dose mismatch, design, retraction, funding | Uses study-detail tags from ingestion, DSLD labels, Crossref data |

## Stack

| Layer | Choice |
|---|---|
| Frontend | React, TypeScript, Next.js |
| Extension | Chrome extension (Manifest V3) |
| API | FastAPI with server-sent events |
| Data | PostgreSQL, pgvector, Postgres full-text search |
| Models | LLM (extraction, verdicts), embedding model, cross-encoder reranker, NLI model |
| Video | Speech-to-text (e.g. Whisper) |
| Experiments | Feature flags + event table |
| Quality | pytest, Vitest, GitHub Actions evaluation gates |
| Observability | OpenTelemetry tracing per pipeline step |
| Deploy | Docker; AWS via Terraform |

Key decisions are recorded in [decisions/](decisions/).
