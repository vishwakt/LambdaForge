"""Crowd mood from the AssetFeed Sentiment Index, for the optional risk rule.

The index runs from 0 (very bearish) to 100 (very bullish), one value per UTC
day. A null day has too few posts to tell and is skipped, never read as 0.
https://assetfeed.com/market-data/api?utm_source=github&utm_medium=pr&utm_campaign=integrations&utm_content=LambdaForge

``crowd_mood`` never raises: with no key, no data or no answer it returns
None, and the risk rule lets the buy through.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

logger = logging.getLogger("stock-trader")

API_URL = "https://api.assetfeed.com/api/v2/get_chart_data"
DAYS = 7
TIMEOUT_SECONDS = 5
# After a failed request, how long before any symbol is asked about again. The
# monitor runs every minute, and a slow API must not stall it on every signal.
RETRY_AFTER_SECONDS = 900


@dataclass(frozen=True)
class Mood:
    value: float  # 0 (very bearish) to 100 (very bullish)
    day: str  # YYYY-MM-DD, UTC


# Kept across warm Lambda invocations: the index changes once a day, and a
# rejected signal comes back every minute.
_cache: dict[str, Mood | None] = {}
_cache_day = None
_paused_until = 0.0


def clear_cache() -> None:
    global _cache_day, _paused_until
    _cache.clear()
    _cache_day = None
    _paused_until = 0.0


def latest_mood(series: list[dict]) -> Mood | None:
    """The newest day that has a value, or None if none of them does."""
    readings = [p for p in series if p["value"] is not None]
    if not readings:
        return None
    newest = max(readings, key=lambda p: p["date"])
    return Mood(value=float(newest["value"]), day=newest["date"])


def _fetch(symbol: str, key: str) -> Mood | None:
    # The watchlist holds stocks and ETFs and doesn't say which is which. The
    # API answers 404 or 422 when there is no such series.
    for asset_class in ("stock", "etf"):
        query = urlencode(
            {"class": asset_class, "identifier": symbol, "kind": "index", "days": DAYS}
        )
        request = Request(
            f"{API_URL}?{query}",
            headers={"Authorization": f"Bearer {key}", "User-Agent": "LambdaForge"},
        )
        try:
            with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                return latest_mood(json.load(response)["data"]["series"])
        except HTTPError as e:
            if e.code not in (404, 422):
                raise
    return None


def _explain(error: Exception) -> str:
    """Name the failures that the owner of the key can act on."""
    code = error.code if isinstance(error, HTTPError) else None
    if code == 401:
        return "AssetFeed rejected the API key (HTTP 401)"
    if code == 403:
        return "AssetFeed refused the request for this key (HTTP 403)"
    if code in (402, 429):
        return f"AssetFeed request limit of the key is reached (HTTP {code})"
    return f"AssetFeed request failed: {error}"


def crowd_mood(symbol: str) -> Mood | None:
    """The latest sentiment reading for a stock or ETF, or None if unknown."""
    global _cache_day, _paused_until

    key = os.getenv("ASSETFEED_API_KEY")
    if not key:
        logger.warning("Crowd mood check skipped: ASSETFEED_API_KEY is not set")
        return None

    today = datetime.now(UTC).date()
    if today != _cache_day:
        _cache.clear()
        _cache_day = today
    if symbol in _cache:
        return _cache[symbol]
    if time.monotonic() < _paused_until:
        return None

    try:
        mood = _fetch(symbol, key)
    except Exception as e:
        logger.warning("Crowd mood check skipped: %s", _explain(e))
        _paused_until = time.monotonic() + RETRY_AFTER_SECONDS
        return None

    if mood is None:
        logger.info("Crowd mood check skipped: no sentiment value for %s", symbol)
    _cache[symbol] = mood
    return mood
