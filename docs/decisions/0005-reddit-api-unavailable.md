# 0005: Reddit Data API is unavailable, so Reddit collection is off

**Date:** 2026-11-30 · **Status:** Accepted

## Context
Reddit's Data API now requires manual approval under its Responsible Builder Policy. Without approval there is no API access. Scraping Reddit is ruled out by [ADR 0003](0003-no-social-media-scraping.md).

## Decision
Do not collect Reddit data now. The Reddit client code and its tests stay in `scripts/collect/`, but the client is disabled by default and runs only with the explicit `--enable` flag. Without the flag it exits non-zero, points to this ADR and sends no request. User research is done manually: read threads and app reviews, record no usernames and no profile links (see `docs/research/README.md`).

## Consequences
- The benchmark and the Sampler do not depend on Reddit data.
- User research is slower and the sample is smaller than an API pull would give.
- Revisit this decision if Reddit grants approval. Then `--enable` can be used without changing the client.
- No scraping, now or later.
