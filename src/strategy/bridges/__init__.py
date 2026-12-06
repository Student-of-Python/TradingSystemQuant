'''Adapters that wrap external research strategies into the Strategy protocol.'''

from src.strategy.bridges.marl import MarlMetaStrategy
from src.strategy.bridges.lstm_pcs import LstmPutCreditSpreadStrategy

__all__ = ["MarlMetaStrategy", "LstmPutCreditSpreadStrategy"]
