// RankIdle K1: ダッシュボードのリンク操作イベント計測 Worker
//
// 役割: ダッシュボード（docs/app.js）から送られる「訪問（view）」と
// 「作品リンク操作（click）」のイベントを受け取り、KV に保存し、
// 日次の集計（/stats）を返す。設計の前提と集計の定義は
// workers/events/README.md を参照。
//
// 個人を特定する情報は保存しない:
// - IP アドレス、User-Agent、referrer の生値は一切記録しない
//   （流入元は区分カテゴリのみをクライアント側で判定して送る）。
// - セッション ID は重複除去のためだけに使い、保存時はハッシュ化する。
//
// 注意（2026-12-05 精査でのチャッピー指摘）: ブラウザ側イベントにも
// 欠測・自動操作（ボット等）はあり得るため、本計測と DMM 側の計上件数
// との差をそのままボット件数には換算できない。あくまで傾向を見る
// ための計測であり、DMM 集計と「並べて見る」用途にとどめる。

const SECTIONS = new Set(["spotlight", "rising", "ranking", "sale_watch"]);
const STORES = new Set(["fanza", "dlsite"]);
const REF_CATEGORIES = new Set([
  "direct",
  "bluesky",
  "note",
  "search",
  "internal",
  "external",
  "unknown",
]);
const ITEM_ID_PATTERN = /^[A-Za-z0-9_-]{1,64}$/;
const SESSION_PATTERN = /^[A-Za-z0-9-]{8,64}$/;
const RETENTION_SECONDS = 90 * 24 * 60 * 60; // 90日

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type",
};

function jstDay(date = new Date()) {
  // JST (UTC+9) の YYYY-MM-DD を返す
  const jst = new Date(date.getTime() + 9 * 60 * 60 * 1000);
  const y = jst.getUTCFullYear();
  const m = String(jst.getUTCMonth() + 1).padStart(2, "0");
  const d = String(jst.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function hashSession(session) {
  // 重複除去専用の簡易ハッシュ（FNV-1a）。元の ID は保存しない。
  let hash = 0x811c9dc5;
  for (let i = 0; i < session.length; i += 1) {
    hash ^= session.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193) >>> 0;
  }
  return hash.toString(16).padStart(8, "0");
}

function validateEvent(body) {
  if (!body || typeof body !== "object") return null;
  const type = body.type;
  if (type !== "view" && type !== "click") return null;
  const ref = REF_CATEGORIES.has(body.ref) ? body.ref : "unknown";
  const base = { type, ref };
  if (typeof body.session === "string" && SESSION_PATTERN.test(body.session)) {
    base.session = hashSession(body.session);
  }
  if (type === "view") return base;
  // click は作品 ID と表示枠が必須
  if (typeof body.item_id !== "string" || !ITEM_ID_PATTERN.test(body.item_id)) return null;
  if (!SECTIONS.has(body.section)) return null;
  base.item_id = body.item_id;
  base.section = body.section;
  base.store = STORES.has(body.store) ? body.store : "fanza";
  return base;
}

async function handleEvent(request, env) {
  let body;
  try {
    body = await request.json();
  } catch (_) {
    return new Response("invalid json", { status: 400, headers: CORS_HEADERS });
  }
  const event = validateEvent(body);
  if (!event) {
    return new Response("invalid event", { status: 400, headers: CORS_HEADERS });
  }
  const now = new Date();
  const day = jstDay(now);
  const rand = Math.random().toString(36).slice(2, 10);
  const key = `e:${day}:${now.getTime()}:${rand}`;
  const record = { t: now.toISOString(), ...event };
  await env.EVENTS.put(key, JSON.stringify(record), {
    expirationTtl: RETENTION_SECONDS,
  });
  return new Response(null, { status: 204, headers: CORS_HEADERS });
}

async function handleStats(request, env) {
  const url = new URL(request.url);
  const dayParam = url.searchParams.get("day");
  const day = /^\d{4}-\d{2}-\d{2}$/.test(dayParam || "") ? dayParam : jstDay();
  const prefix = `e:${day}:`;
  const records = [];
  let cursor;
  // 1日あたりのイベント数は小規模前提。安全のため最大20ページで打ち切る。
  for (let page = 0; page < 20; page += 1) {
    const list = await env.EVENTS.list({ prefix, cursor, limit: 1000 });
    for (const entry of list.keys) {
      const raw = await env.EVENTS.get(entry.name);
      if (!raw) continue;
      try {
        records.push(JSON.parse(raw));
      } catch (_) {
        // 壊れたレコードは集計から除外する
      }
    }
    if (list.list_complete) break;
    cursor = list.cursor;
  }

  const stats = {
    day,
    views: 0,
    clicks_total: 0,
    clicks_unique: 0,
    by_section: {},
    by_store: {},
    by_ref: {},
    note: "ブラウザ側イベントには欠測・自動操作があり得るため、DMM集計との差はボット件数ではない（2026-12-05精査）。",
  };
  const uniquePairs = new Set();
  for (const record of records) {
    if (record.type === "view") {
      stats.views += 1;
      stats.by_ref[record.ref] = (stats.by_ref[record.ref] || 0) + 1;
      continue;
    }
    if (record.type !== "click") continue;
    stats.clicks_total += 1;
    const pair = `${record.session || "nosession"}:${record.item_id}`;
    if (!uniquePairs.has(pair)) {
      uniquePairs.add(pair);
      stats.clicks_unique += 1;
    }
    const section = stats.by_section[record.section] || { total: 0 };
    section.total += 1;
    stats.by_section[record.section] = section;
    stats.by_store[record.store] = (stats.by_store[record.store] || 0) + 1;
  }
  // 表示枠ごとのユニーク数も併記する
  const sectionPairs = {};
  for (const record of records) {
    if (record.type !== "click") continue;
    const set = sectionPairs[record.section] || new Set();
    set.add(`${record.session || "nosession"}:${record.item_id}`);
    sectionPairs[record.section] = set;
  }
  for (const [section, set] of Object.entries(sectionPairs)) {
    stats.by_section[section].unique = set.size;
  }
  // 訪問あたりの作品リンク操作率（K1 の判定指標）
  stats.click_rate_total = stats.views > 0 ? stats.clicks_total / stats.views : null;
  stats.click_rate_unique = stats.views > 0 ? stats.clicks_unique / stats.views : null;
  return new Response(JSON.stringify(stats, null, 2), {
    headers: { "Content-Type": "application/json; charset=utf-8", ...CORS_HEADERS },
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: CORS_HEADERS });
    }
    if (request.method === "POST" && url.pathname === "/event") {
      return handleEvent(request, env);
    }
    if (request.method === "GET" && url.pathname === "/stats") {
      return handleStats(request, env);
    }
    if (request.method === "GET" && url.pathname === "/") {
      return new Response("rankidle-events: POST /event, GET /stats?day=YYYY-MM-DD", {
        headers: { "Content-Type": "text/plain; charset=utf-8" },
      });
    }
    return new Response("not found", { status: 404, headers: CORS_HEADERS });
  },
};
