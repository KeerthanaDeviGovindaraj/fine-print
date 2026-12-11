# Design Document

## Overview

This feature adds a Python package, `scripts/collect/`, that builds Fine Print's evidence and benchmark corpus from official sources: three claim datasets (SciFact, PUBHEALTH, HealthVer), the Google Fact Check Tools API, the NIH DSLD API, and the Reddit Data API. A Sampler draws a reproducible 160-claim stratified candidate set for the benchmark's "dataset" slice (`benchmark/README.md`).

All scripts share two cross-cutting components, a `RateLimiter` and a `RetryPolicy`, and a common idempotency and license-manifest mechanism so that re-running any script is safe and cheap. The Sampler is a separate, offline, read-only step: it never calls a network API, and it recomputes `topic`, `license` and `redistributable`, and maps labels to verdict categories, at run time from three hand-maintained YAML files (`config/topics.yaml`, `config/licenses.yaml`, `config/verdicts.yaml`) so that editing any of them and re-running the Sampler changes the candidate set without re-collecting data.

Each Claim_Record carries a `label_source` field. PUBHEALTH and HealthVer have a claim-level label that is copied verbatim (`label_source = "verbatim"`). SciFact has none, so its `original_label` is derived from the claim's evidence labels by the Evidence_Label_Rule (`label_source = "derived"`, see Dataset loaders). A dataset can have several Source_Files (HealthVer has three), and every loader accepts `--from-file` to use a manually downloaded copy instead of a download, for example for PUBHEALTH, whose Google Drive host often blocks scripted downloads.

The Reddit client is retained but **disabled by default**. Reddit's Data API needs manual approval under its Responsible Builder Policy, which the project does not have (`docs/decisions/0005-reddit-api-unavailable.md`). The client refuses to run without an explicit `--enable` flag, user research is done manually (`docs/research/README.md`), and the Sampler and benchmark never depend on Reddit data.

The design follows `.kiro/steering/tech.md`: Python 3.12, type hints everywhere, ruff for lint/format, pytest for tests with no network access in unit tests, timeouts/retries/rate limiting on every external call, deterministic IDs, and idempotent re-runs.

## Architecture

```mermaid
flowchart TD
    subgraph Collection_Scripts [scripts/collect/]
        RL[RateLimiter]
        RP[RetryPolicy]
        HC[HttpClient<br/>wraps requests.Session + RL + RP]
        DL1[SciFactLoader]
        DL2[PubhealthLoader]
        DL3[HealthVerLoader]
        FC[FactCheckClient]
        DC[DsldClient]
        RC[RedditClient]
        TT[TopicTagger]
        SM[Sampler]
        LM[LicenseManifest writer]
        ST[Storage: idempotent JSONL writer]
    end

    CFG1[config/licenses.yaml]
    CFG2[config/topics.yaml]
    CFG3[config/verdicts.yaml]
    ENV[.env / environment variables]

    DL1 & DL2 & DL3 & FC & DC & RC --> HC
    HC --> RL
    HC --> RP
    DL1 & DL2 & DL3 & FC & DC & RC --> ST
    DL1 & DL2 & DL3 & FC & DC & RC --> LM
    DL1 & DL2 & DL3 & FC & DC & RC --> CFG1
    FC & RC --> ENV
    LM --> CFG1
    ST --> RAW[(data/raw/*.jsonl)]
    LM --> RAW

    SM --> RAW
    SM --> CFG1
    SM --> CFG2
    SM --> CFG3
    SM --> TT
    SM --> CAND[(data/raw/candidate_set.jsonl<br/>+ summary file)]
```

Each collection script (dataset loaders, `FactCheckClient`, `DsldClient`, `RedditClient`) is a standalone CLI entry point under `scripts/collect/`, invoked independently (e.g. `python -m collect.scifact`, run with `scripts/` as the working directory or after `pip install -e "scripts[dev]"`). The Sampler (`python -m collect.sampler`) runs after some or all collection scripts have produced output and never performs network I/O.

**Data flow**: the collection scripts read `config/licenses.yaml` (never `topics.yaml` or `verdicts.yaml`) and write raw records and the License_Manifest to `data/raw/`. The Sampler reads those raw files plus all three config files (`licenses.yaml` for `license`/`redistributable`, `topics.yaml` for `topic`, `verdicts.yaml` for verdict categories and Stratum weights) and writes `candidate_set.jsonl` and the summary file. Because the Sampler recomputes everything derived from the config files, editing a config file and re-running the Sampler is enough to change the candidate set.

## Packaging and Layout

The collection scripts are their own Python project at `scripts/pyproject.toml`. It is separate from `backend/pyproject.toml` and there is no repo-root project file. Dependencies, tooling configuration and tests for the scripts live under `scripts/`.

```text
scripts/
  pyproject.toml
  collect/                  # the Collection_Scripts package (flat layout, no src/)
    __init__.py
    scifact.py  pubhealth.py  healthver.py
    fact_check.py  dsld.py  reddit.py
    sampler.py
    common/
      __init__.py
      http.py  rate_limiter.py  retry.py  env.py  hosts.py
      license_config.py  topic_config.py  topic_tagger.py  verdict_config.py
      storage.py  license_manifest.py  ids.py  records.py  dataset_loader.py
  tests/
    conftest.py             # network guard, Hypothesis profile, shared fixtures
    fixtures/               # recorded HTTP responses and config fixtures
    test_*.py
config/licenses.yaml        # repository root, hand-maintained
config/topics.yaml          # repository root, hand-maintained
config/verdicts.yaml        # repository root, hand-maintained, read only by the Sampler
data/raw/                   # repository root, gitignored
```

**Layout decision**: a flat, src-less layout. `scripts/collect/` is a top-level package found by `[tool.setuptools.packages.find]` with `where = ["."]` and `include = ["collect*"]`, so `tests` and `fixtures` are not packaged. The src layout was rejected because the package is not published and the extra `src/` directory would break the path `scripts/collect/` named in the requirements.

**Install and run**: from the repository root, `pip install -e "scripts[dev]"`, or from `scripts/`, `pip install -e ".[dev]"`. Both work with the same `pyproject.toml`. The editable install makes `collect` importable from any directory. Scripts are run as modules, for example `python -m collect.scifact` and `python -m collect.sampler`, and each module also has a console entry point (`fp-collect-scifact`, `fp-collect-sampler`, and so on) declared under `[project.scripts]`. With `scripts/` as the working directory, `pytest` and `ruff` also resolve `collect` without an install, because `rootdir` is `scripts/` and `pythonpath = ["."]` is set in the pytest configuration.

**Repository paths**: `config/` and `data/raw/` stay at the repository root. The package finds the root with `REPO_ROOT = Path(__file__).resolve().parents[3]` in `scripts/collect/common/paths.py` (the file sits at `<repo>/scripts/collect/common/paths.py`, so index 3 is the repository root), which is valid for the editable install. Each script accepts `--config-dir` and `--output-dir` options (Req 9.5), and tests always pass `tmp_path` directories.

### Intended `scripts/pyproject.toml`

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "fine-print-collect"
version = "0.1.0"
description = "Data collection and benchmark sampling scripts for Fine Print"
requires-python = ">=3.12"
dependencies = [
  "requests>=2.32,<3",
  "PyYAML>=6.0,<7",
]

