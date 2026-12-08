"""Query financial GraphQL APIs and save charts + CSVs.

    python3 -m graphql_finance.demo
    python3 -m graphql_finance.demo --assets USDC WBTC --window LAST_YEAR
    BITQUERY_TOKEN=... python3 -m graphql_finance.demo --currency bid:ethereum

Aave needs no key. The Bitquery chart is skipped unless BITQUERY_TOKEN is set.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import charts, sources
from .client import GraphQLClient, GraphQLError

WINDOWS = ["LAST_DAY", "LAST_WEEK", "LAST_MONTH", "LAST_SIX_MONTHS", "LAST_YEAR"]


def run_aave(client: GraphQLClient, assets: list[str], window: str, out: Path, as_of: str) -> None:
    market, reserves = sources.fetch_aave_reserves(client)
    reserves.to_csv(out / "aave_reserves.csv", index=False)
    print(reserves.head(10).drop(columns="address").to_string(index=False))
    print("wrote", charts.render_reserves(reserves, out / "aave_reserves.png", as_of))

    addresses = dict(zip(reserves["symbol"], reserves["address"]))
    unknown = [a for a in assets if a not in addresses]
    if unknown:
        raise GraphQLError(f"unknown asset(s) {unknown}; available: {sorted(addresses)}")

    history = {}
    for symbol in assets:
        history[symbol] = sources.fetch_aave_apy_history(client, market, addresses[symbol], window)
        history[symbol].to_csv(out / f"aave_apy_{symbol}.csv", index=False)
    print("wrote", charts.render_apy_history(history, out / "aave_apy_history.png", as_of))


def run_bitquery(client: GraphQLClient, currency: str, days: int, out: Path, as_of: str) -> None:
    candles = sources.fetch_bitquery_ohlc(client, currency, days)
    candles.to_csv(out / "bitquery_ohlc.csv", index=False)
    print("wrote", charts.render_ohlc(candles, out / "bitquery_ohlc.png", as_of))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--assets", nargs="+", default=["USDC", "USDT", "WETH"], help="Aave asset symbols")
    parser.add_argument("--window", choices=WINDOWS, default="LAST_SIX_MONTHS", help="APY history window")
    parser.add_argument("--currency", default="bid:bitcoin", help="Bitquery currency id")
    parser.add_argument("--days", type=int, default=7, choices=range(1, 31), metavar="1-30",
                        help="Bitquery candle history")
    parser.add_argument("--out", type=Path, default=Path(__file__).parent / "output")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args.out.mkdir(parents=True, exist_ok=True)
    as_of = f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC"

    jobs = [("Aave", lambda: run_aave(GraphQLClient(sources.AAVE_URL), args.assets, args.window,
                                      args.out, as_of))]
    token = os.environ.get("BITQUERY_TOKEN")
    if token:
        jobs.append(("Bitquery", lambda: run_bitquery(GraphQLClient(sources.BITQUERY_URL, token=token),
                                                      args.currency, args.days, args.out, as_of)))
    else:
        print("BITQUERY_TOKEN not set: skipping the Bitquery chart")

    failed = False
    for name, job in jobs:  # one source being down should not block the other
        try:
            job()
        except GraphQLError as exc:
            print(f"{name} failed: {exc}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
