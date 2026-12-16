# Implementation Plan: Data Collection Scripts

## Overview

Implementation language is Python 3.12 (as in the design). The work builds the `scripts/collect/` package bottom-up: packaging and config files, then shared infrastructure (records, storage, rate limiting, retries, env handling), then config parsing and the topic tagger, then each collection script, then the Sampler, and finally cross-script tests and the CI job. Each step is wired into the previous ones so no code is left orphaned. Tests never use the network.

## Tasks

- [x] 1. Packaging, config files and repository hygiene
  - [x] 1.1 Create the `scripts/` project skeleton and test harness
    - Create `scripts/pyproject.toml` exactly as in the design (setuptools, `requests`, `PyYAML`, dev extras, `[project.scripts]` entry points, pytest and ruff config)
    - Create `scripts/collect/__init__.py`, `scripts/collect/common/__init__.py` and `scripts/collect/common/paths.py` (`REPO_ROOT`, default `config/` and `data/raw/` paths)
    - Create `scripts/tests/conftest.py` with the autouse socket guard (error names the attempted host), a deterministic Hypothesis profile, `tmp_path`-based `raw_dir`, `licenses_yaml` and `topics_yaml` fixtures, and a session-finish hook that fails the run when it exceeds 60 seconds
    - Create the empty `scripts/tests/fixtures/` directory with a `.gitkeep`
    - _Requirements: 12.1, 12.2, 12.9, 9.5_

  - [x] 1.2 Add the hand-maintained config files and verify `.env.example` and `.gitignore`
    - Create `config/licenses.yaml` with entries for `scifact`, `pubhealth`, `healthver`, `fact_check_api`, `dsld` and `reddit`, shaped as in the design
    - Create `config/topics.yaml` with the four in-scope topics in priority order (`supplements`, `nutrition`, `sleep`, `exercise`) and starter keywords
    - Create or confirm `config/verdicts.yaml` with `categories`, `labels` (including `NOT_ENOUGH_INFO` and `CONTRADICT,SUPPORT` for SciFact) and optional `weights`, shaped as in the design
    - Confirm `.env.example` lists `GOOGLE_FACT_CHECK_API_KEY`, `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET` (empty values) and `REDDIT_USER_AGENT`, and has no `DSLD_API_KEY`; edit it only if something is missing
    - Confirm `.gitignore` ignores everything under `data/raw/` except `.gitkeep` (the existing `data/*` rule already does); edit it only if needed
    - _Requirements: 6.5, 9.4, 11.6, 3.2_

  - [x]* 1.3 Write repository hygiene tests
    - Create `scripts/tests/test_repo_hygiene.py` with `test_env_example_contents`, `test_gitignore_covers_raw_dir` (uses `git check-ignore`) and `test_fixture_hygiene` (static scan for keys, tokens, Authorization values, emails and Reddit usernames)
    - _Requirements: 6.5, 9.4, 12.8, 12.17_

  - [x] 1.4 Write the network guard test (required)
    - Create `scripts/tests/test_network_guard.py` with `test_network_guard_blocks_connections`: an attempted socket connection fails with an error that names the attempted host, proving the autouse guard from `conftest.py` is active
    - _Requirements: 12.1, 12.2_

