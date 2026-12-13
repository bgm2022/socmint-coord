# socmint-coord: Coordinated Activity & Misinformation Detection

Detects coordinated inauthentic activity and tracks misinformation narratives across X, Telegram and YouTube.

Author: **Basu Chandra** (CTI & AI for cyber defence) · [LinkedIn](https://www.linkedin.com/in/basu-chandra-1437b0199/) · License: MIT

![Report overview](docs/report-overview.png)

You give it a topic (keyword, hashtag, person, brand or event) and a date range. It:

1. **collects posts** from **X, Telegram and YouTube**, with text, photos, videos, date, engagement and link;
2. **finds the main narratives**: what is being said, grouped, with volume over time and per platform;
3. **finds groups of accounts that appear to act together**, and gives the reason for each group;
4. **traces where each narrative started**: the first accounts and posts, and how it moved across platforms;
5. **exports** everything as JSON and CSV and renders a **single-file HTML report** (or serves a small web UI).

```
topic + dates ──► collectors (X API v2 · Telegram MTProto · YouTube Data API v3)
                      │   rate limiting, retries, cache  (socmint/http.py)
                      ▼
              normalised Post / Account records (socmint/models.py)
                      │
     ┌────────────────┼──────────────────────┐
     ▼                ▼                      ▼
 narratives.py   coordination.py         origins.py
 NMF topics /    6+1 signals → evidence   first posts, platform path,
 embeddings      graph → Louvain groups   explicit cross-platform links
     └────────────────┴──────────┬───────────┘
                                 ▼
             out/results.json · out/*.csv · out/report.html
```

---

## Quick start

```bash
git clone https://github.com/bgm2022/socmint-coord.git && cd socmint-coord
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env    # add the keys you have; any platform without keys is skipped and reported

# 1) No keys needed: synthetic scenario with planted ground truth (shows accuracy numbers)
python -m socmint run --topic "Acme Bank" --since 2026-11-01 --until 2026-11-08 --demo

# 2) Live collection
set -a; source .env; set +a
python -m socmint -v run --topic "#AcmeBankCollapse" --since 2026-12-01 --until 2026-12-08 \
       --platforms x,telegram,youtube --tg-channels some_public_channel,another_one

# 3) Analyse data you already have (JSON / JSONL / CSV; see "Input file format")
python -m socmint run --topic "Acme Bank" --since 2026-11-01 --until 2026-11-08 --input posts.jsonl

# 4) Web form for the live demo
python -m socmint serve      # then open http://127.0.0.1:8765

# Tests
pytest -q
```

Open `out/report.html` in a browser. A sample report from the demo run is in `examples/acme_bank_demo/report.html`.

![Coordinated groups with the evidence behind each one](docs/report-groups.png)
 Machine-readable outputs are in the same folder:

| File | Contents |
| --- | --- |
| `results.json` | Everything: meta, narratives, groups with evidence, origins, accounts, posts, evaluation (demo) |
| `posts.csv` | One row per post: platform, account, time, text, photos, videos, likes, shares, replies, views, link, narrative |
| `narratives.csv` / `narrative_timeline.csv` | Narrative labels, terms, volume, engagement, per-platform counts; volume per time bucket and platform |
| `groups.csv` / `group_members.csv` | Coordinated groups, signals, reasons, confidence; one row per member account |
| `origins.csv` | First posts per narrative |
| `accounts.csv` | Every account seen, with creation date, followers, avatar hash and group |

### Credentials

| Platform | Variable(s) | How to get them | Notes |
| --- | --- | --- | --- |
| X | `X_BEARER_TOKEN` (+ `X_FULL_ARCHIVE=1` on Pro/Enterprise) | developer.x.com project | `search/recent` covers the last 7 days only |
| YouTube | `YOUTUBE_API_KEY` | Google Cloud console, enable YouTube Data API v3 | 10,000 quota units/day by default |
| Telegram | `TG_API_ID`, `TG_API_HASH`, optional `TG_CHANNELS` | my.telegram.org → API development tools | First run asks for a phone login code; session file is reused |
| LLM (optional) | `ANTHROPIC_API_KEY` | console.anthropic.com | Only used to write readable narrative labels |

`pip install telethon` is needed for Telegram; `pip install sentence-transformers` optionally upgrades narrative clustering to multilingual embeddings; `pip install Pillow` enables perceptual avatar hashing.

---

## Methodology and design decisions

### 1. Collection
- **Platforms: X, Telegram, YouTube.** X is where rumours get amplified, Telegram is where they are often seeded (forwards make the chain visible), and YouTube adds long-form content and comment brigades. All three have official, documented APIs, so the module does not depend on scraping that breaks or violates terms.
- **One data model** (`Post`, `Account`) for every platform so the analysis is platform-agnostic. Adding TikTok or Facebook means writing one collector.
- **Client-side topic check**: platform search is fuzzy, so every hit is re-checked against the topic (all words, `#` optional). Shares of matching posts are kept because they are amplification evidence.
- **Shares are linked, not duplicated**: a retweet / forward stores `shared_from`. Narratives are computed on original posts; shares inherit their source's narrative.

### 2. Narratives
- Text is cleaned (URLs, @mentions, `RT`, and the topic words themselves are removed; otherwise every post looks alike).
- Default: **NMF topic model on TF-IDF (1–2 grams)**, k chosen by cosine silhouette over 4–12 (or `--k`). I first used KMeans on SVD-reduced TF-IDF; on short posts it merged the "frozen withdrawals" rumour into news coverage and mixed the crypto-scam spam with outage complaints. NMF separated all of them cleanly on the same data, so it became the default.
- If `sentence-transformers` is installed, KMeans on multilingual MiniLM embeddings is used (better for Arabic/Hindi/mixed-language data).
- Labels are the cluster's most distinctive terms (class-based TF-IDF). Volume is bucketed **hourly** for ranges up to 4 days and **daily** beyond.

### 3. Coordinated activity
Every signal produces an **edge between two accounts with evidence attached** (which signal, a detail string, example post links). No single signal is treated as proof.

| Signal | Rule | Why it is guarded |
| --- | --- | --- |
| Near-duplicate text | char 4-gram TF-IDF cosine ≥ 0.80, posts ≤ 6 h apart, shares excluded | Retweeting is normal; copy-pasting is not. Text posted by ≥ 25 accounts (a quoted headline) is ignored |
| Synchronized posting | same narrative within 5 min on ≥ 2 separate occasions | One coincidence is common in busy topics |
| Co-amplification | share the same source within 10 min ≥ 2 times, share each other ≥ 2 times, or forward a post within 10 min of it appearing | Viral posts with > 60 sharers are excluded (organic waves) |
| Reply/comment burst | ≥ 5 distinct accounts reply to the same post within 15 min | Same viral exclusion |
| Shared rare link | same URL posted by 2–15 accounts (or ≤ 5 % of accounts) | Popular news links are not evidence |
| Reused profile photo | identical hash, or aHash Hamming distance ≤ 4 | Default/blank avatars shared by many accounts are ignored |
| Creation burst | ≥ 5 accounts created within 72 h | **Only strengthens an existing edge**; never creates one |

An edge is kept when it has **≥ 2 distinct signal types**, or one strong signal repeated (≥ 3 near-duplicates or ≥ 3 synchronized bursts). Groups are **Louvain communities** on the weighted graph (min. 3 accounts). Confidence is *high* (≥ 3 signal types and density ≥ 0.3), *medium* (2 types) or *low*. Each group's report lists the reasons in plain language, the narratives it pushed, its active period and up to 12 evidence links.

### 4. Origins and spread
For each narrative: the earliest original posts and their accounts, the **first appearance on each platform** (giving the cross-platform path), **explicit bridges** (posts on one platform linking to another, e.g. X posts linking a `t.me` message, which is stronger than timing), and the share of the first 50 posts that came from flagged groups.

---

## Tools, libraries and APIs
- Python 3.10+, `requests`, `scikit-learn` (TF-IDF, NMF, KMeans, nearest neighbours, silhouette), `networkx` (graph, Louvain), `numpy`.
- Optional: `telethon` (Telegram MTProto), `sentence-transformers`, `Pillow`.
- APIs: X API v2 (`tweets/search/recent` or `/all`), YouTube Data API v3 (`search`, `videos`, `channels`, `commentThreads`), Telegram `messages.SearchGlobal` + per-channel search, Anthropic Messages API (optional labels).
- Report: one static HTML file with Chart.js and vis-network from public CDNs; data is embedded so the file can be emailed.

## How AI was used, and how its output was checked
- **In the product:** an LLM is used **only to name narratives** (label + one-sentence summary from 15 sample posts). It never decides what is coordinated or what is false. A label is accepted only if ≥ 60 % of its content words occur in the cluster's own posts or top terms (`_grounded` in `narratives.py`); otherwise the term-based label is kept and the rejection is logged. The report shows whether each label came from `terms` or `llm`.
- **In development:** an AI assistant helped draft code and the synthetic scenario. Its output was checked by (1) unit tests on planted ground truth, (2) an ablation over thresholds, (3) reading the evidence links of every reported group, and (4) comparing narrative clusters by hand, which is how the KMeans → NMF change was found.

## Rate limits, blocking and platform restrictions
- `socmint/http.py`: per-platform **token bucket**, **exponential backoff with jitter**, honours `x-rate-limit-reset` / `retry-after` on 429 and 5xx, fails fast with a clear message on 401/403 (wrong key or tier).
- **On-disk cache** (`.cache/http`, 6 h TTL), so re-running the same query during a demo costs no quota.
- YouTube quota planning: `search.list` costs 100 units, so search is capped at 4 pages; video, channel and comment lookups (1 unit) are batched 50 ids at a time.
- Telegram: `FloodWaitError` sleeps exactly the requested seconds; one-second pause between global search pages; one session file to avoid repeated logins.
- A failing platform does not stop the run: the error is shown at the top of the report and in `meta.collector_errors`.
- **Official APIs only.** No scraping, no login evasion, no fake accounts. Only public posts are collected. Platforms not in scope (Instagram, Facebook, TikTok, Snapchat) restrict search APIs to approved researchers; the collector interface is ready if access is granted.

## Accuracy: false positives and false negatives
Real data has no ground truth, so accuracy was measured on the synthetic scenario (`--demo`), which plants five coordinated groups among ~350 organic accounts and includes deliberate traps (an organic retweet wave of a news post, organic users repeating the rumour, templated complaints).

| Setting | Groups | Precision | Recall | False positives | False negatives |
| --- | --- | --- | --- | --- | --- |
| **Default** (≥ 2 signal types, dup ≥ 0.80) | 4 | **1.00** | **0.90** | 0 | 4 |
| Any single signal is enough | 18 | 0.14 | 0.90 | 223 | 4 |
| Dup threshold 0.60, ≥ 2 types | 3 | 1.00 | 0.90 | 0 | 4 (two true groups merged) |

Same result across 8 random seeds of the scenario. What this shows:
- **False positives come from single signals.** With one signal allowed, organic users who happened to post about the outage within the same 5 minutes twice, or retweeted the same viral news post, were grouped. Requiring two independent signals removed all of them.
- **The 4 false negatives are the "slow paraphrase" group (G5):** four established accounts that reword the message and post hours apart. They do retweet each other, but that is a single signal. This is the realistic hard case; it would need longer observation windows, stance detection or behavioural baselines per account.
- An earlier version missed the Telegram channel that seeded the rumour (it posted once and was forwarded once by each member). Adding "forwarded within 10 minutes of publication" fixed it.
- An earlier version split the YouTube comment brigade into two groups and missed two members; adding the reply-burst signal fixed it.
- **Synthetic data is easier than real data.** Expect lower precision live. Treat groups as analyst leads, review the evidence links, and tune thresholds per topic (all are function parameters in `coordination.detect`).

## Limitations and assumptions
- Coverage is limited by API access: X recent search is 7 days on lower tiers; Telegram global search only sees public channels and groups; YouTube search returns a sample, not everything.
- Telegram does not expose user account creation dates, and channel "creation" is the channel date.
- Engagement counts are snapshots taken at collection time.
- Coordination ≠ inauthenticity. Fan communities, campaigns and newsrooms legitimately post together. The tool reports *behaviour* and its evidence; it does not judge truth or intent.
- Narrative clustering is language-sensitive with TF-IDF; install `sentence-transformers` for multilingual topics.
- Video and image content is not analysed (only URLs and avatar hashes). OCR / perceptual hashing of post images is a natural next step.
- Time zones: everything is stored and shown in UTC.

## Input file format (`--input`)
JSON list, JSONL, CSV, or this tool's own `results.json`. Required: `platform, post_id, created_at, text, url` and `account_id` or `account_handle`. Optional: `likes, shares, replies, views, shared_from` (`platform:post_id`), `mentions`, `outbound_links`, `photos`, `videos` (lists or `|`-separated in CSV), `account_created_at`, `profile_image_hash`.

## Project layout
```
socmint/
  __main__.py        CLI (run / serve)
  pipeline.py        orchestration, file loading, JSON/CSV export
  models.py          Post / Account
  http.py            rate limiting, retries, cache, image hashing
  collectors/        x.py · youtube.py · telegram.py · demo.py (synthetic + ground truth)
  narratives.py      narrative discovery and labelling
  coordination.py    signals, evidence graph, groups
  origins.py         first posts, platform path, bridges
  evaluate.py        precision / recall against ground truth
  report.py          single-file HTML report
  server.py          web form for live demos
tests/               pytest suite on the synthetic scenario
examples/            sample output from the demo run
```

## Ethics
Public data only, collected through official APIs, for research and defensive analysis. Do not use the output to harass or expose individuals; account-level findings should be reviewed by an analyst before any action.

## Related project
[Kavachra](https://github.com/bgm2022/kavachra): an interactive simulation of an AI-driven SOC that correlates internal findings with OSINT and dark web intelligence and dispatches to L2/L3 every 15 minutes.
