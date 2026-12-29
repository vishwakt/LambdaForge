"""The optional crowd mood rule: the AssetFeed client and the risk check.

Every request is mocked at ``urlopen``; nothing here touches the network.
"""

import io
import json
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from src import mood
from src.config import AppConfig, RiskConfig
from src.risk import RiskManager, RiskVerdict
from src.ssm_config import apply_ssm_params
from src.strategies.base import Action, Signal


def day(days_ago: int) -> str:
    return (datetime.now(UTC).date() - timedelta(days=days_ago)).isoformat()


def series(*values) -> list[dict]:
    """Daily points, oldest first, ending the day before yesterday."""
    last = len(values) + 1
    return [{"date": day(last - i), "value": v} for i, v in enumerate(values)]


def reply(points: list[dict]) -> io.BytesIO:
    body = {"success": True, "data": {"kind": "index", "days": 7, "series": points}}
    return io.BytesIO(json.dumps(body).encode())


def refused(code: int) -> HTTPError:
    return HTTPError(mood.API_URL, code, "refused", None, None)


class FakeAPI:
    """Stands in for urlopen: replies by asset class, and records the requests."""

    def __init__(self, stock=None, etf=None):
        self.answers = {"stock": stock, "etf": etf}
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append((request, timeout))
        query = parse_qs(urlsplit(request.full_url).query)
        answer = self.answers[query["class"][0]]
        if answer is None:
            raise refused(422)
        if isinstance(answer, Exception):
            raise answer
        return reply(answer)


class NoHistory:
    def exited_since(self, symbol, since):
        return False

    def get_previous_snapshot(self):
        return None


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    mood.clear_cache()
    monkeypatch.setenv("ASSETFEED_API_KEY", "test-key")
    yield
    mood.clear_cache()


@pytest.fixture
def api(monkeypatch):
    def install(**answers):
        fake = FakeAPI(**answers)
        monkeypatch.setattr(mood, "urlopen", fake)
        return fake

    return install


def check(min_mood=40.0, action=Action.BUY, confidence=0.8, symbol="AAPL"):
    manager = RiskManager(RiskConfig(min_mood=min_mood), NoHistory())
    signal = Signal(
        symbol=symbol,
        action=action,
        confidence=confidence,
        reason="test",
        entry_price=100.0,
        stop_loss=95.0,
    )
    account = {"portfolio_value": 100_000.0, "cash": 50_000.0, "equity": 100_000.0}
    return manager.check(signal, account, [])


class TestRule:
    def test_bearish_crowd_rejects_the_buy(self, api):
        api(stock=series(55, 52, 50, 47, 41, 36, 31))

        result = check()

        assert result.verdict == RiskVerdict.REJECTED
        assert result.approved_qty == 0
        assert result.rejection_reasons == [
            f"Crowd mood 31/100 on {day(2)} is below the minimum 40 "
            "(AssetFeed Sentiment Index)"
        ]

    def test_reading_at_the_minimum_passes(self, api):
        api(stock=series(20, 22, 25, 28, 30, 35, 40))

        assert check().verdict == RiskVerdict.APPROVED

    def test_off_by_default_and_asks_nothing(self, api):
        fake = api(stock=series(*[5] * 7))

        assert RiskConfig().min_mood == 0
        assert check(min_mood=0).verdict == RiskVerdict.APPROVED
        assert fake.requests == []

    def test_sells_are_never_checked(self, api):
        fake = api(stock=series(*[5] * 7))

        assert check(action=Action.SELL).verdict == RiskVerdict.APPROVED
        assert fake.requests == []

    def test_a_buy_already_refused_asks_nothing(self, api):
        fake = api(stock=series(*[5] * 7))

        assert check(confidence=0.1).verdict == RiskVerdict.REJECTED
        assert fake.requests == []


