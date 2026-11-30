'''
data/value.py
'''
from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal

@dataclass(frozen = True)
class MarketBar:

    symbol: str
    close: Decimal

    def __post_init__(self):
        ... #Simple Data Validation.

    @classmethod
    def from_dict(cls, data: dict[str, float | int | str]) -> MarketBar:
        '''Conversion from dictionary'''
        ...