[project.optional-dependencies]
dev = [
  "pytest>=8.0",
  "hypothesis>=6.100",
  "requests-mock>=1.12",
  "ruff>=0.6",
]

[project.scripts]
fp-collect-scifact = "collect.scifact:main"
fp-collect-pubhealth = "collect.pubhealth:main"
fp-collect-healthver = "collect.healthver:main"
fp-collect-fact-check = "collect.fact_check:main"
fp-collect-dsld = "collect.dsld:main"
fp-collect-reddit = "collect.reddit:main"
fp-collect-sampler = "collect.sampler:main"

[tool.setuptools.packages.find]
where = ["."]
include = ["collect*"]

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["."]
addopts = "-ra --strict-markers"
# tests/conftest.py is loaded automatically and installs the autouse
# network guard, so every test runs without network access.

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "F", "I", "UP", "B", "ANN"]

[tool.ruff.lint.per-file-ignores]
"tests/**" = ["ANN"]
```

The ruff settings follow `.kiro/steering/tech.md` (ruff for linting and formatting, type hints everywhere): the `ANN` rules enforce annotations in the package, and tests are exempt. `ruff format` uses the same `line-length`. Runtime dependencies are `requests` for every HTTP call (wrapped by `HttpClient`) and `PyYAML` for the two config files. `requests-mock` is the HTTP replay library for tests.

## Components and Interfaces

### Shared infrastructure (`scripts/collect/common/`)

- **`http.py` — `HttpClient`**: thin wrapper around a `requests.Session`. Every call goes through `RateLimiter.acquire(source)` then `RetryPolicy.send(request)`. Carries a per-script request timeout (1–120s, default 30, from config). Used by every network-calling component; the Sampler never imports it.
- **`rate_limiter.py` — `RateLimiter`**: token-bucket limiter keyed by source name, configured in requests-per-second (0 < rps ≤ 100). Takes an injectable clock for testing. `acquire()` blocks (sleeps) as needed so that no sliding 1-second window exceeds the configured rate.
- **`retry.py` — `RetryPolicy`**: given a callable that performs one HTTP attempt, retries on timeout, connection error, or status 429/500–599, using exponential backoff (initial delay 1s, multiplier 2, cap 60s, 1–10 attempts, default 5). Honors a `Retry-After` header by waiting `max(backoff_delay, retry_after)`, capped at 300s; if `Retry-After` exceeds 300s the request is treated as failed without further retries. Any 4xx other than 429 fails immediately without retrying. Returns a `RetryOutcome` (success response, or failure with last status/error).
- **`license_config.py` — `load_license_config(path) -> dict[str, LicenseEntry]`**: parses `config/licenses.yaml`; `LicenseEntry` has `license: str` (non-empty) and `redistributable: bool`. `require(source_name)` raises `LicenseConfigError` (caught at the CLI boundary to produce a non-zero exit and a message naming the source) if the entry is missing or malformed.
- **`topic_config.py` — `load_topic_config(path) -> TopicConfig`**: parses `config/topics.yaml` into an ordered list of `(topic, keywords)` for the four in-scope topics, validating: all four topics present exactly once, no unknown topic names, 1–200 keywords per topic, each keyword 1–100 chars after trim. Raises `TopicConfigError` naming the file and the problem. Only `sampler.py` (via `TopicTagger`) imports this module; the dataset loaders, `FactCheckClient`, `DsldClient` and `RedditClient` never import it, satisfying Requirement 3.8.
- **`verdict_config.py` — `load_verdict_config(path) -> VerdictConfig`**: parses `config/verdicts.yaml` (shape under Data Models). `VerdictConfig` holds the ordered `categories`, a normalized-label-to-category lookup, and the `weights` mapping. `normalize_label(raw)` lowercases, replaces each underscore with a space, collapses whitespace runs to one space and trims, so `NOT_ENOUGH_INFO`, `not enough info` and `  Not_Enough   Info ` all give `not enough info`. `category_for(raw) -> str | None` returns the category or `None` for an unmapped label, which the Sampler excludes and counts in the summary. `weight_for(source_dataset, category)` returns the configured weight or 1. Validation raises `VerdictConfigError` naming the file and the problem for: missing file, unparseable file, repeated category, a category in `labels` or `weights` that is absent from `categories`, one normalized label mapped to two categories, and a weight that is not a positive number. Only `sampler.py` imports this module; the collection scripts never read `verdicts.yaml`.
- **`storage.py` — `JsonlStore`**: idempotent append-only JSONL writer/reader for one output file.
  - `load_existing_keys(path, key_fn) -> set[str]`: reads existing lines, parses each as JSON, computes its key, and returns the set of keys; a line that fails to parse is logged with its 1-based line number, excluded from the key set, and left untouched in the file.
  - `append_if_new(path, record, key) -> bool`: returns `False` (no write) if `key` is already known (from the initial load or a prior call in this run); otherwise appends `json.dumps(record) + "\n"` and returns `True`.
  - Creates the output directory (including parents) on first use; raises `StorageError` if the directory cannot be created or written.
  - Tracks counts of written / skipped-existing / skipped-invalid for the end-of-run log line.
- **`license_manifest.py` — `LicenseManifest`**: appends one JSON line per output/downloaded file to `data/raw/license_manifest.jsonl` via the same `JsonlStore` mechanics, with fields `file`, `source`, `license`, `redistributable`, and, for downloaded dataset files, `url`, `sha256`, `downloaded_at` (UTC ISO 8601).
- **`env.py` — `require_env(names: list[str]) -> dict[str, str]`**: reads the named variables, raising `MissingEnvError` listing every missing/blank name (without ever including values of other variables) if any is unset, empty, or whitespace-only. Called before any network request. `REDACTED_ENV_NAMES` is the fixed list `GOOGLE_FACT_CHECK_API_KEY`, `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`, `REDDIT_USER_AGENT`; a `redact(text)` helper strips their current values out of any string before it is logged.
- **`hosts.py` — `ALLOWED_MIRROR_HOSTS`** and `check_host_allowed(url, allowed_hosts)`: validates a URL's host is in an allow-list before any request; raises `DisallowedHostError` naming the dataset and host.

### Dataset loaders (`scripts/collect/scifact.py`, `pubhealth.py`, `healthver.py`)

Each loader shares a `BaseDatasetLoader` (in `common/dataset_loader.py`) parameterized by: dataset name, an ordered list of `SourceFile(name, primary_url, mirrors)`, a constant `label_source` (`"verbatim"` or `"derived"`), a per-dataset `parse(source_file_name, raw_bytes) -> Iterable[NativeRow]`, and a per-dataset `native_id(row) -> str` plus `claim_text(row)` / `original_label(row)` extractors.

Source files per dataset:

| Dataset | Source files | `label_source` | Output file |
|---|---|---|---|
| SciFact | `claims_train.jsonl`, `claims_dev.jsonl` (the test claim file is not used because its labels are withheld) | `derived` | `scifact.jsonl` |
| PUBHEALTH | one file, name from configuration | `verbatim` | `pubhealth.jsonl` |
| HealthVer | `healthver_train.csv`, `healthver_dev.csv`, `healthver_test.csv` from the official repository, each with its own mirrors | `verbatim` | `healthver.jsonl` |

**SciFact derived-label rule (Evidence_Label_Rule).** A SciFact claim has no claim-level label, only an `evidence` object that maps each cited document to a list of evidence entries, each with a `label` of `SUPPORT` or `CONTRADICT`. The loader collects the distinct `label` values over all entries of all cited documents (the Evidence_Label_Set) and sets `original_label` as follows:

| Evidence_Label_Set | `original_label` |
|---|---|
| empty (no evidence) | `NOT_ENOUGH_INFO` |
| exactly one value | that value (`SUPPORT` or `CONTRADICT`) |
| both values | the two values sorted alphabetically and joined with a comma and no space: `CONTRADICT,SUPPORT` |

Claims with empty evidence are kept (they are not skipped rows). The rule is a pure function `derive_scifact_label(evidence) -> str` in `scifact.py` so that it can be tested directly. For PUBHEALTH and HealthVer, `original_label` is the dataset's label string copied byte-for-byte. The loaders do not filter by label value; PUBHEALTH rows whose label is outside `true`, `false`, `mixture` and `unproven` are kept and reported in the Run_Report (see "Skip reasons and the Run_Report"). Only an empty label (missing, null or whitespace-only) skips a row, with the reason `empty_label`. The Sampler later maps these raw strings, including `NOT_ENOUGH_INFO` and `CONTRADICT,SUPPORT`, to verdict categories through `config/verdicts.yaml`.

**CLI.** Every loader accepts `--config-dir`, `--output-dir` and `--from-file PATH`. `--from-file` is repeatable. Each path is matched to a `SourceFile` by the file name of the path (for example `healthver_dev.csv`).

`BaseDatasetLoader.run()`:
1. `license_config.require(dataset_name)` — exit before any request and before reading any local file if missing/invalid (Req 1.8).
2. Validate configured mirror hosts of every Source_File against `ALLOWED_MIRROR_HOSTS` (Req 1.13/1.14) before any request.
3. Resolve `--from-file` arguments: every path's file name must match a configured Source_File (else exit non-zero naming the path, Req 1.32), and either no Source_File or every Source_File must have a local path (else exit non-zero naming the unmatched Source_Files, Req 1.31). Downloaded and local files are never mixed.
4. Obtain the bytes of every Source_File:
   - With `--from-file`: read the Local_File (exit non-zero naming the path if it is missing or unreadable, Req 1.29). No request is sent. The URL recorded for the file is its original primary URL.
   - Otherwise: download the primary URL through `HttpClient`; on failure (per `RetryPolicy`), try each mirror of that Source_File in order. The URL actually used is recorded for the file.
   - If any Source_File fails on all sources, log the dataset, the Source_File and the last failure reason, write nothing and exit non-zero (Req 1.12).
   - Compute the SHA-256 checksum from the bytes and take a UTC timestamp for each Source_File.
5. `parse()` every Source_File with the same parser regardless of origin; on parse failure, log the file name and error, write nothing, exit non-zero (Req 1.9, 1.24).
6. Only now write: for each row, skip it and count it under exactly one Skip_Reason (checked in this order: `malformed_row` from the parser, then `empty_claim_text`, then `empty_label` for datasets with a claim-level label; Req 1.10, 1.34, 1.35; SciFact claims with empty evidence are not skipped, Req 1.20); else build a `ClaimRecord(claim_id=derive_claim_id(dataset_name, native_id(row)), claim_text=..., source_dataset=dataset_name, source_url=url_recorded_for_the_file, original_label=original_label(row), label_source=label_source)` and `JsonlStore.append_if_new`. All Source_Files of a dataset write to the same output file.
7. Append one `LicenseManifest` entry per Source_File (file name, URL recorded for the file, license, `redistributable`, SHA-256, timestamp).
8. Log the Run_Report once at the end (see below). No per-row warning is logged for a skipped row.

**Parsing.** The PUBHEALTH parser uses `csv.reader(io.StringIO(text, newline=""), delimiter="\t", quotechar='"')` with default quoting (never `csv.QUOTE_NONE`), so a quoted field with an embedded tab or newline stays in one row. After parsing, a row whose column count differs from the documented header, or whose claim id, claim text or label cannot be read by column name, is a `malformed_row`. The same rule applies to HealthVer CSV rows (`csv.DictReader`) and to SciFact JSONL lines that lack the id or claim fields.

**Skip reasons and the Run_Report.** The parse step returns `ParsedRow` or a `MalformedRow` marker. The base class counts skips in one structure and returns it in the result:

```python
SKIP_REASONS = ("empty_label", "empty_claim_text", "malformed_row")

