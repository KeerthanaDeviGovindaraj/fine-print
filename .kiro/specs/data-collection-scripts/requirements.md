# Requirements Document

## Introduction

Fine Print needs data to build its evidence corpus, its benchmark and its user research. This feature adds Python collection scripts under `scripts/collect/`. The scripts load three public claim datasets (SciFact, PUBHEALTH, HealthVer), query the Google Fact Check Tools API, fetch NIH DSLD product labels, and include a Reddit client for research posts that is disabled by default. A sampling script draws a stratified 160-claim candidate set for the "dataset" slice of the benchmark described in `benchmark/README.md`.

The scripts follow the project's constraints: official sources and APIs only (ADR 0003), judge claims and not people (ADR 0002, `docs/SAFETY.md`), no creator names, store only extracted text rather than article text, and record each source's license (`docs/DATA_SOURCES.md`). Collection scripts write raw records only: they store no `topic`, `license` or `redistributable` field. Licenses come from the hand-maintained file `config/licenses.yaml`, which also states whether each source is redistributable. The collection scripts check that this file has a well-formed entry for their source and record the license in a manifest of downloaded and output files. The sampler computes each claim's topic at run time from keyword lists in `config/topics.yaml`, looks up `license` and `redistributable` in `config/licenses.yaml`, maps each original label to a verdict category with `config/verdicts.yaml`, draws only in-scope claims, and writes the topic, license and redistributable fields into the candidate set. Editing any of these config files and re-running the sampler updates the candidate set without re-collecting any data. A dataset may consist of several source files (HealthVer has three). Source files may be downloaded from official mirrors when the primary source fails, or supplied from a manually downloaded local file with the `--from-file` option. SciFact has no claim-level label, so its `original_label` is derived from the claim's evidence labels by a documented rule, and every Claim_Record carries a `label_source` field that tells whether the label is `verbatim` or `derived`. All network requests share one rate limiter and one retry policy. Output is JSONL under `data/raw/`, which is gitignored.

Reddit's Data API now requires manual approval under its Responsible Builder Policy, and the project has no approval (`docs/decisions/0005-reddit-api-unavailable.md`). The Reddit client and its tests are retained in case approval is granted later, but the Reddit_Client is disabled by default: it is excluded from any default run and refuses to run unless the explicit flag `--enable` is given. User research is done manually by reading threads and app reviews (`docs/research/README.md`). The Sampler and the benchmark never depend on Reddit data.

Each Dataset_Loader prints one end-of-run report instead of per-row warnings. The report counts skipped rows by reason (`empty_label`, `empty_claim_text`, `malformed_row`). PUBHEALTH is parsed as a quoted TSV so that quoted fields containing tabs or newlines stay in one row. For DSLD labels whose unit is `NP` ("not present"), the record stores no amount and flags the amount as not disclosed.

## Glossary

- **Collection_Scripts**: The Python package under `scripts/collect/` containing all loaders, API clients, the tagger, the sampler and shared utilities.
- **Dataset_Loader**: A Collection_Scripts module that loads one claim dataset (SciFact, PUBHEALTH or HealthVer), either by downloading its Source_Files from the official source or an official Mirror or by reading Local_Files given with `--from-file`, and normalizes it.
- **Source_File**: One file of a dataset, configured with its own file name, primary source URL and ordered Mirrors. SciFact has the Source_Files `claims_train.jsonl` and `claims_dev.jsonl`, HealthVer has `healthver_train.csv`, `healthver_dev.csv` and `healthver_test.csv`, and PUBHEALTH has one Source_File with the file name given in configuration.
- **Local_File**: A manually downloaded copy of a Source_File, supplied to a Dataset_Loader with the `--from-file` option instead of a download.
- **Mirror**: An alternative download location for a Source_File, listed per Source_File in configuration, on one of the hosts `github.com`, `raw.githubusercontent.com`, `drive.google.com`, `drive.usercontent.google.com` or `huggingface.co`.
- **Claim_Record**: A normalized JSON object, as written by a Dataset_Loader, with exactly the fields `claim_id`, `claim_text`, `source_dataset`, `source_url`, `original_label` and `label_source`.
- **Label_Source**: The value of the `label_source` field of a Claim_Record: `verbatim` when `original_label` is the dataset's own claim-level label string (PUBHEALTH, HealthVer, and Fact_Check_Record verdicts mapped by the Sampler), or `derived` when `original_label` is computed by the Evidence_Label_Rule (SciFact).
- **Evidence_Label_Set**: For one SciFact claim, the set of distinct `label` values over all evidence entries of all cited documents in the claim's `evidence` field.
- **Evidence_Label_Rule**: The rule that derives the SciFact `original_label` from the Evidence_Label_Set: an empty set gives `NOT_ENOUGH_INFO`, a set with one value (`SUPPORT` or `CONTRADICT`) gives that value, and a set with both values gives the two values sorted alphabetically and joined with a comma and no space (`CONTRADICT,SUPPORT`).
- **License_Config**: The hand-maintained file `config/licenses.yaml`, which maps each source name to a license identifier and a boolean `redistributable` flag. Collection scripts validate its entries and copy them into the License_Manifest. The Sampler reads it at run time. The source name is the `source_dataset` value (`scifact`, `pubhealth`, `healthver`, `fact_check_api`) for claim sources, `dsld` for the DSLD_Client and `reddit` for the Reddit_Client.
- **License_Manifest**: A JSONL file in `data/raw/` with one entry per downloaded source file or per output file of an API client. Each entry holds the file name, the source name, the license and the `redistributable` flag. Entries for downloaded dataset files also hold the URL actually used, the SHA-256 checksum and the download timestamp.
- **Fact_Check_Client**: The Collection_Scripts module that queries the Google Fact Check Tools API.
- **Fact_Check_Record**: A JSON object, as written by the Fact_Check_Client, with exactly the fields `claim_text`, `verdict`, `publisher`, `url` and `search_term`.
- **Topic**: One of the values `supplements`, `nutrition`, `sleep`, `exercise` or `out_of_scope`, stored in the `topic` field of Candidate_Set records only. The values other than `out_of_scope` are the in-scope topics.
- **Topic_Config**: The file `config/topics.yaml`, which lists, in priority order, each in-scope topic with its keywords. Only the Sampler (through the Topic_Tagger) reads it.
- **Topic_Tagger**: The Collection_Scripts component, used by the Sampler at run time, that assigns a Topic to a `claim_text` using the Topic_Config.
- **DSLD_Client**: The Collection_Scripts module that queries the NIH Dietary Supplement Label Database API, which requires no API key.
- **Label_Ingredient_Record**: A JSON object holding `product_id`, `ingredient`, `amount`, `unit`, `unit_raw` and `amount_disclosed`.
- **NP_Unit**: The unit string `NP`, which the DSLD uses to say that the amount of an ingredient is "not present" on the label.
- **Unit_Raw**: The value of the `unit_raw` field of a Label_Ingredient_Record: the unit string exactly as the DSLD API gave it, or null when the API gave none.
- **Amount_Disclosed**: The boolean `amount_disclosed` field of a Label_Ingredient_Record: false when the unit is the NP_Unit, true for every other record.
- **Reddit_Client**: The Collection_Scripts module that queries the Reddit Data API using an OAuth application. It is disabled by default and runs only with the Enable_Flag.
- **Enable_Flag**: The command-line option `--enable` of the Reddit_Client. Without it the Reddit_Client refuses to run.
- **Skip_Reason**: The reason a Dataset_Loader skipped a source row: `empty_label` (the claim-level label is missing, null or whitespace-only), `empty_claim_text` (the claim text is missing, null or whitespace-only) or `malformed_row` (the row cannot be read as the documented columns).
- **Run_Report**: The output a Dataset_Loader prints once at the end of a run: one Skip_Summary line and, for PUBHEALTH, one line with the counts of undocumented labels.
- **Skip_Summary**: The single Run_Report line that gives the total skipped-row count and the count for each of the three Skip_Reasons, with a count of 0 shown for a Skip_Reason that occurred zero times.
- **Reddit_Post_Record**: A JSON object holding `post_id`, `text`, `subreddit` and `created_date`.
- **Sampler**: The Collection_Scripts module that draws the benchmark candidate set.
- **Verdict_Config**: The hand-maintained file `config/verdicts.yaml`, which lists the verdict categories (`supported`, `refuted`, `mixed`, `unproven`), maps raw label strings to categories and optionally sets Stratum allocation weights. Only the Sampler reads it.
- **Candidate_Set**: The JSONL output of the Sampler, containing 160 records. Each record has the Claim_Record fields (including `label_source`) plus `topic`, `license` and `redistributable`, which the Sampler computes or looks up at run time. Fact_Check_Records are mapped to this schema, with `label_source` set to `verbatim`. Fact_Check_Records themselves are unchanged and carry no `label_source`.
- **Stratum**: A group of claims sharing the same `source_dataset` and normalized verdict category (a category from the Verdict_Config), used for stratified sampling.
- **Raw_Output_Directory**: The directory `data/raw/`, excluded from version control.
- **Rate_Limiter**: The shared component that spaces outgoing requests to stay within a configured requests-per-second limit.
- **Retry_Policy**: The shared component that retries failed requests with exponential backoff. All Dataset_Loaders and API clients use this single Retry_Policy.
- **Fixture**: A recorded HTTP response stored under the test directory and replayed by pytest.