- [x] 2. Record models, IDs and idempotent storage
  - [x] 2.1 Implement `common/records.py` and `common/ids.py`
    - Frozen dataclasses `ClaimRecord` (including `label_source`), `FactCheckRecord`, `LabelIngredientRecord` (`product_id`, `ingredient`, `amount`, `unit`, `unit_raw`, `amount_disclosed`; update the existing four-field record), `RedditPostRecord`, `LicenseManifestEntry`, `CandidateRecord`
    - `to_json_line` / `from_json_line` helpers (UTF-8, one object per line, single trailing newline)
    - `derive_claim_id(dataset_name, native_id)` and the fact-check key `sha256(claim_text|publisher|url)`
    - _Requirements: 1.4, 1.5, 1.11, 4.8, 8.4, 9.1, 10.5_

  - [x] 2.2 Write property test for record JSON round trip
    - File: `scripts/tests/test_property_roundtrip.py`; the Label_Ingredient_Record generator covers null `amount`/`unit`/`unit_raw` and `amount_disclosed` false
    - **Property 1: Record JSON round trip**
    - **Validates: Requirements 1.11, 4.8, 9.1, 10.16**

  - [x] 2.3 Write property test for deterministic claim_id
    - File: `scripts/tests/test_property_claim_id.py`
    - **Property 2: Deterministic claim_id**
    - **Validates: Requirements 1.5**

  - [x] 2.4 Implement `common/storage.py` and `common/license_manifest.py`
    - `JsonlStore` with `load_existing_keys` (logs 1-based line numbers of unparseable lines, leaves them untouched), `append_if_new`, directory creation, `StorageError`, and written/skipped-existing/skipped-invalid counters with an end-of-run log line
    - `LicenseManifest` writer appending to `license_manifest.jsonl` through the same store mechanics
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.6, 8.7, 8.8, 9.1, 9.2, 9.3, 9.5, 11.6_

  - [x] 2.5 Write property test for idempotent rerun
    - File: `scripts/tests/test_property_idempotent.py`
    - **Property 3: Idempotent rerun**
    - **Validates: Requirements 8.3, 8.4, 8.5, 8.6, 8.9**

  - [x]* 2.6 Write unit tests for storage and manifest
    - File: `scripts/tests/test_storage.py` with `test_store_isolates_malformed_lines` (uses `fixtures/store/mixed_valid_invalid.jsonl`), `test_output_dir_created_and_unwritable`, `test_output_dir_override`
    - _Requirements: 8.7, 9.2, 9.3, 9.5_

- [x] 3. Shared HTTP infrastructure
  - [x] 3.1 Implement `common/rate_limiter.py`
    - Token-bucket `RateLimiter` keyed by source, rps in (0, 100], injectable clock, `acquire()`
    - _Requirements: 7.1_

  - [x] 3.2 Implement `common/retry.py`
    - `RetryPolicy` with retry on timeout, connection error, 429 and 5xx; backoff 1s x2 capped at 60s; 1 to 10 attempts (default 5); `Retry-After` handling (max of backoff and header, cap 300s, stop above 300s); no retry on other 4xx; `RetryOutcome` result
    - _Requirements: 7.2, 7.3, 7.4, 7.5, 7.7_

  - [x] 3.3 Implement `common/env.py`, `common/hosts.py` and `common/http.py`
    - `require_env`, `MissingEnvError`, `REDACTED_ENV_NAMES`, `redact`
    - `ALLOWED_MIRROR_HOSTS`, `check_host_allowed`, `DisallowedHostError`; per-source host allow-list that blocks and reports requests to other hosts
    - `HttpClient` wrapping `requests.Session` with `RateLimiter`, `RetryPolicy`, per-request timeout (1 to 120s, default 30) and redaction of logged errors
    - _Requirements: 1.2, 1.13, 1.14, 6.1, 6.2, 6.3, 6.4, 7.6, 11.5, 11.7_

  - [x] 3.4 Write property test for retry schedule bounds
    - File: `scripts/tests/test_property_retry.py`, using a fake transport and fake clock
    - **Property 5: Retry schedule bounds**
    - **Validates: Requirements 7.2, 7.3, 7.5, 7.7**

  - [x]* 3.5 Write unit tests for rate limiter and retry policy
    - Files: `scripts/tests/test_rate_limiter.py` (`test_rate_limiter_window`, rates 0.5, 1, 10, 100 and invalid 0 and 101) and `scripts/tests/test_retry.py` (`test_retry_examples`: 429 with `Retry-After: 5`, 503 then 200, 404, `Retry-After: 301`, five failures)
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.7, 12.3_

  - [x]* 3.6 Write unit tests for env, hosts and HTTP client
    - File: `scripts/tests/test_http_env.py` with `test_env_missing_variables`, `test_redaction_hides_secrets`, `test_request_timeout_applied`, `test_blocked_host_reported_and_run_continues`
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 7.6, 11.5, 11.7_