@dataclass(frozen=True)
class SkipCounts:
    empty_label: int = 0
    empty_claim_text: int = 0
    malformed_row: int = 0

    @property
    def total(self) -> int:
        return self.empty_label + self.empty_claim_text + self.malformed_row

@dataclass(frozen=True)
class LoadResult:
    written: int
    skipped_existing: int
    skipped_rows: int              # always equals skips.total
    skips: SkipCounts
    written_per_file: dict[str, int]   # Source_File name -> Claim_Records written
    label_counts: dict[str, int]       # PUBHEALTH undocumented labels, sorted by label
```

`log_run_report(result)` writes the Run_Report once, after all writing is done. Decision: zero counts are always shown, so the line has a fixed shape:

```text
scifact skipped_rows=0 empty_label=0 empty_claim_text=0 malformed_row=0
pubhealth skipped_rows=7 empty_label=3 empty_claim_text=1 malformed_row=3
```

The report also has one line with the Claim_Records written per Source_File (split). For PUBHEALTH it adds one line with the sorted label-to-count mapping of labels outside `true`, `false`, `mixture` and `unproven` (`label_counts`). A Source_File may carry an optional `expected_rows` in the dataset configuration; when set, the report adds the difference between written plus skipped rows and `expected_rows` for that file and the exit status does not change. The published split sizes are not stored in this spec or in tests. They are checked in a manual run against the real data, and the numbers are put into the configuration only after they are verified against the dataset README or paper.

Because `claim_id` is derived only from the dataset name and the native claim id, a claim has the same `claim_id` whether its file came from the primary URL, a Mirror or `--from-file`.

`derive_claim_id(dataset_name, native_id)` = `f"{dataset_name}:{sha256(native_id.encode()).hexdigest()}"` — deterministic, collision-free for distinct native ids, independent of which URL supplied the row (Req 1.5).

### Fact Check client (`scripts/collect/fact_check.py`)

**CLI.** `main(argv)` parses `--max-pages` as a string and validates it with a pure function `parse_max_pages(raw: str | None) -> int` (default 20 when absent; accepts only a base-10 integer from 1 to 20, otherwise raises `MaxPagesError` naming `max_pages`). Validation runs before the License_Config check, `require_env` and any request; a violation exits with status 2, like the other setup errors, and writes no record (Req 2.14).

`FactCheckClient.run(search_terms=DEFAULT_TERMS, max_pages=20)`:
1. `license_config.require("fact_check_api")`.
2. For each term, page through the API (`languageCode=en` on every page request) until no `nextPageToken` or `max_pages` pages requested for that term (`max_pages` is an integer from 1 to 20, default 20, set with `--max-pages`).
3. For each `claimReview` entry in each result's reviews: if any of claim text / textual rating / publisher name / review URL is missing, skip and log (term, field); otherwise construct a `FactCheckRecord(claim_text, verdict=textualRating, publisher, url, search_term)`, omitting the claimant name entirely, and `JsonlStore.append_if_new` with key `sha256(claim_text + "|" + publisher + "|" + url)`.
4. Empty result set for a term: log term with count 0, continue.
5. On a failed request (after retries): log term + reason, keep records written so far, continue to next term, exit non-zero once all terms are processed.

### DSLD client (`scripts/collect/dsld.py`)

`DsldClient.run(queries)`:
1. `license_config.require("dsld")`.
2. For each query, page until a page returns zero results or the reported total is reached; on failure, stop that query, report it, continue with remaining queries, exit non-zero at the end if any query failed.
3. For each product label, for each ingredient, build `LabelIngredientRecord(product_id, ingredient, amount, unit, unit_raw, amount_disclosed)` and write via `JsonlStore.append_if_new` keyed by `(product_id, ingredient)`. The pure function `build_ingredient_record(product_id, ingredient, amount, unit) -> LabelIngredientRecord` applies these rules:

| API unit | `amount` | `unit` | `unit_raw` | `amount_disclosed` |
|---|---|---|---|---|
| `NP` (not present) | `null` | `null` | `"NP"` | `false` |
| any other string | API amount, or `null` if absent | the string | the same string | `true` |
| absent | API amount, or `null` if absent | `null` | `null` | `true` |

Live verification of DSLD paging against the real API is a manual smoke check run by a person, not a pytest test (the suite has no network access).
4. Append one `LicenseManifest` entry per output file written, for source `dsld`.

### Reddit client (`scripts/collect/reddit.py`)

**Disabled by default.** The client stays in the repository but is off (`docs/decisions/0005-reddit-api-unavailable.md`). `main(argv)` parses `--enable` (a `store_true` flag, default false) and, if it is absent, returns a non-zero status immediately, with an error message that points to the ADR. This check runs before settings validation, the License_Config check, `require_env` and the OAuth call, so no request is sent and no file or manifest entry is written. No default run (there is none today; each script is invoked separately) and no future aggregate "collect all" entry point may include the Reddit client. The class `RedditClient` itself has no flag: tests call it directly or call `main(["--enable", ...])`. The Sampler never reads Reddit output.

`RedditClient.run()` (reached only with `--enable`):
1. Validate settings before any request, including the OAuth request: non-empty subreddit list, `max_posts_per_subreddit` integer in 1–1000 (default 100), `window_months` integer in 1–120 (default 12), every phrase pattern non-empty and a valid regex. Any violation: exit non-zero naming the setting.
2. `license_config.require("reddit")`; `require_env([CLIENT_ID, CLIENT_SECRET, USER_AGENT])`.
3. Authenticate via OAuth; on rejection, exit non-zero with an auth error that excludes credential values, no records written.
4. Compute the date window `[run_date_utc - window_months calendar months (clamped), run_date_utc]`.
5. For each configured subreddit (skip + warn if missing/inaccessible, continue with the rest): stream posts, test each against the phrase patterns (case-insensitive; default patterns `"is this legit"` and a `does X work` pattern matching 1–200 char `X`). For each match: if its UTC creation date is outside the window, discard without counting it; otherwise increment the subreddit's match counter (even if the key is already stored, per Req 5.17) and, if new, replace every `u/<name>` / `/u/<name>` mention with `[user]`, build `RedditPostRecord(post_id, text, subreddit, created_date)` excluding all identity fields, and write via `JsonlStore.append_if_new` keyed by `post_id`. Stop the subreddit once the counter reaches `max_posts_per_subreddit` or no more posts are available.
6. On a request failure (after retries): stop collecting, keep records written, exit non-zero naming the failure type.
7. Append one `LicenseManifest` entry for the Reddit output file.

### Topic tagger (`scripts/collect/common/topic_tagger.py`)

`TopicTagger(config: TopicConfig)`:
- Pre-compiles one regex per keyword per topic at construction time: `(?i)(?<![0-9A-Za-z])` + the keyword's words joined by `\s+` + `(?:es|s)?` + `(?![0-9A-Za-z])`, built by escaping each word and leaving the whitespace-run and suffix/boundary logic literal, satisfying Req 3.3's matching rule (case-insensitive, in-order words separated by whitespace runs, optional trailing `s`/`es` on the last word, non-alphanumeric-or-edge boundaries on both sides).
- `tag(claim_text) -> Topic`: returns the first in-scope topic (in `TopicConfig` file order) with any matching keyword regex; `out_of_scope` if none match. Independent of keyword order within a topic and of any external record ordering — pure function of `(claim_text, config)`.

### Sampler (`scripts/collect/sampler.py`)

The Sampler is the only component that reads `config/verdicts.yaml`. Its behaviour for unmapped labels is to exclude the record and count it in the summary; its validation errors (missing, unparseable or inconsistent file) exit non-zero before anything is written, like `topics.yaml` and `licenses.yaml`.

`sampler.py` is a module of functions, not a class. It exposes `sample(records, topic_config, license_config, verdict_config, seed) -> SampleResult` (pure, in-memory: steps 3 to 9 below), `run(raw_dir, config_dir, output_dir, seed) -> int` (file I/O around `sample`, returns the exit status), `main(argv=None) -> int` (CLI), and the module-level helper `_allocate_strata(sizes: Mapping[Stratum, int], weights: Mapping[Stratum, float], total: int = 160) -> tuple[dict[Stratum, int], int]`, which returns the per-Stratum allocation and the shortfall (0 when at least `total` records are available).

1. `topic_config.load_topic_config`, `license_config.load_license_config` and `verdict_config.load_verdict_config`; malformed/missing configs exit non-zero before any output is written (Req 3.7, 10.18, 10.21).
2. Read every `*.jsonl` claim/fact-check output file in `data/raw/` (skipping `license_manifest.jsonl` and any Reddit output); for each line, parse as JSON (invalid lines counted as invalid and excluded) and require non-empty `claim_text` and `source_dataset`, and for Claim_Records a non-empty `label_source` (else counted invalid and excluded).
3. Map `FactCheckRecord`s to the `ClaimRecord` shape: `source_dataset="fact_check_api"`, `claim_id=sha256(claim_text|publisher|url)`, `original_label=verdict`, `label_source="verbatim"`, `source_url=url`. The stored Fact_Check_Records themselves are unchanged and have no `label_source`.
4. For every remaining record, require a valid `License_Config` entry for its `source_dataset` (else exit non-zero naming the dataset, Req 10.18); map `original_label`/`verdict` to a verdict category with `VerdictConfig.category_for` (normalization ignores case, surrounding and repeated whitespace and underscores). Unmapped records are excluded and counted in the summary (Req 10.4).
5. Tag each record's `claim_text` with `TopicTagger`; drop `out_of_scope` records (counted separately, not toward the shortfall check).
6. Deduplicate by normalized `claim_text` (lowercase, collapse whitespace, trim), keeping the first occurrence in input order, after steps 4–5.
7. Group the rest into Strata (`source_dataset`, verdict category). If the in-scope, deduplicated total is below 160, write all of them, write the summary, exit non-zero stating the shortfall (Req 10.12).
8. Otherwise call `_allocate_strata` to allocate 160 across Strata by the `weights` of the Verdict_Config (key `<source_dataset>/<category>`, default 1, so equal) using largest-remainder rounding; redistribute shortfalls from undersized Strata proportionally across the rest until filled or exhausted (Req 10.11); draw using the configured random seed (default 42) with a seeded PRNG so repeat runs on the same input/config/seed are byte-identical and order-stable.
9. For each selected record, keep `label_source` (copied from the Claim_Record or `"verbatim"` for fact-check records), attach `topic` (from step 5), and `license`/`redistributable` looked up fresh from the loaded `License_Config` by `source_dataset`.
10. Write `data/raw/candidate_set.jsonl` and a summary file (per-stratum counts including zeros, per-topic counts including zeros, total, excluded out-of-scope count, excluded invalid count, and per-`source_dataset` license/redistributable used).

## Data Models

```python
@dataclass(frozen=True)
class ClaimRecord:
    claim_id: str
    claim_text: str
    source_dataset: str        # scifact | pubhealth | healthver | fact_check_api
    source_url: str            # URL actually used (original primary URL with --from-file)
    original_label: str        # verbatim dataset label, or derived for SciFact
    label_source: str          # "verbatim" (PUBHEALTH, HealthVer) | "derived" (SciFact)