## Requirements

### Requirement 1: Download and normalize claim datasets

**User Story:** As a benchmark builder, I want SciFact, PUBHEALTH and HealthVer loaded from their official sources into one schema, so that I can sample across datasets consistently.

#### Acceptance Criteria

1. WHEN a Dataset_Loader is run without `--from-file`, THE Dataset_Loader SHALL download each Source_File of the dataset from the primary source URL configured for that Source_File.
2. THE Dataset_Loader SHALL send every request through the Rate_Limiter and the Retry_Policy defined in Requirement 7.
3. WHEN all Source_Files of a dataset are parsed successfully, THE Dataset_Loader SHALL write one Claim_Record per claim as one line of JSONL in the single output file of that dataset in the Raw_Output_Directory (`scifact.jsonl`, `pubhealth.jsonl` or `healthver.jsonl`).
4. THE Dataset_Loader SHALL populate every Claim_Record with the non-empty string fields `claim_id`, `claim_text`, `source_dataset`, `source_url`, `original_label` and `label_source`, and SHALL NOT store the fields `topic`, `license` or `redistributable` in any Claim_Record.
5. THE Dataset_Loader SHALL derive `claim_id` deterministically from `source_dataset` and the dataset's own claim identifier, so that two runs on the same Source_File content produce identical `claim_id` values for the same claim, regardless of whether the primary URL, a Mirror or a Local_File was the origin of the content, and no two claims in a dataset share a `claim_id`.
6. WHERE the dataset has a claim-level label (PUBHEALTH and HealthVer), THE Dataset_Loader SHALL copy the dataset's label string into `original_label` byte-for-byte, without remapping, trimming or case changes.
7. WHEN all Source_Files of a dataset have been obtained and parsed, THE Dataset_Loader SHALL append one entry per Source_File to the License_Manifest, each containing the file name, the URL actually used (primary or Mirror), the license, the `redistributable` flag, the SHA-256 checksum (64 hexadecimal characters) and the download timestamp in UTC ISO 8601 format.
8. IF the License_Config has no valid entry for a dataset (a non-empty string license identifier and a boolean `redistributable`), THEN THE Dataset_Loader SHALL exit with a non-zero status and an error message naming the dataset, before sending any download request and before reading any Local_File, and without writing any Claim_Record or License_Manifest entry.
9. IF a Source_File cannot be parsed, THEN THE Dataset_Loader SHALL log the file name and the parse error, write no Claim_Records and no License_Manifest entries for the dataset, and exit with a non-zero status.
10. IF a source row has a missing, null, or whitespace-only claim text, THEN THE Dataset_Loader SHALL skip the row and count it under the Skip_Reason `empty_claim_text`.
11. FOR ALL Claim_Records written by a Dataset_Loader, serializing to JSON then parsing SHALL produce an equal Claim_Record (round-trip property).
12. IF a request to the primary source URL of a Source_File fails under criterion 4 or criterion 5 of Requirement 7, THEN THE Dataset_Loader SHALL request each Mirror configured for that Source_File in configured order, through the Rate_Limiter and the Retry_Policy, until one download succeeds, and IF the primary source URL and every configured Mirror of any Source_File fail, THEN THE Dataset_Loader SHALL log the dataset name, the Source_File name and the last failure reason, write no Claim_Records and no License_Manifest entries for that dataset, and exit with a non-zero status.
13. WHERE Mirrors are configured for a Source_File, THE Dataset_Loader SHALL read them as an ordered list of URLs whose hosts are each one of `github.com`, `raw.githubusercontent.com`, `drive.google.com`, `drive.usercontent.google.com` or `huggingface.co`.
14. IF a configured Mirror URL has a host outside the list in criterion 13, THEN THE Dataset_Loader SHALL exit with a non-zero status and an error message naming the dataset and the host, before sending any request.
15. THE Dataset_Loader SHALL set `source_url` of each Claim_Record to the URL actually used to download the Source_File that contained the claim, except as defined in criterion 27 for Local_Files.
16. THE Dataset_Loader SHALL NOT read the Topic_Config or the Verdict_Config, and an invalid or missing Topic_Config or Verdict_Config SHALL NOT change the exit status or the output of the Dataset_Loader.
17. WHEN the SciFact Dataset_Loader processes a claim whose Evidence_Label_Set is empty, THE Dataset_Loader SHALL set `original_label` to `NOT_ENOUGH_INFO`.
18. WHEN the SciFact Dataset_Loader processes a claim whose Evidence_Label_Set contains exactly one value, THE Dataset_Loader SHALL set `original_label` to that value (`SUPPORT` or `CONTRADICT`).
19. WHEN the SciFact Dataset_Loader processes a claim whose Evidence_Label_Set contains both `SUPPORT` and `CONTRADICT`, THE Dataset_Loader SHALL set `original_label` to `CONTRADICT,SUPPORT`, independent of the order of the evidence entries.
20. THE SciFact Dataset_Loader SHALL write a Claim_Record for every claim with empty evidence, and SHALL NOT count such a claim as a skipped row under criterion 10.
21. THE SciFact Dataset_Loader SHALL use the train and dev claim Source_Files (`claims_train.jsonl` and `claims_dev.jsonl`) and SHALL load no test claim file, because the labels of test claims are withheld.
22. THE Dataset_Loader SHALL set `label_source` to `derived` for every SciFact Claim_Record and to `verbatim` for every PUBHEALTH and HealthVer Claim_Record.
23. THE Dataset_Loader SHALL support one or more Source_Files per dataset, each with its own primary source URL and ordered Mirrors, and THE HealthVer Dataset_Loader SHALL use the three Source_Files `healthver_train.csv`, `healthver_dev.csv` and `healthver_test.csv` of the official HealthVer repository, writing all their Claim_Records to the single output file `healthver.jsonl`.
24. THE Dataset_Loader SHALL obtain and parse every Source_File of the dataset before writing any Claim_Record or License_Manifest entry.
25. WHERE `--from-file` is given, THE Dataset_Loader SHALL read the Local_File in place of downloading the Source_File and SHALL send no network request.
26. WHERE `--from-file` is given, THE Dataset_Loader SHALL parse the Local_File with the same parser as a downloaded Source_File.
27. WHERE `--from-file` is given, THE Dataset_Loader SHALL set `source_url` of each Claim_Record from that file to the original primary source URL configured for the Source_File, and not to the local path.
28. WHERE `--from-file` is given, THE Dataset_Loader SHALL append the License_Manifest entry for the Source_File with the SHA-256 checksum computed from the bytes of the Local_File, the original primary source URL as `url`, the load timestamp in UTC ISO 8601 format, and the license and `redistributable` flag copied from the License_Config.
29. IF a Local_File given with `--from-file` does not exist or cannot be read, THEN THE Dataset_Loader SHALL exit with a non-zero status and an error message naming the path, and SHALL write no Claim_Records and no License_Manifest entries.
30. WHERE a dataset has several Source_Files, THE Dataset_Loader SHALL accept `--from-file` once per Source_File (repeatable) and SHALL match each given path to a configured Source_File by the file name of the path (for example `healthver_dev.csv`).
31. IF `--from-file` is given for some but not all Source_Files of a dataset, THEN THE Dataset_Loader SHALL exit with a non-zero status and an error message naming the unmatched Source_Files, before sending any request and before writing any record, so that downloaded and local files are never mixed in one run.
32. IF the file name of a `--from-file` path matches no configured Source_File of the dataset, THEN THE Dataset_Loader SHALL exit with a non-zero status and an error message naming that path, before sending any request and before writing any record.

