import json
import subprocess
import unittest
from pathlib import Path


class K1MeasurementClientTest(unittest.TestCase):
    """K1（リンク操作イベント計測）のクライアント側純粋関数テスト。"""

    @classmethod
    def setUpClass(cls):
        source = Path("docs/app.js").read_text(encoding="utf-8")
        cls.source = source[: source.index("function renderCandidates")]
        cls.full_source = source

    def run_node(self, expression):
        script = self.source + "\nprocess.stdout.write(JSON.stringify(" + expression + "));"
        result = subprocess.run(
            ["node", "-e", script], check=True, capture_output=True, text=True
        )
        return json.loads(result.stdout)

    def test_referrer_category_direct(self):
        self.assertEqual(self.run_node('referrerCategory("", "example.com")'), "direct")
        self.assertEqual(self.run_node('referrerCategory(null, "example.com")'), "direct")

    def test_referrer_category_internal(self):
        self.assertEqual(
            self.run_node(
                'referrerCategory("https://doujin-rankldle.kawahara-musiku.workers.dev/", "doujin-rankldle.kawahara-musiku.workers.dev")'
            ),
            "internal",
        )

    def test_referrer_category_known_sources(self):
        self.assertEqual(self.run_node('referrerCategory("https://bsky.app/profile/x", "h")'), "bluesky")
        self.assertEqual(self.run_node('referrerCategory("https://note.com/doujinrankidle", "h")'), "note")
        self.assertEqual(self.run_node('referrerCategory("https://www.google.com/search?q=x", "h")'), "search")
        self.assertEqual(self.run_node('referrerCategory("https://example.org/page", "h")'), "external")
        self.assertEqual(self.run_node('referrerCategory("not a url", "h")'), "unknown")

    def test_measurement_item_id(self):
        self.assertEqual(self.run_node('measurementItemId({key: "d_123456"})'), "d_123456")
        self.assertEqual(
            self.run_node('measurementItemId({product_id: "RJ01169914"})'), "RJ01169914"
        )
        # クエリ付き URL キーは ID として使わない（"?" 以前が URL 全体になるため弾く対象ではなく、
        # key が URL の場合は空白・記号でパターン不一致になり null になる）
        self.assertEqual(self.run_node('measurementItemId({key: "https://example.com/x"})'), None)
        self.assertEqual(self.run_node('measurementItemId({})'), None)
        self.assertEqual(self.run_node('measurementItemId(null)'), None)

    def test_build_measurement_event_view(self):
        self.assertEqual(
            self.run_node('buildMeasurementEvent("view", {ref: "bluesky"})'),
            {"type": "view", "ref": "bluesky"},
        )

    def test_build_measurement_event_click(self):
        self.assertEqual(
            self.run_node(
                'buildMeasurementEvent("click", {itemId: "d_1", section: "ranking", store: "fanza"})'
            ),
            {
                "type": "click",
                "item_id": "d_1",
                "section": "ranking",
                "store": "fanza",
                "ref": "unknown",
            },
        )

    def test_build_measurement_event_rejects_invalid(self):
        self.assertEqual(
            self.run_node('buildMeasurementEvent("click", {itemId: "d_1", section: "other"})'),
            None,
        )
        self.assertEqual(
            self.run_node('buildMeasurementEvent("click", {section: "ranking"})'), None
        )
        self.assertEqual(self.run_node('buildMeasurementEvent("hover", {})'), None)

    def test_client_wiring_and_link_unchanged(self):
        source = self.full_source
        # 送信は sendBeacon 優先 + fetch keepalive フォールバック
        self.assertIn("navigator.sendBeacon", source)
        self.assertIn("keepalive: true", source)
        self.assertIn("rankidle-events.kawahara-musiku.workers.dev/event", source)
        # リンクの href 決定ロジックは従来どおり（C1 は混ぜない）
        self.assertIn("(useAffiliate && item.affiliate_url) || item.url", source)
        # 各表示枠から section が渡されている
        for section in ("spotlight", "rising", "ranking", "sale_watch"):
            self.assertIn(f'"{section}"', source)
        # 訪問計測は初期化時に1回だけ
        self.assertEqual(source.count("trackPageView();"), 1)


class K1MeasurementWorkerTest(unittest.TestCase):
    """K1 の受け側 Worker の静的チェック。"""

    @classmethod
    def setUpClass(cls):
        cls.worker = Path("workers/events/worker.js").read_text(encoding="utf-8")
        cls.readme = Path("workers/events/README.md").read_text(encoding="utf-8")

    def test_worker_does_not_store_personal_data(self):
        # コメント内の言及ではなく、ヘッダーを実際に読み取るコードがないことを確認する
        lowered = self.worker.lower()
        self.assertNotIn("headers.get", lowered)
        self.assertNotIn("cf-connecting-ip", lowered)
        self.assertNotIn("x-forwarded-for", lowered)

    def test_worker_validates_and_aggregates(self):
        self.assertIn('"/event"', self.worker)
        self.assertIn('"/stats"', self.worker)
        self.assertIn("expirationTtl", self.worker)
        self.assertIn("clicks_unique", self.worker)
        self.assertIn("clicks_total", self.worker)
        for section in ("spotlight", "rising", "ranking", "sale_watch"):
            self.assertIn(f'"{section}"', self.worker)

    def test_readme_keeps_caveat(self):
        # チャッピー指摘: DMM 件数との差をボット件数に換算できない旨が残っている
        self.assertIn("ボット件数には換算できない", self.readme)
        self.assertIn("訪問あたりの作品リンク操作率", self.readme)


if __name__ == "__main__":
    unittest.main()
