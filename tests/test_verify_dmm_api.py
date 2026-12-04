import json
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from src.inspect_dmm_floors import normalize_floors, run as inspect_floors
from src.providers.fanza_api import (
    DOUJIN_FLOOR,
    DOUJIN_SERVICE,
    DmmApiRequestError,
    FanzaApiProvider,
    normalize_items,
    request_json,
)
from src.verify_dmm_api import classify, compare, item_key, load_manual, run


def items(keys):
    return [{"rank": rank, "id": key, "key": key, "title": key, "price": 1, "url": "", "affiliate_url": "", "image_url": "", "service": DOUJIN_SERVICE, "floor": DOUJIN_FLOOR} for rank, key in enumerate(keys, 1)]


class StubProvider:
    def __init__(self, result): self.result = result
    def fetch(self): return self.result


class VerifyDmmApiTests(unittest.TestCase):
    def test_normalization_and_content_id_key(self):
        result = normalize_items([{"content_id": "d_1", "title": "作品", "prices": {"price": "1,200"}, "URL": "normal", "affiliateURL": "affiliate", "imageURL": {"large": "image"}}], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)
        self.assertEqual(result[0], {"rank": 1, "id": "d_1", "key": "d_1", "title": "作品", "price": 1200, "regular_price": None, "discount_rate": None, "on_sale": False, "campaign": None, "sale_end_raw": None, "sale_end": None, "review_count": None, "review_average": None, "genres": [], "circle": None, "release_date": None, "url": "normal", "affiliate_url": "affiliate", "image_url": "image", "sample_image_urls": [], "content_type": None, "service": "doujin", "floor": "digital_doujin"})
        self.assertEqual(item_key({"content_id": "d_2"}), "d_2")

    def test_sample_image_urls_prefer_small_and_cap_at_three(self):
        raw = {"content_id": "d_1", "prices": {"price": "1,000"},
               "sampleImageURL": {"sample_s": {"image": [" s1 ", "s2", "s1", "s3", "s4"]},
                                  "sample_l": {"image": ["L1", "L2"]}}}
        item = normalize_items([raw], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
        self.assertEqual(item["sample_image_urls"], ["s1", "s2", "s3"])

    def test_sample_image_urls_fall_back_to_large_and_missing_is_safe(self):
        large_only = normalize_items([{"content_id": "a", "prices": {"price": "1,000"},
                                       "sampleImageURL": {"sample_l": {"image": ["L1", "L2"]}}}], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
        self.assertEqual(large_only["sample_image_urls"], ["L1", "L2"])
        missing = normalize_items([{"content_id": "b", "prices": {"price": "1,000"}}], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
        self.assertEqual(missing["sample_image_urls"], [])
        malformed = normalize_items([{"content_id": "c", "prices": {"price": "1,000"},
                                      "sampleImageURL": {"sample_s": {"image": "not-a-list"},
                                                         "sample_l": {"image": [42, None, "  "]}}}], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
        self.assertEqual(malformed["sample_image_urls"], [])
        wrong_type = normalize_items([{"content_id": "d", "prices": {"price": "1,000"},
                                       "sampleImageURL": "https://example.invalid/s.jpg"}], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
        self.assertEqual(wrong_type["sample_image_urls"], [])

    def test_content_type_comes_from_image_url_segment(self):
        cases = [
            ("https://doujin-assets.dmm.co.jp/digital/comic/d_1/d_1pl.jpg", "comic"),
            ("https://doujin-assets.dmm.co.jp/digital/game/d_2/d_2pl.jpg", "game"),
            ("https://doujin-assets.dmm.co.jp/digital/cg/d_3/d_3pl.jpg", "cg"),
            ("https://example.invalid/other/d_4.jpg", None),
            ("", None),
        ]
        for url, expected in cases:
            with self.subTest(url=url):
                item = normalize_items([{"content_id": "d_1", "prices": {"price": "1,000"}, "imageURL": {"large": url}}], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
                self.assertEqual(item["content_type"], expected)

    def test_list_price_marks_sale_and_discount_rate(self):
        raw = {"content_id": "d_1", "title": "作品", "prices": {"price": "2,200", "list_price": "4,400"},
               "campaign": {"title": "セール", "date_begin": "2026-11-01", "date_end": "2026-11-30"}}
        item = normalize_items([raw], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
        self.assertEqual(item["regular_price"], 4400)
        self.assertEqual(item["discount_rate"], 50)
        self.assertTrue(item["on_sale"])
        self.assertEqual(item["campaign"], {"title": "セール", "date_begin": "2026-11-01", "date_end": "2026-11-30"})
        self.assertEqual(item["sale_end_raw"], "2026-11-30")
        self.assertEqual(item["sale_end"], "2026-11-30")

    def test_list_price_missing_or_equal_is_not_a_sale(self):
        missing = normalize_items([{"content_id": "a", "prices": {"price": "1,000"}}], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
        self.assertIsNone(missing["regular_price"])
        self.assertIsNone(missing["discount_rate"])
        self.assertFalse(missing["on_sale"])
        equal = normalize_items([{"content_id": "b", "prices": {"price": "1,000", "list_price": "1,000"},
                                  "campaign": {"title": "C", "date_end": "2026-11-30"}}], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
        self.assertEqual(equal["regular_price"], 1000)
        self.assertIsNone(equal["discount_rate"])
        self.assertFalse(equal["on_sale"])
        # The campaign is kept for reference, but without a discount it does
        # not bound a sale.
        self.assertEqual(equal["campaign"], {"title": "C", "date_begin": None, "date_end": "2026-11-30"})
        self.assertIsNone(equal["sale_end_raw"])
        self.assertIsNone(equal["sale_end"])

    def test_review_count_and_average_are_collected(self):
        raw = {"content_id": "d_1", "prices": {"price": "1,000"},
               "review": {"count": 128, "average": "4.5"}}
        item = normalize_items([raw], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
        self.assertEqual(item["review_count"], 128)
        self.assertEqual(item["review_average"], 4.5)
        stringy = normalize_items([{"content_id": "d_2", "review": {"count": "42", "average": "3"}}], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
        self.assertEqual(stringy["review_count"], 42)
        self.assertEqual(stringy["review_average"], 3.0)

    def test_review_missing_or_malformed_is_safe(self):
        missing = normalize_items([{"content_id": "a", "prices": {"price": "1,000"}}], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
        self.assertIsNone(missing["review_count"])
        self.assertIsNone(missing["review_average"])
        malformed = normalize_items([{"content_id": "b", "review": {"count": "many", "average": "good"}}], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
        self.assertIsNone(malformed["review_count"])
        self.assertIsNone(malformed["review_average"])
        out_of_range = normalize_items([{"content_id": "c", "review": {"count": -3, "average": "6.0"}}], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
        self.assertIsNone(out_of_range["review_count"])
        self.assertIsNone(out_of_range["review_average"])
        blank = normalize_items([{"content_id": "d", "review": {"count": "", "average": " "}}], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
        self.assertIsNone(blank["review_count"])
        self.assertIsNone(blank["review_average"])

    def test_malformed_list_price_and_campaign_are_safe(self):
        raw = {"content_id": "d_1", "prices": {"price": "1,000", "list_price": "free"},
               "campaign": {"title": "  ", "date_end": "not a date"}}
        item = normalize_items([raw], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)[0]
        self.assertIsNone(item["regular_price"])
        self.assertFalse(item["on_sale"])
        self.assertIsNone(item["campaign"])
        self.assertIsNone(item["sale_end_raw"])
        self.assertIsNone(item["sale_end"])

    def test_optional_metadata_normalization(self):
        raw={"content_id":"d_1","date":"2026-08-27T12:30:00+09:00","iteminfo":{"genre":[{"id":"2","name":" 人妻 "},{"id":"1","name":"巨乳"},{"id":"2","name":"人妻"},{"id":"x","name":""}],"circle":{"id":"c1","name":" Circle "}}}
        item=normalize_items([raw],service=DOUJIN_SERVICE,floor=DOUJIN_FLOOR)[0]
        self.assertEqual(item["genres"],[{"id":"2","name":"人妻"},{"id":"1","name":"巨乳"}])
        self.assertEqual(item["circle"],{"id":"c1","name":"Circle"})
        self.assertEqual(item["release_date"],"2026-08-27")

    def test_circle_falls_back_to_maker_list(self):
        raw={"content_id":"d_1","iteminfo":{"maker":[{"id":"m1","name":" Maker Circle "},{"id":"m2","name":"Second"}]}}
        item=normalize_items([raw],service=DOUJIN_SERVICE,floor=DOUJIN_FLOOR)[0]
        self.assertEqual(item["circle"],{"id":"m1","name":"Maker Circle"})

    def test_circle_key_takes_precedence_over_maker(self):
        raw={"content_id":"d_1","iteminfo":{"circle":{"id":"c1","name":"Circle"},"maker":[{"id":"m1","name":"Maker"}]}}
        item=normalize_items([raw],service=DOUJIN_SERVICE,floor=DOUJIN_FLOOR)[0]
        self.assertEqual(item["circle"],{"id":"c1","name":"Circle"})

    def test_maker_dict_and_blank_maker_are_safe(self):
        raw=[{"content_id":"a","iteminfo":{"maker":{"id":"m9","name":" Dict Maker "}}},{"content_id":"b","iteminfo":{"maker":[{"name":""}]}}]
        items=normalize_items(raw,service=DOUJIN_SERVICE,floor=DOUJIN_FLOOR)
        self.assertEqual(items[0]["circle"],{"id":"m9","name":"Dict Maker"})
        self.assertIsNone(items[1]["circle"])

    def test_missing_and_malformed_metadata_are_safe(self):
        raw=[{"content_id":"a","date":"next Thursday"},{"content_id":"b","date":"","iteminfo":{"genre":{},"circle":{"name":""}}}]
        items=normalize_items(raw,service=DOUJIN_SERVICE,floor=DOUJIN_FLOOR)
        self.assertTrue(all(x["genres"] == [] and x["circle"] is None and x["release_date"] is None for x in items))

    def test_overlap_exact_and_average(self):
        result = compare(items(["a", "b", "c", "d"]), items(["a", "c", "b", "x"]))
        self.assertEqual(result, {"matched_products": 3, "overlap_rate": 75.0, "exact_rank_matches": 1, "exact_rank_rate": 25.0, "average_rank_difference": 0.67})

    def test_classifications(self):
        high = {"overlap_rate": 85, "average_rank_difference": 1}
        medium = {"overlap_rate": 65, "average_rank_difference": 4}
        low = {"overlap_rate": 40, "average_rank_difference": 8}
        self.assertEqual(classify(high, medium)["likely_match"], "1h")
        self.assertEqual(classify(medium, high)["likely_match"], "24h")
        self.assertEqual(classify(low, low)["likely_match"], "neither")
        self.assertEqual(classify(high, {"overlap_rate": 80, "average_rank_difference": 1.5})["likely_match"], "uncertain")

    def test_empty_api_response(self):
        with self.assertRaisesRegex(RuntimeError, "no items"):
            normalize_items([], service=DOUJIN_SERVICE, floor=DOUJIN_FLOOR)

    def test_missing_manual_current(self):
        with self.assertRaises(FileNotFoundError): load_manual(Path("does-not-exist"))

    def test_missing_secrets(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(RuntimeError, "required"):
            FanzaApiProvider().fetch()

    def test_http_400_includes_body_but_redacts_credentials(self):
        api_id = "secret-api-id"
        affiliate_id = "secret-affiliate-id"
        body = json.dumps(
            {
                "request": {"api_id": api_id, "affiliate_id": affiliate_id},
                "result": {"message": "floor parameter is invalid", "errors": [{"code": "BAD_FLOOR"}]},
                "message": f"rejected {api_id}",
            }
        ).encode()
        error = HTTPError("https://example.invalid/?api_id=secret-api-id", 400, "Bad Request", {}, BytesIO(body))
        with patch("src.providers.fanza_api.urlopen", side_effect=error):
            with self.assertRaises(DmmApiRequestError) as raised:
                request_json("https://example.invalid", {"api_id": api_id, "affiliate_id": affiliate_id})
        message = str(raised.exception)
        self.assertIn("status: 400", message)
        self.assertIn("floor parameter is invalid", message)
        self.assertIn("BAD_FLOOR", message)
        self.assertNotIn(api_id, message)
        self.assertNotIn(affiliate_id, message)
        self.assertNotIn("https://", message)

    def test_floor_api_normalization_preserves_all_returned_floors(self):
        payload = {
            "result": {
                "site": [
                    {"code": "DMM.com", "name": "一般"},
                    {
                        "code": "FANZA",
                        "name": "FANZA",
                        "service": [
                            {
                                "code": "service-a",
                                "name": "サービスA",
                                "floor": [
                                    {"code": "floor-1", "name": "フロア1"},
                                    {"code": "floor-2", "name": "フロア2"},
                                ],
                            }
                        ],
                    },
                ]
            }
        }
        self.assertEqual(
            normalize_floors(payload),
            {
                "site": "FANZA",
                "services": [
                    {
                        "service_code": "service-a",
                        "service_name": "サービスA",
                        "floors": [
                            {"floor_code": "floor-1", "floor_name": "フロア1"},
                            {"floor_code": "floor-2", "floor_name": "フロア2"},
                        ],
                    }
                ],
            },
        )

    def test_floor_inspection_writes_only_injected_artifact(self):
        payload = {"result": {"site": [{"code": "FANZA", "service": []}]}}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "data/verify/dmm_floors.json"
            with (
                patch.dict(os.environ, {"DMM_API_ID": "api", "DMM_AFFILIATE_ID": "affiliate"}, clear=True),
                patch("src.inspect_dmm_floors.request_json", return_value=payload),
            ):
                result = inspect_floors(output=output)

            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), result)
            self.assertEqual([path for path in Path(directory).rglob("*") if path.is_file()], [output])

    def test_run_only_writes_verify_output(self):
        api = items([f"p{i}" for i in range(20)])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "data/verify/result.json"
            with patch("src.verify_dmm_api.load_manual", return_value=api):
                result = run(provider=StubProvider(api), output=output)
            self.assertTrue(output.is_file())
            self.assertEqual(json.loads(output.read_text())["mode"], "verify_dry_run")
            self.assertEqual(result["summary"]["likely_match"], "uncertain")
            self.assertEqual([p for p in Path(directory).rglob("*") if p.is_file()], [output])

    def test_run_rejects_fewer_than_twenty(self):
        with self.assertRaisesRegex(RuntimeError, "at least 20"):
            run(provider=StubProvider(items(["one"])))


if __name__ == "__main__":
    unittest.main()