33. THE PUBHEALTH Dataset_Loader SHALL parse the PUBHEALTH TSV with CSV quoting (double quote as the quote character), so that a quoted field containing a tab or a newline stays in one row and does not split the row.
34. IF a row of a Source_File, after parsing under criterion 33 (PUBHEALTH) or the parser of its format (SciFact, HealthVer), does not have the documented columns, or its claim identifier, claim text or label cannot be read from the documented columns, THEN THE Dataset_Loader SHALL skip the row and count it under the Skip_Reason `malformed_row`.
35. WHERE the dataset has a claim-level label (PUBHEALTH and HealthVer), IF a row has a missing, null or whitespace-only label, THEN THE Dataset_Loader SHALL treat the label as empty, skip the row and count it under the Skip_Reason `empty_label`.
36. WHEN a Dataset_Loader run ends, THE Dataset_Loader SHALL write the Run_Report to the log, containing exactly one Skip_Summary line with the total skipped-row count and the counts of `empty_label`, `empty_claim_text` and `malformed_row`, with a count of 0 shown for a Skip_Reason that did not occur, and SHALL emit no per-row warning for a skipped row.
37. WHEN the PUBHEALTH Dataset_Loader run ends, THE Dataset_Loader SHALL include in the Run_Report one line with a label-to-count mapping, sorted by label, of the labels outside `true`, `false`, `mixture` and `unproven`, and SHALL keep the rows with those labels in the output unchanged.
38. WHEN a Dataset_Loader run ends, THE Dataset_Loader SHALL include in the Run_Report the number of Claim_Records written for each Source_File (split), and WHERE an expected row count is configured for a Source_File, SHALL include the difference between the written count plus skipped rows of that Source_File and the configured count, without changing the exit status.

### Requirement 2: Search the Google Fact Check Tools API

**User Story:** As a benchmark builder, I want fact-checked health claims collected from the Google Fact Check Tools API, so that I have claims with published verdicts without storing article text.

#### Acceptance Criteria

1. WHEN the Fact_Check_Client is run, THE Fact_Check_Client SHALL search the API once for each configured search term, with the default terms `supplement`, `cure`, `detox`, `sleep` and `testosterone`.
2. WHERE a search-term list of 1 to 50 terms, each 1 to 100 characters long, is supplied through configuration, THE Fact_Check_Client SHALL use that list in place of the default terms.
3. WHEN the API returns a response with a next-page token, THE Fact_Check_Client SHALL request the next page until no token remains or `max_pages` pages have been requested for that search term, whichever occurs first, where `max_pages` is an integer from 1 to 20 set with the `--max-pages` option and defaulting to 20.
4. THE Fact_Check_Client SHALL store for each review a Fact_Check_Record containing the fields `claim_text`, `verdict`, `publisher`, `url` and `search_term`, and SHALL NOT store the fields `topic`, `license` or `redistributable` in any Fact_Check_Record.
5. THE Fact_Check_Client SHALL populate `claim_text` with the claim text, `verdict` with the textual rating, `publisher` with the publisher name and `url` with the review URL, and SHALL store no article body text.
6. THE Fact_Check_Client SHALL omit the claimant name from stored records.
7. WHEN a result contains multiple reviews, THE Fact_Check_Client SHALL write one Fact_Check_Record per review.
8. IF the API returns an empty result set for a search term, THEN THE Fact_Check_Client SHALL log the term with a count of 0 and continue with the next term.
9. THE Fact_Check_Client SHALL send every request through the Rate_Limiter and the Retry_Policy defined in Requirement 7.
10. IF a review lacks a claim text, textual rating, publisher name or review URL, THEN THE Fact_Check_Client SHALL skip that review, log the search term and the missing field name, and continue processing the remaining reviews.
11. IF a request fails under criterion 4 or criterion 5 of Requirement 7, THEN THE Fact_Check_Client SHALL log the search term and the failure reason, retain records already stored, continue with the next search term, and exit with a non-zero status after the last search term has been processed.
12. THE Fact_Check_Client SHALL send the parameter `languageCode=en` on every search request, including every page request.
13. IF the License_Config has no valid entry for `fact_check_api` (a non-empty string license identifier and a boolean `redistributable`), THEN THE Fact_Check_Client SHALL exit with a non-zero status and an error message naming `fact_check_api`, before sending any request and without writing any Fact_Check_Record.
14. IF the value of `--max-pages` is not an integer or is outside the range 1 to 20, THEN THE Fact_Check_Client SHALL exit with a non-zero status and an error message naming `max_pages`, before sending any request and without writing any Fact_Check_Record.

### Requirement 3: Tag claims with a topic at sampling time

**User Story:** As a benchmark builder, I want claims tagged with a topic from keyword lists when I sample, so that the benchmark covers only supplement, nutrition, sleep and exercise claims and I can change the keywords without re-collecting data.

#### Acceptance Criteria

