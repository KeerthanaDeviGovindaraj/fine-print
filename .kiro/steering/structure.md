# Repository structure

```
fine-print/
├── backend/
│   ├── app/
│   │   ├── api/          # FastAPI routes (check, feedback, health)
│   │   ├── pipeline/     # orchestration of one claim check
│   │   ├── extraction/   # claim extraction
│   │   ├── retrieval/    # keyword, vector, hybrid, rerank
│   │   ├── verdict/      # verdict generation
│   │   ├── checks/       # citation check + misleading-pattern checks
│   │   ├── cache/        # near-duplicate claim cache
│   │   ├── events/       # event logging and feature flags
│   │   ├── llm/          # provider interface
│   │   ├── prompts/      # versioned prompt files
│   │   └── db/           # models, sessions, migrations
│   └── tests/
├── frontend/             # Next.js app
├── extension/            # Chrome extension
├── scripts/
│   ├── collect/          # dataset loaders and API clients
│   └── ingest/           # ingestion worker
├── benchmark/            # labeled claims, schema, data card
├── eval/                 # evaluation harness and reports
├── infra/                # Terraform for AWS
├── docs/                 # PRD, architecture, decisions, research
└── data/                 # local only, gitignored
```

## Conventions
- One feature per Kiro spec; spec folder names match the module (e.g. `.kiro/specs/retrieval/`).
- Tests mirror source paths: backend/app/retrieval/hybrid.py → backend/tests/retrieval/test_hybrid.py.
- New tradeoffs get a short record in docs/decisions/ using the template.
