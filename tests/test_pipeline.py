from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from anime_reddit_video.analysis import process_raw  # noqa: E402
from anime_reddit_video.common import load_yaml, read_json  # noqa: E402
from anime_reddit_video.media import _split_pages  # noqa: E402
from anime_reddit_video.script_writer import generate_script  # noqa: E402


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        shutil.copy2(PROJECT / "config.yaml", self.root / "config.yaml")
        shutil.copy2(PROJECT / "episode_facts.yaml", self.root / "episode_facts.yaml")
        shutil.copy2(PROJECT / "pronunciation_dictionary.yaml", self.root / "pronunciation_dictionary.yaml")
        (self.root / "fixtures").mkdir()
        shutil.copy2(PROJECT / "fixtures" / "demo_reddit.json", self.root / "fixtures" / "demo_reddit.json")
        self.config = load_yaml(self.root / "config.yaml")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_filtering_excludes_spoiler_short_and_duplicate(self) -> None:
        outputs = process_raw(self.root / "fixtures" / "demo_reddit.json", self.config, self.root)
        accepted = read_json(outputs["comments"])["comments"]
        excluded = read_json(outputs["excluded"])["excluded"]
        reasons = {row["reason"] for row in excluded}
        self.assertIn("possible_source_spoiler", reasons)
        self.assertIn("too_short_or_reaction_only", reasons)
        self.assertIn("near_duplicate", reasons)
        self.assertTrue(all(row["comment_id"] for row in accepted))
        self.assertTrue(all(row["parent_id"] for row in accepted))

    def test_analysis_and_script_keep_traceable_ids(self) -> None:
        process_raw(self.root / "fixtures" / "demo_reddit.json", self.config, self.root)
        script_path, markdown_path = generate_script(self.config, self.root, demo=True)
        script = read_json(script_path)
        self.assertGreaterEqual(script["actual_characters"], self.config["script"]["min_characters"])
        self.assertLessEqual(script["actual_characters"], self.config["script"]["max_characters"] + 300)
        reddit_paragraphs = [row for row in script["paragraphs"] if row["claim_type"] == "Reddit意見"]
        self.assertTrue(reddit_paragraphs)
        self.assertTrue(all(row["source_ids"] for row in reddit_paragraphs))
        self.assertIn("source_ids=", markdown_path.read_text(encoding="utf-8"))

    def test_subtitle_pages_are_at_most_two_twenty_char_lines(self) -> None:
        pages = _split_pages("これは字幕を自然な位置で分割するための日本語テスト文章です。次の文も確認します。Redditでの意見も区別します。", 20)
        self.assertTrue(pages)
        for page in pages:
            lines = page.splitlines()
            self.assertLessEqual(len(lines), 2)
            self.assertTrue(all(len(line) <= 20 for line in lines))


if __name__ == "__main__":
    unittest.main()
