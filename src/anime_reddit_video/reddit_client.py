from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .common import load_dotenv, log_event, utc_now, write_json
from .compliance import purge_expired_reddit_data, revalidate_reddit_data, validate_access_scope


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


def _create_reddit_client(root: Path, log_path: Path) -> Any:
    load_dotenv(root / ".env")
    required = ("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_USER_AGENT")
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        log_event(log_path, "error", "reddit_credentials_missing", missing=missing)
        raise RuntimeError(f"Reddit API credentials are missing: {', '.join(missing)}")

    try:
        import praw
    except ImportError as exc:
        log_event(log_path, "error", "praw_missing", detail=str(exc))
        raise RuntimeError("Install requirements.txt before fetching Reddit data") from exc

    reddit = praw.Reddit(
        client_id=os.environ["REDDIT_CLIENT_ID"],
        client_secret=os.environ["REDDIT_CLIENT_SECRET"],
        user_agent=os.environ["REDDIT_USER_AGENT"],
        check_for_async=False,
    )
    reddit.read_only = True
    return reddit


def fetch_reddit(config: dict[str, Any], root: Path, log_path: Path) -> Path:
    """Fetch a narrowly scoped payload through PRAW only."""
    validate_access_scope(config)
    purge_expired_reddit_data(config, root, log_path)
    reddit = _create_reddit_client(root, log_path)
    rcfg = config["reddit"]
    submissions: dict[str, Any] = {}
    try:
        for url in rcfg.get("thread_urls", []):
            submission = reddit.submission(url=url)
            submissions[submission.id] = submission
            time.sleep(float(rcfg.get("request_delay_seconds", 1.1)))
        for subreddit_name in rcfg.get("subreddits", ["anime"]):
            subreddit = reddit.subreddit(subreddit_name)
            for query in rcfg.get("search_queries", []):
                for submission in subreddit.search(
                    query, sort="relevance", time_filter="all",
                    limit=int(rcfg.get("max_threads", 3)),
                ):
                    submissions[submission.id] = submission
                time.sleep(float(rcfg.get("request_delay_seconds", 1.1)))
    except Exception as exc:
        log_event(log_path, "error", "reddit_search_failed", detail=repr(exc))
        raise

    threads: list[dict[str, Any]] = []
    max_threads = int(rcfg.get("max_threads", 3))
    max_comments = int(rcfg.get("max_comments_per_thread", 100))
    for submission in list(submissions.values())[:max_threads]:
        try:
            submission.comments.replace_more(limit=0)
            comments: list[dict[str, Any]] = []
            for comment in submission.comments.list()[:max_comments]:
                comments.append({
                    "id": f"t1_{comment.id}",
                    "parent_id": str(comment.parent_id),
                    "body": str(comment.body),
                    "score": int(comment.score),
                    "created_utc": _iso(float(comment.created_utc)),
                    "permalink": "https://www.reddit.com" + str(comment.permalink),
                })
            threads.append({
                "id": f"t3_{submission.id}",
                "title": str(submission.title),
                "url": "https://www.reddit.com" + str(submission.permalink),
                "subreddit": str(submission.subreddit.display_name),
                "created_utc": _iso(float(submission.created_utc)),
                "score": int(submission.score),
                "comments": comments,
            })
            log_event(log_path, "info", "reddit_thread_fetched", thread_id=submission.id, comments=len(comments))
            time.sleep(float(rcfg.get("request_delay_seconds", 1.1)))
        except Exception as exc:
            log_event(log_path, "error", "reddit_thread_failed", thread_id=str(getattr(submission, "id", "unknown")), detail=repr(exc))

    if not threads:
        raise RuntimeError("No Reddit threads were fetched; see the JSONL log")
    payload = {"schema_version": 1, "fetched_at": utc_now(), "mode": "live", "threads": threads}
    out = root / config["paths"]["raw_dir"] / f"reddit_{config['project']['id']}.json"
    write_json(out, payload)
    return out


def revalidate_before_build(
    config: dict[str, Any],
    root: Path,
    log_path: Path,
    raw_path: Path,
) -> Path:
    """Refresh stored items immediately before a live build."""
    validate_access_scope(config)
    purge_expired_reddit_data(config, root, log_path)
    if not raw_path.exists():
        raise RuntimeError(
            "Live Reddit data is missing or exceeded the configured retention period; run fetch again"
        )
    reddit = _create_reddit_client(root, log_path)
    return revalidate_reddit_data(reddit, raw_path, config, root, log_path)