1. THE Topic_Tagger SHALL assign exactly one `topic` value, chosen from `supplements`, `nutrition`, `sleep`, `exercise` and `out_of_scope`, to every `claim_text` that the Sampler passes to the Topic_Tagger.
2. THE Topic_Tagger SHALL read the Topic_Config, in which each of the topics `supplements`, `nutrition`, `sleep` and `exercise` appears exactly once with a list of 1 to 200 keywords, each keyword 1 to 100 characters long after trimming leading and trailing whitespace.
3. THE Topic_Tagger SHALL compare keywords with `claim_text` only, and SHALL count a keyword as matched WHEN, ignoring letter case, `claim_text` contains the words of the keyword in order, with a run of one or more whitespace characters between consecutive words, with the last word optionally followed immediately by `s` or `es`, and with a non-alphanumeric character or the start or end of the text immediately before the first word and immediately after the last word including the optional suffix.
4. WHEN no keyword of any in-scope topic matches `claim_text`, THE Topic_Tagger SHALL assign `out_of_scope`.
5. WHEN keywords of more than one in-scope topic match `claim_text`, THE Topic_Tagger SHALL assign the matching topic that appears first in the Topic_Config file order.
6. THE Topic_Tagger SHALL assign the same `topic` to the same `claim_text` under the same Topic_Config on every run, independent of record order, of the number of matching keywords, and of the order of keywords within a topic.
7. IF the Topic_Config is missing, cannot be parsed, omits an in-scope topic, repeats a topic, names a topic other than the four in-scope topics, or contains an empty keyword list or an invalid keyword, THEN THE Sampler SHALL exit with a non-zero status and an error message naming the file and the problem, before writing the Candidate_Set or the summary file.
8. THE Dataset_Loaders, THE Fact_Check_Client, THE DSLD_Client and THE Reddit_Client SHALL NOT read the Topic_Config, and a missing or invalid Topic_Config SHALL NOT cause any of them to exit with a non-zero status.
9. THE Topic_Tagger SHALL satisfy these examples for the keyword `supplement`: the text "Supplements work" matches, the text "A supplement." matches, and the text "supplementary" does not match. For the keyword `box`, the text "Two boxes" matches and the text "boxed" does not match. For the keyword `vitamin d`, the text "VITAMIN   D helps" matches, the text "vitamin ds" matches, and the text "vitamin D3" does not match.

### Requirement 4: Fetch NIH DSLD product labels

**User Story:** As a pipeline developer, I want supplement label ingredients and doses from the NIH DSLD, so that dose-mismatch checks have label data.

#### Acceptance Criteria

1. WHEN the DSLD_Client is run, THE DSLD_Client SHALL fetch product labels from the official NIH DSLD API, which requires no API key, for each configured search query and complete each query's retrieval, including all pages, or report a failure for that query.
2. THE DSLD_Client SHALL write one Label_Ingredient_Record per ingredient per product, with no duplicate records for the same product and ingredient within a single run.
3. THE DSLD_Client SHALL populate `ingredient`, `amount`, `unit`, `unit_raw` and `amount_disclosed` from the label's ingredient data, store `ingredient` as a non-empty string of at most 255 characters, store `amount` as a non-negative number or null, store `unit` as a string of at most 50 characters or null, store `unit_raw` as a string or null, and store `amount_disclosed` as a boolean.
4. IF a label ingredient has no amount or no unit, THEN THE DSLD_Client SHALL write the record with the missing field set to null, `unit_raw` set to the unit string as given by the API (null when the API gave none) and `amount_disclosed` set to true.
5. WHEN a response is paginated, THE DSLD_Client SHALL request subsequent pages until a page returns zero results or the total result count reported by the API has been retrieved.
6. THE DSLD_Client SHALL send every request through the Rate_Limiter and the Retry_Policy defined in Requirement 7.
7. IF a request fails under criterion 4 or criterion 5 of Requirement 7, THEN THE DSLD_Client SHALL stop fetching that query, report an error identifying the query and the failure, keep records already written, continue with the remaining queries, and exit with a non-zero status after the last query has been processed.
8. FOR ALL Label_Ingredient_Records written by the DSLD_Client, including records with null `amount`, `unit` or `unit_raw` and records with `amount_disclosed` false, serializing to JSON then parsing SHALL produce an equal record (round-trip property).
9. WHEN the DSLD_Client writes an output file, THE DSLD_Client SHALL append one License_Manifest entry for that file with the source name `dsld`, and the license and `redistributable` flag copied from the License_Config entry for `dsld`.
10. IF the License_Config has no valid entry for `dsld` (a non-empty string license identifier and a boolean `redistributable`), THEN THE DSLD_Client SHALL exit with a non-zero status and an error message naming `dsld`, before sending any request and without writing any record.
11. WHEN the unit of a label ingredient is the NP_Unit, THE DSLD_Client SHALL write the record with `amount` set to null, `unit` set to null, `unit_raw` set to `NP` and `amount_disclosed` set to false.
12. WHEN the unit of a label ingredient is not the NP_Unit, THE DSLD_Client SHALL write the record with `amount_disclosed` set to true and `unit_raw` set to the unit string as given by the API, or to null when the API gave no unit.

### Requirement 5: Collect Reddit posts for user research (disabled by default)

**User Story:** As a researcher, I want a Reddit client that stays in the project but runs only when I enable it, so that it is ready if Reddit grants API approval and cannot run by accident while approval is missing.

#### Acceptance Criteria

