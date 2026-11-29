# User research: method

Desk research on what people already write online, instead of interviews. Goal: learn which claims people ask about, how they check them now, and what frustrates them.

## Sources

- **Reddit** via the official Data API: r/Supplements, r/nutrition, r/Fitness, r/Biohackers. Posts asking whether a claim, product or influencer is legit.
- **Reviews of competing tools:** app store and review-site reviews of Consensus and similar products.
- **Published health fact-checks** via the Google Fact Check Tools API: which claims get checked most often.

Target: 200–300 posts and reviews. Usernames are never stored.

## Coding each post

Record these fields for each post in `data/research/coded_posts.csv` (gitignored):

| Field | Example |
|---|---|
| post_id | internal ID |
| source | reddit / app_review / fact_check |
| claim | "Ashwagandha raises testosterone" |
| topic | supplements / nutrition / sleep / exercise / other |
| how_they_checked | asked Reddit, Googled, asked ChatGPT, read a study |
| frustration | conflicting answers, too technical, couldn't find dose info |
| quote_paraphrase | short paraphrase, no usernames |

## Output

[summary.md](summary.md): the top 5 frustrations, each with a count and 2–3 paraphrased examples, plus what changed in the plan because of them.