@dataclass(frozen=True)
class FactCheckRecord:      # unchanged: carries `verdict` verbatim, no label_source
    claim_text: str
    verdict: str
    publisher: str
    url: str
    search_term: str

@dataclass(frozen=True)
class LabelIngredientRecord:
    product_id: str
    ingredient: str             # <= 255 chars, non-empty
    amount: float | None        # non-negative when present; null for NP or absent
    unit: str | None            # <= 50 chars when present; null for NP or absent
    unit_raw: str | None        # unit string as the API gave it ("NP" included); null if none
    amount_disclosed: bool      # False only when the API unit is "NP"

@dataclass(frozen=True)
class RedditPostRecord:
    post_id: str
    text: str
    subreddit: str
    created_date: str           # YYYY-MM-DD, UTC

@dataclass(frozen=True)
class LicenseManifestEntry:
    file: str
    source: str
    license: str
    redistributable: bool
    url: str | None = None
    sha256: str | None = None
    downloaded_at: str | None = None   # UTC ISO 8601

@dataclass(frozen=True)
class CandidateRecord:              # ClaimRecord fields + the following
    claim_id: str
    claim_text: str
    source_dataset: str
    source_url: str
    original_label: str
    label_source: str               # copied from the ClaimRecord; "verbatim" for fact_check_api
    topic: str                      # supplements | nutrition | sleep | exercise
    license: str
    redistributable: bool
