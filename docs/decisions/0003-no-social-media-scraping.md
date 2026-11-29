# 0003: No scraping of social platforms

**Date:** 2026-11-29 · **Status:** Accepted

## Context
Real-world claims and user research data could be scraped from TikTok, Instagram and Reddit.

## Decision
Use official APIs (Reddit Data API, Google Fact Check Tools API, NIH DSLD) and public research datasets. Real-world benchmark claims are copied by hand without creator names.

## Consequences
Smaller real-world slice (~40 claims), but every data source is defensible. A product about trustworthy information should be built on data collected within the rules.
