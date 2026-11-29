# Product: Fine Print

Fine Print checks health claims people see online and explains how each one misleads, not just whether it is true. Full PRD: docs/PRD.md.

## Users
- Primary: students and young professionals who follow wellness creators and buy supplements; want an answer in under 30 seconds.
- Not users: clinicians, or anyone seeking diagnosis or personal dosing.

## Core behavior
- Input: pasted text, a link, a screenshot, or (week 3) a short video.
- Output per claim: a verdict (Supported / Mixed / Weak / No good evidence / Can't assess), a short explanation, sources, and any misleading-pattern flags (wrong population, dose mismatch, weak design, retracted study, funding conflict).
- Every explanation sentence must be backed by a cited source; unsupported sentences are removed.
- When evidence is thin, return "Can't assess". Never guess.

## Non-goals (never build these)
- Diagnosis, treatment advice or personal dosing.
- Names, ratings or rankings of creators or any person.
- Scraping of social platforms. Use official APIs and public datasets only.

## Safety
- Every result shows: "Educational, not medical advice."
- Serious-condition claims (cancer cures, stopping prescribed medication) show a warning to talk to a doctor.
- Store extracted claim text only, never the user's original post or media.

## Quality bar
Accuracy is measured on the benchmark in benchmark/ and gated in CI. A change that lowers verdict accuracy or citation pass rate by more than 2 points must not merge.