```

`config/licenses.yaml` shape:
```yaml
scifact:   { license: "CC-BY-NC-2.0", redistributable: false }
pubhealth: { license: "MIT", redistributable: true }
healthver: { license: "research-only", redistributable: false }
fact_check_api: { license: "Google-ToS", redistributable: false }
dsld:      { license: "US-Govt-Public-Domain", redistributable: true }
reddit:    { license: "Reddit-API-ToS", redistributable: false }
```

`config/topics.yaml` shape (list preserves priority order):
```yaml
topics:
  - name: supplements
    keywords: ["supplement", "vitamin d", "multivitamin"]
  - name: nutrition
    keywords: ["diet", "nutrient", "protein intake"]
  - name: sleep
    keywords: ["sleep", "insomnia"]
  - name: exercise
    keywords: ["exercise", "workout"]
```

`config/verdicts.yaml` (new, hand-maintained, read only by the Sampler) shape:
```yaml
categories: [supported, refuted, mixed, unproven]   # unique names
labels:                                             # category -> raw label strings
  supported: ["SUPPORT", "true", "supported"]
  refuted: ["CONTRADICT", "false", "refuted"]
  mixed: ["CONTRADICT,SUPPORT", "mixture"]
  unproven: ["NOT_ENOUGH_INFO", "unproven"]
weights:                                            # optional; default 1 (equal weights)
  scifact/supported: 2
