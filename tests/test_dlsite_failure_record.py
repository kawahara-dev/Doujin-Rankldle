import json
from datetime import datetime
from zoneinfo import ZoneInfo

from src.dlsite_collector import collect
from src.providers import dlsite_ranking
from src.providers.dlsite_ranking import DLsiteRankingProvider
from tests.test_dlsite_ranking import ranking_html

NOW = datetime(2026, 12, 25, 9, 45, tzinfo=ZoneInfo("Asia/Tokyo"))
URL = "https://www.dlsite.com/maniax/ranking"


def run(monkeypatch, tmp_path, html, now=NOW, status=200, url=URL):
    access = {"http_status": status, "final_url": url, "response_size": len(html)}
    monkeypatch.setattr(dlsite_ranking, "fetch", lambda *_: (access, html))
    return collect(DLsiteRankingProvider(), now, tmp_path / "data", tmp_path / "docs")


def test_failure_records_reason_without_touching_last_success(monkeypatch, tmp_path):
    ok = run(monkeypatch, tmp_path, ranking_html())
    html = "<title> Just a\n moment </title>"
    run(monkeypatch, tmp_path, html, NOW.replace(hour=15), url=URL + "?token=secret#x")
    bad = run(monkeypatch, tmp_path, html, NOW.replace(hour=16), url=URL + "?token=secret#x")
    assert bad["last_success"] == ok["last_success"] < bad["last_run"]
    assert bad["consecutive_failures"] == 2
    assert bad["last_failure"] == {
        "at": bad["last_run"], "error": "insufficient ranking items: 0 (minimum 10)", "http_status": 200,
        "final_url": URL, "response_size": len(html), "page_title": "Just a moment",
        "items_detected": 0, "items_ranked": 0}
    assert json.loads((tmp_path / "docs" / "status.json").read_text(encoding="utf-8")) == bad


def test_missing_rank_is_distinguishable_from_missing_items(monkeypatch, tmp_path):
    html = ranking_html().replace("data-rank", "data-x")
    failure = run(monkeypatch, tmp_path, html)["last_failure"]
    assert (failure["items_detected"], failure["items_ranked"]) == (20, 0)


def test_recovery_resets_counter_and_keeps_last_failure(monkeypatch, tmp_path):
    bad = run(monkeypatch, tmp_path, "denied", status=403)
    ok = run(monkeypatch, tmp_path, ranking_html(), NOW.replace(hour=15))
    assert ok["last_error"] is None and ok["consecutive_failures"] == 0
    assert ok["last_success"] == ok["last_run"]
    assert ok["last_failure"] == bad["last_failure"]
