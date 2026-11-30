'''
tests/unit/test_data_adapters.py
'''
import ast
import asyncio
import pathlib
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

pytest.importorskip("alpaca")

from alpaca.data.enums import Adjustment, DataFeed

from src.core.results import ErrorCode
from src.data.adapters.alpaca import AlpacaDataFeed
from src.data.domain.enums import TimeResolution


def raw_bar(**overrides):
    fields = dict(symbol="AAPL", timestamp=datetime(2026, 11, 3, tzinfo=timezone.utc),
                  open=100.0, high=105.0, low=99.0, close=104.0, volume=1000.0,
                  vwap=102.5, trade_count=37.0)
    fields.update(overrides)
    return SimpleNamespace(**fields)


def test_alpaca_bar_translates():
    bar = AlpacaDataFeed.bar_from_alpaca(raw_bar(), TimeResolution.DAILY)
    assert bar.close == Decimal("104.0")
    assert bar.vwap == Decimal("102.5")


def test_alpaca_bar_without_optional_fields():
    raw = raw_bar()
    del raw.vwap, raw.trade_count
    bar = AlpacaDataFeed.bar_from_alpaca(raw, TimeResolution.MINUTE)
    assert bar.vwap is None and bar.trade_count is None


def test_bad_vendor_data_is_rejected_at_the_boundary():
    with pytest.raises(ValueError):
        AlpacaDataFeed.bar_from_alpaca(raw_bar(low=200.0), TimeResolution.DAILY)


class FakeClient:
    '''Stands in for StockHistoricalDataClient. get_stock_bars returns an object with .data like Alpaca's BarSet'''
    def __init__(self, data=None, error=None):
        self._data, self._error = data or {}, error
        self.requests = []

    def get_stock_bars(self, request):
        self.requests.append(request)
        if self._error:
            raise self._error
        return SimpleNamespace(data=self._data)


START = datetime(2026, 11, 1, tzinfo=timezone.utc)
END = datetime(2026, 11, 30, tzinfo=timezone.utc)


def feed(**client_kwargs):
    return AlpacaDataFeed("key", "secret", client=FakeClient(**client_kwargs))


def test_fetch_translates_and_sorts_oldest_first():
    later = raw_bar(timestamp=datetime(2026, 11, 4, tzinfo=timezone.utc))
    earlier = raw_bar(timestamp=datetime(2026, 11, 3, tzinfo=timezone.utc))
    result = feed(data={"AAPL": [later, earlier]}).get_historical_bars("AAPL", START, END)
    assert result.is_success
    assert [b.timestamp.day for b in result.value] == [3, 4]


def test_fetch_symbol_with_no_data_is_empty_success():
    result = feed(data={}).get_historical_bars("AAPL", START, END)
    assert result.is_success and result.value == ()


def test_client_error_becomes_connection_failure():
    result = feed(error=RuntimeError("401 unauthorized")).get_historical_bars("AAPL", START, END)
    assert not result.is_success
    assert result.error.code == ErrorCode.CONNECTION_FAILURE
    assert result.error.details["symbol"] == "AAPL"


def test_bad_bar_from_alpaca_becomes_invalid_data():
    result = feed(data={"AAPL": [raw_bar(low=200.0)]}).get_historical_bars("AAPL", START, END)
    assert not result.is_success
    assert result.error.code == ErrorCode.INVALID_DATA


def test_history_request_is_split_adjusted_on_the_iex_feed():
    client = FakeClient(data={})
    AlpacaDataFeed("key", "secret", client=client).get_historical_bars("AAPL", START, END)
    [request] = client.requests
    assert request.adjustment == Adjustment.SPLIT
    assert request.feed == DataFeed.IEX


def test_cache_tag_names_feed_and_adjustment():
    assert feed().cache_tag == "iex-split"
    raw = AlpacaDataFeed("key", "secret", client=FakeClient(), adjustment=Adjustment.RAW)
    assert raw.cache_tag == "iex-raw"


class FakeStream:
    '''Stands in for StockDataStream: run() blocks like the real one and calls the handler from its own thread'''
    def __init__(self, raws):
        self.raws = raws
        self.handler = None
        self.symbols = None
        self.run_thread = None
        self._stop = threading.Event()

    def subscribe_bars(self, handler, *symbols):
        self.handler, self.symbols = handler, symbols

    def run(self):
        self.run_thread = threading.current_thread()
        for raw in self.raws:
            asyncio.run(self.handler(raw))
        self._stop.wait(5)

    def stop(self):
        self._stop.set()


def wait_for(fn, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = fn()
        if result:
            return result
        time.sleep(0.01)
    return fn()


def test_stream_runs_on_its_own_thread_and_queues_bars():
    stream = FakeStream([raw_bar(timestamp=datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)),
                         raw_bar(timestamp=datetime(2026, 11, 30, 15, 1, tzinfo=timezone.utc))])
    alpaca = AlpacaDataFeed("key", "secret", client=FakeClient(), stream=stream)
    alpaca.start_stream(["AAPL"])
    got = []
    wait_for(lambda: got.extend(alpaca.drain_live()) or len(got) == 2)
    alpaca.stop_stream()
    assert stream.symbols == ("AAPL",)
    assert stream.run_thread is not threading.main_thread()
    assert [b.resolution for b in got] == [TimeResolution.MINUTE] * 2
    assert got[0].close == Decimal("104.0")


def test_bad_live_bar_is_dropped_and_the_stream_keeps_going():
    stream = FakeStream([raw_bar(low=200.0), raw_bar()])
    alpaca = AlpacaDataFeed("key", "secret", client=FakeClient(), stream=stream)
    alpaca.start_stream(["AAPL"])
    got = []
    wait_for(lambda: got.extend(alpaca.drain_live()) or len(got) == 1)
    alpaca.stop_stream()
    assert len(got) == 1


def test_drain_live_empty_and_stop_joins_thread():
    alpaca = AlpacaDataFeed("key", "secret", client=FakeClient(), stream=FakeStream([]))
    assert alpaca.drain_live() == []
    alpaca.start_stream(["AAPL"])
    thread = alpaca._thread
    alpaca.stop_stream()
    assert not thread.is_alive()


def test_starting_twice_is_an_error():
    alpaca = AlpacaDataFeed("key", "secret", client=FakeClient(), stream=FakeStream([]))
    alpaca.start_stream(["AAPL"])
    try:
        with pytest.raises(RuntimeError):
            alpaca.start_stream(["AAPL"])
    finally:
        alpaca.stop_stream()


def test_data_domain_is_pure_stdlib():
    '''Purity Rule from data/design.md: nothing outside stdlib + our own src in the domain'''
    allowed_third_party = set()
    domain = pathlib.Path(__file__).parents[2] / "src" / "data" / "domain"
    for path in domain.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
            for name in names:
                top = name.split(".")[0]
                assert top == "src" or top in __import__("sys").stdlib_module_names or top in allowed_third_party, \
                    f"{path.name} imports {name}"
