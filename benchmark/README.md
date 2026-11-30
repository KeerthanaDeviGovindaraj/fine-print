# Benchmark: data card (draft)

About 200 health claims labeled with a verdict, misleading pattern and supporting evidence, used to measure Fine Print's accuracy.

## Slices

| Slice | Size | How collected |
|---|---|---|
| dataset | ~160 | Stratified sample from SciFact, PUBHEALTH, HealthVer and the Google Fact Check Tools API |
| real_world | ~40 | Copied by hand from public posts and product pages. Claim text, source type and date only; no creator names |

~30 claims are intentionally unanswerable from the corpus, to test "Can't assess".

## Derived labels in the dataset slice

Candidate claims keep their source's `original_label` and a `label_source` field. `label_source` is `verbatim` when `original_label` is the dataset's own claim-level label (PUBHEALTH, HealthVer, and fact-check verdicts), and `derived` when the collection scripts computed it. Only SciFact labels are derived, because SciFact has no claim-level label.

SciFact rule: collect the distinct `label` values over all evidence entries of all cited documents of the claim.

| Evidence labels | `original_label` |
|---|---|
| none (empty evidence) | `NOT_ENOUGH_INFO` |
| only `SUPPORT` | `SUPPORT` |
| only `CONTRADICT` | `CONTRADICT` |
| both | `CONTRADICT,SUPPORT` (sorted alphabetically, joined with a comma) |

SciFact train and dev claims are used. Test claims are skipped because their labels are withheld. Claims without evidence are kept. Treat derived labels as a starting hint, not as a gold verdict; set `gold_verdict` yourself.

## Splits

`dev` for tuning, `test` held out and never tuned on. Split is stratified by slice and verdict.

## Fields

| Field | Type | Description |
|---|---|---|
| claim_id | string | Deterministic ID |
| slice | dataset / real_world | |
| split | dev / test | |
| claim_text | string | The claim as stated |
| source_type | string | e.g. scifact, pubhealth, healthver, fact_check_api, social_post, product_page |
| source_url | string | Dataset or fact-check URL; empty for social posts |
| date_collected | date | |
| topic | supplements / nutrition / sleep / exercise / other | |
| gold_verdict | Supported / Mixed / Weak / No good evidence / Can't assess | |
| gold_patterns | list | wrong_population, dose_mismatch, weak_design, retracted, funding_conflict |
| gold_evidence_ids | list | Chunk IDs or DOIs supporting the label |
| labeler_notes | string | Short reasoning |
| license | string | License of the source record |

## Labeling guide

- **Supported:** consistent human evidence from controlled studies at a comparable dose.
- **Mixed:** credible studies disagree.
- **Weak:** only small, uncontrolled, animal or cell studies.
- **No good evidence:** no relevant research found, or research contradicts the claim.
- **Can't assess:** the corpus doesn't contain enough to judge.

## Limits

Labels are by one non-clinician labeler, checked against an expert review of 50 claims. Real-world slice is small. Dataset claims are cleaner than real social posts.

## License

Each record keeps its source license. Slices that can't be redistributed ship as IDs plus a rebuild script.
