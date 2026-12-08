"""Offline tests: the HTTP session is faked, so no network or token is needed."""

import math

import pytest
import requests

from graphql_finance import charts, demo, sources
from graphql_finance.client import GraphQLClient, GraphQLError, TransientError


class FakeResponse:
    def __init__(self, body=None, status=200, text=""):
        self.status_code = status
        self.ok = status < 400
        self.text = text
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("not JSON")
        return self._body


class FakeSession:
    """Replays the given responses (or exceptions) and records each request."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def client_for(*replies, **kwargs):
    return GraphQLClient("https://example.test/graphql", session=FakeSession(*replies), initial_wait=0, **kwargs)


def ok(data):
    return FakeResponse({"data": data})


def test_sends_query_variables_and_token():
    client = client_for(ok({"x": 1}), token="secret")
    assert client.execute("query Q { x }", {"a": 2}) == {"x": 1}
    call = client.session.calls[0]
    assert call["json"] == {"query": "query Q { x }", "variables": {"a": 2}}
    assert call["headers"] == {"Authorization": "Bearer secret"}


def test_errors_in_a_200_response_raise_without_retry():
    client = client_for(FakeResponse({"data": {"x": None}, "errors": [{"message": "Unknown field"}]}))
    with pytest.raises(GraphQLError, match="Unknown field"):
        client.execute("{ x }")
    assert len(client.session.calls) == 1


@pytest.mark.parametrize("failure", [FakeResponse(status=429), FakeResponse(status=503), requests.Timeout("slow")])
def test_transient_failures_are_retried(failure):
    client = client_for(failure, ok({"x": 1}))
    assert client.execute("{ x }") == {"x": 1}
    assert len(client.session.calls) == 2


def test_gives_up_after_max_attempts():
    client = client_for(*[FakeResponse(status=500)] * 3, max_attempts=3)
    with pytest.raises(TransientError):
        client.execute("{ x }")
    assert len(client.session.calls) == 3


@pytest.mark.parametrize("response, message", [
    (FakeResponse(status=401, text="Unauthorized"), "token"),
    (FakeResponse(status=200, text="<html>"), "non-JSON"),
])
def test_unusable_responses_raise(response, message):
    with pytest.raises(GraphQLError, match=message):
        client_for(response).execute("{ x }")


def _reserve(symbol, usd, borrowable=True):
    return {
        "underlyingToken": {"symbol": symbol, "address": f"0x{symbol}"},
        "isFrozen": False,
        "isPaused": False,
        "size": {"usd": str(usd)},
        "supplyInfo": {"apy": {"value": "0.02"}},
        "borrowInfo": {
            "apy": {"value": "0.03"},
            "total": {"usd": str(usd / 2)},
            "utilizationRate": {"value": "0.5"},
        } if borrowable else None,
    }


MARKETS = {"markets": [
    {"name": "Other", "address": "0xother", "reserves": []},
    {"name": "AaveV3Ethereum", "address": "0xcore",
     "reserves": [_reserve("SMALL", 10), _reserve("BIG", 100, borrowable=False)]},
]}


def test_reserves_are_parsed_and_sorted():
    market, df = sources.fetch_aave_reserves(client_for(ok(MARKETS)))
    assert market == "0xcore"
    assert list(df["symbol"]) == ["BIG", "SMALL"]
    assert df["supplied_usd"].tolist() == [100.0, 10.0]
    assert math.isnan(df["borrow_apy"][0])  # not borrowable is not the same as 0%
    assert df["borrow_apy"][1] == 0.03


def test_missing_market_raises():
    with pytest.raises(GraphQLError, match="not found"):
        sources.fetch_aave_reserves(client_for(ok({"markets": []})))


def _sample(date, value):
    return {"date": date, "avgRate": {"value": value}}


HISTORY = {  # newest first, as the API returns it
    "supply": [_sample("2026-01-02T00:00:00Z", "0.04"), _sample("2026-01-01T00:00:00Z", "0.03")],
    "borrow": [_sample("2026-01-02T00:00:00Z", "0.06"), _sample("2026-01-01T00:00:00Z", "0.05")],
}


def test_apy_history_is_oldest_first():
    df = sources.fetch_aave_apy_history(client_for(ok(HISTORY)), "0xcore", "0xusdc")
    assert df["supply_apy"].tolist() == [0.03, 0.04]
    assert df["borrow_apy"].tolist() == [0.05, 0.06]


def test_empty_apy_history_raises():
    with pytest.raises(GraphQLError, match="no supply APY history"):
        sources.fetch_aave_apy_history(client_for(ok({"supply": [], "borrow": []})), "0xcore", "0xbad")


def _candle(start, close):
    # Shape follows Bitquery's documented fields; not captured from a live call.
    return {
        "Currency": {"Id": "bid:bitcoin", "Symbol": "BTC"},
        "Interval": {"Time": {"Start": start}},
        "Volume": {"Usd": "1000"},
        "Price": {"Ohlc": {"Open": 100, "High": 120, "Low": 90, "Close": close}},
    }


CANDLES = {"Trading": {"Currencies": [_candle("2026-01-01T01:00:00Z", 95), _candle("2026-01-01T00:00:00Z", 110)]}}


def test_bitquery_candles_are_parsed():
    client = client_for(ok(CANDLES))
    df = sources.fetch_bitquery_ohlc(client, days=2)
    assert df["close"].tolist() == [110, 95]
    assert client.session.calls[0]["json"]["variables"] == {"currencyId": "bid:bitcoin", "days": 2, "limit": 48}


def test_charts_render(tmp_path):
    _, reserves = sources.fetch_aave_reserves(client_for(ok(MARKETS)))
    history = sources.fetch_aave_apy_history(client_for(ok(HISTORY)), "0xcore", "0xusdc")
    candles = sources.fetch_bitquery_ohlc(client_for(ok(CANDLES)))
    for path in (
        charts.render_reserves(reserves, tmp_path / "r.png", "now"),
        charts.render_apy_history({"USDC": history}, tmp_path / "h.png", "now"),
        charts.render_ohlc(candles, tmp_path / "o.png", "now"),
    ):
        assert path.stat().st_size > 0


def test_demo_reports_failure_with_exit_code(monkeypatch, tmp_path, capsys):
    def boom(*args, **kwargs):
        raise GraphQLError("endpoint down")

    monkeypatch.delenv("BITQUERY_TOKEN", raising=False)
    monkeypatch.setattr(demo, "run_aave", boom)
    assert demo.main(["--out", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert "endpoint down" in captured.err
    assert "skipping the Bitquery chart" in captured.out
