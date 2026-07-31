from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .common import log_event, read_json, utc_now, write_json


REDDIT_DELETED_MARKERS = {"[deleted]", "[removed]"}
PROCESSED_REDDIT_FILES = {
    "analysis.json",
    "comments.json",
    "excluded_comments.json",
    "compliance_report.json",
}


def _as_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def validate_access_scope(config: dict[str, Any]) -> None:
    reddit = config.get("reddit", {})
    policy = config.get("compliance", {})
    allowed = set(policy.get("allowed_subreddits", ["anime"]))
    requested = set(reddit.get("subreddits", ["anime"]))
    if not requested or not requested.issubset(allowed):
        raise RuntimeError(
            f"Requested subreddits {sorted(requested)} exceed the approved scope {sorted(allowed)}"
        )

    max_threads = int(reddit.get("max_threads", 3))
    hard_threads = int(policy.get("hard_max_threads", 3))
    if max_threads > hard_threads:
        raise RuntimeError(f"max_threads={max_threads} exceeds compliance hard limit {hard_threads}")

    max_comments = int(reddit.get("max_comments_per_thread", 100))
    hard_comments = int(policy.get("hard_max_comments_per_thread", 100))
    if max_comments > hard_comments:
        raise RuntimeError(
            f"max_comments_per_thread={max_comments} exceeds compliance hard limit {hard_comments}"
        )


def purge_expired_reddit_data(
    config: dict[str, Any],
    root: Path,
    log_path: Path,
    *,
    now: datetime | None = None,
) -> list[Path]:
    """Delete expired live Reddit payloads and derived processed JSON.

    Demo fixtures are never deleted. The cleanup is restricted to configured
    data directories and known JSON files.
    """
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    retention_hours = float(config.get("compliance", {}).get("raw_retention_hours", 48))
    raw_dir = (root / config["paths"].get("raw_dir", "data/raw")).resolve()
    processed_dir = (root / config["paths"].get("processed_dir", "data/processed")).resolve()
    removed: list[Path] = []
    expired_live_found = False

    if raw_dir.exists():
        for path in raw_dir.glob("reddit_*.json"):
            try:
                payload = read_json(path)
                if payload.get("mode") != "live":
                    continue
                fetched_at = _as_utc(str(payload["fetched_at"]))
                age_hours = (now_utc - fetched_at).total_seconds() / 3600
                if age_hours < retention_hours:
                    continue
                path.unlink()
                removed.append(path)
                expired_live_found = True
                log_event(
                    log_path,
                    "info",
                    "expired_reddit_data_deleted",
                    path=str(path),
                    age_hours=round(age_hours, 2),
                )
            except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
                log_event(
                    log_path,
                    "error",
                    "retention_cleanup_failed",
                    path=str(path),
                    detail=repr(exc),
                )

    if expired_live_found and processed_dir.exists():
        for name in PROCESSED_REDDIT_FILES:
            path = processed_dir / name
            if path.exists():
                path.unlink()
                removed.append(path)
                log_event(log_path, "info", "derived_reddit_data_deleted", path=str(path))
    return removed


def filter_payload_against_live_items(
    payload: dict[str, Any],
    live_items: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """Return a payload stripped of missing or deleted Reddit items."""
    report = {"removed_threads": [], "removed_comments": []}
    clean_threads: list[dict[str, Any]] = []

    for thread in payload.get("threads", []):
        thread_id = str(thread.get("id", ""))
        live_thread = live_items.get(thread_id)
        live_title = str(getattr(live_thread, "title", "")).strip() if live_thread else ""
        if not live_thread or live_title in REDDIT_DELETED_MARKERS or not live_title:
            report["removed_threads"].append(thread_id)
            continue

        clean_comments: list[dict[str, Any]] = []
        for comment in thread.get("comments", []):
            comment_id = str(comment.get("id", ""))
            live_comment = live_items.get(comment_id)
            live_body = str(getattr(live_comment, "body", "")).strip() if live_comment else ""
            if not live_comment or live_body in REDDIT_DELETED_MARKERS or not live_body:
                report["removed_comments"].append(comment_id)
                continue
            updated = dict(comment)
            updated["body"] = live_body
            clean_comments.append(updated)

        updated_thread = dict(thread)
        updated_thread["title"] = live_title
        updated_thread["comments"] = clean_comments
        clean_threads.append(updated_thread)

    clean_payload = dict(payload)
    clean_payload["threads"] = clean_threads
    clean_payload["last_revalidated_at"] = utc_now()
    return clean_payload, report


def revalidate_reddit_data(
    reddit: Any,
    raw_path: Path,
    config: dict[str, Any],
    root: Path,
    log_path: Path,
) -> Path:
    """Re-query stored fullnames and remove content no longer available."""
    payload = read_json(raw_path)
    if payload.get("mode") != "live":
        raise RuntimeError("Only live Reddit payloads can be revalidated")

    fullnames: list[str] = []
    for thread in payload.get("threads", []):
        fullnames.append(str(thread.get("id", "")))
        fullnames.extend(str(comment.get("id", "")) for comment in thread.get("comments", []))
    fullnames = [item for item in fullnames if item.startswith(("t1_", "t3_"))]

    live_items: dict[str, Any] = {}
    for offset in range(0, len(fullnames), 100):
        for item in reddit.info(fullnames=fullnames[offset : offset + 100]):
            fullname = str(getattr(item, "fullname", "") or "")
            if not fullname:
                prefix = "t1_" if item.__class__.__name__.lower() == "comment" else "t3_"
                fullname = prefix + str(getattr(item, "id", ""))
            live_items[fullname] = item

    clean_payload, report = filter_payload_against_live_items(payload, live_items)
    if not clean_payload.get("threads"):
        raise RuntimeError("All referenced Reddit threads are missing or deleted; live build stopped")
    write_json(raw_path, clean_payload)
    report_path = root / config["paths"]["processed_dir"] / "compliance_report.json"
    write_json(
        report_path,
        {
            "checked_at": utc_now(),
            "raw_path": str(raw_path),
            **report,
            "remaining_threads": len(clean_payload.get("threads", [])),
            "remaining_comments": sum(
                len(thread.get("comments", [])) for thread in clean_payload.get("threads", [])
            ),
        },
    )
    log_event(log_path, "info", "reddit_data_revalidated", report_path=str(report_path), **report)
    return report_path