1. WHEN the Reddit_Client is run with the Enable_Flag, THE Reddit_Client SHALL authenticate to the Reddit Data API using the OAuth credentials of a registered application before issuing any query.
2. WHEN the Reddit_Client is run, THE Reddit_Client SHALL query only the subreddits in a configurable subreddit list.
3. IF the subreddit list is empty or not configured, THEN THE Reddit_Client SHALL exit with a non-zero status, a message that names the missing setting, and without querying Reddit or writing any Reddit_Post_Records.
4. WHEN the Reddit_Client queries a subreddit, THE Reddit_Client SHALL select posts whose text matches at least one configurable phrase pattern, using case-insensitive matching, with the default patterns "is this legit" and "does X work", where X matches any non-empty text of 1 to 200 characters.
5. WHEN the Reddit_Client stores a post, THE Reddit_Client SHALL store the fields `post_id`, `text`, `subreddit` and `created_date`, with `created_date` in UTC ISO 8601 date format (YYYY-MM-DD).
6. THE Reddit_Client SHALL exclude usernames, author identifiers, profile links and flair from stored records.
7. WHEN post text contains a user mention in the form `u/<name>` or `/u/<name>`, THE Reddit_Client SHALL replace each such mention with the placeholder `[user]` before storing.
8. THE Reddit_Client SHALL write Reddit_Post_Records to a file separate from the claim and fact-check outputs.
9. THE Reddit_Client SHALL use only official Reddit Data API endpoints and SHALL NOT fetch Reddit pages by web scraping.
10. IF the Reddit API rejects the credentials, THEN THE Reddit_Client SHALL exit with a non-zero status and an authentication error message that excludes the credential values, without writing any Reddit_Post_Records.
11. THE Reddit_Client SHALL send every request through the Rate_Limiter and the Retry_Policy defined in Requirement 7.
12. IF a subreddit in the list does not exist or is inaccessible, THEN THE Reddit_Client SHALL skip that subreddit, report its name in a warning message, and continue with the remaining subreddits.
13. IF a request fails under criterion 4 or criterion 5 of Requirement 7, THEN THE Reddit_Client SHALL stop collecting, keep any Reddit_Post_Records already written, and exit with a non-zero status and an error message naming the failure type.
14. THE Reddit_Client SHALL read the setting `max_posts_per_subreddit`, an integer from 1 to 1000 with a default of 100.
15. THE Reddit_Client SHALL read the setting `window_months`, an integer from 1 to 120 with a default of 12, and SHALL define the date window as the dates from the run date in UTC minus `window_months` calendar months (clamped to the last day of the target month) through the run date in UTC, both inclusive.
16. WHEN a post matches a phrase pattern and its creation date in UTC lies outside the date window, THE Reddit_Client SHALL not store the post and SHALL not count the post toward `max_posts_per_subreddit`.
17. WHILE collecting from a subreddit, THE Reddit_Client SHALL count each post that matches a phrase pattern and lies inside the date window, including posts skipped as already existing under Requirement 8, and SHALL stop collecting from that subreddit when the count reaches `max_posts_per_subreddit` or no further posts are available.
18. IF `max_posts_per_subreddit` or `window_months` is not an integer or lies outside its allowed range, or a phrase pattern is empty or not a valid regular expression, THEN THE Reddit_Client SHALL exit with a non-zero status and an error message naming the setting, before sending any request, including the authentication request.
19. WHEN the Reddit_Client writes an output file, THE Reddit_Client SHALL append one License_Manifest entry for that file with the source name `reddit`, and the license and `redistributable` flag copied from the License_Config entry for `reddit`.
20. IF the License_Config has no valid entry for `reddit` (a non-empty string license identifier and a boolean `redistributable`), THEN THE Reddit_Client SHALL exit with a non-zero status and an error message naming `reddit`, before sending any request and without writing any Reddit_Post_Record.
21. THE Reddit_Client SHALL be disabled by default and SHALL be excluded from any default run of the Collection_Scripts.
22. IF the Reddit_Client is started without the Enable_Flag, THEN THE Reddit_Client SHALL exit with a non-zero status and an error message that points to `docs/decisions/0005-reddit-api-unavailable.md`, before any other check (settings, License_Config, environment variables), without sending any request (including the OAuth request), and without writing any Reddit_Post_Record or License_Manifest entry.
23. WHERE the Enable_Flag is given, THE Reddit_Client SHALL apply criteria 1 to 20 unchanged.
24. THE Sampler and the benchmark SHALL NOT depend on any Reddit_Post_Record or on any run of the Reddit_Client.

### Requirement 6: Read credentials from environment variables

**User Story:** As a maintainer, I want all keys read from the environment, so that no secret is committed or logged.

#### Acceptance Criteria

1. THE Collection_Scripts SHALL read API keys, client IDs and client secrets only from environment variables.
2. THE Collection_Scripts SHALL read the variables `GOOGLE_FACT_CHECK_API_KEY`, `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET` and `REDDIT_USER_AGENT`, and SHALL require no environment variable for the Dataset_Loaders and the DSLD_Client.
3. IF a variable required by the invoked script is unset, empty, or contains only whitespace, THEN THE Collection_Scripts SHALL exit with a non-zero status within 1 second, before sending any network request, and SHALL write a message to standard error that names every missing variable and does not include any value of any other variable.
4. THE Collection_Scripts SHALL exclude the values of the variables listed in criterion 2 from log output, error messages and written records, including when a request fails or a response is echoed.
5. THE Collection_Scripts SHALL list every environment variable they read in `.env.example`, one per line, with an empty value for the secret variables `GOOGLE_FACT_CHECK_API_KEY`, `REDDIT_CLIENT_ID` and `REDDIT_CLIENT_SECRET`, and with a non-secret placeholder value allowed for `REDDIT_USER_AGENT`.

### Requirement 7: Rate limiting and retries

**User Story:** As a maintainer, I want requests throttled and retried by one shared policy, so that runs respect API terms and survive transient failures.

#### Acceptance Criteria

1. THE Rate_Limiter SHALL keep outgoing requests to each API at or below a configured requests-per-second value, where the value is a number greater than 0 and at most 100, measured over any 1-second window.
2. WHEN a request fails with a network timeout, a connection error or an HTTP status of 429 or 500 to 599, THE Retry_Policy SHALL retry the request using exponential backoff, with a configured maximum of 1 to 10 attempts (default 5, counting the initial request), an initial delay of 1 second, a delay multiplier of 2 for each retry, and a maximum delay of 60 seconds between attempts.
3. WHEN an API response includes a `Retry-After` header, THE Retry_Policy SHALL wait at least the stated duration, capped at 300 seconds, before the next attempt, and SHALL use the longer of the stated duration and the backoff delay.
4. IF a request still fails after the maximum number of attempts, THEN THE Collection_Scripts SHALL log the failing endpoint and the last status or error type, preserve records already written without truncation or rollback, apply the source-specific failure handling defined in Requirements 1, 2, 4 and 5, and exit with a non-zero status when the run ends.
5. IF an API returns an HTTP status of 400 to 499 other than 429, THEN THE Retry_Policy SHALL fail the request without retrying, and THE Collection_Scripts SHALL handle the failure as defined in criterion 4.
6. THE Collection_Scripts SHALL apply a configured request timeout of 1 to 120 seconds (default 30) to every outgoing request.
7. IF a `Retry-After` header value exceeds 300 seconds, THEN THE Retry_Policy SHALL stop retrying that request and THE Collection_Scripts SHALL treat the request as failed under criterion 4.

### Requirement 8: Idempotent runs

**User Story:** As a maintainer, I want reruns to skip records already collected, so that interrupted runs resume and repeated runs create no duplicates.

#### Acceptance Criteria

1. WHEN a collection script starts, THE Collection_Scripts SHALL read the existing output file and build the set of record keys already stored.
2. IF the output file does not exist or is empty when a collection script starts, THEN THE Collection_Scripts SHALL start with an empty set of stored keys and create the output file on the first write.
3. WHEN a record's key is already stored, THE Collection_Scripts SHALL skip the record and not write it again.
4. THE Collection_Scripts SHALL define the record key as `claim_id` for Claim_Records, the SHA-256 hash of `claim_text`, `publisher` and `url` for Fact_Check_Records, the pair of `product_id` and `ingredient` for Label_Ingredient_Records, and `post_id` for Reddit_Post_Records.
5. WHEN a script is run twice with identical source data, THE Collection_Scripts SHALL write 0 records during the second run and leave the output file byte-identical to its state after the first run.
6. WHEN a new record is written, THE Collection_Scripts SHALL append the record to the output file as one complete line terminated by a newline character, so that an interrupted run leaves no partial line.
7. IF the existing output file contains a line that cannot be parsed as a valid record, THEN THE Collection_Scripts SHALL log the 1-based line number of that line, exclude it from the set of stored keys, leave the line unchanged in the output file, and continue with the remaining lines.
8. WHEN a script finishes, THE Collection_Scripts SHALL log the counts of records written, skipped as existing, and skipped as invalid.
9. THE Collection_Scripts SHALL define every record key without using any value from the Topic_Config, the License_Config or the Verdict_Config, and SHALL write no field derived from the Topic_Config or the License_Config (`topic`, `license`, `redistributable`) into any Claim_Record, Fact_Check_Record, Label_Ingredient_Record or Reddit_Post_Record.

