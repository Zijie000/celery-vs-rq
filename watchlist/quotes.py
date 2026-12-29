"""Fetch quotes from Yahoo Finance's chart endpoint.

No API key is needed, but the endpoint is unofficial and undocumented: it can
change or rate-limit without notice. Everything that depends on it is here.
"""

from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import quote

import requests
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
HEADERS = {"User-Agent": "watchlist-cli/0.1"}


class QuoteError(Exception):
    """The quote could not be fetched."""


class UnknownTicker(QuoteError):
    """The API has no data for this symbol."""


class _Transient(QuoteError):
    pass


@retry(
    retry=retry_if_exception_type(_Transient),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, max=5),
    reraise=True,
)
def _get(ticker: str) -> dict:
    try:
        resp = requests.get(
            URL.format(quote(ticker, safe="")),
            params={"range": "1mo", "interval": "1d"},
            headers=HEADERS,
            timeout=15,
        )
    except (requests.ConnectionError, requests.Timeout) as exc:
        raise _Transient(f"network error: {type(exc).__name__}") from exc
    if resp.status_code == 404:
        raise UnknownTicker("unknown ticker")
    if resp.status_code == 429 or resp.status_code >= 500:
        raise _Transient(f"HTTP {resp.status_code}")
    if not resp.ok:
        raise QuoteError(f"HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        raise QuoteError("response was not JSON") from exc


def _pct(new: float, old: float | None) -> float | None:
    return (new / old - 1) * 100 if old else None


def parse(payload: dict) -> dict:
    """Turn a chart response into a flat quote."""
    try:
        result = payload["chart"]["result"][0]
        meta = result["meta"]
        price = float(meta["regularMarketPrice"])
        offset = meta.get("gmtoffset", 0)
        closes = result["indicators"]["quote"][0].get("close", [])

        def day(ts):  # calendar date at the exchange
            return datetime.fromtimestamp(ts + offset, timezone.utc).date()

        today = day(meta["regularMarketTime"])
        # Days without a trade come back as null.
        history = [(day(ts), c) for ts, c in zip(result.get("timestamp", []), closes) if c is not None]
    except (KeyError, IndexError, TypeError) as exc:
        raise QuoteError("unexpected response format") from exc

    earlier = [c for d, c in history if d < today]
    month = [c for _, c in history] or [price]
    return {
        "ticker": meta["symbol"],
        "name": meta.get("shortName") or meta.get("longName") or "",
        "currency": meta.get("currency", ""),
        "price": price,
        "day_change_pct": _pct(price, earlier[-1] if earlier else None),
        "month_change_pct": _pct(price, month[0]),
        "month_avg": sum(month) / len(month),
        "week52_low": meta.get("fiftyTwoWeekLow"),
        "week52_high": meta.get("fiftyTwoWeekHigh"),
        "volume": meta.get("regularMarketVolume"),
        "market_time": datetime.fromtimestamp(meta["regularMarketTime"], timezone.utc).isoformat(),
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def fetch_quote(ticker: str) -> dict:
    return parse(_get(ticker))
