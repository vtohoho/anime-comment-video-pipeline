# Reddit anime reaction video pipeline

Redditの公式Data APIから取得した少量の公開エピソード議論を、人手で確認できる日本語の
要約、台本、VOICEVOX音声、SRT字幕、権利上安全な動画へ変換する個人用の
read-onlyパイプラインです。

初期対象:

- ふつつかな悪女ではございますが ～雛宮蝶鼠とりかえ伝～
- 第2話「ここで、暮らすのですか？」

## Current use and commercial status

This application is currently personal and non-commercial. It will not be used
for a monetized video, sponsored content, paid service, advertisement-supported
product, or other commercial purpose unless Reddit grants separate explicit
written commercial permission.

## Reddit access scope

- OAuth and PRAW only; no HTML scraping or unofficial endpoint fallback.
- Read-only access to `r/anime`.
- Each run is manually initiated for one specified anime episode.
- Hard limit: 3 public threads and 100 comments per thread.
- No posting, voting, private messaging, moderation, or access to private data.
- No collection or display of Reddit usernames.
- A descriptive User-Agent is required:
  `windows:anime-comment-video:0.1 (by /u/REDDIT_ACCOUNT)`
- API errors and unsuccessful fetches are retained in a local JSONL log.

Changing `config.yaml` beyond the hard limits or allowed subreddit causes the
application to stop before making an API request.

## Data flow and AI statement

1. Public thread and comment data is fetched locally through Reddit OAuth.
2. Raw JSON is stored temporarily under `data/raw/`.
3. Deterministic local filtering groups similar reactions and excludes deleted,
   removed, explicit, abusive, and likely source-material-spoiler comments.
4. A human reviews episode facts, exclusions, summaries, and source IDs.
5. The video displays aggregate paraphrases, not Reddit screenshots or usernames.
6. Only short quotations may be used after human review and attribution.

Reddit data is not used to train or fine-tune any machine-learning or AI model.
The repository has no external LLM API integration and does not transmit raw
Reddit comments to an AI provider. If this architecture changes, a new policy
review and any required written approval must be obtained before use.

## Deletion handling and retention

- Live raw data has a maximum configured retention period of 48 hours.
- `fetch`, `build`, and `cleanup` delete expired live payloads and known derived
  processed JSON files.
- `build` re-queries every stored thread and comment immediately before a live
  build. Missing, removed, or deleted items are removed from the local payload.
- A compliance report is written to
  `data/processed/compliance_report.json`.
- Expired live data cannot be used for a build; it must be fetched again.
- Demo fixtures are synthetic and are not deleted by retention cleanup.

For a strict 48-hour guarantee even when the pipeline is otherwise idle, schedule
the following command at least daily using Windows Task Scheduler:

```powershell
.venv\Scripts\python -m anime_reddit_video.cli cleanup --config config.yaml
```

The operator must re-run the compliance check before publication and remove or
revise any unpublished artifact affected by a Reddit deletion. This project does
not automate YouTube publication.

## Copyright and safety boundaries

- Anime footage, official images, music, and Reddit screenshots are not fetched.
- Only user-provided licensed assets from `assets/approved/` and `assets/bgm/`
  may enter the video.
- Raw comments remain internal; video cards use paraphrased aggregate trends.
- Original-source spoilers beyond the specified episode are filtered and reviewed.
- A minority opinion is never presented as the consensus of Reddit.
- The demo uses synthetic comments and test audio and is not publishable.

## Setup

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pip install -e .
Copy-Item .env.example .env
```

Set approved Reddit application credentials in `.env`. Never commit `.env`.
Start VOICEVOX Engine at `http://127.0.0.1:50021` for a live build.

## Commands

```powershell
# Fetch narrowly scoped live data through the approved Reddit API
python -m anime_reddit_video.cli fetch --config config.yaml

# Revalidate live Reddit items, then build all artifacts
python -m anime_reddit_video.cli build --config config.yaml

# Purge live data older than the configured retention period
python -m anime_reddit_video.cli cleanup --config config.yaml

# Run the full pipeline with synthetic fixtures and test audio
python -m anime_reddit_video.cli demo --config config.yaml

# Run unit tests
python -m unittest discover -s tests -v
```

## Required human review

1. Confirm only episode facts visible through the specified episode in
   `episode_facts.yaml`, then set `reviewed: true`.
2. Review exclusions, duplicate grouping, sentiment, and spoiler flags.
3. Verify every script paragraph's source IDs and fact/opinion/speculation label.
4. Confirm `output/qa/report.json` contains no failures.
5. Confirm `data/processed/compliance_report.json` was generated immediately
   before the live build and contains no unexpected removals.
6. Record every user-supplied asset and license in `assets/licenses.yaml`.
7. Confirm the intended publication remains non-commercial unless separate
   written commercial approval has been obtained.

Always review the current Responsible Builder Policy, Developer Terms, and Data
API Terms before live use. An API credential is not included in this repository.
