# K1: ダッシュボードのリンク操作イベント計測（設計メモ）

2026-12-09 実装。出典は精査文書 `click-growth-review-2026-12-05.md` の K1 と
`conversion-review-2026-12-09-followup.md` §5〜§6（統合推奨で「K1 部分は
E1 と並行着手可」）。たかひろの承認は「K1 だけ先に進める」（2026-12-09）。
C1（明示リンク「FANZAで見る」の追加などの UI 変更）は本実装に含めない。
リンクの見た目・文言・遷移先は従来どおり。

## 目的

ダッシュボード経由（af_id rankidle-990）のクリックが DMM 側で計上されて
いるのに、ダッシュボード側に閲覧・操作の記録がなく、「流入が減ったのか
クリック率が下がったのか」を切り分けられない問題への計測基盤。
既存の直リンク（タイトルリンク等）を維持したまま、作品リンクを開いた
操作をダッシュボード側でも記録し、DMM 集計と並べて見る。

## 構成

- 送り側: `docs/app.js` の計測ヘルパー（`trackPageView` / `trackWorkClick`）。
  `navigator.sendBeacon` を優先し、失敗時は `fetch`（keepalive）に
  フォールバックする。計測の失敗がリンク遷移や表示を妨げることはない
  （全処理を try/catch で隔離）。
- 受け側: 本ディレクトリの `worker.js`（Cloudflare Worker
  `rankidle-events`、KV バインディング `EVENTS` に保存、保持期間90日）。
- 集計: `GET /stats?day=YYYY-MM-DD`（JST の日付。省略時は当日）。

## 記録項目

- イベント種別: `view`（訪問）/ `click`（作品リンク操作）
- 時刻（サーバー側で付与）
- 作品 ID（click のみ。FANZA は `d_...`、DLsite は product_id）
- 表示枠（click のみ）: `spotlight`（1位スポットライト）/ `rising`（急上昇）/
  `ranking`（通常行）/ `sale_watch`（SALE WATCH）
- ストア区分（click のみ）: `fanza` / `dlsite`
- 流入元区分（view のみ）: referrer の生値ではなく区分のみ
  （direct / bluesky / note / search / internal / external / unknown）
- セッション ID（重複除去用。ブラウザの sessionStorage 内でのみ保持し、
  サーバーにはハッシュ化して保存）

## 記録しないもの

- IP アドレス、User-Agent、referrer の生値、その他個人を特定し得る情報。

## 集計の定義（判定指標）

- 総操作数（`clicks_total`）と、同一セッション・同一作品の重複を除いた
  ユニーク操作数（`clicks_unique`）を併記する。表示枠別も同様。
- 判定指標は「訪問あたりの作品リンク操作率」
  （`click_rate_total` / `click_rate_unique` = 操作数 ÷ 訪問数）と
  「週あたりの操作数」。DMM 側の 990 日次計上と突き合わせて読む。

## 前提・留保（重要）

ブラウザ側イベントにも欠測（計測ブロッカー、sendBeacon の失敗等）と
自動操作（ボット等）はあり得るため、**本計測と DMM 件数との差をそのまま
ボット件数には換算できない**（2026-12-05 精査でのチャッピー指摘）。
本計測は傾向と切り分けのためのものであり、単独で結論を出さない。

## デプロイ

デプロイスクリプトはリポジトリ外（運用側 hidden_files の
`deploy_rankidle_events.py`、OG 画像 Worker の `deploy_rankidle_og.py`
と同じ方式で Cloudflare REST API 経由）。手順:

1. KV 名前空間 `rankidle-events` を作成（既存なら再利用）。
2. `worker.js` をスクリプト名 `rankidle-events` でアップロード
   （バインディング `EVENTS` を KV に接続）。
3. workers.dev サブドメインを有効化し、
   `https://rankidle-events.kawahara-musiku.workers.dev/` で応答を確認。

ダッシュボード本体（GitHub Pages / Workers ミラー）の配信とは独立して
いるため、本 Worker の障害がダッシュボード表示に影響することはない
（送り側も失敗を握りつぶす）。
