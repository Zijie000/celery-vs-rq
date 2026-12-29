"""Track a personal watchlist of tickers.

    python3 -m watchlist add AAPL MSFT BTC-USD
    python3 -m watchlist refresh                 # fetch latest prices + stats
    python3 -m watchlist refresh --csv out.csv   # ...and export them
    python3 -m watchlist show                    # last fetched data, no network
    python3 -m watchlist export out.csv
    python3 -m watchlist remove MSFT
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .quotes import QuoteError, UnknownTicker, fetch_quote

FIELDS = [
    "ticker", "name", "currency", "price", "day_change_pct", "month_change_pct",
    "month_avg", "week52_low", "week52_high", "volume", "market_time", "fetched_at",
]


def default_path() -> Path:
    return Path(os.environ.get("WATCHLIST_FILE") or Path.home() / ".watchlist.json")


def load(path: Path) -> dict:
    """State is {"tickers": [...], "quotes": {ticker: last fetched quote}}."""
    if not path.exists():
        return {"tickers": [], "quotes": {}}
    try:
        state = json.loads(path.read_text())
        return {"tickers": list(state["tickers"]), "quotes": dict(state["quotes"])}
    except (ValueError, KeyError, TypeError) as exc:
        # Refuse to continue: saving now would overwrite the user's list.
        raise SystemExit(f"{path} is not a valid watchlist file; fix or move it") from exc


def save(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(path)  # atomic: an interrupted write keeps the old file


def fetch_many(tickers: list[str]) -> tuple[dict[str, dict], dict[str, QuoteError]]:
    def one(ticker):
        try:
            return ticker, fetch_quote(ticker)
        except QuoteError as exc:
            return ticker, exc

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(one, tickers))
    ok = {t: r for t, r in results if not isinstance(r, QuoteError)}
    failed = {t: r for t, r in results if isinstance(r, QuoteError)}
    return ok, failed


def _num(value, fmt: str = ",.2f", suffix: str = "") -> str:
    return "-" if value is None else f"{value:{fmt}}{suffix}"


def _range_position(q: dict) -> str:
    """Where the price sits between the 52-week low (0%) and high (100%)."""
    low, high = q.get("week52_low"), q.get("week52_high")
    if low is None or high is None or high <= low:
        return "-"
    return f"{(q['price'] - low) / (high - low):.0%}"


def format_report(state: dict) -> str:
    quotes = [state["quotes"][t] for t in state["tickers"] if t in state["quotes"]]
    header = ["TICKER", "PRICE", "CCY", "DAY", "1 MONTH", "1M AVG", "52W POS", "VOLUME", "AS OF (UTC)"]
    rows = [
        [
            q["ticker"], _num(q["price"]), q["currency"],
            _num(q["day_change_pct"], "+.2f", "%"), _num(q["month_change_pct"], "+.2f", "%"),
            _num(q["month_avg"]), _range_position(q), _num(q["volume"], ",.0f"),
            q["market_time"][:16].replace("T", " "),
        ]
        for q in quotes
    ]
    missing = [t for t in state["tickers"] if t not in state["quotes"]]
    lines = []
    if rows:
        widths = [max(len(r[i]) for r in [header, *rows]) for i in range(len(header))]
        for row in [header, *rows]:
            lines.append("  ".join(
                cell.ljust(w) if i == 0 else cell.rjust(w) for i, (cell, w) in enumerate(zip(row, widths))
            ))
    moves = [(q["day_change_pct"], q["ticker"]) for q in quotes if q["day_change_pct"] is not None]
    if moves:
        up = sum(m > 0 for m, _ in moves)
        down = sum(m < 0 for m, _ in moves)
        best, worst = max(moves), min(moves)
        lines += [
            "",
            f"{len(quotes)} tickers: {up} up, {down} down, {len(moves) - up - down} flat (day)",
            f"Average day change: {sum(m for m, _ in moves) / len(moves):+.2f}%",
            f"Best: {best[1]} {best[0]:+.2f}%   Worst: {worst[1]} {worst[0]:+.2f}%",
        ]
    if missing:
        lines.append(f"No data yet (run refresh): {', '.join(missing)}")
    return "\n".join(lines)


def export_csv(state: dict, path: Path) -> int:
    quotes = [state["quotes"][t] for t in state["tickers"] if t in state["quotes"]]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(quotes)
    return len(quotes)


def cmd_add(state: dict, tickers: list[str]) -> int:
    new = [t for t in dict.fromkeys(tickers) if t not in state["tickers"]]
    ok, failed = fetch_many(new)
    status = 0
    for ticker in new:
        error = failed.get(ticker)
        if isinstance(error, UnknownTicker):
            print(f"{ticker}: unknown ticker, not added", file=sys.stderr)
            status = 1
            continue
        state["tickers"].append(ticker)
        if error:  # can't verify right now; keep it and let refresh retry
            print(f"{ticker}: added, but no price yet ({error})", file=sys.stderr)
        else:
            state["quotes"][ticker] = ok[ticker]
            print(f"{ticker}: added")
    for ticker in set(tickers) - set(new):
        print(f"{ticker}: already on the watchlist")
    return status


def cmd_remove(state: dict, tickers: list[str]) -> int:
    status = 0
    for ticker in dict.fromkeys(tickers):
        if ticker in state["tickers"]:
            state["tickers"].remove(ticker)
            state["quotes"].pop(ticker, None)
            print(f"{ticker}: removed")
        else:
            print(f"{ticker}: not on the watchlist", file=sys.stderr)
            status = 1
    return status


def cmd_refresh(state: dict) -> int:
    ok, failed = fetch_many(state["tickers"])
    state["quotes"].update(ok)
    print(format_report(state))
    for ticker, error in failed.items():
        old = state["quotes"].get(ticker)
        note = f"; showing data fetched {old['fetched_at']}" if old else ""
        print(f"warning: {ticker}: {error}{note}", file=sys.stderr)
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="watchlist", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--file", type=Path, default=default_path(),
                        help="watchlist file (default: $WATCHLIST_FILE or ~/.watchlist.json)")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("add", "add tickers"), ("remove", "remove tickers")):
        sub.add_parser(name, help=text).add_argument("tickers", nargs="+", type=lambda s: s.strip().upper())
    sub.add_parser("refresh", help="fetch latest prices and print stats").add_argument(
        "--csv", type=Path, help="also export to this CSV file")
    sub.add_parser("show", help="print the last fetched data")
    sub.add_parser("export", help="export the last fetched data to CSV").add_argument("path", type=Path)
    args = parser.parse_args(argv)

    state = load(args.file)
    if args.command == "add":
        status = cmd_add(state, args.tickers)
        save(args.file, state)
        return status
    if args.command == "remove":
        status = cmd_remove(state, args.tickers)
        save(args.file, state)
        return status

    if not state["tickers"]:
        print("Watchlist is empty. Add tickers with: python3 -m watchlist add AAPL MSFT")
        return 0
    status = 0
    if args.command == "refresh":
        status = cmd_refresh(state)
        save(args.file, state)
        target = args.csv
    elif args.command == "show":
        print(format_report(state))
        target = None
    else:
        target = args.path
    if target:
        print(f"wrote {export_csv(state, target)} rows to {target}")
    return status
