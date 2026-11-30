'''
tests/unit/test_data_cache.py
'''
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from src.core.results import Error, Result
from src.data.adapters.cache import CachedDataFeed
from src.data.domain.enums import TimeResolution
from src.data.domain.value import MarketBar

START = datetime(2026, 11, 1, tzinfo=timezone.utc)
END = datetime(2026, 11, 30, tzinfo=timezone.utc)
NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)   # after END, so END is "in the past"


def bar(day, vwap=None):
    return MarketBar(symbol="AAPL", timestamp=datetime(2026, 11, day, tzinfo=timezone.utc),
                     resolution=TimeResolution.DAILY,
                     open=Decimal("100.10"), high=Decimal("105"), low=Decimal("99"),
                     close=Decimal("104.25"), volume=Decimal("1000"), vwap=vwap)


class CountingProvider:
    def __init__(self, result):
        self.result = result
        self.calls = 0

    def get_historical_bars(self, symbol, start, end, timeframe=TimeResolution.DAILY):
        self.calls += 1
        return self.result


def test_first_call_fetches_second_call_reads_disk(tmp_path):
    provider = CountingProvider(Result.successful((bar(3, vwap=Decimal("102.5")), bar(4))))
    feed = CachedDataFeed(provider, tmp_path, clock=lambda: NOW)

    first = feed.get_historical_bars("AAPL", START, END)
    second = feed.get_historical_bars("AAPL", START, END)

    assert provider.calls == 1
    assert second.value == first.value          # exact Decimals and missing vwap survive the file
    assert len(list(tmp_path.glob("*.csv"))) == 1


def test_cache_survives_a_new_instance(tmp_path):
    '''the point of a disk cache: a restarted program doesn't re-download'''
    CachedDataFeed(CountingProvider(Result.successful((bar(3),))), tmp_path, clock=lambda: NOW) \
        .get_historical_bars("AAPL", START, END)
    provider = CountingProvider(Result.successful(()))
    result = CachedDataFeed(provider, tmp_path, clock=lambda: NOW).get_historical_bars("AAPL", START, END)
    assert provider.calls == 0
    assert result.value == (bar(3),)


def test_different_ranges_are_different_files(tmp_path):
    provider = CountingProvider(Result.successful(()))
    feed = CachedDataFeed(provider, tmp_path, clock=lambda: NOW)
    feed.get_historical_bars("AAPL", START, END)
    feed.get_historical_bars("AAPL", START, END, TimeResolution.MINUTE)
    feed.get_historical_bars("MSFT", START, END)
    assert provider.calls == 3


def test_failures_are_not_cached(tmp_path):
    provider = CountingProvider(Result.failure(Error.connection_failed("down", None)))
    feed = CachedDataFeed(provider, tmp_path, clock=lambda: NOW)
    assert not feed.get_historical_bars("AAPL", START, END).is_success
    feed.get_historical_bars("AAPL", START, END)
    assert provider.calls == 2
    assert list(tmp_path.glob("*")) == []


def test_requests_ending_in_the_future_are_not_cached(tmp_path):
    provider = CountingProvider(Result.successful((bar(3),)))
    feed = CachedDataFeed(provider, tmp_path, clock=lambda: datetime(2026, 11, 10, tzinfo=timezone.utc))
    feed.get_historical_bars("AAPL", START, END)
    feed.get_historical_bars("AAPL", START, END)
    assert provider.calls == 2


def test_symbol_with_slash_makes_a_safe_filename(tmp_path):
    feed = CachedDataFeed(CountingProvider(Result.successful(())), tmp_path, clock=lambda: NOW)
    feed.get_historical_bars("BTC/USD", START, END)
    [path] = tmp_path.glob("*.csv")
    assert path.name.startswith("BTC-USD_DAILY_")


class TaggedProvider(CountingProvider):
    cache_tag = "iex-split"


def test_provider_cache_tag_goes_in_the_filename(tmp_path):
    CachedDataFeed(TaggedProvider(Result.successful(())), tmp_path, clock=lambda: NOW) \
        .get_historical_bars("AAPL", START, END)
    [path] = tmp_path.glob("*.csv")
    assert path.name.startswith("AAPL_DAILY_iex-split_")


def test_differently_tagged_providers_do_not_share_files(tmp_path):
    CachedDataFeed(TaggedProvider(Result.successful((bar(3),))), tmp_path, clock=lambda: NOW) \
        .get_historical_bars("AAPL", START, END)
    raw = CountingProvider(Result.successful(()))
    CachedDataFeed(raw, tmp_path, clock=lambda: NOW).get_historical_bars("AAPL", START, END)
    assert raw.calls == 1


def test_files_older_than_max_age_are_refetched(tmp_path):
    provider = CountingProvider(Result.successful((bar(3),)))
    feed = CachedDataFeed(provider, tmp_path, clock=lambda: NOW, max_age=timedelta(days=7))
    feed.get_historical_bars("AAPL", START, END)
    [path] = tmp_path.glob("*.csv")
    eight_days_ago = (NOW - timedelta(days=8)).timestamp()
    os.utime(path, (eight_days_ago, eight_days_ago))
    feed.get_historical_bars("AAPL", START, END)
    assert provider.calls == 2


def test_files_within_max_age_are_used(tmp_path):
    provider = CountingProvider(Result.successful((bar(3),)))
    feed = CachedDataFeed(provider, tmp_path, clock=lambda: NOW, max_age=timedelta(days=7))
    feed.get_historical_bars("AAPL", START, END)
    [path] = tmp_path.glob("*.csv")
    two_days_ago = (NOW - timedelta(days=2)).timestamp()
    os.utime(path, (two_days_ago, two_days_ago))
    feed.get_historical_bars("AAPL", START, END)
    assert provider.calls == 1


def test_live_bars_pass_through_uncached(tmp_path):
    class Live(CountingProvider):
        def drain_live(self): return [bar(3)]
    assert CachedDataFeed(Live(Result.successful(())), tmp_path).drain_live() == [bar(3)]
