from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from anime_reddit_video.reddit_client import fetch_reddit  # noqa: E402


class RedditClientTests(unittest.TestCase):
    def test_missing_credentials_fail_without_network(self) -> None:
        old = {key: os.environ.pop(key, None) for key in ("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_USER_AGENT")}
        try:
            with tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                config = {"reddit": {}, "paths": {"raw_dir": "data/raw"}, "project": {"id": "test"}}
                with self.assertRaisesRegex(RuntimeError, "credentials are missing"):
                    fetch_reddit(config, root, root / "logs" / "pipeline.jsonl")
                self.assertTrue((root / "logs" / "pipeline.jsonl").exists())
        finally:
            for key, value in old.items():
                if value is not None:
                    os.environ[key] = value


if __name__ == "__main__":
    unittest.main()
