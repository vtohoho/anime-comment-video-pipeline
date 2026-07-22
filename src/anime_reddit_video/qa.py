from __future__ import annotations

import re
import subprocess
import unicodedata
import wave
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import numpy as np

from .common import load_yaml, read_json, write_json
from .media import find_ffmpeg, wav_duration


def _result(name: str, status: str, detail: str, **metrics: Any) -> dict[str, Any]:
    return {"name": name, "status": status, "detail": detail, "metrics": metrics}


def _video_duration(ffmpeg: str, path: Path) -> float:
    completed = subprocess.run([ffmpeg, "-i", str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", completed.stderr)
    if not match:
        raise RuntimeError("Could not read video duration from FFmpeg")
    return int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3))


def _audio_stats(path: Path) -> tuple[float, float]:
    max_silence = 0.0
    with wave.open(str(path), "rb") as handle:
        rate, channels, width = handle.getframerate(), handle.getnchannels(), handle.getsampwidth()
        if width != 2:
            raise RuntimeError("QA currently expects 16-bit PCM WAV")
        peak = 0.0
        silent_run = 0.0
        while True:
            raw = handle.readframes(rate)
            if not raw:
                break
            samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
            if channels > 1:
                samples = samples.reshape(-1, channels).mean(axis=1)
            peak = max(peak, float(np.max(np.abs(samples))))
            rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
            block_seconds = samples.size / rate
            if rms < 10 ** (-50 / 20):
                silent_run += block_seconds
                max_silence = max(max_silence, silent_run)
            else:
                silent_run = 0.0
    return peak, max_silence


def _display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(char) in {"W", "F", "A"} else 1 for char in text)


def run_qa(
    config: dict[str, Any], root: Path, raw_path: Path, script_path: Path,
    audio_path: Path, subtitle_meta_path: Path, video_path: Path, visual_manifest: Path,
) -> Path:
    checks: list[dict[str, Any]] = []
    ffmpeg = find_ffmpeg(config, root)
    video_seconds = _video_duration(ffmpeg, video_path)
    min_seconds = float(config["script"]["acceptable_min_minutes"]) * 60
    max_seconds = float(config["script"]["acceptable_max_minutes"]) * 60
    checks.append(_result("video_duration", "pass" if min_seconds <= video_seconds <= max_seconds else "fail", f"{video_seconds:.2f}s; expected {min_seconds:.0f}-{max_seconds:.0f}s", seconds=video_seconds))

    peak, max_silence = _audio_stats(audio_path)
    checks.append(_result("audio_clipping", "pass" if peak < 0.99 else "fail", f"peak={peak:.4f}", peak=peak))
    checks.append(_result("long_silence", "pass" if max_silence < 5.0 else "fail", f"longest silence={max_silence:.2f}s", seconds=max_silence))

    subtitle_meta = read_json(subtitle_meta_path)
    max_chars = int(config["subtitles"]["max_fullwidth_chars_per_line"])
    bad_cues = []
    for index, cue in enumerate(subtitle_meta["cues"], start=1):
        lines = cue["text"].splitlines()
        if len(lines) > int(config["subtitles"]["max_lines"]) or any(_display_width(line) > max_chars * 2 for line in lines):
            bad_cues.append(index)
    checks.append(_result("subtitle_bounds", "pass" if not bad_cues else "fail", f"invalid cues={bad_cues[:10]}", invalid_cues=bad_cues))
    audio_seconds = wav_duration(audio_path)
    last_end = float(subtitle_meta["cues"][-1]["end"]) if subtitle_meta["cues"] else 0.0
    drift = abs(audio_seconds - last_end)
    checks.append(_result("subtitle_audio_sync", "pass" if drift <= 0.5 else "fail", f"end drift={drift:.3f}s", drift_seconds=drift))

    script = read_json(script_path)
    missing_sources = [p["id"] for p in script["paragraphs"] if p["claim_type"] == "Reddit意見" and not p["source_ids"]]
    checks.append(_result("reddit_claim_provenance", "pass" if not missing_sources else "fail", f"paragraphs without source IDs={missing_sources}", paragraph_ids=missing_sources))

    processed = read_json(root / config["paths"]["processed_dir"] / "comments.json")
    spoiler_ids = [row["comment_id"] for row in processed["comments"] if row.get("spoiler_risk")]
    checks.append(_result("source_spoiler_filter", "pass" if not spoiler_ids else "fail", f"accepted spoiler candidates={spoiler_ids}", comment_ids=spoiler_ids))

    facts = load_yaml(root / "episode_facts.yaml")
    entity_status = "pass" if facts.get("reviewed") else "warning"
    entity_detail = "episode facts and allowed names were human-reviewed" if facts.get("reviewed") else "episode facts are not human-reviewed; nonexistent names/events cannot be ruled out for publication"
    checks.append(_result("entity_and_event_validation", entity_status, entity_detail, allowed_names=facts.get("allowed_names", [])))

    raw = read_json(raw_path)
    invalid_urls = []
    for thread in raw["threads"]:
        parsed = urlparse(thread["url"])
        if parsed.scheme != "https" or parsed.netloc.lower() not in {"reddit.com", "www.reddit.com", "old.reddit.com"}:
            invalid_urls.append(thread["url"])
    checks.append(_result("source_url_format", "pass" if not invalid_urls else "fail", f"invalid URLs={invalid_urls}", invalid_urls=invalid_urls))

    manifest = read_json(visual_manifest)
    external = [Path(path).resolve() for path in manifest.get("external_assets_used", [])]
    allowed_roots = [(root / config["paths"]["assets_approved_dir"]).resolve(), (root / config["paths"]["assets_bgm_dir"]).resolve()]
    outside = [str(path) for path in external if not any(path == base or base in path.parents for base in allowed_roots)]
    checks.append(_result("asset_provenance", "pass" if not outside else "fail", f"outside approved assets={outside}", outside_assets=outside))

    status = "fail" if any(row["status"] == "fail" for row in checks) else "warning" if any(row["status"] == "warning" for row in checks) else "pass"
    report = {
        "overall_status": status,
        "publication_ready": status == "pass" and not script.get("demo"),
        "demo": script.get("demo", False),
        "checks": checks,
        "limitations": [
            "Subtitle timing uses chapter WAV duration and character-weight allocation; phoneme-level timestamps are not exposed by the default VOICEVOX synthesis API.",
            "Entity/event validation is a guardrail plus required human review, not a general hallucination detector.",
            "Reddit API retrieval completeness depends on Reddit search results, permissions, deletions, and API limits.",
        ],
    }
    out = root / config["paths"]["output_dir"] / "qa" / "report.json"
    write_json(out, report)
    return out