```

- Label matching ignores case, surrounding and repeated whitespace, and underscores (underscores are treated as spaces), so `NOT_ENOUGH_INFO` and `not enough info` are the same label.
- `weights` keys have the form `<source_dataset>/<category>` and values are positive numbers. A Stratum without an entry has weight 1.
- A raw label that matches no entry is unmapped: the record is excluded and counted in the summary file.
- Errors that make the Sampler exit non-zero before writing anything: missing or unparseable file, repeated category, a category in `labels` or `weights` that is absent from `categories`, a normalized label mapped to two categories, a weight that is not a positive number.
- The collection scripts never read this file, so an invalid `verdicts.yaml` does not affect them.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

Only the eight behaviors below are checked with property-based tests. They are pure or near-pure functions with a large input space. All other acceptance criteria are covered by example tests with recorded fixtures (see Testing Strategy).

### Property 1: Record JSON round trip

For any Claim_Record, Fact_Check_Record, Label_Ingredient_Record, Reddit_Post_Record or Candidate_Set record generated within its field constraints (including Unicode text, quotes, newlines, null `amount`/`unit`/`unit_raw` and `amount_disclosed` false), serializing the record to one JSONL line and parsing that line produces an equal record, and the line is UTF-8 encoded, contains exactly one JSON object and ends with a single newline.

**Validates: Requirements 1.11, 4.8, 9.1, 10.16**

### Property 2: Deterministic claim_id

For any dataset name and any list of distinct native row identifiers, deriving the `claim_id` of each identifier twice gives equal results (also when the simulated download URL differs between the two derivations), and no two distinct native identifiers of the same dataset produce the same `claim_id`.

**Validates: Requirements 1.5**

### Property 3: Idempotent rerun

For any list of records with keys and any set of already stored keys (including the empty set), writing the list appends exactly the records whose keys were not stored, each as one complete newline-terminated line, and writing the same list a second time writes 0 records and leaves the file byte-identical to its state after the first write.

**Validates: Requirements 8.3, 8.4, 8.5, 8.6, 8.9**

### Property 4: Forbidden fields are never written

For any source record that carries extra identity fields (author, username, handle, profile URL, author identifier, flair, claimant name) or article body text in addition to its permitted fields, and for any post text containing any number of `u/<name>` and `/u/<name>` mentions, the written record of its type contains only the permitted fields of that type, contains none of the forbidden values, and has every mention replaced by exactly one `[user]` placeholder.

**Validates: Requirements 2.4, 2.5, 2.6, 5.6, 5.7, 11.1, 11.2, 11.3, 11.4**

### Property 5: Retry schedule bounds

For any sequence of simulated attempt outcomes (timeouts, connection errors, HTTP statuses, optional `Retry-After` values) and any configured maximum of 1 to 10 attempts, the Retry_Policy retries only on timeout, connection error, 429 or 500 to 599, makes at most the configured number of attempts, waits for each retry the larger of the exponential backoff delay (1 s initial, multiplier 2, capped at 60 s) and the `Retry-After` value (capped at 300 s), stops retrying when `Retry-After` exceeds 300 s, and never retries any other 4xx status.

**Validates: Requirements 7.2, 7.3, 7.5, 7.7**

### Property 6: Sampler determinism

For any input corpus, valid configuration and random seed, running the Sampler twice produces byte-identical Candidate_Set files with the same records in the same order.

**Validates: Requirements 10.6, 12.7**

### Property 7: Allocation sums to 160 or reports shortfall

For any set of Stratum weights and Stratum sizes, the allocation function returns per-Stratum counts that sum to exactly 160 when at least 160 records are available, never exceed a Stratum's size and redistribute any shortfall of an undersized Stratum across Strata with remaining records; when fewer than 160 records are available in total it returns all records and reports a shortfall equal to 160 minus the number available.

**Validates: Requirements 10.2, 10.11, 10.12**

### Property 8: Topic matching

For any valid Topic_Config and any `claim_text`, the Topic_Tagger returns exactly one of the five topic values. A keyword (one or more words) embedded in text matches regardless of letter case, with any whitespace run between its words, and with an optional `s` or `es` after its last word, when it is bounded on both sides by a non-alphanumeric character or the text edge. It does not match when it is part of a longer alphanumeric run on either side. When no keyword of an in-scope topic matches, the result is `out_of_scope`. When several in-scope topics match, the result is the matching topic that appears first in the Topic_Config order. The result does not change with the order of keywords inside a topic or with repeated calls.

**Validates: Requirements 3.1, 3.3, 3.4, 3.5, 3.6, 3.9**

## Error Handling

- **Fail fast, before any I/O**: missing/invalid `License_Config` entry, disallowed mirror host, invalid Reddit settings, and missing required env vars are all checked first and raise a typed exception caught at each script's `main()`, which prints a message naming the problem and exits non-zero without sending a request or writing a record.
- **Partial-failure tolerance**: once a run has started, a failure on one unit of work (one search term, one DSLD query, one subreddit, one dataset's mirrors) is logged with that unit's identifier and reason; already-written records are kept; the script continues with remaining units of work and exits non-zero only after finishing them all, per each requirement's specific wording (Req 1.12, 2.11, 4.7, 5.13).
- **Malformed input data**: unparseable downloaded files, unparseable existing JSONL lines, and un-mappable verdict/label values are logged with enough detail to locate the problem (file name + parse error, 1-based line number, or record + field) and are excluded from output rather than crashing the run, except where a criterion specifically requires exiting (e.g., dataset parse failure — Req 1.9).
- **Retryable vs terminal HTTP failures**: the `RetryPolicy` is the single place that decides whether a failure is retryable (timeout, connection error, 429, 5xx) or terminal (other 4xx); every client defers to it rather than re-implementing retry logic.
- **Secret safety**: `env.redact()` is applied to every string before it is logged or written to an error message, including inside exception handlers that might otherwise echo a failed request's headers or body.
- **Sampler shortfall**: when fewer than 160 in-scope, deduplicated records are available, the Sampler still writes everything it has plus the summary file (so partial progress is visible), then exits non-zero with the exact shortfall count, rather than writing nothing.

## Testing Strategy

**Approach**: Hypothesis is used only for the eight properties in the Correctness Properties section. All other coverage is example tests that replay recorded fixtures. Property tests target pure functions (serialization, ID derivation, the storage layer, the filter/scrubber, the retry decision function, the allocation function, the Sampler on an in-memory corpus, the Topic_Tagger). Network-facing behavior, file-system layout and configuration handling are covered by example tests.

**Libraries and configuration**:
- pytest runs everything. [Hypothesis](https://hypothesis.readthedocs.io/) runs the eight property tests, each with `@settings(max_examples=100)` at minimum and one test per property.
- Each property test carries a tag comment of the form `# Feature: data-collection-scripts, Property N: <property text>`.
- `requests-mock` replays recorded HTTP Fixtures stored in `scripts/tests/fixtures/`. No test uses a real connection.
- `scripts/tests/conftest.py` installs an autouse socket guard that fails any test attempting a real connection with an error naming the attempted host (Req 12.2), sets a deterministic Hypothesis profile and provides `tmp_path`-based `raw_dir`, `licenses_yaml` and `topics_yaml` fixtures.
- Fixtures contain no API key, token, password, Authorization value, email address or Reddit username.

### Property-based tests

| Property | Test target |
|---|---|
| 1. Record JSON round trip | `common/records.py` serialize/parse for all five record types |
| 2. Deterministic claim_id | `common/ids.py: derive_claim_id` |
| 3. Idempotent rerun | `JsonlStore.load_existing_keys` / `append_if_new` |
| 4. Forbidden fields are never written | the record builders of each client plus `RedditClient._scrub_mentions`, using a shared `assert_no_forbidden_fields` helper |
| 5. Retry schedule bounds | `RetryPolicy.send` with a fake transport and fake clock |
| 6. Sampler determinism | `sampler.sample` (and `sampler.run` for the written bytes) on an in-memory corpus, comparing output bytes |
| 7. Allocation sums to 160 or reports shortfall | the module-level function `sampler._allocate_strata(sizes, weights, total=160)` |
| 8. Topic matching | `TopicTagger.tag` and the keyword regex builder |

### Example and integration tests

Each test below uses recorded fixtures or small in-memory inputs and no network. The "Covers" column lists the acceptance criteria it verifies. Tests that replace former property tests are marked (was property).

