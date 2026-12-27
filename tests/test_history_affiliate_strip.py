"""History snapshots must not carry completed affiliate URLs.

Decision 2026-12-27: remove affiliate_url from history JSON only;
current.json and post links keep theirs.
"""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from src import collector


def payload(rank=1):
    return {
        "fetched_at": "2026-12-27T10:00:00+09:00",
        "ranking_type": "api",
        "items": [
            {
                "rank": rank,
                "id": "d_1",
                "title": "作品",
                "url": "https://example.invalid/work",
                "affiliate_url": "https://example.invalid/?af_id=rankidle-990",
            }
        ],
    }


class HistoryAffiliateStripTest(unittest.TestCase):
    def test_save_history_strips_affiliate_url_and_keeps_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            fanza_dir = Path(directory) / "fanza"
            now = datetime.fromisoformat("2026-12-27T10:00:00+09:00")
            original = payload()
            with patch.object(collector, "FANZA_DIR", fanza_dir):
                collector.save_history(now, original, "api")
                # A second, changed snapshot also strips, and rewrites the
                # earlier entry without affiliate_url.
                collector.save_history(now, payload(rank=2), "api")
            saved = json.loads(
                (fanza_dir / "api" / "history" / "2026-12-27.json").read_text(
                    encoding="utf-8"
                )
            )
        self.assertEqual(len(saved), 2)
        for entry in saved:
            for item in entry["items"]:
                self.assertNotIn("affiliate_url", item)
                self.assertEqual(item["url"], "https://example.invalid/work")
        # The caller's payload (used for current.json) is untouched.
        self.assertIn("affiliate_url", original["items"][0])

    def test_strip_history_files_cleans_old_snapshots(self):
        with tempfile.TemporaryDirectory() as directory:
            fanza_dir = Path(directory) / "fanza"
            history = fanza_dir / "api" / "history"
            history.mkdir(parents=True)
            old = history / "2026-12-01.json"
            old.write_text(json.dumps([payload()]), encoding="utf-8")
            clean = history / "2026-12-02.json"
            clean_text = json.dumps([{"items": [{"id": "d_2"}]}])
            clean.write_text(clean_text, encoding="utf-8")
            with patch.object(collector, "FANZA_DIR", fanza_dir):
                collector.strip_history_files("api")
            saved = json.loads(old.read_text(encoding="utf-8"))
            self.assertNotIn("affiliate_url", saved[0]["items"][0])
            # Already-clean files are not rewritten.
            self.assertEqual(clean.read_text(encoding="utf-8"), clean_text)


if __name__ == "__main__":
    unittest.main()
