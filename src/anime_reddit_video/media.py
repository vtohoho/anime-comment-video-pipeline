from __future__ import annotations

import json
import math
import re
import shutil
import struct
import subprocess
import sys
import wave
from pathlib import Path
from typing import Any

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFont

from .common import load_yaml, read_json, write_json


def find_ffmpeg(config: dict[str, Any], root: Path) -> str:
    configured = str(config["video"].get("ffmpeg_path", "")).strip()
    if configured:
        return configured
    found = shutil.which("ffmpeg")
    if found:
        return found
    vendor = root.parent / ".vendor" / "video"
    if vendor.exists():
        sys.path.insert(0, str(vendor))
        try:
            import imageio_ffmpeg
            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            pass
    raise RuntimeError("FFmpeg not found; set video.ffmpeg_path or install imageio-ffmpeg")


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / handle.getframerate()


def _chapter_texts(script: dict[str, Any]) -> list[tuple[dict[str, Any], str]]:
    result = []
    for chapter in script["chapters"]:
        text = "\n".join(p["text"] for p in script["paragraphs"] if p["chapter"] == chapter["id"])
        result.append((chapter, text))
    return result


def _tts_text(text: str, dictionary: dict[str, Any]) -> str:
    for entry in dictionary.get("entries", []):
        text = text.replace(str(entry["surface"]), str(entry["pronunciation"]))
    return text


def _synthesize_voicevox(text: str, path: Path, config: dict[str, Any], dictionary: dict[str, Any]) -> None:
    cfg = config["voicevox"]
    base = cfg["base_url"].rstrip("/")
    speaker = int(cfg["speaker_id"])
    timeout = float(cfg.get("timeout_seconds", 120))
    prepared = _tts_text(text, dictionary)
    query_response = requests.post(f"{base}/audio_query", params={"text": prepared, "speaker": speaker}, timeout=timeout)
    query_response.raise_for_status()
    query = query_response.json()
    for source, target in (
        ("speed_scale", "speedScale"), ("pitch_scale", "pitchScale"),
        ("intonation_scale", "intonationScale"), ("volume_scale", "volumeScale"),
        ("output_sampling_rate", "outputSamplingRate"),
    ):
        query[target] = cfg[source]
    query["outputStereo"] = False
    response = requests.post(
        f"{base}/synthesis", params={"speaker": speaker, "enable_interrogative_upspeak": "true"},
        json=query, timeout=timeout,
    )
    response.raise_for_status()
    path.write_bytes(response.content)