| Test | Fixture / input | Covers |
|---|---|---|
| `test_<dataset>_loader_writes_records` (one per SciFact, PUBHEALTH, HealthVer) | `fixtures/<dataset>/sample.*` (SciFact: train and dev claim files; HealthVer: train, dev and test files) | 1.1, 1.3, 1.4, 1.15, 1.22, 1.23, 12.3, 12.18 |
| `test_loader_original_label_verbatim` (was property) | PUBHEALTH and HealthVer fixtures with labels that have mixed case, padding and non-ASCII characters | 1.6, 1.22, 12.22 |
| `test_scifact_derived_label_examples` | `fixtures/scifact/sample.*` with empty evidence, one label (also across several cited documents), both labels in either order | 1.17, 1.18, 1.19, 1.20, 1.22, 12.21 |
| `test_derive_scifact_label` | direct calls of `derive_scifact_label` on evidence dictionaries | 1.17, 1.18, 1.19, 12.21 |
| `test_scifact_skips_test_claims` | request history shows no test claim file requested | 1.21, 12.21 |
| `test_healthver_three_splits_one_output_three_manifest_entries` | `fixtures/healthver/healthver_{train,dev,test}.csv` | 1.3, 1.7, 1.23, 12.23 |
| `test_healthver_one_file_fails_writes_nothing` | one file fails on the primary URL and all mirrors | 1.12, 1.24, 12.23 |
| `test_<dataset>_from_file_no_requests` (one per dataset) | recorded file passed with `--from-file`, socket guard active | 1.25, 1.26, 12.24 |
| `test_from_file_source_url_manifest_and_claim_id` | local file versus the same bytes served by a Fixture download | 1.5, 1.27, 1.28, 12.24 |
| `test_from_file_license_checked_first_and_missing_file` | `licenses.yaml` without the entry, then a nonexistent path | 1.8, 1.29, 12.24 |
| `test_healthver_from_file_matching` | three files by name, only some files, an unknown file name | 1.30, 1.31, 1.32, 12.25 |
| `test_loader_skips_blank_claim_rows` (was property) | dataset fixture with missing, null and whitespace-only claim text | 1.10 |
| `test_pubhealth_quoted_tab_and_newline_one_row` | `fixtures/pubhealth/quoted_fields.tsv` with a quoted field holding a tab and a newline, plus a row with the wrong column count | 1.33, 1.34, 12.29 |
| `test_loader_skip_reasons_and_single_report_line` | per-dataset fixtures with whitespace-only label, whitespace-only claim text and an unreadable row; `caplog` asserts exactly one Skip_Summary line, zero counts shown, total equals `LoadResult.skipped_rows`, no per-row warning | 1.10, 1.34, 1.35, 1.36, 12.30 |
| `test_pubhealth_run_report_labels_and_split_counts` | `fixtures/pubhealth/undocumented_labels.tsv`, configured `expected_rows` | 1.37, 1.38, 12.31 |
| `test_loader_unparseable_file_exits_nonzero` | `fixtures/<dataset>/corrupt.*` | 1.9 |
| `test_loader_mirror_fallback` | primary URL returns 503 on every attempt, first mirror returns 200 | 1.2, 1.12, 1.15, 1.7, 12.14 |
| `test_loader_all_sources_fail` | primary and all mirrors fail | 1.12, 7.4 |
| `test_loader_manifest_entry` | any dataset fixture | 1.7, 11.6, 12.13 |
| `test_loader_rejects_disallowed_mirror_host` (was property) | licenses and dataset config with mirror on `example.org`, plus one example for each allowed host | 1.13, 1.14, 11.5, 11.7, 12.14 |
| `test_loader_ignores_topic_and_verdict_config` | invalid or missing `topics.yaml` and `verdicts.yaml` | 1.16, 3.8, 10.23, 12.20, 12.26 |
| `test_fact_check_maps_reviews` (was property) | `fixtures/fact_check/multi_review.json`, with reviews each missing one required field | 2.4, 2.5, 2.7, 2.10, 12.3, 12.18 |
| `test_fact_check_omits_claimant_and_article_text` | `fixtures/fact_check/with_claimant.json` | 2.5, 2.6, 11.1, 11.4 |
| `test_fact_check_paging_and_language_code` | `fixtures/fact_check/page1.json`, `page2.json` | 2.3, 2.12, 12.15 |
| `test_fact_check_page_limit_default_20` | fixture that always returns a next-page token, no `--max-pages` | 2.3, 12.35 |
| `test_fact_check_max_pages_1` | same fixture, `--max-pages 1`; exactly one request per term | 2.3, 12.35 |
| `test_fact_check_max_pages_invalid` | `--max-pages` of `0`, `21` and `abc`, socket guard active; exit status 2, message names `max_pages`, 0 requests, no output file | 2.14, 12.35 |
| `test_fact_check_default_and_custom_terms` | `fixtures/fact_check/*.json` | 2.1, 2.2 |
| `test_fact_check_empty_result_logged` | `fixtures/fact_check/empty.json` | 2.8 |
| `test_fact_check_failure_continues_and_exits_nonzero` | term 1 fails with 500 on every attempt, term 2 succeeds | 2.9, 2.11, 7.4 |
| `test_fact_check_429_then_200` | `fixtures/fact_check/429_then_200` | 12.4 |
| `test_dsld_writes_ingredients` | `fixtures/dsld/page1.json`, `page2.json`, `empty.json` | 4.1, 4.3, 4.5, 12.3 |
| `test_dsld_dedup_and_null_fields` (was property) | `fixtures/dsld/duplicates_and_missing.json` | 4.2, 4.3, 4.4 |
| `test_dsld_np_unit_and_unit_raw` | `fixtures/dsld/np_unit.json` with an `NP` ingredient, a normal unit and a missing unit; exact six record fields; JSON round trip | 4.3, 4.8, 4.11, 4.12, 12.18, 12.32 |
| `test_dsld_failure_continues_and_exits_nonzero` | one query fails, another succeeds | 4.7, 7.4 |
| `test_dsld_manifest_and_license` | `licenses.yaml` with and without a `dsld` entry | 4.9, 4.10, 12.13 |
| `test_dsld_429_then_200` | `fixtures/dsld/429_then_200` | 4.6, 12.4 |
| `test_reddit_disabled_without_enable` | `main([])` with valid and with missing env and settings, socket guard active; asserts non-zero exit, message names `docs/decisions/0005-reddit-api-unavailable.md`, 0 requests, no output file, no manifest entry | 5.21, 5.22, 12.34 |
| `test_reddit_enable_behaves_as_before` | `main(["--enable", ...])` on `fixtures/reddit/listing.json`; all other Reddit tests below pass `--enable` or call `RedditClient` directly | 5.23, 12.34 |
| `test_reddit_auth_and_query` | `fixtures/reddit/token.json`, `listing.json` | 5.1, 5.2, 5.4, 5.5, 5.9, 12.3 |
| `test_reddit_phrase_patterns` | `fixtures/reddit/listing.json` with matching and non-matching posts, custom pattern | 5.4 |
| `test_reddit_removes_authors_and_mentions` | `fixtures/reddit/with_authors.json` | 5.6, 5.7, 8.9, 11.1, 12.6 |
| `test_reddit_date_window_and_cap` (was property) | `fixtures/reddit/dated_listing.json`, window and `max_posts_per_subreddit` set, one post already stored | 5.15, 5.16, 5.17, 12.16 |
| `test_reddit_window_month_clamping` | run dates 2025-03-31 with `window_months` 1, 2025-12-31 with 12 | 5.15 |
| `test_reddit_settings_validation` | `max_posts_per_subreddit` 0 and 1001, `window_months` 0, empty subreddit list, bad regex, each checked for zero requests | 5.3, 5.14, 5.18, 12.16 |
| `test_reddit_auth_rejected` | `fixtures/reddit/token_401.json` | 5.10 |
| `test_reddit_inaccessible_subreddit_skipped` | `fixtures/reddit/forbidden.json` | 5.12 |
| `test_reddit_failure_exits_nonzero` | listing fails with 500 on every attempt | 5.13, 7.4 |
| `test_reddit_output_separate_file_and_manifest` | any listing fixture | 5.8, 5.19, 5.20, 12.13 |
| `test_reddit_429_then_200` | `fixtures/reddit/429_then_200` | 5.11, 12.4 |
| `test_env_missing_variables` (was property) | environment patched to unset, empty and whitespace-only values for each variable subset | 6.1, 6.2, 6.3 |
| `test_redaction_hides_secrets` (was property) | patched secret values embedded in log text, error messages and a failing-request fixture | 6.4 |
| `test_env_example_contents` | repository `.env.example` | 6.5, 12.17 |
| `test_rate_limiter_window` (was property) | fake clock, rates 0.5, 1, 10 and 100, plus invalid rates 0 and 101 | 7.1 |
| `test_retry_examples` | scripted outcomes: 429 with `Retry-After: 5`, 503 then 200, 404, `Retry-After: 301`, five failures | 7.2, 7.3, 7.4, 7.5, 7.7 |
| `test_request_timeout_applied` | `requests-mock` request history | 7.6 |
| `test_every_script_idempotent_rerun` | each script run twice on the same fixtures and storage | 8.1, 8.2, 8.5, 8.8, 12.5 |
| `test_rerun_after_config_change` | run once, change `topics.yaml` and `licenses.yaml` (entry stays valid), run again | 8.9, 12.11 |
| `test_store_isolates_malformed_lines` (was property) | `fixtures/store/mixed_valid_invalid.jsonl` | 8.7 |
| `test_output_dir_created_and_unwritable` | `tmp_path` that is missing, and a read-only directory | 9.2, 9.3 |
| `test_output_dir_override` | configured output directory | 9.5 |
| `test_gitignore_covers_raw_dir` | repository `.gitignore`, checked with `git check-ignore` | 9.4 |
| `test_sampler_writes_160_with_fields` | in-memory corpus of at least 160 in-scope records | 10.1, 10.5, 10.7, 10.8, 10.16, 12.3 |
| `test_sampler_strata_and_unmapped_verdicts` | corpus with unmapped labels | 10.3, 10.4 |
| `test_verdict_config_validation` | invalid `verdicts.yaml` variants (missing, unparseable, repeated category, unknown category in `labels` or `weights`, label in two categories, weight 0, negative weight, non-numeric weight) | 10.19, 10.21, 12.26 |
| `test_verdict_label_mapping_examples` | `NOT_ENOUGH_INFO`, `not enough info`, `  Not_Enough   Info `, `CONTRADICT,SUPPORT`, an unmapped label | 10.4, 10.20, 12.27 |
| `test_sampler_weights_from_verdict_config` | `weights` entries and the default weight of 1 | 10.2, 10.19 |
| `test_sampler_carries_label_source` | corpus with SciFact, PUBHEALTH, HealthVer and fact-check records | 10.5, 10.16, 12.28 |
| `test_sampler_recomputes_from_edited_verdicts` | same raw files, two `verdicts.yaml` versions, socket guard active | 10.22, 12.28 |
| `test_sampler_dedup_first_occurrence` (was property) | records differing only by case and whitespace | 10.9 |
| `test_sampler_includes_non_redistributable` | licenses with `redistributable: false` | 10.10 |
| `test_sampler_shortfall_exit` | corpus with fewer than 160 in-scope records plus out-of-scope records | 10.12, 12.12 |
| `test_sampler_summary_counts` | mixed corpus with invalid lines | 10.13, 10.15, 12.12 |
| `test_sampler_excludes_out_of_scope` (was property) | corpus with every topic including `out_of_scope` | 10.14, 12.12 |
| `test_sampler_recomputes_from_current_config` (was property) | same raw files, two `topics.yaml`/`licenses.yaml` pairs, socket guard active | 10.14, 10.16, 10.17, 12.19 |
| `test_sampler_license_errors` | missing license entry for a `source_dataset`, missing and unparseable `licenses.yaml` | 10.18, 11.8, 12.13 |
| `test_sampler_same_seed_same_output` | three runs on one corpus | 10.6, 12.7 |
| `test_topic_config_validation` | invalid `topics.yaml` variants (missing topic, duplicate, unknown topic, empty list, 201 keywords, empty keyword) | 3.2, 3.7, 12.20 |
| `test_topic_tagger_examples` | `topics.yaml` and a copy with the topic order swapped | 3.3, 3.9, 12.10 |
| `test_collection_scripts_succeed_with_invalid_topic_config` | each script on the same fixtures with an invalid `topics.yaml` | 3.8, 12.20 |
| `test_license_missing_for_each_source` | `licenses.yaml` without the entry, one test per loader and client; assert exit code, named source, 0 requests, 0 records; then with the entry present, assert the manifest values | 1.8, 2.13, 4.10, 5.20, 11.8, 12.13 |
| `test_blocked_host_reported_and_run_continues` | a request to a host not configured for the source | 11.5, 11.7 |
| `test_no_identity_or_media_fields_in_outputs` | outputs of all clients on their fixtures | 11.1, 11.2, 11.3, 11.4 |
| `test_exact_field_sets` | output of each Dataset_Loader (six Claim_Record fields including `label_source`) and the Fact_Check_Client (five fields, unchanged) | 1.4, 2.4, 11.3, 12.18 |
| `test_sampler_ignores_reddit_output` | `raw_dir` with and without a Reddit output file | 5.24, 10.8 |
| `test_fixture_hygiene` | static scan of every file in `scripts/tests/fixtures/` | 12.8 |
| `test_network_guard_blocks_connections` | a test that opens a socket and expects the guard error naming the host | 12.1, 12.2 |

