"""scripts/collect_dlsite_title_en.py のテスト（ネットワーク不使用）。"""

import json
from pathlib import Path

from scripts.collect_dlsite_title_en import (
    all_targets_found,
    contains_japanese,
    decide_title_en,
    load_targets,
    merge_page,
    page_url,
    parse_page,
    strip_circle_suffix,
)


def eng_list_page(rows: str) -> str:
    return (
        '<html lang="en-US"><head><title>English Works Search results | DLsite</title></head>'
        '<body><div id="search_result_list"><ul id="search_result_img_box" class="n_worklist">'
        + rows
        + "</ul></div></body></html>"
    )


def row(product_id: str, alt: str) -> str:
    return (
        f'<li data-list_item_product_id="{product_id}" class="search_result_img_box_inner">'
        '<dl class="work_img_main"><dt class="search_img work_thumb">'
        '<div class="work_thumb_inner"><thumb-with-ng-filter-block '
        f'ref="popup_img" link="https://www.dlsite.com/maniax/work/=/product_id/{product_id}.html" '
        f':thumb-candidates="[]" alt="{alt}"></thumb-with-ng-filter-block>'
        "</div></dt></dl></li>"
    )


def test_page_url_first_page_uses_short_form():
    assert page_url(1) == (
        "https://www.dlsite.com/maniax/fsr/=/work_category/doujin/options/ENG/?locale=en_US"
    )


def test_page_url_later_pages_insert_per_page_and_page():
    assert page_url(2) == (
        "https://www.dlsite.com/maniax/fsr/=/work_category/doujin/options/ENG/"
        "per_page/30/page/2/?locale=en_US"
    )
    assert page_url(451).endswith("per_page/30/page/451/?locale=en_US")


def test_parse_page_extracts_display_titles_and_unescapes_entities():
    body = eng_list_page(
        row("RJ01609862", "Summer Witches! ~Midsummer Country Life with Two Witches~ [oginomesoft]")
        + row("RJ01741196", "Personality Excretion Simulator ~A Haughty Scientist&#039;s Defeat and Climax Hell Show~ [Burarakku]")
        + row("RJ01733143", "Furina &amp; Hu Tao&#039;s Conception Journal [toxtutokoStarou]")
    )
    items = parse_page(body)
    assert items["RJ01609862"] == "Summer Witches! ~Midsummer Country Life with Two Witches~"
    assert items["RJ01741196"] == (
        "Personality Excretion Simulator ~A Haughty Scientist's Defeat and Climax Hell Show~"
    )
    assert items["RJ01733143"] == "Furina & Hu Tao's Conception Journal"


def test_parse_page_ignores_non_english_pages():
    body = eng_list_page(row("RJ01609862", "Summer Witches! [oginomesoft]")).replace(
        'lang="en-US"', 'lang="ja-JP"'
    )
    assert parse_page(body) == {}


def test_parse_page_ignores_malformed_html():
    assert parse_page("<li><a href='/not-a-product'>broken") == {}
    assert parse_page("") == {}


def test_strip_circle_suffix():
    assert strip_circle_suffix("Summer Witches! [oginomesoft]") == "Summer Witches!"
    assert strip_circle_suffix("The Ravished Dark Elf [azcat]") == "The Ravished Dark Elf"
    assert strip_circle_suffix("タイトル") == "タイトル"


def test_contains_japanese():
    assert contains_japanese("淫祠屋敷 ~艶なる祟りの供物~")
    assert contains_japanese("エロ力で生意気なギャルディーラーを分からせろ！！")
    assert not contains_japanese("Summer Witches! ~Midsummer Country Life~")
    assert not contains_japanese("GAL's Naughty Room")


def test_decide_title_en():
    # 英語タイトルあり：日本語と異なり日本語文字を含まない
    assert decide_title_en(
        "Summer Witches! ~Midsummer Country Life with Two Witches~",
        "なつまじょ！ -二人の魔女と真夏の田舎生活-",
    ) == "Summer Witches! ~Midsummer Country Life with Two Witches~"
    # 英語タイトルなし：表示が日本語タイトルと一致
    assert decide_title_en("淫祠屋敷 ~艶なる祟りの供物~", "淫祠屋敷 ~艶なる祟りの供物~") is None
    # 日本語タイトルと異なるが日本語を含む：タイトル変更の可能性のため採用しない
    assert decide_title_en("淫祠屋敷 ~艶なる祟りの供物~ 改", "淫祠屋敷 ~艶なる祟りの供物~") is None
    # 日本語タイトル不明：日本語文字を含まなければ採用
    assert decide_title_en("The Ravished Dark Elf", None) == "The Ravished Dark Elf"
    assert decide_title_en("淫祠屋敷", None) is None


def test_merge_page_records_targets_and_english_titles_only():
    state = {"titles": {}, "targets": {}, "pages_scanned": [], "next_page": 1}
    items = {
        "RJ01609862": "Summer Witches! ~Midsummer Country Life with Two Witches~",
        "RJ01751739": "淫祠屋敷 ~艶なる祟りの供物~",
    }
    targets = {
        "RJ01609862": "なつまじょ！ -二人の魔女と真夏の田舎生活-",
        "RJ01751739": "淫祠屋敷 ~艶なる祟りの供物~",
    }
    merge_page(state, 1, items, targets)
    assert state["titles"] == {
        "RJ01609862": "Summer Witches! ~Midsummer Country Life with Two Witches~",
    }
    assert state["targets"]["RJ01609862"]["title_en"] == (
        "Summer Witches! ~Midsummer Country Life with Two Witches~"
    )
    assert state["targets"]["RJ01751739"]["title_en"] is None
    assert state["targets"]["RJ01751739"]["page"] == 1
    assert state["pages_scanned"] == [1]
    assert state["next_page"] == 2


def test_all_targets_found_requires_every_target_seen():
    targets = {"RJ00000001": "A", "RJ00000002": "B"}
    assert not all_targets_found({"targets": {"RJ00000001": {}}}, targets)
    assert all_targets_found(
        {"targets": {"RJ00000001": {}, "RJ00000002": {}}}, targets)
    assert not all_targets_found({"targets": {}}, targets)
    assert not all_targets_found({"targets": {}}, {})


def test_load_targets_reads_current_json(tmp_path: Path):
    payload = {
        "items": [
            {"product_id": "RJ00000001", "title": "タイトル1"},
            {"product_id": "RJ00000002", "title": "Title 2"},
            {"title": "no id"},
        ]
    }
    path = tmp_path / "current.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert load_targets(path) == {"RJ00000001": "タイトル1", "RJ00000002": "Title 2"}
