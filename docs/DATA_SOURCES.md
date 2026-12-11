# Data sources

Every source, how it's used, and its license. **Confirm each license before ingesting or redistributing.** This file is a working record, not legal advice.

| Source | Use | License / terms | Verified on |
|---|---|---|---|
| PubMed Central Open Access | Research abstracts and full text | Commercial-use subset only (CC BY, CC0); keep each article's license | |
| PubMed via NCBI E-utilities | Abstracts and metadata | NCBI usage rules and rate limits; link back rather than republish | |
| NIH Office of Dietary Supplements fact sheets | Plain-language summaries, typical doses | US government work; check page reuse notes | |
| NIH Dietary Supplement Label Database (DSLD) | Product labels and doses | US government data, official API | |
| MedlinePlus | Consumer explanations | Government-written pages only; some content is licensed from other publishers | |
| Crossref Retraction Watch data | Retraction lookups by DOI | Openly available through Crossref; cite it | |
| SciFact | Benchmark claims | Check license (some research datasets are non-commercial) | |
| PUBHEALTH | Benchmark claims | Check license | |
| HealthVer | Benchmark claims | Check license | |
| Google Fact Check Tools API | Fact-checked claims | API key + API terms; store claim and verdict, link to articles | |
| Reddit Data API | **Unavailable.** Needs manual approval under Reddit's Responsible Builder Policy; see [ADR 0005](decisions/0005-reddit-api-unavailable.md). The client code stays in `scripts/collect/`, disabled by default (`--enable` required) | Registered app, rate limits, terms; usernames dropped, if ever enabled | |
| Manual user research | Replaces Reddit: threads and app reviews read by hand (see [research/README.md](research/README.md)) | No usernames or profile links recorded; paraphrase only | |

## Rules

- No scraping of social platforms. Real-world claims are copied by hand, without creator names.
- The benchmark and the Sampler never use Reddit data.
- Raw downloads live in `data/` (gitignored), never in the repo.
- The published benchmark includes only slices whose licenses allow redistribution; other slices ship as IDs plus a rebuild script.
