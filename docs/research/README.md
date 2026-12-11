# User research: method

Desk research on what people already write online, instead of interviews. Goal: learn which claims people ask about, how they check them now, and what frustrates them.

## Sources

- **Public threads, read by hand:** for example r/Supplements, r/nutrition, r/Fitness, r/Biohackers. Posts asking whether a claim, product or influencer is legit. The Reddit Data API is not used, because it needs manual approval we do not have (see [ADR 0005](../decisions/0005-reddit-api-unavailable.md)). Nothing is scraped.
- **Reviews of competing tools:** app store and review-site reviews of Consensus and similar products, read by hand.
- **Published health fact-checks** via the Google Fact Check Tools API: which claims get checked most often.

Target: 200–300 posts and reviews. Usernames and profile links are never recorded, not even in notes (see `docs/SAFETY.md`).

## What to record

Per post or review: the phrasing of the question (paraphrased), the claim type, the product or topic, and the date (YYYY-MM-DD). Do not copy long quotes, and do not record who wrote it.

## Coding each post

Record these fields for each post in `data/research/coded_posts.csv` (gitignored):

| Field | Example |
|---|---|
| post_id | internal ID |
| source | forum_thread / app_review / fact_check |
| date | 2026-11-30 |
| claim | "Ashwagandha raises testosterone" |
| topic | supplements / nutrition / sleep / exercise / other |
| how_they_checked | asked Reddit, Googled, asked ChatGPT, read a study |
| frustration | conflicting answers, too technical, couldn't find dose info |
| quote_paraphrase | short paraphrase, no usernames |

## Output

[summary.md](summary.md): the top 5 frustrations, each with a count and 2–3 paraphrased examples, plus what changed in the plan because of them.
