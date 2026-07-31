from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import Any

from .analysis import process_raw
from .common import load_yaml, log_event, read_json, utc_now, write_json
from .compliance import purge_expired_reddit_data
from .media import build_video, generate_audio, generate_subtitles, generate_visuals, write_youtube_description
from .qa import run_qa
from .reddit_client import fetch_reddit, revalidate_before_build
from .script_writer import generate_script


def _load(config_path: Path) -> tuple[dict[str, Any], Path, Path]:
    path = config_path.resolve()
    root = path.parent
    config = load_yaml(path)
    log_path = root / config["paths"]["log_dir"] / "pipeline.jsonl"
    return config, root, log_path


def _build(config: dict[str, Any], root: Path, log_path: Path, raw_path: Path, demo: bool) -> dict[str, str]:
    log_event(log_path, "info", "build_started", demo=demo, raw_path=str(raw_path))
    try:
        processed = process_raw(raw_path, config, root)
        script_json, script_md = generate_script(config, root, demo=demo)
        chapter_audio, narration, audio_meta = generate_audio(config, root, script_json, demo=demo)
        subtitle_path, _ = generate_subtitles(config, root, script_json, audio_meta)
        visuals, manifest = generate_visuals(config, root, script_json, chapter_audio)
        video = build_video(config, root, visuals, narration, audio_meta)
        description = write_youtube_description(config, root, raw_path, demo=demo)
        report = run_qa(config, root, raw_path, script_json, narration, subtitle_path.with_suffix(".metadata.json"), video, manifest)
        outputs = {
            "raw": str(raw_path), "comments": str(processed["comments"]), "analysis": str(processed["analysis"]),
            "script_json": str(script_json), "script_markdown": str(script_md), "narration": str(narration),
            "subtitles": str(subtitle_path), "video": str(video), "youtube_description": str(description), "qa_report": str(report),
        }
        write_json(root / config["paths"]["output_dir"] / "build_manifest.json", {"created_at": utc_now(), "demo": demo, "outputs": outputs})
        log_event(log_path, "info", "build_completed", outputs=outputs, qa=read_json(report)["overall_status"])
        return outputs
    except Exception as exc:
        log_event(log_path, "error", "build_failed", detail=repr(exc))
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a traceable Japanese Reddit anime reaction video")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("fetch", "build", "demo", "cleanup"):
        child = sub.add_parser(name)
        child.add_argument("--config", type=Path, default=Path("config.yaml"))
    args = parser.parse_args(argv)
    config, root, log_path = _load(args.config)
    try:
        if args.command == "cleanup":
            removed = purge_expired_reddit_data(config, root, log_path)
            for path in removed:
                print(f"deleted: {path}")
            print(f"deleted_count: {len(removed)}")
            return 0
        if args.command == "fetch":
            path = fetch_reddit(config, root, log_path)
            print(path)
            return 0
        if args.command == "demo":
            raw = root / config["paths"]["raw_dir"] / f"reddit_{config['project']['id']}_demo.json"
            raw.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / "fixtures" / "demo_reddit.json", raw)
            outputs = _build(config, root, log_path, raw, demo=True)
        else:
            raw = root / config["paths"]["raw_dir"] / f"reddit_{config['project']['id']}.json"
            if not raw.exists():
                raise RuntimeError(f"Raw data not found: {raw}. Run fetch first.")
            if config.get("compliance", {}).get("revalidate_before_build", True):
                report = revalidate_before_build(config, root, log_path, raw)
                print(f"compliance_report: {report}")
            outputs = _build(config, root, log_path, raw, demo=False)
        for key, value in outputs.items():
            print(f"{key}: {value}")
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
