from __future__ import annotations

import json
import math
import os
import re
from datetime import date, datetime
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from .base import RankingProvider

API_URL = "https://api.dmm.com/affiliate/v3/ItemList"
SITE = "FANZA"
# DMM Web Service's doujin service uses digital_doujin (not digital/videoa).
DOUJIN_SERVICE = "doujin"
DOUJIN_FLOOR = "digital_doujin"


class DmmApiRequestError(RuntimeError):
    """An API failure whose text is safe to print in CI logs."""


def _redact(value: str, secrets: tuple[str, ...]) -> str:
    for secret in secrets:
        if secret:
            value = value.replace(secret, "[REDACTED]")
    return value


def _error_details(body: bytes, secrets: tuple[str, ...]) -> str:
    """Return useful API error fields without echoing credentials or a URL."""
    text = body.decode("utf-8", errors="replace")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return _redact(text.strip(), secrets) or "(empty response body)"

    def safe(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: safe(item)
                for key, item in value.items()
                if key.lower() not in {"api_id", "affiliate_id", "url", "request"}
            }
        if isinstance(value, list):
            return [safe(item) for item in value]
        if isinstance(value, str):
            return _redact(value, secrets)
        return value

    details: dict[str, Any] = {}
    for key in ("message", "errors"):
        if key in payload:
            details[key] = safe(payload[key])
    result = payload.get("result")
    if isinstance(result, dict):
        result_errors = {key: safe(result[key]) for key in ("message", "errors") if key in result}
        if result_errors:
            details["result"] = result_errors
    if not details:
        details = safe(payload)
    return json.dumps(details, ensure_ascii=False, separators=(",", ":"))