### Requirement 9: JSONL output location

**User Story:** As a maintainer, I want all raw data in one ignored directory, so that downloaded data never enters the repository.

#### Acceptance Criteria

1. WHEN a Collection_Script writes an output file, THE Collection_Scripts SHALL write the file under the Raw_Output_Directory in JSONL format, with exactly one JSON object per line, each line terminated by a newline character, encoded as UTF-8.
2. IF the Raw_Output_Directory does not exist when a Collection_Script starts, THEN THE Collection_Scripts SHALL create it, including any missing parent directories, before writing any output file.
3. IF the Raw_Output_Directory cannot be created or written to, THEN THE Collection_Scripts SHALL exit with a non-zero exit status, report an error indicating the directory path and the cause, and write no output files elsewhere.
4. THE repository `.gitignore` SHALL contain an entry that causes `git status` to report no untracked files for any file placed inside the Raw_Output_Directory, except the `.gitkeep` placeholder file.
5. WHERE an output directory is supplied through configuration, THE Collection_Scripts SHALL write all output files to that directory in place of the default Raw_Output_Directory and SHALL write no output files to the default directory.

### Requirement 10: Stratified benchmark candidate sampling

**User Story:** As a benchmark builder, I want a reproducible stratified sample of 160 in-scope claims, so that I can label a balanced "dataset" slice.

#### Acceptance Criteria

1. WHEN the Sampler is run, THE Sampler SHALL read all Claim_Records and Fact_Check_Records from the Raw_Output_Directory and write a Candidate_Set of exactly 160 records, except as defined in criterion 12.
2. THE Sampler SHALL allocate the 160 records across Strata in proportion to the allocation weights in the `weights` section of the Verdict_Config, with equal weights across Strata by default, rounding each allocation to a whole number using largest-remainder rounding so that the allocations sum to exactly 160.
3. THE Sampler SHALL define each Stratum as a unique pair of `source_dataset` and a normalized verdict category, where the category is mapped from `original_label` or, for Fact_Check_Records, from `verdict`, and is one of the categories listed in the `categories` section of the Verdict_Config (`config/verdicts.yaml`).
4. IF a record's `original_label` or `verdict` cannot be mapped to a category by the `labels` section of the Verdict_Config, THEN THE Sampler SHALL exclude the record from the Candidate_Set and report the count of excluded unmapped records in the summary file.
5. THE Sampler SHALL map each Fact_Check_Record to the Claim_Record schema, setting `source_dataset` to `fact_check_api`, `claim_id` to the SHA-256 hash defined as the record key in Requirement 8 criterion 4, `original_label` to the verdict, `label_source` to `verbatim` and `source_url` to the review URL.
6. WHEN the same inputs, the same configuration and the same random seed are supplied, THE Sampler SHALL produce a byte-identical Candidate_Set, with records in the same order.
7. THE Sampler SHALL read the random seed from a configurable setting and SHALL record the seed value used in the output header file, with a default seed of 42 when none is configured.
8. THE Sampler SHALL exclude Reddit_Post_Records from the Candidate_Set.
9. THE Sampler SHALL remove records with duplicate `claim_text` after lowercasing, collapsing consecutive whitespace to a single space, and trimming leading and trailing whitespace, keeping the first occurrence in input order, after the exclusions in criteria 4, 14 and 15 and before drawing.
10. THE Sampler SHALL include every record whose `source_dataset` has a valid License_Config entry, regardless of the value of `redistributable`, because filtering records for publication happens in a later step outside the Sampler.
11. IF a Stratum contains fewer records than its allocation, THEN THE Sampler SHALL take all records in that Stratum and redistribute the shortfall across the remaining Strata in proportion to their allocation weights, repeating until the allocation is filled or no Stratum has unselected records remaining.
12. IF the in-scope records available after the exclusions in criteria 4, 14 and 15 and the deduplication in criterion 9 total fewer than 160, THEN THE Sampler SHALL write all of those records to the Candidate_Set, write the summary file, and exit with a non-zero status and an error message stating the shortfall as a number of records, where records with topic `out_of_scope` are not counted as available.
13. WHEN the Sampler finishes writing the Candidate_Set, THE Sampler SHALL write a summary file reporting the record count for each Stratum, including Strata with a count of 0, the record count for each of the topics `supplements`, `nutrition`, `sleep` and `exercise`, including topics with a count of 0, the total count, the count of excluded `out_of_scope` records, the count of excluded invalid records, and for each `source_dataset` in the Candidate_Set the `license` and `redistributable` values used.
14. THE Sampler SHALL assign each record a `topic` at run time by applying the Topic_Tagger to its `claim_text`, SHALL draw records only from records whose `topic` is one of `supplements`, `nutrition`, `sleep` or `exercise`, and SHALL exclude every record whose `topic` is `out_of_scope`.
15. IF a line read from the Raw_Output_Directory cannot be parsed as a record, or a record lacks a non-empty `claim_text` or a non-empty `source_dataset`, or a Claim_Record lacks a non-empty `label_source`, THEN THE Sampler SHALL exclude the record from the Candidate_Set and count it as an invalid record in the summary file.
16. THE Sampler SHALL write every Candidate_Set record with the Claim_Record fields (`claim_id`, `claim_text`, `source_dataset`, `source_url`, `original_label` and `label_source`) plus `topic`, `license` and `redistributable`, where `label_source` is copied from the Claim_Record or, for a Fact_Check_Record, set to `verbatim`, and where `topic` is the run-time topic under criterion 14 and `license` and `redistributable` are looked up in the License_Config by the record's `source_dataset` at run time.
17. WHEN the Topic_Config or the License_Config is edited and the Sampler is run again on the same files in the Raw_Output_Directory, THE Sampler SHALL reflect the edited values in the `topic`, `license` and `redistributable` fields of the new Candidate_Set, SHALL apply the edited Topic_Config to decide which records are in scope and therefore eligible for drawing, and SHALL send no network request and require no collection script to run.
18. IF a Claim_Record or Fact_Check_Record read by the Sampler has a `source_dataset` without a valid License_Config entry (a non-empty string license identifier and a boolean `redistributable`), or the License_Config is missing or cannot be parsed, THEN THE Sampler SHALL exit with a non-zero status and an error message naming the file or the `source_dataset`, before writing the Candidate_Set or the summary file.

19. THE Sampler SHALL read the Verdict_Config, in which `categories` is a list of unique category names (`supported`, `refuted`, `mixed`, `unproven`), `labels` maps each category to a list of raw label strings, and the optional `weights` maps keys of the form `<source_dataset>/<category>` to positive numbers, with a default weight of 1 for every Stratum that has no entry.
20. THE Sampler SHALL match a raw label (`original_label` or `verdict`) to a `labels` entry after normalizing both by lowercasing, replacing each underscore with a space, collapsing runs of whitespace to one space and trimming leading and trailing whitespace.
21. IF the Verdict_Config is missing, cannot be parsed, repeats a category, lists a category in `labels` or `weights` that is absent from `categories`, maps one normalized label to two categories, or has a weight that is not a positive number, THEN THE Sampler SHALL exit with a non-zero status and an error message naming the file and the problem, before writing the Candidate_Set or the summary file.
22. WHEN the Verdict_Config is edited and the Sampler is run again on the same files in the Raw_Output_Directory, THE Sampler SHALL reflect the edited categories, label mappings and weights in the new Candidate_Set and the summary file, and SHALL send no network request.
23. THE Collection_Scripts other than the Sampler SHALL NOT read the Verdict_Config.

