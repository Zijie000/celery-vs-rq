"""Offline tests: quote fetching is faked."""

import csv
from datetime import datetime, timezone

import pytest

from watchlist import cli, quotes


def _ts(day):
    return int(datetime(2026, 1, day, 15, tzinfo=timezone.utc).timestamp())


def _payload(closes, price=110.0):
    return {"chart": {"result": [{
        "meta": {"symbol": "AAA", "currency": "USD", "regularMarketPrice": price,
                 "regularMarketTime": _ts(len(closes)), "gmtoffset": -18000,
                 "fiftyTwoWeekLow": 60, "fiftyTwoWeekHigh": 160},
        "timestamp": [_ts(d) for d in range(1, len(closes) + 1)],
        "indicators": {"quote": [{"close": closes}]},
    }]}}


def test_day_change_uses_previous_trading_day():
    q = quotes.parse(_payload([88.0, 100.0, None, 109.0]))  # last bar is today
    assert q["day_change_pct"] == pytest.approx(10.0)
    assert q["month_change_pct"] == pytest.approx(25.0)
    assert q["month_avg"] == pytest.approx(99.0)


def test_no_earlier_close_gives_no_day_change():
    assert quotes.parse(_payload([100.0]))["day_change_pct"] is None


def test_bad_payload_raises():
    with pytest.raises(quotes.QuoteError):
        quotes.parse({"chart": {"result": None}})


@pytest.fixture
def fake(monkeypatch):
    errors = {}

    def fetch(ticker):
        if ticker in errors:
            raise errors[ticker]
        return {**quotes.parse(_payload([100.0, 109.0])), "ticker": ticker}

    monkeypatch.setattr(cli, "fetch_quote", fetch)
    return errors


@pytest.fixture
def run(tmp_path):
    return lambda *args: cli.main(["--file", str(tmp_path / "w.json"), *args])


def test_add_dedupes_uppercases_and_rejects_unknown(fake, run, tmp_path):
    fake["NOPE"] = quotes.UnknownTicker("unknown ticker")
    assert run("add", "aaa", "AAA", "nope") == 1
    assert cli.load(tmp_path / "w.json")["tickers"] == ["AAA"]


def test_failed_refresh_keeps_old_quote(fake, run, capsys, tmp_path):
    run("add", "AAA", "BBB")
    fake["BBB"] = quotes.QuoteError("HTTP 500")
    assert run("refresh") == 1
    assert "showing data fetched" in capsys.readouterr().err
    assert set(cli.load(tmp_path / "w.json")["quotes"]) == {"AAA", "BBB"}


def test_csv_export_and_remove(fake, run, tmp_path):
    run("add", "AAA", "BBB")
    run("remove", "BBB")
    out = tmp_path / "out" / "w.csv"
    assert run("refresh", "--csv", str(out)) == 0
    rows = list(csv.DictReader(out.open()))
    assert [r["ticker"] for r in rows] == ["AAA"]
    assert float(rows[0]["price"]) == 110.0


def test_corrupt_file_is_not_overwritten(fake, run, tmp_path):
    (tmp_path / "w.json").write_text("{oops")
    with pytest.raises(SystemExit):
        run("add", "AAA")
    assert (tmp_path / "w.json").read_text() == "{oops"
