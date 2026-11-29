# 0004: Return "Can't assess" when evidence is thin

**Date:** 2026-11-29 · **Status:** Proposed (threshold set in week 2)

## Context
An LLM will produce a confident verdict even when retrieval finds weak or no evidence.

## Decision
Return "Can't assess" below a threshold on retrieval score and citation-check pass rate. Choose the threshold on the dev set so the "Can't assess" rate stays between 10% and 25%.

## Consequences
Fewer wrong verdicts at the cost of some unanswered checks. Watch the guardrail: above 25% the product stops being useful.
