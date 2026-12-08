"""Run the sample queries and turn the responses into tidy DataFrames."""

from __future__ import annotations

import pandas as pd

from .client import GraphQLClient, GraphQLError, load_query

AAVE_URL = "https://api.v3.aave.com/graphql"
BITQUERY_URL = "https://streaming.bitquery.io/graphql"

ETHEREUM = 1
CORE_MARKET = "AaveV3Ethereum"


def _num(node: dict | None, *path: str) -> float:
    """Walk nested response objects; the APIs send decimals as strings."""
    for key in path:
        if node is None:
            return float("nan")
        node = node.get(key)
    return float("nan") if node is None else float(node)


def fetch_aave_reserves(
    client: GraphQLClient, chain_id: int = ETHEREUM, market_name: str = CORE_MARKET
) -> tuple[str, pd.DataFrame]:
    """Return (market address, one row per asset sorted by supplied USD)."""
    data = client.execute(load_query("aave_markets"), {"request": {"chainIds": [chain_id]}})
    market = next((m for m in data["markets"] if m["name"] == market_name), None)
    if market is None:
        raise GraphQLError(f"market {market_name!r} not found; got {[m['name'] for m in data['markets']]}")

    rows = [
        {
            "symbol": r["underlyingToken"]["symbol"],
            "address": r["underlyingToken"]["address"],
            "supplied_usd": _num(r, "size", "usd"),
            "borrowed_usd": _num(r, "borrowInfo", "total", "usd"),
            "supply_apy": _num(r, "supplyInfo", "apy", "value"),
            "borrow_apy": _num(r, "borrowInfo", "apy", "value"),
            "utilization": _num(r, "borrowInfo", "utilizationRate", "value"),
            "frozen_or_paused": r["isFrozen"] or r["isPaused"],
        }
        for r in market["reserves"]
    ]
    if not rows:
        raise GraphQLError(f"market {market_name!r} returned no reserves")
    df = pd.DataFrame(rows).sort_values("supplied_usd", ascending=False, ignore_index=True)
    return market["address"], df


def fetch_aave_apy_history(
    client: GraphQLClient,
    market: str,
    token: str,
    window: str = "LAST_SIX_MONTHS",
    chain_id: int = ETHEREUM,
) -> pd.DataFrame:
    """Return columns date, supply_apy, borrow_apy, oldest first."""
    request = {"chainId": chain_id, "market": market, "underlyingToken": token, "window": window}
    data = client.execute(load_query("aave_apy_history"), {"supply": request, "borrow": request})

    series = []
    for side in ("supply", "borrow"):
        # An unknown token address yields [] rather than an error.
        if not data[side]:
            raise GraphQLError(f"no {side} APY history for token {token}")
        series.append(
            pd.Series(
                {pd.Timestamp(s["date"]): _num(s, "avgRate", "value") for s in data[side]},
                name=f"{side}_apy",
            )
        )
    return pd.concat(series, axis=1).sort_index().rename_axis("date").reset_index()


def fetch_bitquery_ohlc(client: GraphQLClient, currency_id: str = "bid:bitcoin", days: int = 7) -> pd.DataFrame:
    """Return hourly candles: time, symbol, open, high, low, close, volume_usd."""
    data = client.execute(
        load_query("bitquery_ohlc"), {"currencyId": currency_id, "days": days, "limit": days * 24}
    )
    rows = [
        {
            "time": pd.Timestamp(c["Interval"]["Time"]["Start"]),
            "symbol": c["Currency"]["Symbol"],
            "open": _num(c, "Price", "Ohlc", "Open"),
            "high": _num(c, "Price", "Ohlc", "High"),
            "low": _num(c, "Price", "Ohlc", "Low"),
            "close": _num(c, "Price", "Ohlc", "Close"),
            "volume_usd": _num(c, "Volume", "Usd"),
        }
        for c in data["Trading"]["Currencies"]
    ]
    if not rows:
        raise GraphQLError(f"no candles for {currency_id!r} in the last {days} days")
    return pd.DataFrame(rows).drop_duplicates("time").sort_values("time", ignore_index=True)
