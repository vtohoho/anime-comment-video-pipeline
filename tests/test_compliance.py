from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from anime_reddit_video.common import write_json  # noqa: E402
from anime_reddit_video.compliance import (  # noqa: E402
    filter_payload_against_live_items,
    purge_expired_reddit_data,
    validate_access_scope,
)


def _config() -> dict:
    return {
        "reddit": {
            "subreddits": ["anime"],
            "max_threads": 3,
            "max_comments_per_thread": 100,
        },
        "compliance": {
            "allowed_subreddits": ["anime"],
            "hard_max_threads": 3,
            "hard_max_comments_per_thread": 100,
            "raw_retention_hours": 48,
        },
        "paths": {"raw_dir": "data/raw", "processed_dir": "data/processed"},
    }


class ComplianceTests(unittest.TestCase):
    def test_scope_hard_limits_reject_excess(self) -> None:
        config = _config()
        config["reddit"]["max_comments_per_thread"] = 101
        with self.assertRaisesRegex(RuntimeError, "hard limit"):
            validate_access_scope(config)

    def test_expired_live_data_and_derivatives_are_deleted(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            raw = root / "data/raw"
            processed = root / "data/processed"
            old = datetime.now(timezone.utc) - timedelta(hours=49)
            write_json(
                raw / "reddit_live.json",
                {"mode": "live", "fetched_at": old.isoformat(), "threads": []},
            )
            write_json(
                raw / "reddit_demo.json",
                {"mode": "demo", "fetched_at": old.isoformat(), "threads": []},
            )
            write_json(processed / "comments.json", {"comments": []})

            removed = purge_expired_reddit_data(
                _config(), root, root / "logs/pipeline.jsonl"
            )

            self.assertIn(raw / "reddit_live.json", removed)
            self.assertFalse((raw / "reddit_live.json").exists())
            self.assertTrue((raw / "reddit_demo.json").exists())
            self.assertFalse((processed / "comments.json").exists())

    def test_revalidation_removes_missing_and_deleted_items(self) -> None:
        payload = {
            "mode": "live",
            "threads": [
                {
                    "id": "t3_keep",
                    "title": "Old title",
                    "comments": [
                        {"id": "t1_keep", "body": "Old body"},
                        {"id": "t1_deleted", "body": "Sensitive body"},
                        {"id": "t1_missing", "body": "Missing body"},
                    ],
                },
                {"id": "t3_missing", "title": "Missing", "comments": []},
            ],
        }
        live = {
            "t3_keep": SimpleNamespace(title="Current title"),
            "t1_keep": SimpleNamespace(body="Current body"),
            "t1_deleted": SimpleNamespace(body="[deleted]"),
        }

        clean, report = filter_payload_against_live_items(payload, live)

        self.assertEqual([thread["id"] for thread in clean["threads"]], ["t3_keep"])
        self.assertEqual(clean["threads"][0]["title"], "Current title")
        self.assertEqual(clean["threads"][0]["comments"][0]["body"], "Current body")
        self.assertEqual(report["removed_threads"], ["t3_missing"])
        self.assertEqual(
            report["removed_comments"], ["t1_deleted", "t1_missing"]
        )


if __name__ == "__main__":
    unittest.main()