### Requirement 11: Safety and privacy constraints

**User Story:** As the product owner, I want collection to follow the project's safety rules, so that the data judges claims and never identifies people.

#### Acceptance Criteria

1. WHEN the Collection_Scripts write an output record, THE Collection_Scripts SHALL omit creator names, usernames, user handles, profile URLs and author identifiers from that record, so that 0 records in any output file contain these fields.
2. IF a source record contains creator names, usernames, user handles, profile URLs or author identifiers, THEN THE Collection_Scripts SHALL discard those values before writing, and SHALL still write the remaining permitted fields of that record.
3. WHEN the Collection_Scripts write an output record, THE Collection_Scripts SHALL store only extracted claim text, verdicts, label data, post text, and the source fields defined for that record type, and SHALL store no `topic`, `license` or `redistributable` field.
4. IF a source record includes a full article page body or the original media of a post (image, video or audio), THEN THE Collection_Scripts SHALL exclude that content from the written record, and SHALL write 0 bytes of media content to disk.
5. WHEN the Collection_Scripts send a request, THE Collection_Scripts SHALL send it only to the official API and dataset hosts configured for the source being collected and, for a Dataset_Loader, to the Mirror hosts configured for that dataset, where Mirror hosts are limited to those listed in Requirement 1 criterion 13.
6. WHEN a collection script writes an output file, THE Collection_Scripts SHALL record the source name, the license identifier and the `redistributable` flag from the License_Config in the License_Manifest entry for that file, and WHEN the Sampler writes the Candidate_Set, THE Sampler SHALL record the `license` and `redistributable` values in each Candidate_Set record under Requirement 10 criterion 16.
7. IF a request target host is not in the configured host list of the current source, THEN THE Collection_Scripts SHALL block the request, SHALL report an error identifying the blocked host, and SHALL continue with the remaining configured sources.
8. IF the License_Config is missing or cannot be parsed, or has no valid entry (a non-empty string `license` and a boolean `redistributable`) for a source that the invoked collection script collects, THEN THE Collection_Scripts SHALL exit with a non-zero status and an error message naming the file or the source, before sending any request and without writing any record.

### Requirement 12: Offline automated tests

**User Story:** As a developer, I want tests that run without a network, so that CI is fast and deterministic.

#### Acceptance Criteria

