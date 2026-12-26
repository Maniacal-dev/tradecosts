"""What fees, slippage and funding take from a trade or a strategy."""

__version__ = "0.1.0"

from .core import (BookFill, CostError, Costs, Edge, Settlement, TradeResult, break_even_move, edge,
                   funding_cost, settlements_between, slippage_from_book, trade)

__all__ = ["BookFill", "CostError", "Costs", "Edge", "Settlement", "TradeResult", "break_even_move", "edge",
           "funding_cost", "settlements_between", "slippage_from_book", "trade"]
