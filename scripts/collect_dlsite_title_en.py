#!/usr/bin/env python3
"""DLsite英語タイトル（title_en）対応表の収集スクリプト。

ENG一覧（`?locale=en_US` 付き）をページ送りで走査し、product_id → 英語タイトル
の対応表 `data/dlsite/title_en.json` を作る。英語タイトルが無い作品は一覧でも
日本語表示のままなので、対応表には英語タイトルが確認できた作品だけを載せ、
表示時は `title_en ?? title` で日本語へフォールバックする（準備メモ §7）。

取得ルート（2026-12-01 実証済み）:
- 1ページ目: /maniax/fsr/=/work_category/doujin/options/ENG/?locale=en_US
- Nページ目: /maniax/fsr/=/work_category/doujin/options/ENG/per_page/30/page/N/?locale=en_US
- 一覧の各作品は <li data-list_item_product_id="RJ..."> 内の
  <thumb-with-ng-filter-block ... alt="表示タイトル [サークル名]"> に載る。
  alt は英語タイトルがあれば英語、無ければ日本語のまま。
- 作品ページの <title>／og:title は locale 付きでも日本語固定のため使わない。

運用:
- Crawl-delay 10秒を守る（--delay、既定10秒）。年齢確認の回避はしない。
- 既定の対象は data/dlsite/current.json の TOP20。対象が全件見つかった時点で
  早期終了する。全451ページの走査は約75分かかるため、1ランでは --max-pages
  で区切り、--resume で次回に続きから再開する（next_page を出力に記録）。
- title_en の判定: alt から末尾の ` [サークル名]` を除いた表示タイトルが
  日本語タイトルと一致すれば英語タイトル無し（null）。異なり、かつ日本語の
  文字（ひらがな／カタカナ／漢字）を含まなければ英語タイトルとして採用する。
  異なるが日本語を含む場合は日本語タイトルの変更の可能性があるため採用しない。
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

USER_AGENT = "RankIdle-DLsite-Probe/0.1"
BASE_URL = "https://www.dlsite.com"
ENG_LIST_PATH = "/maniax/fsr/=/work_category/doujin/options/ENG/"
TOTAL_PAGES = 451
PER_PAGE = 30
JST = ZoneInfo("Asia/Tokyo")

# <li data-list_item_product_id="RJ..."> ... <thumb-with-ng-filter-block ... alt="...">
ITEM_RE = re.compile(
    r'<li\s+data-list_item_product_id="(RJ\d+)"[^>]*>'
    r'.*?<thumb-with-ng-filter-block[^>]*alt="([^"]*)"',
    re.S,
)
LANG_RE = re.compile(r'<html[^>]*lang="([^"]+)"')
CIRCLE_SUFFIX_RE = re.compile(r"\s\[[^\[\]]+\]\s*$")
JAPANESE_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff\u4e00-\u9fff\uff00-\uffef]")


def page_url(page: int) -> str:
    """ENG一覧の英語表示URL。1ページ目は短形式、2ページ目以降は per_page/30/page/N/ 付き。"""
    if page <= 1:
        return BASE_URL + ENG_LIST_PATH + "?locale=en_US"
    return BASE_URL + ENG_LIST_PATH + f"per_page/{PER_PAGE}/page/{page}/?locale=en_US"


def strip_circle_suffix(display_title: str) -> str:
    """表示タイトル末尾の ` [サークル名]` を除く。"""
    return CIRCLE_SUFFIX_RE.sub("", display_title).strip()


def contains_japanese(text: str) -> bool:
    """ひらがな／カタカナ／漢字／全角文字を含むか。"""
    return bool(JAPANESE_RE.search(text))


def parse_page(body: str) -> dict[str, str]:
    """ENG一覧ページのHTMLから {product_id: 表示タイトル} を抽出する。

    alt は HTML エンティティを含むため unescape し、末尾のサークル名を除く。
    英語ページでない（html lang が en-US でない）場合は空を返す。
    """
    lang = LANG_RE.search(body)
    if not lang or lang.group(1).lower() != "en-us":
        return {}
    items: dict[str, str] = {}
    for product_id, alt in ITEM_RE.findall(body):
        title = strip_circle_suffix(html_lib.unescape(alt))
        if title and product_id not in items:
            items[product_id] = title
    return items


def decide_title_en(display_title: str, title_ja: str | None) -> str | None:
    """表示タイトルと日本語タイトルから title_en を決める。

    日本語タイトルが不明な場合は、日本語文字を含まない表示タイトルのみ採用する。
    """
    if title_ja is not None and display_title == title_ja:
        return None
    if contains_japanese(display_title):
        return None
    return display_title


def fetch_page(page: int, delay: float) -> str:
    """ENG一覧の1ページを取得する。HTTPエラー時は例外を送出する。"""
    req = urllib.request.Request(page_url(page), headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"page {page}: HTTP {exc.code} ({page_url(page)})") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"page {page}: {exc.reason} ({page_url(page)})") from exc


def load_targets(targets_path: Path) -> dict[str, str]:
    """対象一覧を読む。data/dlsite/current.json 形式（items[].product_id/title）。"""
    payload = json.loads(targets_path.read_text(encoding="utf-8"))
    items = payload.get("items", []) if isinstance(payload, dict) else payload
    targets: dict[str, str] = {}
    for item in items:
        product_id = item.get("product_id")
        title = item.get("title")
        if isinstance(product_id, str) and product_id:
            targets[product_id] = title if isinstance(title, str) else None
    return targets


def load_existing(output_path: Path) -> dict:
    """前回の出力を読む。無ければ空の土台を返す。"""
    if not output_path.exists():
        return {"titles": {}, "targets": {}, "pages_scanned": [], "next_page": 1}
    payload = json.loads(output_path.read_text(encoding="utf-8"))
    payload.setdefault("titles", {})
    payload.setdefault("targets", {})
    payload.setdefault("pages_scanned", [])
    payload.setdefault("next_page", 1)
    return payload


def merge_page(state: dict, page: int, items: dict[str, str],
               targets: dict[str, str]) -> dict:
    """1ページ分の抽出結果を state へ反映し、対象の title_en 判定も更新する。"""
    state["titles"] = dict(state.get("titles", {}))
    state["targets"] = dict(state.get("targets", {}))
    for product_id, display_title in items.items():
        title_ja = targets.get(product_id)
        title_en = decide_title_en(display_title, title_ja)
        if title_en is not None:
            state["titles"][product_id] = title_en
        if product_id in targets:
            state["targets"][product_id] = {
                "title_ja": title_ja,
                "title_en": title_en,
                "displayed_title": display_title,
                "page": page,
            }
    if page not in state["pages_scanned"]:
        state["pages_scanned"].append(page)
    state["pages_scanned"] = sorted(state["pages_scanned"])
    state["next_page"] = page + 1
    return state


def all_targets_found(state: dict, targets: dict[str, str]) -> bool:
    """対象が全件見つかったか（title_en の有無は問わず、表示タイトル確認済みか）。"""
    found = set(state.get("targets", {}))
    return bool(targets) and set(targets) <= found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--targets", type=Path, default=Path("data/dlsite/current.json"),
                        help="対象一覧（既定: data/dlsite/current.json）")
    parser.add_argument("--output", type=Path, default=Path("data/dlsite/title_en.json"),
                        help="出力先（既定: data/dlsite/title_en.json）")
    parser.add_argument("--max-pages", type=int, default=10,
                        help="この実行で走査する最大ページ数（既定: 10）")
    parser.add_argument("--delay", type=float, default=10.0,
                        help="ページ間の待ち秒数（既定: 10、Crawl-delay 遵守）")
    parser.add_argument("--resume", action="store_true",
                        help="既存の出力を引き継ぎ next_page から再開する")
    parser.add_argument("--start-page", type=int, default=1,
                        help="開始ページ（既定: 1。--resume 時は出力の next_page が優先）")
    args = parser.parse_args(argv)

    root = Path(__file__).resolve().parents[1]
    targets_path = args.targets if args.targets.is_absolute() else root / args.targets
    output_path = args.output if args.output.is_absolute() else root / args.output
    targets = load_targets(targets_path)
    state = load_existing(output_path) if args.resume else {
        "titles": {}, "targets": {}, "pages_scanned": [], "next_page": 1,
    }
    page = state["next_page"] if args.resume else args.start_page
    scanned = 0
    while scanned < args.max_pages and page <= TOTAL_PAGES:
        if all_targets_found(state, targets):
            print(f"targets all found ({len(targets)}件); stop before page {page}")
            break
        try:
            body = fetch_page(page, args.delay)
        except RuntimeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            break
        items = parse_page(body)
        if not items:
            print(f"page {page}: no items parsed (not en-US or empty); stop", file=sys.stderr)
            break
        merge_page(state, page, items, targets)
        found = len(state["targets"])
        print(f"page {page}: {len(items)}件抽出（対象 {found}/{len(targets)}件確認）")
        scanned += 1
        page += 1
        if scanned < args.max_pages and page <= TOTAL_PAGES \
                and not all_targets_found(state, targets):
            time.sleep(args.delay)
    state["updated_at"] = datetime.now(JST).isoformat(timespec="seconds")
    state["source"] = "ENG一覧 (?locale=en_US)"
    state["total_pages"] = TOTAL_PAGES
    state["complete"] = all_targets_found(state, targets) or page > TOTAL_PAGES
    state["targets_found"] = len(state["targets"])
    state["targets_total"] = len(targets)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {output_path} (pages_scanned={state['pages_scanned']}, "
          f"next_page={state['next_page']}, titles={len(state['titles'])}件, "
          f"targets {state['targets_found']}/{state['targets_total']}件, "
          f"complete={state['complete']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
