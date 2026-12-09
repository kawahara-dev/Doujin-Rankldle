const HOUR = 60 * 60 * 1000;
const SCANNING_TIME = 5000;
const POLL_INTERVAL = 15000;
const SCHEDULE_UTC_HOURS = [0, 5, 13, 18];
let nextScan = null;
let knownLastRun = null;
let loading = false;
let selectedRanking = "api";
let selectedStore = "fanza";
let dlsiteData = { items: [] };
let dlsiteStatus = null;
let dlsiteAvailable = true;
let dlsiteFilter = "all";
let dlsitePriceFilter = "all";
let dlsiteTitleEn = {};
let dlsiteLang = "ja";
const DLSITE_LANG_KEY = "rankidle-dlsite-lang";
let rankingData = { "api": { items: [] }, "1h": { items: [] }, "24h": { items: [] } };
let analyticsData = { "api": { items: [] }, "1h": { items: [] }, "24h": { items: [] } };
const expandedAnalytics = { "api": new Set(), "1h": new Set(), "24h": new Set() };
const RANKING_PREVIEW = 10;
const RANKING_LIMIT = 100;
let apiExpanded = false;
let apiFilter = "all";
let apiPriceFilter = "all";
let apiGenreFilter = "all";
let weeklyGenreExpanded = false;
let dlsiteExpanded = false;
let onboardingExpanded = false;

const el = (id) => document.getElementById(id);
const pad = (number) => String(number).padStart(2, "0");
const number = (value) => Math.max(0, Number(value) || 0);

function updateCountdown() {
  if (!nextScan) return;
  const remaining = nextScan - Date.now();
  if (remaining > 0) {
    const seconds = Math.floor(remaining / 1000);
    el("countdown").textContent = `${pad(Math.floor(seconds / 3600))}:${pad(Math.floor(seconds % 3600 / 60))}:${pad(seconds % 60)}`;
    el("scanState").textContent = "SCHEDULED";
  } else if (remaining > -SCANNING_TIME) {
    el("countdown").textContent = "SCANNING...";
    el("scanState").textContent = "ACTION RUNNING";
  } else {
    el("countdown").textContent = "WAITING FOR UPDATE...";
    el("scanState").textContent = "VERIFYING STATUS.JSON";
  }
}

function nextScheduledRun(now = new Date()) {
  for (let day = 0; day < 2; day += 1) for (const hour of SCHEDULE_UTC_HOURS) {
    const candidate = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + day, hour, 17));
    if (candidate > now) return candidate.getTime();
  }
}
// Kept as pure compatibility helpers for candidate-generation tests; rendering lives in ops.js.
function candidatePriority(item) {
  return item.ranking_type === "cross" ? 5
    : item.event_type || item.ranking_type === "sale" ? 1
    : item.current_rank <= 10 && (item.previous_rank == null || item.previous_rank > 10) ? 4
    : item.rank_change >= 5 ? 3
    : item.status === "new" || item.status === "reentry" || item.previous_rank == null ? 2
    : 0;
}
function selectCandidates(candidates) {
  const isNewFormat = (item) => Object.prototype.hasOwnProperty.call(item, "comment") || String(item.text || "").includes("💬 RankIdleメモ");
  const byPostingValueAndDate = (a, b) => candidatePriority(b) - candidatePriority(a) || (Date.parse(b.generated_at || 0) || 0) - (Date.parse(a.generated_at || 0) || 0);
  const current = candidates.filter(isNewFormat).sort(byPostingValueAndDate);
  const legacy = candidates.filter((item) => !isNewFormat(item)).sort(byPostingValueAndDate);
  return current.concat(current.length < 3 ? legacy : []).slice(0, 3);
}

const SPARKLINE_WIDTH = 76;
const SPARKLINE_HEIGHT = 22;
const SPARKLINE_PAD = 2;

function sparklineGeometry(rankHistory, width = SPARKLINE_WIDTH, height = SPARKLINE_HEIGHT) {
  const history = Array.isArray(rankHistory) ? rankHistory : [];
  const ranks = history.map((rank) => {
    const value = Number(rank);
    return Number.isFinite(value) && value > 0 ? value : null;
  });
  const values = ranks.filter((rank) => rank != null);
  if (values.length < 2) return null;
  const maxRank = Math.max(...values);
  const range = Math.max(1, maxRank - 1);
  const round1 = (value) => Math.round(value * 10) / 10;
  const point = (index, rank) => {
    const x = SPARKLINE_PAD + (history.length > 1 ? index / (history.length - 1) : 0) * (width - SPARKLINE_PAD * 2);
    const y = SPARKLINE_PAD + ((rank - 1) / range) * (height - SPARKLINE_PAD * 2);
    return `${round1(x)},${round1(y)}`;
  };
  const segments = [];
  let current = [];
  ranks.forEach((rank, index) => {
    if (rank == null) {
      if (current.length >= 2) segments.push(current);
      current = [];
      return;
    }
    current.push(point(index, rank));
  });
  if (current.length >= 2) segments.push(current);
  if (!segments.length) return null;
  const first = values[0], last = values[values.length - 1];
  return { segments, trend: last < first ? "up" : last > first ? "down" : "flat", first, last, samples: values.length };
}

function createSparkline(rankHistory) {
  const geometry = sparklineGeometry(rankHistory);
  if (!geometry) return null;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", `rank-sparkline trend-${geometry.trend}`);
  svg.setAttribute("width", String(SPARKLINE_WIDTH));
  svg.setAttribute("height", String(SPARKLINE_HEIGHT));
  svg.setAttribute("viewBox", `0 0 ${SPARKLINE_WIDTH} ${SPARKLINE_HEIGHT}`);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `順位推移（直近${geometry.samples}回）: ${geometry.first}位 → ${geometry.last}位`);
  for (const points of geometry.segments) {
    const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    line.setAttribute("points", points.join(" "));
    svg.append(line);
  }
  return svg;
}

