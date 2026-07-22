from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from .common import normalize_text, read_json, write_json


CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "全体評価": ("episode", "overall", "enjoy", "great", "good", "好き", "面白"),
    "キャラクター": ("character", "heroine", "protagonist", "玲琳", "慧月", "characterization"),
    "作画・映像": ("animation", "art", "visual", "sakuga", "color", "作画", "映像"),
    "演出": ("direction", "scene", "cut", "pacing", "演出", "構図"),
    "音楽・声優": ("voice", "actor", "music", "ost", "sound", "声優", "音楽"),
    "ストーリー": ("story", "plot", "narrative", "development", "storyline", "物語"),
    "伏線・考察": ("foreshadow", "theory", "hint", "symbol", "伏線", "考察"),
    "原作比較": ("novel", "manga", "adaptation", "source", "原作"),
    "否定的意見": ("weak", "confus", "rushed", "slow", "dislike", "bad", "不満"),
    "ネタ・ミーム": ("lol", "meme", "joke", "haha", "ネタ"),
    "次回予想": ("next episode", "expect", "wonder", "predict", "次回", "予想"),
}
POSITIVE = ("love", "great", "good", "enjoy", "strong", "effective", "面白", "好き", "良い")
NEGATIVE = ("bad", "weak", "dislike", "confus", "rushed", "slow", "problem", "不満")
ABUSIVE_PATTERNS = (
    re.compile(r"\b(?:kill yourself|racial slur)\b", re.I),
    re.compile(r"(?:死ね|殺すぞ)"),
)


def _sentiment(text: str) -> str:
    lower = text.lower()
    pos = sum(term in lower for term in POSITIVE)
    neg = sum(term in lower for term in NEGATIVE)
    return "肯定" if pos > neg else "否定" if neg > pos else "中立"


def _specificity(text: str) -> float:
    length_score = min(len(text) / 240.0, 1.0)
    reason_score = 0.2 if re.search(r"\b(because|since|while|but|although)\b|(?:ので|から|一方|ただ)", text, re.I) else 0
    return round(min(1.0, length_score + reason_score), 3)


def _categories(text: str) -> list[str]:
    lower = text.lower()
    found = [name for name, words in CATEGORY_KEYWORDS.items() if any(word.lower() in lower for word in words)]
    return found or ["全体評価"]


def _summarize(category: str, records: list[dict[str, Any]]) -> str:
    sentiments = {name: sum(r["sentiment"] == name for r in records) for name in ("肯定", "否定", "中立")}
    dominant = max(sentiments, key=sentiments.get)
    qualifier = "好意的な見方" if dominant == "肯定" else "慎重・否定的な見方" if dominant == "否定" else "断定を避けた観察"
    return f"{category}について、{qualifier}を含む具体的な意見が確認された。個別表現は転載せず、共通する論点のみを整理した。"


def process_raw(raw_path: Path, config: dict[str, Any], root: Path) -> dict[str, Path]:
    raw = read_json(raw_path)
    fcfg = config["filtering"]
    accepted: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    seen: list[tuple[str, str]] = []
    for thread in raw["threads"]:
        for comment in thread.get("comments", []):
            body = normalize_text(str(comment.get("body", "")))
            reason = ""
            lower = body.lower()
            if any(term.lower() in lower for term in fcfg.get("explicit_terms", [])):
                reason = "deleted_or_removed"
            elif any(pattern.search(body) for pattern in ABUSIVE_PATTERNS) or any(term.lower() in lower for term in fcfg.get("blocked_terms", [])):
                reason = "abusive_or_explicit"
            elif len(body) < int(fcfg.get("minimum_length", 24)):
                reason = "too_short_or_reaction_only"
            spoiler_terms = [term for term in fcfg.get("spoiler_terms", []) if term.lower() in lower]
            if spoiler_terms:
                reason = "possible_source_spoiler"
            duplicate_of = ""
            if not reason:
                canonical = re.sub(r"[^a-z0-9ぁ-んァ-ン一-龯]", "", lower)
                for prior_id, prior_text in seen:
                    if SequenceMatcher(None, canonical, prior_text).ratio() >= float(fcfg.get("duplicate_similarity", 0.86)):
                        duplicate_of = prior_id
                        reason = "near_duplicate"
                        break
            base = {
                "comment_id": comment["id"], "parent_id": comment.get("parent_id"),
                "thread_id": thread["id"], "thread_title": thread["title"],
                "thread_url": thread["url"], "subreddit": thread["subreddit"],
                "thread_created_utc": thread["created_utc"], "thread_score": thread["score"],
                "comment_created_utc": comment["created_utc"], "comment_score": comment["score"],
            }
            if reason:
                excluded.append({**base, "reason": reason, "duplicate_of": duplicate_of, "matched_spoiler_terms": spoiler_terms})
                continue
            canonical = re.sub(r"[^a-z0-9ぁ-んァ-ン一-龯]", "", lower)
            seen.append((comment["id"], canonical))
            accepted.append({
                **base, "body": body, "specificity": _specificity(body),
                "sentiment": _sentiment(body), "categories": _categories(body),
                "spoiler_risk": False,
            })

    analysis: list[dict[str, Any]] = []
    for category in CATEGORY_KEYWORDS:
        rows = [row for row in accepted if category in row["categories"]]
        if not rows:
            continue
        rows.sort(key=lambda row: (row["specificity"], row["comment_score"]), reverse=True)
        sentiments = [row["sentiment"] for row in rows]
        dominant = max(set(sentiments), key=sentiments.count)
        analysis.append({
            "category": category,
            "summary": _summarize(category, rows),
            "approximate_count_in_collected_comments": len(rows),
            "representative_comment_ids": [row["comment_id"] for row in rows[:3]],
            "sentiment": dominant,
            "confidence": round(min(0.95, 0.45 + len(rows) * 0.06 + sum(r["specificity"] for r in rows) / max(1, len(rows)) * 0.2), 2),
            "source_spoiler_possibility": False,
        })

    processed_dir = root / config["paths"]["processed_dir"]
    outputs = {
        "comments": processed_dir / "comments.json",
        "excluded": processed_dir / "excluded_comments.json",
        "analysis": processed_dir / "analysis.json",
    }
    write_json(outputs["comments"], {"mode": raw.get("mode", "unknown"), "comments": accepted})
    write_json(outputs["excluded"], {"excluded": excluded})
    write_json(outputs["analysis"], {
        "scope_note": "件数は今回取得したコメント内の概数であり、Reddit全体の割合ではない。",
        "categories": analysis,
    })
    return outputs