- [x] 4. Config parsing and topic tagger
  - [x] 4.1 Implement `common/license_config.py` and `common/topic_config.py`
    - `load_license_config`, `LicenseEntry`, `require(source_name)`, `LicenseConfigError` (missing file, unparseable file, missing or malformed entry)
    - `load_topic_config`, `TopicConfig`, `TopicConfigError` with all validation rules (four topics exactly once, no unknown topic, 1 to 200 keywords, 1 to 100 chars after trim)
    - _Requirements: 1.8, 2.13, 3.2, 3.7, 4.10, 5.20, 10.18, 11.8_

  - [x] 4.2 Implement `common/topic_tagger.py`
    - `TopicTagger` precompiling one regex per keyword (case-insensitive, whitespace runs between words, optional `s`/`es`, alphanumeric boundaries), `tag(claim_text)` returning the first matching in-scope topic in config order or `out_of_scope`
    - _Requirements: 3.1, 3.3, 3.4, 3.5, 3.6, 3.9_

  - [x] 4.3 Write property test for topic matching
    - File: `scripts/tests/test_property_topic_tagger.py`
    - **Property 8: Topic matching**
    - **Validates: Requirements 3.1, 3.3, 3.4, 3.5, 3.6, 3.9**

  - [x]* 4.4 Write unit tests for config validation and tagger examples
    - File: `scripts/tests/test_configs.py` with `test_topic_config_validation` (missing topic, duplicate, unknown topic, empty list, 201 keywords, empty keyword), `test_topic_tagger_examples` (all Req 3.9 examples, plus swapped topic order), and license config error cases
    - _Requirements: 3.2, 3.7, 3.9, 12.3, 12.10, 12.20_