class TestRequest:
    def test_asks_for_seven_days_of_the_index(self, api):
        fake = api(stock=series(*[60] * 7))

        check()

        ((request, timeout),) = fake.requests
        url = urlsplit(request.full_url)
        assert f"{url.scheme}://{url.netloc}{url.path}" == (
            "https://api.assetfeed.com/api/v2/get_chart_data"
        )
        assert parse_qs(url.query) == {
            "class": ["stock"],
            "identifier": ["AAPL"],
            "kind": ["index"],
            "days": ["7"],
        }
        assert request.get_header("Authorization") == "Bearer test-key"
        assert timeout == mood.TIMEOUT_SECONDS

    def test_an_etf_is_asked_for_as_an_etf(self, api):
        fake = api(etf=series(*[10] * 7))

        assert check(symbol="SPY").verdict == RiskVerdict.REJECTED
        assert len(fake.requests) == 2

    def test_one_request_per_symbol_per_day(self, api):
        fake = api(stock=series(*[60] * 7))

        check()
        check()

        assert len(fake.requests) == 1

    def test_a_symbol_with_no_index_is_not_asked_again(self, api):
        fake = api()

        assert check().verdict == RiskVerdict.APPROVED
        assert check().verdict == RiskVerdict.APPROVED
        assert len(fake.requests) == 2  # as a stock, then as an ETF


class TestNullDays:
    """A null day has too few posts to tell. It is never read as 0."""

    def test_latest_days_null_uses_the_last_day_with_a_value(self, api):
        api(stock=series(50, 50, 50, 50, 33, None, None))

        assert check().rejection_reasons[0].startswith(f"Crowd mood 33/100 on {day(4)}")

    def test_null_in_the_latest_day_is_not_a_bearish_reading(self, api):
        api(stock=series(70, 70, None, 70, 70, 70, None))

        assert check().verdict == RiskVerdict.APPROVED

    def test_a_week_of_nulls_lets_the_buy_through(self, api, caplog):
        caplog.set_level("INFO", logger="stock-trader")
        api(stock=series(*[None] * 7))

        assert check().verdict == RiskVerdict.APPROVED
        assert "no sentiment value for AAPL" in caplog.text

    def test_an_empty_series_lets_the_buy_through(self, api):
        api(stock=[])

        assert check().verdict == RiskVerdict.APPROVED


class TestUnavailable:
    """The rule never stops trading just because it cannot read the mood."""

    def test_no_key_asks_nothing(self, api, monkeypatch, caplog):
        fake = api(stock=series(*[5] * 7))
        monkeypatch.delenv("ASSETFEED_API_KEY")

        assert check().verdict == RiskVerdict.APPROVED
        assert fake.requests == []
        assert "ASSETFEED_API_KEY" in caplog.text

    @pytest.mark.parametrize(
        "error",
        [refused(401), refused(429), refused(500), URLError("down"), TimeoutError()],
    )
    def test_a_failed_request_pauses_every_symbol(self, api, error):
        fake = api(stock=error)

        assert check().verdict == RiskVerdict.APPROVED
        assert check(symbol="MSFT").verdict == RiskVerdict.APPROVED
        assert len(fake.requests) == 1

    @pytest.mark.parametrize(
        "code,text",
        [
            (401, "AssetFeed rejected the API key"),
            (402, "AssetFeed request limit of the key is reached"),
            (403, "AssetFeed refused the request for this key"),
            (429, "AssetFeed request limit of the key is reached"),
        ],
    )
    def test_key_and_limit_failures_are_named_in_the_log(self, api, caplog, code, text):
        api(stock=refused(code))

        assert check().verdict == RiskVerdict.APPROVED
        assert f"Crowd mood check skipped: {text}" in caplog.text

    def test_asks_again_after_the_pause(self, api, monkeypatch):
        clock = [1000.0]
        monkeypatch.setattr(mood.time, "monotonic", lambda: clock[0])
        api(stock=URLError("down"))
        check()
        api(stock=series(*[10] * 7))

        clock[0] += mood.RETRY_AFTER_SECONDS + 1

        assert check().verdict == RiskVerdict.REJECTED

    def test_an_unreadable_reply_lets_the_buy_through(self, monkeypatch):
        monkeypatch.setattr(
            mood, "urlopen", lambda request, timeout: io.BytesIO(b"<html>")
        )

        assert check().verdict == RiskVerdict.APPROVED


class TestSettings:
    def test_ssm_sets_the_minimum_and_the_key(self, monkeypatch):
        monkeypatch.delenv("ASSETFEED_API_KEY")
        config = AppConfig()

        apply_ssm_params(config, {"min_mood": "35", "assetfeed_api_key": "from-ssm"})

        assert config.risk.min_mood == 35.0
        assert mood.os.environ["ASSETFEED_API_KEY"] == "from-ssm"
