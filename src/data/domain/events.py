'''
src/data/domain/events.py
'''
from dataclasses import dataclass
from datetime import datetime
from src.core import BaseEvent
from src.data.domain.value import MarketBar

@dataclass(frozen=True)
class MarketBarEvent(BaseEvent):
    bar: MarketBar


@dataclass(frozen=True)
class HistoricalBarsEvent(BaseEvent):
    bars: tuple[MarketBar, ...]


@dataclass(frozen=True)
class DataStaleEvent(BaseEvent):
    '''
    Published once when the live feed goes quiet during market hours.
    Data only reports it; whether to pause trading is up to whoever subscribes (e.g. risk).

    symbols: the symbols being streamed
    last_bar_at: when the last live bar arrived (None if none arrived since streaming started)
    detected_at: when the silence was noticed
    '''
    symbols: tuple[str, ...]
    last_bar_at: datetime | None
    detected_at: datetime
