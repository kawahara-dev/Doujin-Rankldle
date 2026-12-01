import json
import subprocess
import unittest
from pathlib import Path


class DlsiteLangToggleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path("docs/app.js").read_text(encoding="utf-8")
        cls.source = source[:source.index("function renderCandidates")]

    def run_node(self, expression):
        script = self.source + "\nprocess.stdout.write(JSON.stringify(" + expression + "));"
        result = subprocess.run(
            ["node", "-e", script], check=True, capture_output=True, text=True
        )
        return json.loads(result.stdout)

    def test_english_title_used_when_available(self):
        self.assertEqual(
            self.run_node(
                'dlsiteDisplayTitle({product_id: "RJ01169914", title: "日本語タイトル"}, {"RJ01169914": "SiNiSistar2"}, "en")'
            ),
            "SiNiSistar2",
        )

    def test_japanese_title_fallback_when_no_english_title(self):
        self.assertEqual(
            self.run_node(
                'dlsiteDisplayTitle({product_id: "RJ01704529", title: "クロネのとなり"}, {}, "en")'
            ),
            "クロネのとなり",
        )

    def test_japanese_mode_ignores_english_titles(self):
        self.assertEqual(
            self.run_node(
                'dlsiteDisplayTitle({product_id: "RJ01169914", title: "日本語タイトル"}, {"RJ01169914": "SiNiSistar2"}, "ja")'
            ),
            "日本語タイトル",
        )

    def test_missing_or_blank_title_returns_empty_string(self):
        self.assertEqual(self.run_node('dlsiteDisplayTitle({}, {}, "en")'), "")
        self.assertEqual(
            self.run_node(
                'dlsiteDisplayTitle({product_id: "RJ01169914", title: "日本語タイトル"}, {"RJ01169914": "  "}, "en")'
            ),
            "日本語タイトル",
        )

    def test_texts_cover_both_languages(self):
        for key in ("intro", "note", "empty", "notFetched", "trend", "toggle"):
            japanese = self.run_node(f'dlsiteLangText("{key}", "ja")')
            english = self.run_node(f'dlsiteLangText("{key}", "en")')
            self.assertTrue(japanese and english and japanese != english, key)
        self.assertEqual(
            self.run_node('dlsiteLangText("tracking", "ja", 20)'), "観測中 20作品"
        )
        self.assertEqual(
            self.run_node('dlsiteLangText("tracking", "en", 20)'), "TRACKING 20 WORKS"
        )

    def test_unknown_language_falls_back_to_japanese(self):
        self.assertEqual(
            self.run_node('dlsiteLangText("empty", "xx")'),
            "この条件に一致する作品はありません。",
        )

    def test_dashboard_loads_title_en_and_has_toggle(self):
        app = Path("docs/app.js").read_text(encoding="utf-8")
        self.assertIn('fetch("data/dlsite/title_en.json"', app)
        self.assertIn('el("dlsiteLangToggle")', app)
        index = Path("docs/index.html").read_text(encoding="utf-8")
        self.assertIn('id="dlsiteLangToggle"', index)
        self.assertIn('id="dlsiteIntroText"', index)
        self.assertIn('id="dlsiteIntroNote"', index)
        style = Path("docs/style.css").read_text(encoding="utf-8")
        self.assertIn(".lang-toggle", style)


if __name__ == "__main__":
    unittest.main()