Every acceptance criterion that a former property covered appears in the table above: 1.6 and 1.10 (loader tests), 1.13, 1.14, 11.5 and 11.7 (host test), 2.7 and 2.10 (fact-check mapping), 4.2 and 4.4 (DSLD), 5.16 and 5.17 (Reddit window), 6.3 and 6.4 (environment and redaction), 7.1 (rate limiter), 8.7 (malformed lines), 10.9 (deduplication), 10.14 (out-of-scope exclusion) and 10.16 and 10.17 (config recomputation).

Manual smoke checks (not part of pytest, Requirement 12.33): run `python -m collect.dsld` against the real DSLD API to confirm paging, and run `python -m collect.pubhealth` against the real file to compare the per-split counts in the Run_Report with the published split sizes (verified from the dataset README or paper before they are written into the configuration).

Requirement 12.9 (full run in under 60 seconds with no network) is checked by the CI job in the next section, which fails if the pytest step exceeds its time limit, and by a `--durations` report in the log.

## CI Job

The existing `.github/workflows/ci.yml` has jobs named with one lowercase word (`backend`, `frontend`), uses `runs-on: ubuntu-latest`, `actions/checkout@v4`, `actions/setup-python@v5` with Python `"3.12"`, no dependency caching, `working-directory` on each step, and `hashFiles(...) != ''` guards with a "Skip note" step. The new job follows the same style. It installs from `scripts/pyproject.toml`, sets no credentials and no step needs the network except the `pip install` step. Tests run offline because of the socket guard.

This step does not modify the workflow file. The job to add under `jobs:` is:

```yaml
  scripts:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - name: Install
        if: hashFiles('scripts/pyproject.toml') != ''
        working-directory: scripts
        run: pip install -e ".[dev]"
      - name: Lint
        if: hashFiles('scripts/pyproject.toml') != ''
        working-directory: scripts
        run: ruff check .
      - name: Format check
        if: hashFiles('scripts/pyproject.toml') != ''
        working-directory: scripts
        run: ruff format --check .
      - name: Test
        if: hashFiles('scripts/pyproject.toml') != ''
        working-directory: scripts
        run: pytest --durations=10
      - name: Skip note
        if: hashFiles('scripts/pyproject.toml') == ''
        run: echo "No scripts project yet; skipping."
```

Notes: the job has no `env:` block, so `GOOGLE_FACT_CHECK_API_KEY`, `REDDIT_CLIENT_ID` and `REDDIT_CLIENT_SECRET` are unset, and tests that need them patch the environment with dummy values. `pytest` takes its options from `[tool.pytest.ini_options]` in `scripts/pyproject.toml`, so no flags are needed beyond `--durations`. The `timeout-minutes` limit is a coarse guard; the 60-second suite budget of Requirement 12.9 is enforced by a `pytest` session-finish hook in `conftest.py` that fails the session when the test run exceeds 60 seconds.
