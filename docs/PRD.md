# PRD: Fine Print

**Owner:** Keerthana Devi Govindaraj · **Status:** Draft · **Last updated:** 2026-11-29

## Problem

Health-curious young adults see dozens of confident health claims a week and have no fast way to judge them. Most misleading claims cite real studies but misuse them: the study was in mice, used a different dose, or was too small to mean much.

## Users

- **Primary:** a student or young professional who follows fitness and wellness creators and buys supplements. Checks a claim on their phone and wants an answer in under 30 seconds.
- **Secondary:** someone who shares claim checks with friends or in group chats. Drives distribution.
- **Not the user:** clinicians, or anyone seeking a diagnosis or personal dosing.

## Research

Desk research on public posts and reviews; method and findings in [research/](research/README.md). *(Update this section with the top findings once `research/summary.md` is written.)*

## Positioning

| Product | What it does | How Fine Print differs |
|---|---|---|
| Consensus | Answers research questions, with a meter showing how studies lean | Starts from a claim someone made; explains how the claim misuses evidence |
| Examine.com | Human-written, evidence-graded supplement database | Works on any claim in seconds, including the dose on a product label |
| ChatGPT / Perplexity | General answers with web citations | Checks every sentence against its source, declines when evidence is weak, publishes its accuracy |

## Scope (version 1)

Supplements, nutrition, sleep and exercise claims, in English, from text, links and screenshots. Video in week 3.

| Feature | Week |
|---|---|
| Claim extraction from pasted text | 1 |
| Hybrid retrieval (keyword + vector) with reranking | 1 |
| Verdict per claim with sources: Supported / Mixed / Weak / No good evidence / Can't assess | 1–2 |
| Sentence-level citation checks | 2 |
| Misleading-pattern checks: population, dose mismatch, design, retraction, funding | 2 |
| Shareable verdict card | 3 |
| Chrome extension | 3 |
| Video input (speech-to-text) | 3 |
| Cache of repeated claims | 3 |

## Non-goals

- No diagnosis, personal dosing or treatment advice.
- No ratings or rankings of creators or people. Fine Print judges claims only.
- No clinical users in version 1.
- English only in version 1.

## Success metrics

| Metric | Type | Target |
|---|---|---|
| Helpful, fully verified checks per week | Main success metric | 300 by end of week 4 |
| Users who check a second claim within 7 days | Retention | 30% |
| Checks where the user opens a source | Trust signal | 25% |
| Checks shared as a card or link | Growth | 10% |
| Sentences failing citation verification before removal | Guardrail | < 5% |
| Checks returning "Can't assess" | Guardrail | 10–25% |
| Agreement with expert reviewer | Guardrail | ≥ 80% |
| p95 time to first verdict | Guardrail | < 5 s |
| Cost per check | Guardrail | < 2¢ |

Targets are starting guesses, revised after the first week of real use.

**Funnel events:** visited → submitted claim → read verdict → opened source → rated → shared → returned within 7 days.

## Experiments

| Experiment | A | B | Decides on | Guardrail |
|---|---|---|---|---|
| Answer format (first) | Verdict first | Explanation first | Source-open rate, helpful rating | Time to read verdict |
| Evidence strength display | Verdict label only | Verdict plus pattern badges | Helpful rating, share rate | Reported confusion |

Each experiment gets a write-up: hypothesis, sample size, result (with an honest note on sample size), decision, next test.

## Risks

| Risk | Fallback |
|---|---|
| Too few real users | Launch earlier with fewer features; share in communities where rules allow |
| Dose extraction from product pages is unreliable | Start with pasted label text; use NIH DSLD labels |
| No expert reviewer by week 3 | Ask nutrition or public health faculty for one student |
| LLM cost grows | Cache first; smaller model for extraction; daily rate limits |
| Wrong verdict on a serious claim | Warnings on serious conditions; "Can't assess" when unsure; report-a-problem link |
