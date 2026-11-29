# 0001: One PostgreSQL database with pgvector

**Date:** 2026-11-29 · **Status:** Accepted

## Context
The pipeline needs vector search, keyword search, a claim cache and an event table.

## Options
1. **PostgreSQL + pgvector + full-text search:** one system, transactional, familiar; vector search slower than dedicated engines at very large scale.
2. **Separate vector database plus Postgres:** faster vector search at scale; two systems to run, sync and pay for.

## Decision
Option 1. The corpus is tens of thousands of chunks, well within pgvector's comfortable range, and keyword and vector search can be fused in one query.

## Consequences
Simpler deployment and testing. Revisit if the corpus grows past a few million chunks or p95 retrieval latency exceeds its budget.