1. THE Collection_Scripts test suite SHALL use pytest and replay recorded Fixtures for every HTTP interaction.
2. IF a test attempts to open a real network connection, THEN THE Collection_Scripts test suite SHALL fail that test with an error identifying the attempted host, and SHALL send no network traffic.
3. THE Collection_Scripts test suite SHALL contain at least one passing test for each of the following components: every Dataset_Loader, the Fact_Check_Client, the DSLD_Client, the Reddit_Client, the Topic_Tagger, the Rate_Limiter, the Retry_Policy and the Sampler.
4. WHEN a Fixture returns HTTP status 429 on the first request and 200 on the second request, THE Collection_Scripts test suite SHALL verify for each of the Fact_Check_Client, the DSLD_Client and the Reddit_Client that the client makes exactly 2 requests and returns the data from the 200 response.
5. WHEN each script is run twice in succession against the same Fixtures and the same storage, THE Collection_Scripts test suite SHALL verify that the second run writes 0 new records and leaves the stored record count unchanged from after the first run.
6. WHEN the Reddit_Client processes a Fixture that contains author fields and `u/` mentions, THE Collection_Scripts test suite SHALL verify that none of the resulting Reddit_Post_Records contains any username from that Fixture in any field.
7. WHEN the Sampler runs 2 or more times with the same seed and the same input, THE Collection_Scripts test suite SHALL verify that every run returns a Candidate_Set with the same members in the same order.
8. THE Collection_Scripts test suite SHALL verify that no stored Fixture contains an API key, token, password, Authorization header value, email address or Reddit username.
9. THE Collection_Scripts test suite SHALL complete its full run with no network access within 60 seconds on the CI runner.
10. THE Collection_Scripts test suite SHALL verify that the Topic_Tagger matches keywords case-insensitively, assigns `out_of_scope` when no keyword matches, assigns the first matching topic in Topic_Config file order when keywords of several topics match (using one Topic_Config and a second Topic_Config with the topic order swapped, and checking that the results differ accordingly), assigns the same topic across 2 or more runs on the same input, and satisfies every example in Requirement 3 criterion 9, including that `supplement` matches "Supplements work" and does not match "supplementary".
11. WHEN a collection script is run once, the Topic_Config or the License_Config is then changed to different values (the License_Config entry for the source remaining valid), and the script is run a second time against the same Fixtures, THE Collection_Scripts test suite SHALL verify that the second run writes 0 records and leaves the output file byte-identical to its state after the first run.
12. WHEN the Sampler runs on an input containing records of every topic including `out_of_scope`, THE Collection_Scripts test suite SHALL verify that the Candidate_Set contains 0 records with topic `out_of_scope`, that the per-topic counts in the summary file add up to the Candidate_Set total, and that the shortfall error counts only in-scope records.
13. WHEN the License_Config lacks the entry for a source, THE Collection_Scripts test suite SHALL verify for each Dataset_Loader, the Fact_Check_Client, the DSLD_Client and the Reddit_Client that the script exits with a non-zero status naming the source, sends 0 requests and writes 0 records, and WHEN the entry is present, SHALL verify that `license` and `redistributable` in the License_Manifest entries equal the configured values. WHEN the License_Config lacks the entry for a `source_dataset` present in the raw input, THE test suite SHALL verify that the Sampler exits with a non-zero status naming the `source_dataset` and writes no Candidate_Set, and WHEN the entry is present, SHALL verify that `license` and `redistributable` in every Candidate_Set record equal the configured values.
14. WHEN a Fixture returns a failing status for the primary URL of a Source_File on every attempt and 200 for its first Mirror, THE Collection_Scripts test suite SHALL verify that the Dataset_Loader writes the Claim_Records, and that `source_url` and the License_Manifest entry for that Source_File name the Mirror URL, and SHALL verify that a Mirror URL on a host outside the allowed list makes the Dataset_Loader exit with a non-zero status before any request.
15. THE Collection_Scripts test suite SHALL verify that every Fact_Check_Client search request, including page requests after the first, contains `languageCode=en`.
16. THE Collection_Scripts test suite SHALL verify that the Reddit_Client does not store posts outside the date window, stops a subreddit at `max_posts_per_subreddit` counting posts skipped as already existing, and exits with a non-zero status naming the setting, before any request, for a `max_posts_per_subreddit` of 0 and of 1001 and for a `window_months` of 0.
17. THE Collection_Scripts test suite SHALL verify that `.env.example` lists `GOOGLE_FACT_CHECK_API_KEY`, `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET` and `REDDIT_USER_AGENT`, with an empty value for the first three, and lists no `DSLD_API_KEY`.
18. THE Collection_Scripts test suite SHALL verify that every Claim_Record written by each Dataset_Loader contains exactly the six fields `claim_id`, `claim_text`, `source_dataset`, `source_url`, `original_label` and `label_source`, that every Fact_Check_Record written by the Fact_Check_Client contains exactly the five fields `claim_text`, `verdict`, `publisher`, `url` and `search_term` (unchanged, with no `label_source`), that every Label_Ingredient_Record written by the DSLD_Client contains exactly the six fields `product_id`, `ingredient`, `amount`, `unit`, `unit_raw` and `amount_disclosed`, and that none of these records contains a `topic`, `license` or `redistributable` field.
19. WHEN the Topic_Config or the License_Config fixture is changed and the Sampler is re-run on the same raw files with network access disabled, THE Collection_Scripts test suite SHALL verify that the `topic`, `license` and `redistributable` values, and the set of in-scope records eligible for drawing, in the new Candidate_Set follow the changed fixture, and that 0 requests were attempted.
20. WHEN the Topic_Config fixture is invalid, THE Collection_Scripts test suite SHALL verify that the Sampler exits with a non-zero status naming the file and writes no Candidate_Set, and that each collection script run against the same Fixtures with the same invalid Topic_Config still succeeds.
21. THE Collection_Scripts test suite SHALL verify the Evidence_Label_Rule on SciFact Fixtures: a claim with empty evidence gets `original_label` `NOT_ENOUGH_INFO` and is written, a claim whose evidence entries all carry `SUPPORT` (also across several cited documents) gets `SUPPORT`, a claim whose evidence entries all carry `CONTRADICT` gets `CONTRADICT`, a claim with both labels gets `CONTRADICT,SUPPORT` for both evidence orders, every SciFact Claim_Record has `label_source` `derived`, and no test claim file is requested.
22. THE Collection_Scripts test suite SHALL verify that every PUBHEALTH and HealthVer Claim_Record has an `original_label` byte-identical to the label string of the Fixture row (including case, padding and non-ASCII characters) and a `label_source` of `verbatim`.
23. WHEN the HealthVer Dataset_Loader runs against Fixtures for `healthver_train.csv`, `healthver_dev.csv` and `healthver_test.csv`, THE Collection_Scripts test suite SHALL verify that all Claim_Records are in the single file `healthver.jsonl`, that the License_Manifest has exactly one entry per file with the file name, the URL actually used, the license, the `redistributable` flag, a 64-character SHA-256 checksum and the UTC timestamp, and, WHEN one of the three files fails on the primary URL and every Mirror, that no Claim_Record and no License_Manifest entry is written and the exit status is non-zero.
24. WHEN each Dataset_Loader runs with `--from-file` against a recorded file, THE Collection_Scripts test suite SHALL verify that 0 requests are attempted, that the License_Manifest entry holds the SHA-256 checksum of the local file bytes, the original primary URL as `url` and the configured license and `redistributable` values, that `source_url` of every Claim_Record is the original primary URL and not a local path, that every `claim_id` equals the `claim_id` produced by a download of the same content, that a missing License_Config entry exits non-zero before the local file is read, and that a missing or unreadable local file exits non-zero naming the path with 0 records written.
25. THE Collection_Scripts test suite SHALL verify for the HealthVer Dataset_Loader that `--from-file` can be repeated once per Source_File and is matched by file name, that giving only some of the three files exits non-zero naming the unmatched Source_Files with 0 requests and 0 records, and that a `--from-file` path whose file name matches no Source_File exits non-zero naming the path with 0 requests and 0 records.
26. THE Collection_Scripts test suite SHALL verify the Verdict_Config validation (missing file, unparseable file, repeated category, unknown category in `labels` or `weights`, a label mapped to two categories after normalization, a weight of 0, a negative weight and a non-numeric weight), each of which makes the Sampler exit non-zero naming the file and write no Candidate_Set, and that each collection script run against the same Fixtures with the same invalid Verdict_Config still succeeds.
27. THE Collection_Scripts test suite SHALL verify the label mapping examples that `NOT_ENOUGH_INFO`, `not enough info` and `  Not_Enough   Info ` normalize to the same label, that `CONTRADICT,SUPPORT` maps to the category configured for it, and that an unmapped label excludes the record and increments the unmapped count in the summary file.
28. THE Collection_Scripts test suite SHALL verify that every Candidate_Set record carries `label_source`, with `derived` for SciFact records and `verbatim` for PUBHEALTH, HealthVer and `fact_check_api` records, and that editing the Verdict_Config and re-running the Sampler on the same raw files with network access disabled changes the categories and weights applied and attempts 0 requests.
29. THE Collection_Scripts test suite SHALL verify with a PUBHEALTH Fixture that a row with a quoted field containing a tab and a newline stays one row with that field intact, that a row with the wrong column count after proper parsing is skipped and counted as `malformed_row`, and that the parser does not use unquoted splitting (no `QUOTE_NONE`).
30. THE Collection_Scripts test suite SHALL verify with Fixtures for each Dataset_Loader that a whitespace-only label is counted as `empty_label`, a whitespace-only claim text as `empty_claim_text` and an unreadable row as `malformed_row`, that the Run_Report contains exactly one Skip_Summary line whose total equals the sum of the three reason counts and equals `LoadResult.skipped_rows`, that the line shows a count of 0 for a reason that did not occur, and that no per-row warning is logged.
31. THE Collection_Scripts test suite SHALL verify with a PUBHEALTH Fixture that the Run_Report lists the undocumented labels with their counts, sorted by label, and the number of Claim_Records written per Source_File (split), and that a configured expected row count produces a reported difference without changing the exit status. The test suite SHALL NOT assert the published PUBHEALTH split sizes, which are compared only in a manual run against the real data.
32. THE Collection_Scripts test suite SHALL verify with DSLD Fixtures that an ingredient with the NP_Unit is written with `amount` null, `unit` null, `unit_raw` `NP` and `amount_disclosed` false, that an ingredient with any other unit is written with `amount_disclosed` true and `unit_raw` equal to the API unit string, that an ingredient without a unit is written with `unit_raw` null and `amount_disclosed` true, and that the records round-trip through JSON.
33. THE Collection_Scripts test suite SHALL treat the live verification of DSLD paging against the real API as a manual smoke check documented outside the pytest suite, and SHALL contain no test that opens a network connection for it.
34. THE Collection_Scripts test suite SHALL verify that running the Reddit_Client without the Enable_Flag exits with a non-zero status, names `docs/decisions/0005-reddit-api-unavailable.md`, sends 0 requests (including the OAuth request), writes 0 Reddit_Post_Records and 0 License_Manifest entries, and does so even when the Reddit environment variables and settings are missing or invalid, and that with the Enable_Flag the Reddit_Client behaves as defined in Requirement 5 criteria 1 to 20. The existing Reddit tests SHALL either pass the Enable_Flag or call the Reddit_Client class directly.
35. THE Collection_Scripts test suite SHALL verify with Fact_Check_Client Fixtures that, with no `--max-pages` option, the Fact_Check_Client requests 20 pages for a search term whose responses always carry a next-page token, that `--max-pages 1` makes the Fact_Check_Client request exactly 1 page per search term, and that a `--max-pages` value of 0, of 21 and of a non-integer string exits with a non-zero status naming `max_pages`, sends 0 requests and writes 0 Fact_Check_Records.