function reviewValue(value) {
  if (value == null || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function reviewLabel(item) {
  const average = reviewValue(item?.review_average);
  const count = reviewValue(item?.review_count);
  const hasAverage = average != null && average >= 0 && average <= 5;
  const hasCount = count != null && count >= 0;
  if (!hasAverage && !hasCount) return null;
  const stars = hasAverage ? `★${average.toFixed(1)}` : null;
  const reviews = hasCount ? `${Math.trunc(count).toLocaleString("ja-JP")}件` : null;
  if (stars && reviews) return `${stars} (${reviews})`;
  if (stars) return stars;
  return `レビュー ${reviews}`;
}

// ==== K1: リンク操作イベント計測（2026-12-09） ====
// 既存の直リンク（af_id rankidle-990 等）は維持したまま、訪問と作品リンク
// 操作をダッシュボード側でも記録し、DMM 集計と並べて見るための計測。
// 設計・前提は workers/events/README.md を参照。特に、ブラウザ側イベント
// にも欠測・自動操作はあり得るため、DMM 件数との差をそのままボット件数
// には換算できない（2026-12-05 精査でのチャッピー指摘）。
// 計測の失敗がリンク遷移や表示を妨げることは絶対にないよう、送信処理は
// すべて try/catch で隔離し、例外を外へ出さない。
const MEASUREMENT_ENDPOINT = "https://rankidle-events.kawahara-musiku.workers.dev/event";
const MEASUREMENT_SECTIONS = new Set(["spotlight", "rising", "ranking", "sale_watch"]);
const MEASUREMENT_SESSION_KEY = "rankidle-measurement-session";
let measurementSessionId = null;

function referrerCategory(referrer, ownHost) {
  if (!referrer) return "direct";
  let url;
  try {
    url = new URL(referrer);
  } catch (_) {
    return "unknown";
  }
  const host = url.hostname || "";
  if (host && ownHost && host === ownHost) return "internal";
  if (host === "bsky.app" || host.endsWith(".bsky.app") || host === "bsky.social" || host.endsWith(".bsky.social")) return "bluesky";
  if (host === "note.com" || host.endsWith(".note.com")) return "note";
  if (/(^|\.)google\./.test(host) || host === "www.bing.com" || host === "duckduckgo.com" || /(^|\.)yahoo\./.test(host)) return "search";
  return "external";
}

function measurementItemId(item) {
  const raw = String(item?.key || item?.id || item?.product_id || "").split("?")[0];
  return /^[A-Za-z0-9_-]{1,64}$/.test(raw) ? raw : null;
}

function buildMeasurementEvent(kind, fields = {}) {
  const ref = fields.ref || "unknown";
  if (kind === "view") return { type: "view", ref };
  if (kind !== "click") return null;
  if (!MEASUREMENT_SECTIONS.has(fields.section)) return null;
  if (!fields.itemId) return null;
  return {
    type: "click",
    item_id: fields.itemId,
    section: fields.section,
    store: fields.store === "dlsite" ? "dlsite" : "fanza",
    ref,
  };
}

function measurementSession() {
  if (measurementSessionId) return measurementSessionId;
  try {
    let saved = window.sessionStorage.getItem(MEASUREMENT_SESSION_KEY);
    if (!saved) {
      saved = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
      window.sessionStorage.setItem(MEASUREMENT_SESSION_KEY, saved);
    }
    measurementSessionId = saved;
  } catch (_) {
    measurementSessionId = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
  }
  return measurementSessionId;
}

function sendMeasurement(event) {
  if (!event) return;
  try {
    const payload = JSON.stringify({ ...event, session: measurementSession() });
    if (typeof navigator !== "undefined" && typeof navigator.sendBeacon === "function") {
      const blob = new Blob([payload], { type: "text/plain;charset=UTF-8" });
      if (navigator.sendBeacon(MEASUREMENT_ENDPOINT, blob)) return;
    }
    fetch(MEASUREMENT_ENDPOINT, {
      method: "POST",
      body: payload,
      headers: { "Content-Type": "text/plain;charset=UTF-8" },
      keepalive: true,
      mode: "no-cors",
    }).catch(() => {});
  } catch (_) {
    // 計測の失敗は本体の動作に影響させない
  }
}

function trackPageView() {
  try {
    const ref = referrerCategory(document.referrer, window.location.hostname);
    sendMeasurement(buildMeasurementEvent("view", { ref }));
  } catch (_) {}
}

function trackWorkClick(item, section, isDlsite) {
  try {
    const itemId = measurementItemId(item);
    if (!itemId) return;
    sendMeasurement(buildMeasurementEvent("click", {
      itemId,
      section,
      store: isDlsite ? "dlsite" : "fanza",
    }));
  } catch (_) {}
}

const DLSITE_TEXT = {
  ja: {
    intro: "DLsite公開ランキングTOP20を定期観測しています。順位変動はRankIdleが前回snapshotとの差から算出しています。",
    note: "販売数・売上・閲覧数を示すものではありません。",
    empty: "この条件に一致する作品はありません。",
    notFetched: "未取得",
    trend: "📡 DLSITE / 公開ランキング TOP20",
    toggle: "EN",
    tracking: (count) => `観測中 ${count}作品`,
  },
  en: {
    intro: "Tracking the DLsite public ranking TOP20 on a regular basis. Rank changes are calculated by RankIdle from the difference with the previous snapshot.",
    note: "Does not indicate sales, revenue, or views.",
    empty: "No works match these filters.",
    notFetched: "NOT FETCHED",
    trend: "📡 DLSITE / PUBLIC RANKING TOP20",
    toggle: "日本語",
    tracking: (count) => `TRACKING ${count} WORKS`,
  },
};

function dlsiteLangText(key, lang, value) {
  const table = DLSITE_TEXT[lang] || DLSITE_TEXT.ja;
  const entry = table[key] ?? DLSITE_TEXT.ja[key];
  return typeof entry === "function" ? entry(value) : entry;
}

function dlsiteDisplayTitle(item, titles, lang) {
  if (lang === "en" && item && typeof item.product_id === "string") {
    const english = titles ? titles[item.product_id] : null;
    if (typeof english === "string" && english.trim()) return english;
  }
  return item && typeof item.title === "string" ? item.title : "";
}

function renderCandidates(candidates) {
  if (!candidates.length) return;
  const featured = selectCandidates(candidates);
  el("postCandidates").replaceChildren(...featured.map((item) => {
    const card = document.createElement("article"); card.className = "candidate";
    const heading = document.createElement("strong"); heading.textContent = `🔥 Trend Score ${item.trend_score}`;
    const title = document.createElement("p"); title.textContent = item.title;
    const movement = document.createElement("p"); movement.textContent = `${item.previous_rank ?? "NEW"} → ${item.current_rank}  ${item.rank_change > 0 ? `+${item.rank_change}` : ""}`;
    const completedText = item.text || "";
    const pre = document.createElement("pre"); pre.textContent = completedText;
    const button = document.createElement("button"); button.textContent = "COPY POST";
    card.append(heading, title, movement, pre, button); return card;
  }));
}

function movementFor(item) {
  const status = String(item.status || "stay").toLowerCase();
  const change = Math.abs(Number(item.rank_change) || 0);
  if (status === "up") return { status, label: `▲ ${change}` };
  if (status === "down") return { status, label: `▼ ${change}` };
  if (status === "new") return { status, label: "NEW" };
  if (status === "reentry") return { status, label: "REENTRY" };
  return { status: "stay", label: "— 0" };
}

function formatPrice(value) {
  return value == null || !Number.isFinite(Number(value)) ? null : `¥${Number(value).toLocaleString("ja-JP")}`;
}

function normalizeDlsiteItem(item) {
  return { ...item, rank: Number(item.rank), current_rank: Number(item.rank), rank_change: item.rank_change == null ? null : Number(item.rank_change), previous_rank: item.previous_rank == null ? null : Number(item.previous_rank), status: String(item.status || "stay").toLowerCase() };
}

function matchesDlsiteFilters(item) {
  if (dlsiteFilter !== "all" && item.status !== dlsiteFilter) return false;
  if (dlsitePriceFilter === "all") return true;
  const price = Number(item.price);
  if (item.price == null || !Number.isFinite(price)) return false;
  return dlsitePriceFilter === "under1000" ? price <= 999 : dlsitePriceFilter === "1000to1999" ? price >= 1000 && price <= 1999 : dlsitePriceFilter === "2000to2999" ? price >= 2000 && price <= 2999 : price >= 3000;
}

function renderDlsiteItems() {
  const items = dlsiteAvailable ? (dlsiteData.items || []).map(normalizeDlsiteItem).filter(matchesDlsiteFilters) : [];
  el("filteredCount").hidden = dlsiteFilter === "all" && dlsitePriceFilter === "all";
  el("filteredCount").textContent = `FILTERED ${items.length}`;
  const count = Math.min(RANKING_LIMIT, items.length);
  updateRankingMore(count, dlsiteExpanded);
  if (!items.length) {
    renderRankingMessage(dlsiteAvailable ? dlsiteLangText("empty", dlsiteLang) : "DLsite ranking temporarily unavailable.");
    return;
  }
  const visible = items.slice(0, dlsiteExpanded ? count : RANKING_PREVIEW);
  el("productList").replaceChildren(...visible.map(item => createRankingRow(item, true)));
}

function matchesApiFilter(item) {
  if (apiFilter === "up") return item.status === "up";
  if (apiFilter === "new") return item.status === "new" || item.status === "reentry";
  if (apiFilter === "momentum") return item.momentum === "UP" || item.strong_momentum === true;
  if (apiFilter === "sale") return item.on_sale === true;
  return true;
}

function matchesApiPriceFilter(item) {
  if (apiPriceFilter === "all") return true;
  if (item.price == null) return false;
  const price = Number(item.price);
  if (!Number.isFinite(price)) return false;
  if (apiPriceFilter === "under1000") return price >= 0 && price <= 999;
  if (apiPriceFilter === "1000to1999") return price >= 1000 && price <= 1999;
  if (apiPriceFilter === "2000to2999") return price >= 2000 && price <= 2999;
  if (apiPriceFilter === "3000plus") return price >= 3000;
  return true;
}

const GENRE_ANALYTICS_EXCLUDE_IDS = new Set(["156023", "156022", "156021"]);
const GENRE_ANALYTICS_EXCLUDE_NAMES = new Set(["成人向け", "男性向け", "専売"]);

function meaningfulGenres(item) {
  return (Array.isArray(item?.genres) ? item.genres : []).filter((genre) => {
    const name = String(genre?.name || "").trim();
    return name && !GENRE_ANALYTICS_EXCLUDE_IDS.has(String(genre?.id || "")) && !GENRE_ANALYTICS_EXCLUDE_NAMES.has(name);
  });
}

function uniqueGenreNames(genres) {
  return [...new Set(genres.map((genre) => String(genre?.name || "").trim()).filter(Boolean))];
}

function matchesApiFilters(item) {
  const genres = meaningfulGenres(item);
  return matchesApiFilter(item) && matchesApiPriceFilter(item) && (apiGenreFilter === "all" || genres.some(genre => genre?.name === apiGenreFilter));
}

function metadataLines(item) {
  const lines=[];
  if (item.circle?.name) lines.push(`🎨 ${item.circle.name}`);
  const meaningful=uniqueGenreNames(meaningfulGenres(item));
  const names=meaningful.length ? meaningful : uniqueGenreNames(Array.isArray(item.genres) ? item.genres : []);
  if (names.length) lines.push(`🏷 ${names.slice(0,3).join(" / ")}${names.length>3 ? ` +${names.length-3}` : ""}`);
  if (item.release_date) lines.push(`📅 ${String(item.release_date).replaceAll("-",".")}`);
  return lines;
}

function isNewRelease(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(String(value || ""))) return false;
  const today=new Date(new Date().toLocaleString("en-US",{timeZone:"Asia/Tokyo"}));
  const released=new Date(`${value}T00:00:00+09:00`); const days=(today-released)/HOUR/24;
  return days>=0 && days<=7;
}

function textElement(tag, className, content) {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = content ?? "";
  return element;
}

function workLink(item, isDlsite, className, useAffiliate = true, section = null) {
  const link = document.createElement("a");
  link.className = className;
  link.href = (useAffiliate && item.affiliate_url) || item.url;
  link.target = "_blank";
  link.rel = isDlsite && !item.affiliate_url ? "noopener noreferrer" : "noopener noreferrer sponsored";
  // K1: リンクの見た目・遷移先は変えず、開いた操作だけを計測する
  if (section && MEASUREMENT_SECTIONS.has(section)) {
    link.addEventListener("click", () => trackWorkClick(item, section, isDlsite));
  }
  return link;
}

function workTitle(item, isDlsite) {
  return isDlsite ? dlsiteDisplayTitle(item, dlsiteTitleEn, dlsiteLang) : item.title;
}

function circleName(item) {
  return item.circle?.name || item.circle_name || item.maker || "";
}

function appendPrice(container, item) {
  const price = formatPrice(item.price);
  const regular = formatPrice(item.regular_price);
  container.append(textElement("span", "current-price", price || "—"));
  if (!item.on_sale) return;
  const discount = number(item.discount_rate);
  if (discount > 0) container.append(textElement("span", "sale-badge", `${discount}% OFF`));
  if (regular && Number(item.regular_price) > Number(item.price)) {
    container.append(textElement("del", "regular-price", regular));
  }
}

function renderSpotlight(items) {
  const item = items.find(work => Number(work.current_rank ?? work.rank) === 1);
  const spotlight = el("spotlightWork");
  if (!item) {
    spotlight.replaceChildren(textElement("p", "empty", "現在の1位は未取得です。"));
    return;
  }

  const isDlsite = selectedStore === "dlsite";
  const link = workLink(item, isDlsite, "spot-title", true, "spotlight");
  link.textContent = workTitle(item, isDlsite);
  const meta = document.createElement("div");
  meta.className = "spot-meta";
  const price = document.createElement("span");
  appendPrice(price, item);
  meta.append(price);
  const review = reviewLabel(item);
  if (review) meta.append(textElement("span", "review-badge", review));
  const key = rankingItemKey(item);
  const insight = isDlsite ? null : (analyticsData.api?.items || []).find(entry => entry.key === key);
  const sparkline = insight ? createSparkline(insight.rank_history) : null;
  if (sparkline) meta.append(sparkline);

  spotlight.replaceChildren(
    textElement("span", "spot-rank", "RANK 01"),
    link,
    textElement("p", "work-circle", circleName(item)),
    meta,
  );
}

function renderRising(items) {
  renderSpotlight(items);
  const rising = items.filter(item => item.status === "up" && Number(item.rank_change) > 0)
    .sort((a, b) => Number(b.rank_change) - Number(a.rank_change)
      || Number(a.current_rank ?? a.rank) - Number(b.current_rank ?? b.rank)
      || String(a.title || "").localeCompare(String(b.title || ""), "ja"))
    .slice(0, 3);
  const isDlsite = selectedStore === "dlsite";
  if (!rising.length) {
    const message = isDlsite ? "NO RISING ITEMS THIS SCAN" : "まだ急上昇データはありません。";
    el("risingList").replaceChildren(textElement("p", "empty", message));
    return;
  }

  el("risingList").replaceChildren(...rising.map(item => {
    const link = workLink(item, isDlsite, "rising-row", true, "rising");
    const change = textElement("strong", "delta", `+${Number(item.rank_change)}`);
    const rank = item.current_rank ?? item.rank;
    const ranks = item.previous_rank == null ? `#${rank}` : `#${item.previous_rank} → #${rank}`;
    change.append(textElement("small", "rising-ranks", ranks));

    const work = document.createElement("span");
    work.append(textElement("span", "work-title", workTitle(item, isDlsite)));
    const subtitle = [circleName(item), ...uniqueGenreNames(meaningfulGenres(item)).slice(0, 2)].filter(Boolean).join(" ／ ");
    if (subtitle) work.append(textElement("span", "work-circle", subtitle));
    link.append(change, work, textElement("span", "rising-price", formatPrice(item.price) || "—"));
    return link;
  }));
}

function rankingItemKey(item) {
  return String(item.key || item.id || item.url || "").split("?")[0];
}

function createRankingRow(item, isDlsite) {
  const rank = item.current_rank ?? item.rank;
  const movement = movementFor(item);
  const row = document.createElement("tr");
  row.className = `work-row${Number(rank) >= 1 && Number(rank) <= 3 ? " top-three" : ""}`;
  const rankCell = textElement("th", "rk", rank);
  rankCell.scope = "row";
  const change = textElement("td", `chg rank-${movement.status}`, "");
  change.append(textElement("span", "movement", movement.label));
  const work = document.createElement("td");
  const link = workLink(item, isDlsite, "work-title", isDlsite || selectedRanking === "api", "ranking");
  link.textContent = workTitle(item, isDlsite);
  work.append(link);
  const circle = circleName(item);
  if (circle) work.append(textElement("span", "work-circle", circle));
  if (isDlsite && item.product_id) work.append(textElement("small", "work-id mono", item.product_id));
  const price = document.createElement("td");
  price.className = "price";
  appendPrice(price, item);
  row.append(rankCell, change, work, price, textElement("td", "rev", ""), textElement("td", "spark", ""));
  return row;
}

function renderRankingMessage(message) {
  const row = document.createElement("tr");
  const cell = textElement("td", "empty", message);
  cell.colSpan = 6;
  row.append(cell);
  el("productList").replaceChildren(row);
}

function createAnalyticsRow(item, row, key, insight, isApi) {
  const expanded = expandedAnalytics[selectedRanking];
  const detailRow = document.createElement("tr");
  detailRow.className = "analytics-row";
  detailRow.hidden = !expanded.has(key);
  const cell = document.createElement("td");
  cell.colSpan = 6;
  const detail = document.createElement("div");
  detail.className = "analytics-detail";
  cell.append(detail);
  detailRow.append(cell);

  if (insight) {
    const history = document.createElement("div");
    history.className = "rank-history";
    (insight.rank_history || []).forEach((rank, index) => {
      if (index) history.append(textElement("i", "", "→"));
      history.append(textElement("span", "", rank ?? "OUT"));
    });
    const historyGroup = textElement("div", "analytics-history", "");
    historyGroup.append(textElement("small", "", "RANK HISTORY"), history);
    const stay = textElement("div", "analytics-stay", "");
    stay.append(
      textElement("small", "", "TOP10 / SAMPLES"),
      textElement("strong", "", `${insight.top10_count} / ${insight.sample_count}`),
      textElement("b", "", `${insight.top10_rate}%`),
    );
    const status = document.createElement("div");
    const statusClass = String(insight.analytics_status || "").toLowerCase().replaceAll(" ", "-");
    status.append(textElement("small", "", "ANALYTICS STATUS"), textElement("strong", `analytics-status ${statusClass}`, insight.analytics_status));
    detail.append(historyGroup, stay, status);
  } else {
    detail.append(textElement("span", "analytics-status insufficient-data", "INSUFFICIENT DATA"));
  }

  if (isApi) {
    const metadata = metadataLines(item);
    detail.append(textElement("div", "analytics-metadata", metadata.length ? metadata.join("\n") : "METADATA NOT AVAILABLE"));
  }

  const button = textElement("button", "analytics-toggle", detailRow.hidden ? "ANALYTICS" : "CLOSE");
  button.type = "button";
  button.setAttribute("aria-expanded", String(!detailRow.hidden));
  button.addEventListener("click", () => {
    detailRow.hidden = !detailRow.hidden;
    if (detailRow.hidden) expanded.delete(key); else expanded.add(key);
    button.setAttribute("aria-expanded", String(!detailRow.hidden));
    button.textContent = detailRow.hidden ? "ANALYTICS" : "CLOSE";
  });
  row.children[2].append(button);
  return detailRow;
}

function renderItems(items) {
  const isApi = selectedRanking === "api";
  const filteredItems = isApi ? items.filter(matchesApiFilters) : items;
  const visibleItems = isApi ? filteredItems.slice(0, apiExpanded ? RANKING_LIMIT : RANKING_PREVIEW) : filteredItems;
  if (!visibleItems.length) {
    renderRankingMessage(items.length ? "この条件に一致する作品はありません。" : "まだ商品データがありません。");
    return;
  }
  const analytics = new Map((analyticsData[selectedRanking]?.items || []).map(item => [item.key, item]));
  el("productList").replaceChildren(...visibleItems.flatMap(item => {
    const row = createRankingRow(item, false);
    const key = rankingItemKey(item);
    const insight = analytics.get(key);
    if (isApi) {
      if (isNewRelease(item.release_date)) row.children[2].append(textElement("small", "work-tag", "NEW RELEASE"));
      if (item.strong_momentum || item.momentum === "UP") {
        row.children[2].append(textElement("small", "work-tag momentum", item.strong_momentum ? "🔥 MOMENTUM" : "MOMENTUM ↑"));
      }
      const review = reviewLabel(item);
      if (review) {
        const badge = document.createElement("small");
        badge.className="review-badge";
        badge.textContent = review;
        row.children[4].append(badge);
      }
      const sparkline = insight ? createSparkline(insight.rank_history) : null;
      if (sparkline) row.children[5].append(sparkline);
    }
    return [row, createAnalyticsRow(item, row, key, insight, isApi)];
  }));
}

function updateRankingMore(count, expanded) {
  const button = el("rankingMore");
  button.hidden = count <= RANKING_PREVIEW;
  button.textContent = expanded ? "閉じる" : `もっと見る（残り${Math.max(0, count - RANKING_PREVIEW)}件）`;
  button.setAttribute("aria-expanded", String(expanded));
}

function updateApiControls(items) {
  const isApi = selectedRanking === "api";
  el("apiFilters").hidden = !isApi;
  el("momentumDeck").hidden = !isApi;
  el("weeklyGenreWatch").hidden = !isApi;
  el("observedCount").hidden = false;
  el("observedCount").textContent = `観測中 ${items.length.toLocaleString("ja-JP")}作品`;
  document.querySelectorAll("[data-api-filter]").forEach(button => button.classList.toggle("active", button.dataset.apiFilter === apiFilter));
  document.querySelectorAll("[data-api-price-filter]").forEach(button => button.classList.toggle("active", button.dataset.apiPriceFilter === apiPriceFilter));
  const counts=new Map(); items.forEach(item=>new Set(uniqueGenreNames(meaningfulGenres(item))).forEach(name=>counts.set(name,(counts.get(name)||0)+1)));
  const choices=[...counts].sort((a,b)=>b[1]-a[1] || a[0].localeCompare(b[0],"ja")).slice(0,10);
  if (apiGenreFilter !== "all" && !counts.has(apiGenreFilter)) apiGenreFilter="all";
  const genreBox=el("apiGenreFilters");
  const genreButtons = [["all", null], ...choices].map(([name, count]) => {
    const button = textElement("button", "", name === "all" ? "ALL" : `${name} ${count}`);
    button.type = "button";
    button.dataset.apiGenreFilter = name;
    button.classList.toggle("active", name === apiGenreFilter);
    button.addEventListener("click", () => {
      apiGenreFilter = name;
      apiExpanded = false;
      updateApiControls(items);
      renderItems(items);
    });
    return button;
  });
  genreBox.replaceChildren(...genreButtons);
  const matches = items.filter(matchesApiFilters).length;
  const filtered = apiFilter !== "all" || apiPriceFilter !== "all" || apiGenreFilter !== "all";
  el("filteredCount").hidden = !isApi || !filtered;
  el("filteredCount").textContent = `FILTERED ${matches}`;
  updateRankingMore(isApi ? Math.min(RANKING_LIMIT, matches) : 0, apiExpanded);
}

function renderSaleWatch(items) {
  const active = items.filter(item => item.on_sale);
  el("saleMetrics").textContent = `セール中 ${active.length.toLocaleString("ja-JP")}作品`;
  const chosen = active.sort((a, b) => number(b.discount_rate) - number(a.discount_rate)
    || number(b.sale_score) - number(a.sale_score)).slice(0, 3);
  if (!chosen.length) {
    el("saleList").replaceChildren(textElement("p", "empty", "セール情報はまだないよ。"));
    return;
  }
  el("saleList").replaceChildren(...chosen.map(item => {
    const link = workLink(item, false, "sale-row", true, "sale_watch");
    link.append(textElement("span", "sale-title", item.title),
      textElement("b", "sale-discount", `${number(item.discount_rate)}% OFF`));
    return link;
  }));
}

function renderWeekly(report) {
  const partial = report.data_status !== "COMPLETE";
  el("weeklyStatus").textContent = partial ? "PARTIAL DATA" : "COMPLETE";
  el("weeklyStatus").classList.toggle("partial", partial);
  el("weeklyPeriod").textContent = `${report.week_start} — ${report.week_end} / 観測 ${number(report.observed_days)}日 / 1H ${number(report.snapshot_counts?.["1h"])}・24H ${number(report.snapshot_counts?.["24h"])} snapshots`;
  el("weeklyPrices").replaceChildren(...(report.price_analysis?.price_buckets || []).map(bucket => {
    const row = document.createElement("p");
    row.append(textElement("span", "mono", bucket.label), textElement("b", "", bucket.count),
      textElement("small", "", `TOP10 ${bucket.top10_count}`));
    return row;
  }));
  const stays = report.stable_top10 || report.top10_stays || [];
  const stayRows = stays.map(item => {
    const row = document.createElement("li");
    row.append(textElement("span", "", item.title), textElement("b", "", `${item.top10_snapshots}回観測`));
    return row;
  });
  el("weeklyStays").replaceChildren(...(stayRows.length ? stayRows : [textElement("li", "", "観測データなし")]));
}

function createWeeklyGenreCard(genre, rank) {
  const observed=number(genre?.observed_products),top10=number(genre?.top10_products);
  const rate=observed>0 ? top10/observed*100 : 0;
  const card=document.createElement("article"),rankLabel=document.createElement("b"),name=document.createElement("strong"),counts=document.createElement("span"),top=document.createElement("small"),rateRow=document.createElement("div"),rateLabel=document.createElement("small"),bar=document.createElement("i");
  rankLabel.textContent=`#${rank}`; name.textContent=String(genre?.name||"名称不明"); counts.textContent=`${observed.toLocaleString("ja-JP")}作品`; top.textContent=`TOP10 ${top10.toLocaleString("ja-JP")}`;
  rateRow.className="genre-watch-rate"; rateLabel.textContent=`TOP10観測率 ${rate.toFixed(1)}%`; bar.setAttribute("role","img"); bar.setAttribute("aria-label",`TOP10観測率 ${rate.toFixed(1)}%`); bar.style.setProperty("--genre-rate",`${Math.min(100,Math.max(0,rate))}%`); rateRow.append(rateLabel,bar);
  card.append(rankLabel,name,counts,top,rateRow); return card;
}

function renderWeeklyGenreWatch(report) {
  if (!report || typeof report !== "object") {
    el("weeklyGenreContent").innerHTML = '<p class="genre-watch-empty">まだ週次データがないよ。<br>観測データが溜まるのを待ってね📡</p>';
    el("weeklyGenreStatus").hidden = true; el("weeklyGenrePartial").hidden = true;
    el("weeklyGenrePeriod").textContent = ""; el("weeklyGenreUpdated").textContent = "";
    el("weeklyGenreDetailsButton").hidden = true; el("weeklyGenreDetails").hidden = true; return;
  }
  const partial=report.data_status==="PARTIAL"; el("weeklyGenreStatus").hidden=!partial; el("weeklyGenrePartial").hidden=!partial;
  el("weeklyGenrePeriod").textContent=report.week_start&&report.week_end?`PERIOD ${report.week_start} → ${report.week_end}`:"";
  const generated=report.generated_at?new Date(report.generated_at):null; el("weeklyGenreUpdated").textContent=generated&&!Number.isNaN(generated.getTime())?`GENERATED ${generated.toLocaleString("ja-JP",{year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit"})}`:"";
  const genres=Array.isArray(report.top_genres)?report.top_genres:[],topGenres=genres.slice(0,3),detailGenres=genres.slice(3,10),group=document.createElement("div"),heading=document.createElement("h4"),list=document.createElement("div"); group.className="genre-watch-group"; heading.textContent="🏷 TOP GENRES"; list.className="genre-watch-list"; group.append(heading);
  if(topGenres.length) list.append(...topGenres.map((genre,index)=>createWeeklyGenreCard(genre,index+1))); else { const empty=document.createElement("p"); empty.className="genre-watch-empty compact"; empty.textContent="ジャンル観測データなし"; list.append(empty); } group.append(list);
  const summary=document.createElement("div");summary.className="genre-watch-summary";[["🆕 NEW RELEASE",`${number(report.new_release_products).toLocaleString("ja-JP")}作品`,`${number(report.new_release_share).toLocaleString("ja-JP")}%`],["🔥 NEW × TOP10",`${number(report.new_release_top10_products).toLocaleString("ja-JP")}作品`,""]].forEach(([title,value,note])=>{const card=document.createElement("article"),h=document.createElement("h4"),strong=document.createElement("strong"),small=document.createElement("small");h.textContent=title;strong.textContent=value;small.textContent=note;card.append(h,strong);if(note)card.append(small);summary.append(card);});el("weeklyGenreContent").replaceChildren(group,summary);
  const detailList=el("weeklyGenreDetailList"); if(detailGenres.length) detailList.replaceChildren(...detailGenres.map((genre,index)=>createWeeklyGenreCard(genre,index+4))); else { const empty=document.createElement("p"); empty.className="genre-watch-empty compact"; empty.textContent="追加のジャンル観測データなし"; detailList.replaceChildren(empty); }
  const prices=(Array.isArray(report.genre_price_summary)?report.genre_price_summary:[]).slice(0,10);el("weeklyGenrePrices").replaceChildren(...prices.map(item=>{const row=document.createElement("p"),name=document.createElement("span"),price=document.createElement("b");name.textContent=String(item?.name||"名称不明");price.textContent=`¥${number(item?.median_price).toLocaleString("ja-JP")}`;row.append(name,price);return row;}));
  const coverage=report.metadata_coverage||{},total=number(coverage.total_products);el("weeklyGenreCoverage").replaceChildren(...[["GENRE",coverage.genre],["RELEASE DATE",coverage.release_date]].map(([label,value])=>{const row=document.createElement("p"),name=document.createElement("span"),count=document.createElement("b");name.textContent=label;count.textContent=`${number(value).toLocaleString("ja-JP")} / ${total.toLocaleString("ja-JP")}`;row.append(name,count);return row;}));
  const hasDetails=detailGenres.length>0||prices.length>0||total>0||report.week_start||report.week_end||report.generated_at||report.methodology_note;el("weeklyGenreDetailsButton").hidden=!hasDetails;el("weeklyGenreDetailsButton").textContent=weeklyGenreExpanded?"HIDE DETAILS":"DETAILS";el("weeklyGenreDetailsButton").setAttribute("aria-expanded",String(weeklyGenreExpanded));el("weeklyGenreDetails").hidden=!hasDetails||!weeklyGenreExpanded;
  el("weeklyGenreMethodology").textContent=report.methodology_note?String(report.methodology_note):"※RankIdleが保存したFANZA APIランキング観測データによる集計です。\n販売数・売上を示すものではありません。";
}

function formatScanTime(timestamp) {
  return new Date(timestamp).toLocaleString("ja-JP", {
    timeZone: "Asia/Tokyo", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
  }) + " JST";
}

function selectRanking(type) {
  selectedRanking = type;
  document.querySelectorAll("[data-ranking]").forEach(button => button.classList.toggle("active", button.dataset.ranking === type));
  el("trendLabel").textContent = type === "api" ? "📡 API RANKING / FANZA API 人気順" : type === "1h" ? "🔥 SPECIAL OBSERVATION / 1H" : "📊 SPECIAL OBSERVATION / 24H";
  const items = rankingData[type]?.items || [];
  updateApiControls(items);
  if (type === "api") renderRising(rankingData.api.items || []);
  renderItems(items);
  const timestamp = (type === "api" && knownLastRun) || rankingData[type]?.fetched_at;
  el("updatedAt").textContent = timestamp ? formatScanTime(timestamp) : "未取得";
}

function updateDlsiteSummary() {
  const timestamp = dlsiteStatus?.last_success || dlsiteData.fetched_at;
  const date = timestamp ? new Date(timestamp) : null;
  el("dlsiteLastScan").textContent = date && !Number.isNaN(date.getTime()) ? date.toLocaleTimeString("ja-JP", { hour: "2-digit", minute: "2-digit" }) : "--:--";
  el("dlsiteItems").textContent = Number(dlsiteStatus?.items ?? dlsiteData.items?.length ?? 0).toLocaleString("ja-JP");
  const online = dlsiteAvailable && dlsiteStatus?.last_error == null && Number(dlsiteStatus?.http_status) === 200;
  el("dlsiteStatus").textContent = online ? "ONLINE" : "UNAVAILABLE"; el("dlsiteStatus").classList.toggle("online-text", online);
}

function applyDlsiteLang(rerender = true) {
  const toggle = el("dlsiteLangToggle");
  if (toggle) { toggle.textContent = dlsiteLangText("toggle", dlsiteLang); toggle.setAttribute("aria-pressed", String(dlsiteLang === "en")); }
  const intro = el("dlsiteIntroText");
  if (intro) intro.textContent = dlsiteLangText("intro", dlsiteLang);
  const note = el("dlsiteIntroNote");
  if (note) note.textContent = dlsiteLangText("note", dlsiteLang);
  if (!rerender || selectedStore !== "dlsite") return;
  renderDlsiteRanking();
}

function renderDlsiteRanking() {
  const items = dlsiteData.items || [];
  const timestamp = dlsiteStatus?.last_success || dlsiteData.fetched_at;
  el("trendLabel").textContent = dlsiteLangText("trend", dlsiteLang);
  el("observedCount").textContent = dlsiteLangText("tracking", dlsiteLang, items.length);
  el("updatedAt").textContent = timestamp ? formatScanTime(timestamp) : dlsiteLangText("notFetched", dlsiteLang);
  updateDlsiteSummary();
  renderRising(items.map(normalizeDlsiteItem));
  renderDlsiteItems();
}

function selectStore(store) {
  selectedStore = store === "dlsite" ? "dlsite" : "fanza";
  document.querySelectorAll("[data-store]").forEach(button => { const active=button.dataset.store===selectedStore; button.classList.toggle("active",active); button.setAttribute("aria-pressed",String(active)); });
  const dlsite = selectedStore === "dlsite";
  document.querySelector(".ranking-tabs").hidden = dlsite;
  el("dlsiteIntro").hidden = !dlsite;
  el("apiFilters").hidden = dlsite;
  el("dlsiteFilters").hidden = !dlsite;
  el("weeklyGenreWatch").hidden = dlsite;
  el("risingHeading").textContent = dlsite ? "DLsite 急上昇 TOP3" : "急上昇 TOP3";
  if (dlsite) {
    el("momentumDeck").hidden = false;
    renderDlsiteRanking();
  } else {
    selectRanking(selectedRanking);
  }
}

async function loadDashboard() {
  if (loading) return;
  loading = true;
  try {
    const [latestResponse, statusResponse, rankApi, rank1h, rank24h, analyticsApi, analytics1h, analytics24h, weekly, dlCurrent, dlStatus, dlTitleEn] = await Promise.all([fetch("data/latest.json", { cache: "no-store" }), fetch("data/status.json", { cache: "no-store" }), fetch("data/fanza/api/current.json", { cache: "no-store" }).catch(() => null), fetch("data/fanza/1h/current.json", { cache: "no-store" }).catch(() => null), fetch("data/fanza/24h/current.json", { cache: "no-store" }).catch(() => null), fetch("data/analytics/fanza_api.json", { cache: "no-store" }).catch(() => null), fetch("data/analytics/fanza_1h.json", { cache: "no-store" }).catch(() => null), fetch("data/analytics/fanza_24h.json", { cache: "no-store" }).catch(() => null), fetch("data/reports/weekly/latest.json", { cache: "no-store" }).catch(() => null), fetch("data/dlsite/current.json", {cache:"no-store"}).catch(()=>null), fetch("data/dlsite/status.json", {cache:"no-store"}).catch(()=>null), fetch("data/dlsite/title_en.json", {cache:"no-store"}).catch(()=>null)]);
    if (!latestResponse.ok || !statusResponse.ok) throw new Error("データ取得に失敗しました");
    const [latest, status] = await Promise.all([latestResponse.json(), statusResponse.json()]);
    rankingData = { "api": rankApi?.ok ? await rankApi.json() : { items: [] }, "1h": rank1h?.ok ? await rank1h.json() : { items: [] }, "24h": rank24h?.ok ? await rank24h.json() : { items: [] } };
    analyticsData = { "api": analyticsApi?.ok ? await analyticsApi.json() : { items: [] }, "1h": analytics1h?.ok ? await analytics1h.json() : { items: [] }, "24h": analytics24h?.ok ? await analytics24h.json() : { items: [] } };
    dlsiteAvailable=Boolean(dlCurrent?.ok); dlsiteData=dlCurrent?.ok ? await dlCurrent.json() : {items:[]}; dlsiteStatus=dlStatus?.ok ? await dlStatus.json() : null;
    let titleEnData = null;
    if (dlTitleEn?.ok) { try { titleEnData = await dlTitleEn.json(); } catch (_) { titleEnData = null; } }
    dlsiteTitleEn = titleEnData && typeof titleEnData.titles === "object" && titleEnData.titles ? titleEnData.titles : {};
    try { const saved = window.localStorage.getItem(DLSITE_LANG_KEY); if (saved === "en" || saved === "ja") dlsiteLang = saved; } catch (_) {}
    applyDlsiteLang(false);
    selectStore(selectedStore);
    renderSaleWatch(rankingData["api"]?.items || []);
    let weeklyReport = null;
    if (weekly?.ok) { try { weeklyReport = await weekly.json(); } catch (_) { weeklyReport = null; } }
    if (weeklyReport) renderWeekly(weeklyReport);
    renderWeeklyGenreWatch(weeklyReport);
    renderMarketSignals(status.market_signals || {});
    if (status.last_run || latest.updated_at) {
      const timestamp = status.last_run || latest.updated_at;
      if (selectedStore === "fanza") el("updatedAt").textContent = formatScanTime(timestamp);
      if (timestamp !== knownLastRun) { knownLastRun = timestamp; nextScan = nextScheduledRun(); }
      el("botStatus").classList.add("active"); el("botStatus").querySelector("span").textContent = "ONLINE";
    }
  } catch (error) {
    el("botStatus").classList.remove("active"); el("botStatus").querySelector("span").textContent = "OFFLINE";
    if (!knownLastRun) renderRankingMessage(error.message);
  } finally { loading = false; updateCountdown(); }
}

function renderMarketSignals(signals) {
  const rows = [
    ["1H MAX RISE", signals["1h_max_rise"]],
    ["24H MAX RISE", signals["24h_max_rise"]],
    ["CROSS TREND", signals.cross_trend],
    ["ACTIVE SALES", signals.active_sales],
    ["HOT SALES", signals.hot_sales],
    ["MAX DISCOUNT", `${number(signals.max_discount)}%`],
  ];
  el("marketSignals").replaceChildren(...rows.map(([label, value]) => {
    const row = document.createElement("article");
    const prefix = label.includes("RISE") && number(value) ? "+" : "";
    row.append(textElement("small", "", label), textElement("strong", prefix ? "rank-up" : "", `${prefix}${value ?? 0}`));
    return row;
  }));
}

document.querySelectorAll("[data-ranking]").forEach(button => button.addEventListener("click", () => selectRanking(button.dataset.ranking)));
document.querySelectorAll("[data-store]").forEach(button => button.addEventListener("click",()=>selectStore(button.dataset.store)));
el("dlsiteLangToggle").addEventListener("click", () => {
  dlsiteLang = dlsiteLang === "en" ? "ja" : "en";
  try { window.localStorage.setItem(DLSITE_LANG_KEY, dlsiteLang); } catch (_) {}
  applyDlsiteLang();
});
document.querySelectorAll("[data-dlsite-filter]").forEach(button=>button.addEventListener("click",()=>{dlsiteFilter=button.dataset.dlsiteFilter;document.querySelectorAll("[data-dlsite-filter]").forEach(b=>b.classList.toggle("active",b.dataset.dlsiteFilter===dlsiteFilter));renderDlsiteItems();}));
document.querySelectorAll("[data-dlsite-price]").forEach(button=>button.addEventListener("click",()=>{dlsitePriceFilter=button.dataset.dlsitePrice;document.querySelectorAll("[data-dlsite-price]").forEach(b=>b.classList.toggle("active",b.dataset.dlsitePrice===dlsitePriceFilter));renderDlsiteItems();}));
document.querySelectorAll("[data-api-filter]").forEach(button => button.addEventListener("click", () => { apiFilter = button.dataset.apiFilter; apiExpanded = false; updateApiControls(rankingData.api.items || []); renderItems(rankingData.api.items || []); }));
document.querySelectorAll("[data-api-price-filter]").forEach(button => button.addEventListener("click", () => { apiPriceFilter = button.dataset.apiPriceFilter; apiExpanded = false; updateApiControls(rankingData.api.items || []); renderItems(rankingData.api.items || []); }));
el("rankingMore").addEventListener("click", () => {
  if (selectedStore === "dlsite") {
    dlsiteExpanded = !dlsiteExpanded;
    renderDlsiteItems();
    if (dlsiteExpanded) return;
  } else {
    apiExpanded = !apiExpanded;
    const items = rankingData.api.items || [];
    updateApiControls(items);
    renderItems(items);
    if (apiExpanded) return;
  }
  el("trendLabel").scrollIntoView({ behavior: "smooth", block: "start" });
});
el("weeklyGenreDetailsButton").addEventListener("click", () => { weeklyGenreExpanded=!weeklyGenreExpanded; el("weeklyGenreDetails").hidden=!weeklyGenreExpanded; el("weeklyGenreDetailsButton").textContent=weeklyGenreExpanded?"HIDE DETAILS":"DETAILS"; el("weeklyGenreDetailsButton").setAttribute("aria-expanded",String(weeklyGenreExpanded)); });
function setOnboardingExpanded(expanded) {
  onboardingExpanded = expanded;
  el("onboardingGuide").hidden = !expanded;
  el("onboardingGuide").setAttribute("aria-hidden", String(!expanded));
  el("onboardingToggle").setAttribute("aria-expanded", String(expanded));
  el("onboardingToggle").textContent = expanded ? "HIDE GUIDE" : "HOW TO READ";
}
el("onboardingToggle").addEventListener("click", () => setOnboardingExpanded(!onboardingExpanded));
el("onboardingClose").addEventListener("click", () => setOnboardingExpanded(false));
updateCountdown(); setInterval(updateCountdown, 1000); setInterval(loadDashboard, POLL_INTERVAL); loadDashboard();
// K1: 訪問（ページビュー）はページ読み込み時に1回だけ数える（ポーリングでは数えない）
trackPageView();