def _synthesize_demo_tone(path: Path, duration: float, sample_rate: int = 48000) -> None:
    """Clearly non-speech test signal. It only verifies timing/media plumbing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frames_per_block = 48000
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        total = int(duration * sample_rate)
        position = 0
        while position < total:
            count = min(frames_per_block, total - position)
            t = (np.arange(count, dtype=np.float64) + position) / sample_rate
            envelope = 0.32 + 0.68 * (np.sin(2 * np.pi * 2.7 * t) ** 2)
            signal = 0.055 * envelope * (np.sin(2 * np.pi * 185 * t) + 0.35 * np.sin(2 * np.pi * 247 * t))
            pcm = np.clip(signal * 32767, -32768, 32767).astype("<i2")
            handle.writeframes(pcm.tobytes())
            position += count


def generate_audio(config: dict[str, Any], root: Path, script_path: Path, demo: bool) -> tuple[list[Path], Path, dict[str, Any]]:
    script = read_json(script_path)
    dictionary = load_yaml(root / "pronunciation_dictionary.yaml")
    audio_dir = root / config["paths"]["output_dir"] / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    metadata = {"engine": "synthetic_test_tone" if demo else "VOICEVOX", "speaker_credit": config["voicevox"]["speaker_credit"], "chapters": []}
    for index, (chapter, text) in enumerate(_chapter_texts(script), start=1):
        path = audio_dir / f"{index:02d}_{chapter['id']}.wav"
        if demo:
            _synthesize_demo_tone(path, float(chapter["target_seconds"]), int(config["voicevox"]["output_sampling_rate"]))
        else:
            _synthesize_voicevox(text, path, config, dictionary)
        duration = wav_duration(path)
        paths.append(path)
        metadata["chapters"].append({"id": chapter["id"], "path": str(path), "duration_seconds": round(duration, 3)})

    combined = audio_dir / "narration.wav"
    with wave.open(str(paths[0]), "rb") as first:
        params = first.getparams()
    with wave.open(str(combined), "wb") as target:
        target.setparams(params)
        for path in paths:
            with wave.open(str(path), "rb") as source:
                if source.getnchannels() != params.nchannels or source.getsampwidth() != params.sampwidth or source.getframerate() != params.framerate:
                    raise RuntimeError("VOICEVOX chapter WAV formats do not match")
                while True:
                    block = source.readframes(65536)
                    if not block:
                        break
                    target.writeframesraw(block)
    metadata["combined_path"] = str(combined)
    metadata["duration_seconds"] = round(wav_duration(combined), 3)
    write_json(audio_dir / "metadata.json", metadata)
    return paths, combined, metadata


def _split_pages(text: str, max_chars: int) -> list[str]:
    clean = re.sub(r"\s+", "", text.strip())
    if not clean:
        return []
    sentences = [piece for piece in re.split(r"(?<=[。！？])", clean) if piece]
    pages: list[str] = []
    for sentence in sentences:
        remaining = sentence
        while remaining:
            if len(remaining) <= max_chars * 2:
                cut = math.ceil(len(remaining) / 2) if len(remaining) > max_chars else len(remaining)
            else:
                cut = max_chars
                window = remaining[:max_chars]
                candidates = [window.rfind(mark) + 1 for mark in ("、", "。", "が", "は", "を", "に")]
                natural = max(candidates)
                if natural >= max(6, max_chars // 2):
                    cut = min(max_chars, natural)
            first = remaining[:cut]
            remaining = remaining[cut:]
            if remaining and len(first) <= max_chars and len(remaining) <= max_chars:
                pages.append(first + "\n" + remaining)
                remaining = ""
            else:
                pages.append(first)
    return pages


def _srt_time(seconds: float) -> str:
    millis = max(0, round(seconds * 1000))
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def generate_subtitles(config: dict[str, Any], root: Path, script_path: Path, audio_meta: dict[str, Any]) -> tuple[Path, list[dict[str, Any]]]:
    script = read_json(script_path)
    max_chars = int(config["subtitles"]["max_fullwidth_chars_per_line"])
    min_seconds = float(config["subtitles"].get("minimum_cue_seconds", 1.2))
    chapter_durations = {row["id"]: float(row["duration_seconds"]) for row in audio_meta["chapters"]}
    cues: list[dict[str, Any]] = []
    chapter_start = 0.0
    for chapter in script["chapters"]:
        paragraphs = [p for p in script["paragraphs"] if p["chapter"] == chapter["id"]]
        duration = chapter_durations[chapter["id"]]
        weights = [max(1, len(p["text"])) for p in paragraphs]
        cursor = chapter_start
        for idx, paragraph in enumerate(paragraphs):
            paragraph_duration = duration * weights[idx] / sum(weights)
            pages = _split_pages(paragraph["text"], max_chars)
            page_weights = [max(1, len(page.replace("\n", ""))) for page in pages]
            local = cursor
            for page_index, page in enumerate(pages):
                allocated = paragraph_duration * page_weights[page_index] / sum(page_weights)
                end = cursor + paragraph_duration if page_index == len(pages) - 1 else local + max(min_seconds, allocated)
                end = min(end, cursor + paragraph_duration)
                cues.append({"start": local, "end": end, "text": page, "paragraph_id": paragraph["id"]})
                local = end
            cursor += paragraph_duration
        chapter_start += duration
    srt_path = root / config["paths"]["output_dir"] / "subtitles" / "video.srt"
    srt_path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for index, cue in enumerate(cues, start=1):
        lines.extend([str(index), f"{_srt_time(cue['start'])} --> {_srt_time(cue['end'])}", cue["text"], ""])
    srt_path.write_text("\n".join(lines), encoding="utf-8-sig")
    write_json(srt_path.with_suffix(".metadata.json"), {"timing_source": "VOICEVOX chapter duration with paragraph/character proportional allocation", "cues": cues})
    return srt_path, cues


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = [Path(r"C:\Windows\Fonts\YuGothB.ttc") if bold else Path(r"C:\Windows\Fonts\YuGothM.ttc"), Path(r"C:\Windows\Fonts\meiryo.ttc")]
    for path in candidates:
        if path.exists():
            return ImageFont.truetype(str(path), size=size)
    return ImageFont.load_default()


def _wrap_draw(draw: ImageDraw.ImageDraw, text: str, box: tuple[int, int, int, int], size: int, fill: str, bold: bool = False) -> None:
    x1, y1, x2, y2 = box
    font = _font(size, bold)
    max_width = x2 - x1
    lines: list[str] = []
    current = ""
    for char in text:
        candidate = current + char
        if current and draw.textlength(candidate, font=font) > max_width:
            break_at = max(current.rfind(mark) + 1 for mark in ("。", "、", "，", " "))
            if break_at >= max(4, len(current) // 2):
                lines.append(current[:break_at])
                current = current[break_at:] + char
            else:
                lines.append(current)
                current = char
        else:
            current = candidate
    if current:
        lines.append(current)
    for index, line in enumerate(lines[: max(1, int((y2-y1)/(size*1.35)))]):
        draw.text((x1, y1 + index * int(size * 1.35)), line, font=font, fill=fill)


def _waveform_envelope(path: Path | None, bars: int = 180) -> list[float]:
    if path is None or not path.exists():
        return [0.0] * bars
    with wave.open(str(path), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
        channels = handle.getnchannels()
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32)
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    if not samples.size:
        return [0.0] * bars
    chunks = np.array_split(np.abs(samples), bars)
    envelope = np.asarray([float(np.sqrt(np.mean(chunk * chunk))) if chunk.size else 0.0 for chunk in chunks])
    maximum = float(envelope.max()) or 1.0
    return (envelope / maximum).tolist()


def generate_visuals(config: dict[str, Any], root: Path, script_path: Path, audio_paths: list[Path] | None = None) -> tuple[list[Path], Path]:
    script = read_json(script_path)
    analysis = read_json(root / config["paths"]["processed_dir"] / "analysis.json")
    width, height = int(config["video"]["width"]), int(config["video"]["height"])
    out_dir = root / config["paths"]["output_dir"] / "visuals"
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    colors = ["#e5b95c", "#53d6be", "#6ca0ff", "#ff7d86", "#b58cff", "#7acb6a", "#e78bd2"]
    categories = analysis.get("categories", [])
    for index, chapter in enumerate(script["chapters"], start=1):
        image = Image.new("RGB", (width, height), config["video"]["background_color"])
        draw = ImageDraw.Draw(image, "RGBA")
        draw.ellipse((width-650, -300, width+250, 600), fill=(83, 214, 190, 25))
        draw.ellipse((-380, height-500, 500, height+350), fill=(229, 185, 92, 20))
        accent = colors[(index-1) % len(colors)]
        draw.rounded_rectangle((90, 70, 480, 135), radius=30, fill=accent)
        draw.text((285, 102), f"CHAPTER {index}", font=_font(28, True), fill="#081827", anchor="mm")
        draw.text((90, 205), chapter["title"], font=_font(62, True), fill="#f7fbff")
        draw.line((90, 295, width-90, 295), fill=accent, width=5)
        chapter_paragraphs = [p for p in script["paragraphs"] if p["chapter"] == chapter["id"]]
        key_text = chapter_paragraphs[0]["text"] if chapter_paragraphs else ""
        draw.rounded_rectangle((100, 350, width-100, 755), radius=35, fill=(12, 38, 62, 235), outline=accent, width=3)
        _wrap_draw(draw, key_text, (155, 405, width-155, 675), 38, "#f7fbff", False)
        envelope = _waveform_envelope(audio_paths[index-1] if audio_paths else None)
        wave_left, wave_right, center = 155, width-155, 710
        step = (wave_right - wave_left) / max(1, len(envelope))
        for bar_index, level in enumerate(envelope):
            x = wave_left + bar_index * step
            half = 4 + level * 20
            draw.line((x, center-half, x, center+half), fill=accent, width=max(1, int(step * 0.55)))
        if chapter["id"] in {"positive", "divided", "details"} and categories:
            top = sorted(categories, key=lambda row: row["approximate_count_in_collected_comments"], reverse=True)[:5]
            max_count = max(row["approximate_count_in_collected_comments"] for row in top)
            y = 790
            for row in top:
                label = row["category"]
                count = row["approximate_count_in_collected_comments"]
                draw.text((125, y), label, font=_font(25, True), fill="#c5d4e2")
                draw.rounded_rectangle((390, y+2, 1450, y+35), radius=16, fill="#25445d")
                draw.rounded_rectangle((390, y+2, 390 + int(1060*count/max_count), y+35), radius=16, fill=accent)
                draw.text((1500, y), f"取得内 約{count}件", font=_font(24, True), fill="#f7fbff")
                y += 48
        draw.text((90, height-55), "要約・翻訳・再構成 / ユーザー名非表示", font=_font(23), fill="#9db1c3")
        if script.get("demo"):
            draw.rounded_rectangle((width-570, height-105, width-90, height-40), radius=20, fill="#cc3344")
            draw.text((width-330, height-72), "DEMO / NOT FOR PUBLISHING", font=_font(24, True), fill="white", anchor="mm")
        path = out_dir / f"{index:02d}_{chapter['id']}.png"
        image.save(path)
        paths.append(path)
    manifest = out_dir / "manifest.json"
    write_json(manifest, {"generated_original_visuals": [str(p) for p in paths], "audio_waveform_source": [str(p) for p in (audio_paths or [])], "external_assets_used": [], "source_policy": "Only generated originals and assets/approved or assets/bgm are permitted"})
    return paths, manifest


def _escape_ffconcat(path: Path) -> str:
    return str(path.resolve()).replace("\\", "/").replace("'", "'\\''")


def build_video(config: dict[str, Any], root: Path, visual_paths: list[Path], audio_path: Path, audio_meta: dict[str, Any]) -> Path:
    ffmpeg = find_ffmpeg(config, root)
    video_dir = root / config["paths"]["output_dir"] / "video"
    video_dir.mkdir(parents=True, exist_ok=True)
    concat = video_dir / "visuals.ffconcat"
    lines = ["ffconcat version 1.0"]
    for path, chapter in zip(visual_paths, audio_meta["chapters"]):
        lines.extend([f"file '{_escape_ffconcat(path)}'", f"duration {chapter['duration_seconds']:.6f}"])
    lines.append(f"file '{_escape_ffconcat(visual_paths[-1])}'")
    concat.write_text("\n".join(lines), encoding="utf-8")

    bgm_dir = root / config["paths"]["assets_bgm_dir"]
    bgm_files = [path for path in bgm_dir.glob("*") if path.is_file() and path.suffix.lower() in {".wav", ".mp3", ".m4a", ".ogg", ".flac"}]
    output = video_dir / "video.mp4"
    command = [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat), "-i", str(audio_path)]
    if bgm_files:
        command.extend(["-stream_loop", "-1", "-i", str(bgm_files[0]), "-filter_complex", f"[2:a]volume={float(config['video']['bgm_volume'])}[bgm];[bgm][1:a]sidechaincompress=threshold=0.02:ratio=10[ducked];[1:a][ducked]amix=inputs=2:duration=first[aout]", "-map", "0:v", "-map", "[aout]"])
    else:
        command.extend(["-map", "0:v", "-map", "1:a"])
    command.extend([
        "-vf", f"fps={int(config['video']['fps'])},format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "29",
        "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(output),
    ])
    completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if completed.returncode != 0:
        raise RuntimeError("FFmpeg video build failed: " + completed.stderr[-3000:])
    return output


def write_youtube_description(config: dict[str, Any], root: Path, raw_path: Path, demo: bool) -> Path:
    raw = read_json(raw_path)
    project = config["project"]
    lines = [
        f"# {project['title']} 第{project['episode_number']}話「{project['episode_title']}」感想・考察",
        "", f"【ネタバレ注意】{project['spoiler_limit']}の内容に触れます。", "",
    ]
    if demo:
        lines.extend(["※これは合成データによる工程確認用デモです。実在するReddit反応の紹介ではなく、公開用ではありません。", ""])
    lines.extend(["## 参照スレッド", ""])
    for thread in raw["threads"]:
        lines.append(f"- r/{thread['subreddit']} / {thread['created_utc']} / {thread['url']}")
    lines.extend([
        "", "コメントは引用ではなく、原則として要約・翻訳・再構成しています。件数は今回取得したコメント内の概数であり、Reddit全体の割合ではありません。",
        "", "## 使用素材・生成工程", "",
        "- 背景・カード・グラフ: 本プロジェクトで生成したオリジナル図形",
        f"- ナレーション: {'合成テスト音（デモのみ、音声ではありません）' if demo else config['voicevox']['speaker_credit']}",
        "- BGM: assets/bgm/ に利用者が配置した許諾済み素材のみ（未配置時はBGMなし）",
        "- アニメ本編映像・公式画像・Redditスクリーンショット: 不使用",
        "- 自動工程: Reddit API取得、候補分類、台本下書き、音声、字幕、映像、QA。公開前の本編照合と権利確認は人が実施。",
    ])
    path = root / config["paths"]["output_dir"] / "youtube" / "description.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