def request_json(api_url: str, params: dict[str, Any]) -> dict[str, Any]:
    """Call a DMM endpoint and raise a credential-safe error on HTTP failure."""
    secrets = (str(params.get("api_id") or ""), str(params.get("affiliate_id") or ""))
    try:
        with urlopen(f"{api_url}?{urlencode(params)}", timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        details = _error_details(error.read(), secrets)
        raise DmmApiRequestError(
            f"DMM API request failed\nstatus: {error.code}\nresponse: {details}"
        ) from None


def _price(item: dict[str, Any]) -> int:
    value = (item.get("prices") or {}).get("price", 0)
    try:
        return int(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return 0


def _list_price(item: dict[str, Any]) -> int | None:
    """Return the DMM ``prices.list_price`` (regular price), if present.

    The field is optional in the ItemList schema and may be absent on some
    floors; a missing, blank, malformed, or non-positive value means the
    regular price is unknown (``None``), never a sale.
    """
    prices = item.get("prices")
    value = prices.get("list_price") if isinstance(prices, dict) else None
    if value is None:
        return None
    try:
        parsed = int(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _review_block(item: dict[str, Any]) -> dict[str, Any]:
    value = item.get("review")
    return value if isinstance(value, dict) else {}


def _review_count(item: dict[str, Any]) -> int | None:
    """Return the DMM ``review.count`` (number of reviews), if present.

    The field is optional in the ItemList schema and may be absent on some
    floors; a missing, blank, malformed, or negative value means the count
    is unknown (``None``). Accepts an int or a numeric string, like the
    price helpers above.
    """
    value = _review_block(item).get("count")
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _review_average(item: dict[str, Any]) -> float | None:
    """Return the DMM ``review.average`` (mean score), if present.

    DMM scores reviews on a 5-point scale and returns the average as a
    numeric string; a missing, blank, malformed, or out-of-scale value
    means the average is unknown (``None``).
    """
    value = _review_block(item).get("average")
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return parsed if 0 <= parsed <= 5 else None


def _campaign(item: dict[str, Any]) -> dict[str, str | None] | None:
    """Return the DMM ``campaign`` block (title + period), if any is present.

    A campaign is not itself a discount (it can be point-back etc.), so this
    is kept as auxiliary info; only a ``list_price`` discount marks a sale.
    """
    value = item.get("campaign")
    if not isinstance(value, dict):
        return None
    title = str(value.get("title") or "").strip() or None
    date_begin = _release_date(value.get("date_begin"))
    date_end = _release_date(value.get("date_end"))
    if title is None and date_begin is None and date_end is None:
        return None
    return {"title": title, "date_begin": date_begin, "date_end": date_end}


SAMPLE_IMAGE_LIMIT = 3


def _sample_image_urls(item: dict[str, Any]) -> list[str]:
    """Return up to 3 DMM ``sampleImageURL`` image URLs, if present.

    The ItemList schema returns ``sampleImageURL`` as
    ``{"sample_s": {"image": [...]}, "sample_l": {"image": [...]}}``.
    Small samples are preferred (Bluesky-friendly size, and the DMM
    affiliate terms explicitly allow sample images (small)); large samples
    are the fallback when no small ones are returned. A missing,
    malformed, or empty value means no samples are known (``[]``), never
    an error -- the same no-op-safe rule as the other optional fields.
    """
    value = item.get("sampleImageURL")
    if not isinstance(value, dict):
        return []
    for size in ("sample_s", "sample_l"):
        block = value.get(size)
        images = block.get("image") if isinstance(block, dict) else None
        if not isinstance(images, list):
            continue
        cleaned: list[str] = []
        for image in images:
            if isinstance(image, str) and image.strip():
                url = image.strip()
                if url not in cleaned:
                    cleaned.append(url)
            if len(cleaned) >= SAMPLE_IMAGE_LIMIT:
                break
        if cleaned:
            return cleaned
    return []


_CONTENT_TYPE_RE = re.compile(r"/digital/(comic|game|cg)/")


def _content_type(image_url: str) -> str | None:
    """Return the DMM asset-path work type (``comic``/``game``/``cg``).

    The package image URL embeds DMM's own work-type classification
    (``https://doujin-assets.dmm.co.jp/digital/comic/...``); ``comic`` is
    the manga category, which is how the manga-sample post picks its work.
    The segment was verified against the live ranking (known game
    d_834498 maps to ``game``; manga series map to ``comic``; a CG
    collection maps to ``cg``). An URL without that segment means the
    type is unknown (``None``).
    """
    match = _CONTENT_TYPE_RE.search(image_url or "")
    return match.group(1) if match else None


def _named(value: Any) -> dict[str, str | None] | None:
    """Keep only a non-empty DMM id/name pair."""
    if not isinstance(value, dict):
        return None
    name = str(value.get("name") or "").strip()
    if not name:
        return None
    identifier = str(value.get("id") or "").strip() or None
    return {"id": identifier, "name": name}


def _named_first(value: Any) -> dict[str, str | None] | None:
    """Return the first usable id/name pair from a dict or a list of dicts."""
    if isinstance(value, dict):
        return _named(value)
    if isinstance(value, list):
        for entry in value:
            named = _named(entry)
            if named:
                return named
    return None


def _circle(iteminfo: dict[str, Any]) -> dict[str, str | None] | None:
    """Resolve the circle for a normalized item.

    The DMM Web Service API has no ``circle`` key in ``iteminfo``; for the
    doujin floor the circle is returned as ``iteminfo.maker`` (a list of
    id/name pairs). Prefer an explicit ``circle`` entry when one is present
    so older fixtures and any future API change keep working.
    """
    return _named_first(iteminfo.get("circle")) or _named_first(iteminfo.get("maker"))


def _genres(iteminfo: Any) -> list[dict[str, str | None]]:
    values = iteminfo.get("genre") if isinstance(iteminfo, dict) else None
    if isinstance(values, dict):
        values = [values]
    if not isinstance(values, list):
        return []
    unique: dict[tuple[str | None, str], dict[str, str | None]] = {}
    for value in values:
        genre = _named(value)
        if genre:
            unique[(genre["id"], genre["name"])] = genre
    return sorted(unique.values(), key=lambda genre: (genre["name"], genre["id"] or ""))


def _release_date(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    # Accept an ISO calendar date, or the unambiguous date portion of an ISO timestamp.
    try:
        parsed = date.fromisoformat(text) if len(text) == 10 else datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return None
    return parsed.isoformat()


def normalize_items(raw: Any, *, service: str, floor: str) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        raise RuntimeError("FANZA API response has no items")

    normalized = []
    for rank, item in enumerate(raw, 1):
        content_id = str(item.get("content_id") or "").strip()
        if not content_id:
            raise RuntimeError("FANZA API item has no content_id")
        images = item.get("imageURL") or {}
        iteminfo = item.get("iteminfo") if isinstance(item.get("iteminfo"), dict) else {}
        price = _price(item)
        regular_price = _list_price(item)
        on_sale = regular_price is not None and regular_price > price
        discount_rate = round((regular_price - price) / regular_price * 100) if on_sale else None
        campaign = _campaign(item)
        image_url = str(images.get("large") or images.get("list") or images.get("small") or "")
        # A campaign period only bounds a sale when the price is actually
        # discounted; otherwise it is kept in ``campaign`` for reference.
        sale_end_raw = None
        if on_sale and isinstance(item.get("campaign"), dict):
            sale_end_raw = str(item["campaign"].get("date_end") or "").strip() or None
        normalized.append(
            {
                "rank": rank,
                "id": content_id,
                "key": content_id,
                "title": str(item.get("title") or ""),
                "price": price,
                "regular_price": regular_price,
                "discount_rate": discount_rate,
                "on_sale": on_sale,
                "campaign": campaign,
                "sale_end_raw": sale_end_raw,
                "sale_end": _release_date(sale_end_raw),
                "review_count": _review_count(item),
                "review_average": _review_average(item),
                "genres": _genres(iteminfo),
                "circle": _circle(iteminfo),
                "release_date": _release_date(item.get("date")),
                "url": str(item.get("URL") or ""),
                "affiliate_url": str(item.get("affiliateURL") or ""),
                "image_url": image_url,
                "sample_image_urls": _sample_image_urls(item),
                "content_type": _content_type(image_url),
                "service": service,
                "floor": floor,
            }
        )
    return normalized


class FanzaApiProvider(RankingProvider):
    def __init__(self, *, hits: int | None = None, service: str | None = None, floor: str | None = None):
        requested_hits = hits if hits is not None else int(os.getenv("FANZA_HITS", "100"))
        self.hits = max(20, min(requested_hits, 100))
        self.service = service or os.getenv("FANZA_SERVICE", DOUJIN_SERVICE)
        self.floor = floor or os.getenv("FANZA_FLOOR", DOUJIN_FLOOR)

    def fetch(self) -> list[dict[str, Any]]:
        api_id = os.getenv("DMM_API_ID")
        affiliate_id = os.getenv("DMM_AFFILIATE_ID")
        if not api_id or not affiliate_id:
            raise RuntimeError("DMM_API_ID and DMM_AFFILIATE_ID are required")
        params = {
            "api_id": api_id,
            "affiliate_id": affiliate_id,
            "site": SITE,
            "service": self.service,
            "floor": self.floor,
            "hits": self.hits,
            "sort": "rank",
            "output": "json",
        }
        payload = request_json(API_URL, params)
        result = payload.get("result") or {}
        if result.get("errors") or payload.get("errors"):
            raise RuntimeError("FANZA API returned an error")
        items = normalize_items(result.get("items"), service=self.service, floor=self.floor)
        if len(items) < 20:
            raise RuntimeError(f"FANZA API returned only {len(items)} items; at least 20 are required")
        return items