- [x] 5. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 6. Dataset loaders
  - [x] 6.1 Implement `common/dataset_loader.py` (`BaseDatasetLoader`)
    - Parameterize the base class by an ordered list of `SourceFile(name, primary_url, mirrors)` per dataset, a constant `label_source` and a `parse(source_file_name, raw_bytes)` per dataset; all Source_Files of a dataset write to one output file
    - Run order: license check (before any request and before reading any local file), mirror host validation for every Source_File, `--from-file` resolution (match by file name, error on unmatched Source_Files or unknown names, no mixing of downloaded and local files), obtain bytes for every Source_File (local read, or primary download with mirror fallback), SHA-256 and timestamp per file, parse every file, then write (all-or-nothing): row filtering that counts each skipped row under one Skip_Reason (`malformed_row`, `empty_claim_text`, `empty_label`), `ClaimRecord` writing via `JsonlStore`, one manifest entry per Source_File
    - Add `SkipCounts` and `LoadResult` (`written`, `skipped_existing`, `skipped_rows` equal to `skips.total`, `skips`, `written_per_file`, `label_counts`) as in the design, and `log_run_report(result)` that writes the Run_Report once at the end: one Skip_Summary line with all three reason counts (zero counts shown), one line with records written per Source_File (with the difference to an optional configured `expected_rows`, no exit status change), and a hook for dataset-specific lines; emit no per-row warning
    - `source_url` set to the URL actually used, or to the original primary URL for a Local_File; manifest `url` follows the same rule and the checksum comes from the bytes read; `original_label` copied verbatim where the dataset has a claim-level label; `label_source` written on every record; never imports `topic_config` or `verdict_config`
    - CLI plumbing shared by all scripts (`--config-dir`, `--output-dir`, repeatable `--from-file`, non-zero exit on typed errors)
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10, 1.12, 1.13, 1.14, 1.15, 1.16, 1.22, 1.24, 1.25, 1.26, 1.27, 1.28, 1.29, 1.30, 1.31, 1.32, 1.34, 1.35, 1.36, 1.38, 3.8, 9.5_

  - [x] 6.2 Implement `scifact.py`, `pubhealth.py` and `healthver.py`
    - Per-dataset Source_Files with primary URLs and ordered mirrors, `parse`, `native_id`, `claim_text`, `original_label`, and `main()` entry points matching `[project.scripts]`
    - SciFact: Source_Files `claims_train.jsonl` and `claims_dev.jsonl` only (test claims skipped), `label_source = "derived"`, and the pure function `derive_scifact_label(evidence)` implementing the Evidence_Label_Rule (empty gives `NOT_ENOUGH_INFO`, one value gives that value, both give `CONTRADICT,SUPPORT`); claims with empty evidence are kept
    - PUBHEALTH: one Source_File (or one per split if the source has split files; `expected_rows` is left unset until the published split sizes are verified from the dataset README or paper), `label_source = "verbatim"`; parse the TSV with `csv.reader` and tab delimiter using proper quoting (never `QUOTE_NONE`) so quoted fields with tabs or newlines stay in one row, and treat a row with the wrong column count as `malformed_row`; rows are not filtered by label value (labels outside true/false/mixture/unproven are kept verbatim and the Sampler's verdict mapping excludes them); a whitespace-only label is an empty label (`empty_label`, skipped); the undocumented-label counts go into `LoadResult.label_counts` and the Run_Report through the base class hook, not into a separate log call
    - SciFact and HealthVer: unreadable rows or lines are `malformed_row` (HealthVer also applies `empty_label`)
    - HealthVer: Source_Files `healthver_train.csv`, `healthver_dev.csv` and `healthver_test.csv`, each with its own mirrors, all written to `healthver.jsonl`, `label_source = "verbatim"`
    - _Requirements: 1.1, 1.3, 1.4, 1.5, 1.6, 1.15, 1.17, 1.18, 1.19, 1.20, 1.21, 1.22, 1.23, 1.33, 1.34, 1.35, 1.37_

  - [x]* 6.3 Write loader tests with recorded fixtures
    - Create fixtures under `scripts/tests/fixtures/{scifact,pubhealth,healthver}/` (`sample.*`, `corrupt.*`; SciFact train and dev claim files with empty, single-label and both-label evidence; HealthVer `healthver_train.csv`, `healthver_dev.csv`, `healthver_test.csv`)
    - File: `scripts/tests/test_loaders.py` with `test_<dataset>_loader_writes_records`, `test_loader_original_label_verbatim` (PUBHEALTH and HealthVer, `label_source` verbatim), `test_loader_skips_blank_claim_rows`, `test_loader_skip_reasons_and_single_report_line` (whitespace-only label, whitespace-only claim text, unreadable row; exactly one Skip_Summary line with zero counts shown; total equals `LoadResult.skipped_rows`; no per-row warning), `test_loader_unparseable_file_exits_nonzero`, `test_loader_mirror_fallback`, `test_loader_all_sources_fail`, `test_loader_manifest_entry`, `test_loader_rejects_disallowed_mirror_host`, `test_loader_ignores_topic_and_verdict_config`, and a license-missing test per loader
    - PUBHEALTH parsing and report tests: `test_pubhealth_quoted_tab_and_newline_one_row` (fixture `quoted_fields.tsv` with a quoted field holding a tab and a newline stays one row; a wrong-column-count row is `malformed_row`) and `test_pubhealth_run_report_labels_and_split_counts` (sorted undocumented-label counts and records written per Source_File in the Run_Report; configured `expected_rows` reports a difference without changing the exit status; no published split sizes asserted in tests)
    - SciFact derived-label tests: `test_scifact_derived_label_examples` (no evidence, one label also across several documents, both labels in either order, `label_source` derived), `test_derive_scifact_label`, `test_scifact_skips_test_claims`
    - HealthVer multi-file tests: `test_healthver_three_splits_one_output_three_manifest_entries` (one `healthver.jsonl`, one manifest entry per file with file name, URL used, license, `redistributable`, SHA-256, timestamp) and `test_healthver_one_file_fails_writes_nothing` (no records, no manifest entries, non-zero exit)
    - `--from-file` tests (offline, socket guard active): `test_<dataset>_from_file_no_requests` (one per dataset), `test_from_file_source_url_manifest_and_claim_id` (original primary URL as `source_url` and manifest `url`, checksum of local bytes, `claim_id` equal to the downloaded case), `test_from_file_license_checked_first_and_missing_file`, `test_healthver_from_file_matching` (repeatable, matched by name, only some files, unknown file name)
    - _Requirements: 1.1 to 1.38, 3.8, 10.23, 11.8, 12.3, 12.13, 12.14, 12.18, 12.20, 12.21, 12.22, 12.23, 12.24, 12.25, 12.29, 12.30, 12.31_

- [x] 7. Fact Check client
  - [x] 7.1 Implement `fact_check.py`
    - `FactCheckClient.run` with default and custom search terms (1 to 50 terms, 1 to 100 chars), `languageCode=en` on every page request, per-term page limit `max_pages` (`--max-pages`, integer 1 to 20, default 20; invalid values exit with status 2 naming `max_pages` before any request, via `parse_max_pages`), review skipping with logged field name, claimant and article text omitted, empty-term logging, per-term failure handling with non-zero exit at the end, key `sha256(claim_text|publisher|url)`, license check, `require_env` for `GOOGLE_FACT_CHECK_API_KEY`, and `main()`
    - _Requirements: 2.1 to 2.14, 6.2, 6.3, 6.4, 7.4, 11.1, 11.4_

  - [x]* 7.2 Write Fact Check client tests
    - Fixtures under `scripts/tests/fixtures/fact_check/` (`multi_review.json`, `with_claimant.json`, `page1.json`, `page2.json`, `empty.json`); the 429-then-200 fixtures are created by required task 7.3 and not needed here
    - File: `scripts/tests/test_fact_check.py` covering `test_fact_check_maps_reviews`, `..._omits_claimant_and_article_text`, `..._paging_and_language_code`, `..._page_limit_default_20`, `..._max_pages_1`, `..._max_pages_invalid` (0, 21 and a non-integer fail before any request), `..._default_and_custom_terms`, `..._empty_result_logged`, `..._failure_continues_and_exits_nonzero`
    - _Requirements: 2.1 to 2.12, 2.14, 12.3, 12.15, 12.18, 12.35_

  - [x] 7.3 Write Fact Check 429-then-200 test (required)
    - Create the fixtures `scripts/tests/fixtures/fact_check/rate_limited_429.json` and `success_200.json` (optional task 7.2 does not need them)
    - File: `scripts/tests/test_fact_check_429.py` with `test_fact_check_429_then_200`: the first response is 429, the retry succeeds, and the records from the 200 page are written
    - _Requirements: 2.1, 7.2, 7.4, 12.3, 12.4_

- [x] 8. DSLD client
  - [x] 8.1 Implement `dsld.py`
    - `DsldClient.run` with paging until an empty page or the reported total, one `LabelIngredientRecord` per product and ingredient built by the pure function `build_ingredient_record` (unit `NP` gives null `amount` and `unit`, `unit_raw` `NP`, `amount_disclosed` false; any other record has `amount_disclosed` true and `unit_raw` equal to the API unit string, or null when absent), key `(product_id, ingredient)`, per-query failure handling with non-zero exit at the end, license check, manifest entry per output file, and `main()`
    - Live paging verification against the real API is a manual smoke check, not a pytest test
    - _Requirements: 4.1 to 4.7, 4.9 to 4.12, 6.2, 7.4_

  - [x]* 8.2 Write DSLD client tests
    - Fixtures under `scripts/tests/fixtures/dsld/` (`page1.json`, `page2.json`, `empty.json`, `duplicates_and_missing.json`); the 429-then-200 fixtures are created by required task 8.3 and not needed here
    - File: `scripts/tests/test_dsld.py` covering `test_dsld_writes_ingredients`, `test_dsld_dedup_and_null_fields`, `test_dsld_failure_continues_and_exits_nonzero`, `test_dsld_manifest_and_license`, and `test_dsld_np_unit_and_unit_raw` (fixture `fixtures/dsld/np_unit.json`: an `NP` ingredient gives null `amount` and `unit`, `unit_raw` `NP`, `amount_disclosed` false; a normal unit and a missing unit give `amount_disclosed` true; exact six fields; JSON round trip)
    - _Requirements: 4.1 to 4.12, 12.3, 12.18, 12.32_

  - [x] 8.3 Write DSLD 429-then-200 test (required)
    - Create the fixtures `scripts/tests/fixtures/dsld/rate_limited_429.json` and `success_200.json` (optional task 8.2 does not need them)
    - File: `scripts/tests/test_dsld_429.py` with `test_dsld_429_then_200`: the first response is 429, the retry succeeds, and the ingredient records from the 200 page are written
    - _Requirements: 4.1, 7.2, 7.4, 12.3, 12.4_

- [x] 9. Reddit client
  - [x] 9.1 Implement `reddit.py`
    - Disabled by default: `main(argv)` takes the flag `--enable` (default off) and, without it, exits non-zero with a message that points to `docs/decisions/0005-reddit-api-unavailable.md`, before settings validation, the license check, `require_env` and the OAuth call, sending no request and writing no record or manifest entry; the `RedditClient` class has no such flag; the client is in no default or aggregate run
    - With `--enable`: settings validation before any request (subreddit list, `max_posts_per_subreddit` 1 to 1000 default 100, `window_months` 1 to 120 default 12, regex validity), license check, `require_env` for the three Reddit variables, OAuth with credential-free error messages, calendar-month window with end-of-month clamping, default phrase patterns, `u/<name>` and `/u/<name>` replacement with `[user]`, identity fields excluded, per-subreddit counting that includes already-stored posts, skipping inaccessible subreddits, failure handling, separate output file, manifest entry, and `main()`
    - Expose `RedditClient._scrub_mentions` for direct testing
    - _Requirements: 5.1 to 5.24, 6.2, 6.3, 6.4, 7.4, 11.1, 11.2, 11.4_

  - [x]* 9.2 Write Reddit client tests
    - Fixtures under `scripts/tests/fixtures/reddit/`: create `token_401.json`, `listing.json`, `dated_listing.json` and `forbidden.json`; reuse `token.json` (created by required task 9.4) and `with_authors.json` (created by required task 9.5)
    - File: `scripts/tests/test_reddit.py`: tests that go through `main` pass `--enable`, the others call `RedditClient` directly; covering `test_reddit_disabled_without_enable` (non-zero exit, message names the ADR, 0 requests, nothing written, also with missing env and invalid settings), `test_reddit_enable_behaves_as_before`, `test_reddit_auth_and_query`, `..._phrase_patterns`, `..._date_window_and_cap`, `..._window_month_clamping`, `..._settings_validation`, `..._auth_rejected`, `..._inaccessible_subreddit_skipped`, `..._failure_exits_nonzero`, `..._output_separate_file_and_manifest`
    - _Requirements: 5.1 to 5.24, 8.9, 12.3, 12.34_

  - [x] 9.3 Write property test for forbidden fields
    - File: `scripts/tests/test_property_forbidden_fields.py`, using a shared `assert_no_forbidden_fields` helper against the Fact Check, DSLD and Reddit record builders and `_scrub_mentions`
    - **Property 4: Forbidden fields are never written**
    - **Validates: Requirements 2.4, 2.5, 2.6, 5.6, 5.7, 11.1, 11.2, 11.3, 11.4**

  - [x] 9.4 Write Reddit 429-then-200 test (required)
    - Create the fixtures `scripts/tests/fixtures/reddit/token.json` (shared with later tasks), `rate_limited_429.json` and `success_200.json`; optional task 9.2 reuses `token.json`
    - File: `scripts/tests/test_reddit_429.py` (calls `RedditClient` directly or `main` with `--enable`) with `test_reddit_429_then_200`: the first listing response is 429, the retry succeeds, and the posts from the 200 page are written
    - _Requirements: 5.1, 7.2, 7.4, 12.3, 12.4_

  - [x] 9.5 Write Reddit username scrub test (required)
    - Create the fixture `scripts/tests/fixtures/reddit/with_authors.json` (posts carrying author fields and `u/<name>` and `/u/<name>` mentions, using synthetic names only); optional task 9.2 reuses it; reuse `token.json` from task 9.4
    - File: `scripts/tests/test_reddit_scrub.py` (calls `RedditClient` directly or `main` with `--enable`) with `test_reddit_removes_authors_and_mentions`: no author or identity field is written and mentions are replaced with `[user]`
    - _Requirements: 5.6, 5.7, 12.6, 12.16_

- [x] 10. Sampler
  - [x] 10.1 Implement `sampler.py`
    - Create `common/verdict_config.py` (`load_verdict_config`, `VerdictConfig`, `normalize_label`, `category_for`, `weight_for`, `VerdictConfigError`) implementing the `config/verdicts.yaml` shape and validation from the design; only the Sampler imports it
    - Structure `sampler.py` as module-level functions: `sample(...)`, `run(...)`, `main(...)` and `_allocate_strata(sizes, weights, total=160) -> (allocation, shortfall)` (no Sampler class)
    - Load and validate all three configs (topics, licenses, verdicts) before writing anything; read raw claim and fact-check JSONL (skip manifest and Reddit files); count invalid lines; map fact-check records to the claim schema; require a license entry per `source_dataset`; require `label_source` on Claim_Records; map labels to verdict categories through the Verdict_Config and count unmapped records; tag topics and drop `out_of_scope`; dedupe on normalized `claim_text`; group into strata
    - `_allocate_strata` using the Verdict_Config weights (default 1), largest-remainder rounding and shortfall redistribution; seeded draw (default seed 42, configurable, recorded in the summary); carry `label_source` into each Candidate record (`verbatim` for fact-check records); look up `license` and `redistributable` fresh from the license config
    - Write `candidate_set.jsonl` and the summary file (stratum counts including zeros, topic counts including zeros, total, excluded counts, per-dataset license values, seed); on fewer than 160 in-scope records write everything and exit non-zero with the shortfall; no network imports; `main()`
    - _Requirements: 3.7, 10.1 to 10.23_

  - [x] 10.2 Write property test for allocation
    - File: `scripts/tests/test_property_allocation.py`
    - **Property 7: Allocation sums to 160 or reports shortfall**
    - **Validates: Requirements 10.2, 10.11, 10.12**

  - [x] 10.3 Write property test for Sampler determinism
    - File: `scripts/tests/test_property_sampler_determinism.py`, running the Sampler on an in-memory corpus and comparing output bytes
    - **Property 6: Sampler determinism**
    - **Validates: Requirements 10.6, 12.7**

  - [x]* 10.4 Write Sampler tests
    - File: `scripts/tests/test_sampler.py` covering `test_sampler_writes_160_with_fields`, `..._strata_and_unmapped_verdicts`, `..._dedup_first_occurrence`, `..._includes_non_redistributable`, `..._shortfall_exit`, `..._summary_counts`, `..._excludes_out_of_scope`, `..._recomputes_from_current_config` (socket guard active), `..._license_errors`, `..._same_seed_same_output`, and invalid `topics.yaml` exiting non-zero without writing output
    - Verdict_Config tests: `test_verdict_config_validation` (missing, unparseable, repeated category, unknown category in `labels` or `weights`, label mapped to two categories, weight 0, negative, non-numeric; each exits non-zero without output), `test_verdict_label_mapping_examples` (`NOT_ENOUGH_INFO`, `not enough info`, `  Not_Enough   Info `, `CONTRADICT,SUPPORT`, unmapped label counted in the summary), `test_sampler_weights_from_verdict_config`, `test_sampler_recomputes_from_edited_verdicts` (socket guard active)
    - `test_sampler_carries_label_source`: `derived` for SciFact, `verbatim` for PUBHEALTH, HealthVer and `fact_check_api` Candidate records
    - _Requirements: 10.1 to 10.23, 12.7, 12.12, 12.13, 12.19, 12.20, 12.26, 12.27, 12.28_

- [x] 11. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 12. Cross-script tests and CI
  - [x]* 12.1 Write cross-script example tests
    - File: `scripts/tests/test_cross_script.py` with `test_rerun_after_config_change`, `test_collection_scripts_succeed_with_invalid_topic_config`, `test_license_missing_for_each_source` (one per loader and client: exit code, named source, 0 requests, 0 records, then manifest values with the entry present), `test_no_identity_or_media_fields_in_outputs`, `test_exact_field_sets` (six Claim_Record fields, five Fact_Check_Record fields, six Label_Ingredient_Record fields including `unit_raw` and `amount_disclosed`)
    - _Requirements: 1.4, 3.8, 8.1, 8.2, 8.8, 8.9, 11.1, 11.2, 11.3, 11.4, 11.8, 12.11, 12.13, 12.18, 12.20_

  - [x] 12.2 Add the `scripts` job to `.github/workflows/ci.yml`
    - Append the job from the design under `jobs:` (ubuntu-latest, 10-minute timeout, checkout, Python 3.12, install, `ruff check .`, `ruff format --check .`, `pytest --durations=10`, all with `working-directory: scripts` and `hashFiles('scripts/pyproject.toml')` guards, plus the Skip note step); set no credentials; leave existing jobs untouched
    - _Requirements: 12.1, 12.9_

  - [x] 12.3 Write the idempotent rerun test for every script (required)
    - File: `scripts/tests/test_idempotent_rerun.py` with `test_every_script_idempotent_rerun`: run each loader, client (the Reddit client with `--enable` or called directly) and the Sampler twice against recorded fixtures and assert the second run adds no records and leaves output files byte-identical; requires every script (tasks 6.2, 7.1, 8.1, 9.1, 10.1) to be implemented
    - _Requirements: 8.3, 8.4, 8.5, 12.5_

- [x] 13. Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for a faster MVP.
- Required test sub-tasks (no `*`): the network guard test (1.4), the 8 property tests (2.2, 2.3, 2.5, 3.4, 4.3, 9.3, 10.2, 10.3), the 429-then-200 tests (7.3, 8.3, 9.4), the idempotent rerun test (12.3) and the Reddit username scrub test (9.5). Every other test sub-task is optional.
- Required test tasks create the fixtures they use (429-then-200 fixtures per client, `token.json`, `with_authors.json`); optional sibling tasks reuse them.
- The Reddit client is disabled by default and needs `--enable` (`docs/decisions/0005-reddit-api-unavailable.md`). The Sampler and benchmark never use Reddit data.
- Tasks 2, 6, 8 and 9 and their sub-tasks 2.1, 2.2, 6.1 to 6.3, 8.1, 8.2, 9.1 and 9.2 were reopened after the real-API smoke run (quoted PUBHEALTH parsing, skip reasons and Run_Report, DSLD `NP` units, Reddit `--enable`). Live DSLD paging and PUBHEALTH split-size comparison are manual smoke checks, not pytest tests.
- Each task references specific requirements for traceability.
- Checkpoints ensure incremental validation.
- Property tests (Hypothesis, at least 100 examples each, tagged `# Feature: data-collection-scripts, Property N: ...`) validate the eight universal properties in the design. Example tests cover everything else with recorded fixtures.
- Fixtures must contain no API key, token, password, Authorization value, email or Reddit username.
- Run tests with `pytest` from `scripts/`; do not use watch modes.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "2.1", "3.1", "3.2"] },
    { "id": 2, "tasks": ["1.3", "1.4", "2.2", "2.3", "2.4", "3.3", "3.4", "3.5", "4.1"] },
    { "id": 3, "tasks": ["2.5", "2.6", "3.6", "4.2", "4.4", "6.1", "7.1", "8.1", "9.1"] },
    { "id": 4, "tasks": ["4.3", "6.2", "7.2", "7.3", "8.2", "8.3", "9.3", "9.4", "10.1"] },
    { "id": 5, "tasks": ["6.3", "9.2", "9.5", "10.2", "10.3", "10.4"] },
    { "id": 6, "tasks": ["12.1", "12.3", "12.2"] }
  ]
}
```
