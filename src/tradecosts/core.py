"""The sums: what fees, slippage and funding take from a trade or a strategy.

Every rate is in percent, so 0.05 means 0.05%. Prices are *quoted* prices, the ones a
chart or a backtest without costs shows; slippage moves the fill against you from there.
If you already have real fills, use those prices with a slippage of 0.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, List, NamedTuple, Optional, Sequence

HOUR = 3600


class CostError(ValueError):
    """An input that makes no sense, with a message meant for the person who typed it."""


def _number(name: str, value: float, low: float = -math.inf, high: float = math.inf,
            low_open: bool = False, high_open: bool = False) -> float:
    try:
        x = float(value)
    except (TypeError, ValueError):
        raise CostError(f"{name} is not a number: {value!r}") from None
    if not math.isfinite(x):
        raise CostError(f"{name} must be a finite number")
    if x < low or (low_open and x == low):
        raise CostError(f"{name} must be {'above' if low_open else 'at least'} {low:g}, got {x:g}")
    if x > high or (high_open and x == high):
        raise CostError(f"{name} must be {'below' if high_open else 'at most'} {high:g}, got {x:g}")
    return x


def _side(side: str) -> int:
    s = str(side).strip().lower()
    if s in ("long", "buy"):
        return 1
    if s in ("short", "sell"):
        return -1
    raise CostError(f"side must be long or short, got {side!r}")


@dataclass(frozen=True)
class Costs:
    """Fee and slippage of the two fills, in percent. A negative fee is a maker rebate."""

    entry_fee: float = 0.0
    exit_fee: float = 0.0
    entry_slippage: float = 0.0
    exit_slippage: float = 0.0

    def __post_init__(self) -> None:
        for name in ("entry_fee", "exit_fee"):
            object.__setattr__(self, name, _number(name, getattr(self, name), -1, 100, high_open=True))
        for name in ("entry_slippage", "exit_slippage"):
            object.__setattr__(self, name, _number(name, getattr(self, name), 0, 100, high_open=True))

    @classmethod
    def per_side(cls, fee: float = 0.0, slippage: float = 0.0) -> "Costs":
        """The same fee and slippage on the way in and on the way out."""
        return cls(fee, fee, slippage, slippage)

    def scaled(self, factor: float) -> "Costs":
        """The same costs, `factor` times as high. A rebate is not raised."""
        k = _number("factor", factor, 0)

        def fee(f: float) -> float:
            return f * k if f > 0 else f

        return Costs(fee(self.entry_fee), fee(self.exit_fee),
                     self.entry_slippage * k, self.exit_slippage * k)


class Settlement(NamedTuple):
    """One funding settlement: the rate in percent and the price the position is valued at."""

    rate: float
    price: float


@dataclass(frozen=True)
class TradeResult:
    """One round trip in the quote currency. Costs are positive when they are paid."""

    notional: float  # quantity x quoted entry price
    gross: float     # the result with no costs at all
    fees: float
    slippage: float
    funding: float   # negative when received
    net: float

    @property
    def costs(self) -> float:
        return self.fees + self.slippage + self.funding


def funding_cost(side: str, quantity: float, settlements: Iterable[Settlement],
                 factor: float = 1.0) -> float:
    """Funding of a perpetual position: positive when paid, negative when received.

    A positive rate is paid by longs and received by shorts. `factor` raises what is
    paid and leaves what is received alone, so a stress test never helps the result.
    """
    d = _side(side)
    q = _number("quantity", quantity, 0, low_open=True)
    k = _number("factor", factor, 0)
    total = 0.0
    for s in settlements:
        rate = _number("funding rate", s.rate, -100, 100)
        price = _number("funding price", s.price, 0, low_open=True)
        f = d * q * price * rate / 100
        total += f * k if f > 0 else f
    return total


def trade(side: str, quantity: float, entry: float, exit: float, costs: Costs = Costs(),
          settlements: Iterable[Settlement] = (), factor: float = 1.0) -> TradeResult:
    """A round trip: fees on the value of each fill, slippage on each quoted price, funding.

    `factor` makes every cost that many times as high (see `Costs.scaled`).
    """
    d = _side(side)
    q = _number("quantity", quantity, 0, low_open=True)
    a = _number("entry price", entry, 0, low_open=True)
    b = _number("exit price", exit, 0, low_open=True)
    c = costs if factor == 1 else costs.scaled(factor)
    if max(c.entry_slippage, c.exit_slippage) >= 100:
        raise CostError("slippage must stay below 100% of the price")
    fill_in = a * (1 + d * c.entry_slippage / 100)
    fill_out = b * (1 - d * c.exit_slippage / 100)
    gross = d * (b - a) * q
    fees = q * (fill_in * c.entry_fee + fill_out * c.exit_fee) / 100
    slippage = q * (a * c.entry_slippage + b * c.exit_slippage) / 100
    funding = funding_cost(side, q, settlements, factor)
    net = d * (fill_out - fill_in) * q - fees - funding
    return TradeResult(a * q, gross, fees, slippage, funding, net)


def break_even_move(side: str, costs: Costs, funding: float = 0.0) -> float:
    """How far the price must move your way, in percent, before the trade earns nothing.

    `funding` is what the whole trade pays, in percent of the position at the entry price
    (negative when received).
    """
    d = _side(side)
    f = _number("funding", funding, -100, 100) / 100
    si, so = costs.entry_slippage / 100, costs.exit_slippage / 100
    fi, fo = costs.entry_fee / 100, costs.exit_fee / 100
    if d > 0:
        ratio = ((1 + si) * (1 + fi) + f) / ((1 - so) * (1 - fo))
        return (ratio - 1) * 100
    ratio = ((1 - si) * (1 - fi) - f) / ((1 + so) * (1 + fo))
    return (1 - ratio) * 100


def settlements_between(opened: float, closed: float, every_hours: float = 8) -> List[int]:
    """Funding times (Unix seconds, UTC) that a position open from `opened` to `closed` meets.

    Settlements sit on whole multiples of `every_hours` from 00:00 UTC. One at the moment
    of opening is not counted and one at the moment of closing is.
    """
    a = _number("opened", opened, 0)
    b = _number("closed", closed, 0)
    if b < a:
        raise CostError("the trade closes before it opens")
    every = _number("funding interval", every_hours, 0, low_open=True) * HOUR
    if every != int(every):
        raise CostError("the funding interval must be a whole number of seconds")
    step = int(every)
    first, last = math.floor(a / step) + 1, math.floor(b / step)
    if last - first > 1_000_000:
        raise CostError("the trade is too long for that funding interval; check the times")
    return [k * step for k in range(first, last + 1)]


@dataclass(frozen=True)
class Edge:
    """An average trade, in percent of the position at the entry price."""

    gross: float
    fees: float
    slippage: float
    funding: float
    net: float
    break_even: float                    # average gross move needed for a net of 0
    max_slippage: Optional[float]        # per side, with the fees unchanged; None if already lost
    win_rate_needed: Optional[float]     # only when average win and loss are known
    win_rate_needed_free: Optional[float]  # the same without costs


def _net(side: str, move: float, costs: Costs, funding: float) -> TradeResult:
    d = _side(side)
    r = trade(side, 1, 100, 100 * (1 + d * move / 100), costs)
    return TradeResult(r.notional, r.gross, r.fees, r.slippage, funding, r.net - funding)


def edge(gross: float, costs: Costs, side: str = "long", funding: float = 0.0,
         avg_win: Optional[float] = None, avg_loss: Optional[float] = None) -> Edge:
    """What is left of an average trade that earns `gross` percent before costs.

    Costs are linear in the exit price, so the average trade gives the exact average
    result; the spread of wins and losses around it does not matter. `avg_win` and
    `avg_loss` (both positive, in percent) add the win rate the strategy needs.
    """
    g = _number("average gross result", gross, -100, 1000, low_open=True, high_open=True)
    _number("funding", funding, -100, 100)
    r = _net(side, g, costs, funding)

    # The highest slippage per side that still leaves something, by bisection: net only falls.
    def left(s: float) -> float:
        return _net(side, g, Costs(costs.entry_fee, costs.exit_fee, s, s), funding).net

    max_slip: Optional[float] = None
    if left(0.0) >= 0:
        lo, hi = 0.0, 99.0
        for _ in range(100):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if left(mid) >= 0 else (lo, mid)
        max_slip = lo

    need = free = None
    if (avg_win is None) != (avg_loss is None):
        raise CostError("give both the average win and the average loss, or neither")
    if avg_win is not None and avg_loss is not None:
        w = _number("average win", avg_win, 0, 1000, low_open=True)
        x = _number("average loss", avg_loss, 0, 100, low_open=True, high_open=True)
        nw, nl = _net(side, w, costs, funding).net, _net(side, -x, costs, funding).net
        # Above 100 means that even winning every trade is not enough.
        need = 100 * -nl / (nw - nl)
        free = 100 * x / (w + x)
    return Edge(r.gross, r.fees, r.slippage, r.funding, r.net,
                break_even_move(side, costs, funding), max_slip, need, free)


class BookFill(NamedTuple):
    """A market order walked through an order book."""

    quantity: float
    average_price: float
    mid: float
    slippage: float  # percent against the middle of the spread, so half the spread is in it
    levels: int


def slippage_from_book(bids: Sequence[Sequence[float]], asks: Sequence[Sequence[float]], side: str,
                       quantity: Optional[float] = None, notional: Optional[float] = None) -> BookFill:
    """The slippage a market order would have had on a snapshot of the order book.

    `bids` and `asks` are lists of [price, quantity]. Give the order size either as
    `quantity` (base currency) or as `notional` (quote currency).
    """
    if (quantity is None) == (notional is None):
        raise CostError("give either quantity or notional")
    size = _number("order size", quantity if quantity is not None else notional, 0, low_open=True)

    def clean(name: str, rows: Sequence[Sequence[float]], best_first_high: bool) -> List[List[float]]:
        out = []
        for row in rows:
            try:
                price, qty = row[0], row[1]
            except (TypeError, IndexError, KeyError):
                raise CostError(f"each level of {name} must be [price, quantity]") from None
            p = _number(f"price in {name}", price, 0, low_open=True)
            q = _number(f"quantity in {name}", qty, 0)
            if q:
                out.append([p, q])
        if not out:
            raise CostError(f"{name} is empty")
        return sorted(out, key=lambda r: r[0], reverse=best_first_high)

    b, a = clean("bids", bids, True), clean("asks", asks, False)
    if b[0][0] >= a[0][0]:
        raise CostError("the best bid is not below the best ask; the book is crossed or mixed up")
    mid = (b[0][0] + a[0][0]) / 2
    d = _side(side)
    left, got, paid, used = size, 0.0, 0.0, 0
    for price, qty in (a if d > 0 else b):
        used += 1
        take = min(qty, left if quantity is not None else left / price)
        got += take
        paid += take * price
        left -= take if quantity is not None else take * price
        if left <= size * 1e-12:
            break
    else:
        raise CostError("the order is bigger than the book you gave; "
                        f"{100 * (1 - left / size):.1f}% of it would fill")
    avg = paid / got
    return BookFill(got, avg, mid, d * (avg / mid - 1) * 100, used)
