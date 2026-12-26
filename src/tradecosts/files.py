"""Reading trades, funding rates and order books from files."""

from __future__ import annotations

import csv
import json
from bisect import bisect_right
from datetime import datetime, timezone
from math import fsum
from typing import Dict, Iterator, List, NamedTuple, Optional, Tuple

from .core import CostError, Costs, Settlement, TradeResult, _number, _side, settlements_between, trade

NAMES = {
    "side": ("side", "direction"),
    "quantity": ("quantity", "qty", "size", "amount"),
    "entry": ("entry_price", "entry", "open_price"),
    "exit": ("exit_price", "exit", "close_price"),
    "opened": ("opened_at", "entry_time", "open_time"),
    "closed": ("closed_at", "exit_time", "close_time"),
}


class Trade(NamedTuple):
    side: str
    quantity: float
    entry: float
    exit: float
    opened: Optional[float]
    closed: Optional[float]


class Rates(NamedTuple):
    """Past funding rates, oldest first. A price of None means that the file had none."""

    times: List[float]
    rates: List[float]
    prices: List[Optional[float]]


def parse_time(text: str) -> float:
    """Unix seconds from an ISO date and time or from a Unix time in seconds or milliseconds.

    A time without an offset is taken as UTC.
    """
    s = text.strip()
    try:
        n = float(s)
    except ValueError:
        pass
    else:
        n = _number("time", n, 0)
        return n / 1000 if n >= 1e11 else n
    try:
        t = datetime.fromisoformat(s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s)
    except ValueError:
        raise CostError(f"not a time I can read: {text!r} (use 2026-01-31 14:00 or a Unix time)") from None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.timestamp()


def _rows(path: str) -> Iterator[Tuple[int, Dict[str, str]]]:
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames:
                raise CostError(f"{path}: the file is empty")
            reader.fieldnames = [(n or "").strip().lower().replace(" ", "_") for n in reader.fieldnames]
            for row in reader:
                if any((v or "").strip() for v in row.values() if isinstance(v, str)):
                    yield reader.line_num, {k: v or "" for k, v in row.items() if k and not isinstance(v, list)}
    except UnicodeDecodeError:
        raise CostError(f"{path}: not a UTF-8 text file") from None
    except csv.Error as e:
        raise CostError(f"{path}: {e}") from None


def read_trades(path: str) -> List[Trade]:
    """Closed trades from a CSV file with a header; see NAMES for the accepted column names."""
    out = []
    for line, row in _rows(path):
        def cell(key: str, needed: bool = True) -> str:
            for n in NAMES[key]:
                if row.get(n, "").strip():
                    return row[n].strip()
            if needed:
                raise CostError(f"no value for {NAMES[key][0]}")
            return ""

        try:
            side = "long" if _side(cell("side")) > 0 else "short"
            q, a, b = (_number(k, cell(k), 0, low_open=True) for k in ("quantity", "entry", "exit"))
            t = [parse_time(x) if x else None for x in (cell("opened", False), cell("closed", False))]
            if t[0] is not None and t[1] is not None and t[1] < t[0]:
                raise CostError("the trade closes before it opens")
        except CostError as e:
            raise CostError(f"{path}, line {line}: {e}") from None
        out.append(Trade(side, q, a, b, t[0], t[1]))
    if not out:
        raise CostError(f"{path}: no trades in it")
    return out


def read_rates(path: str) -> Rates:
    """Funding rates from a CSV file: `time`, then `rate` (0.0001) or `rate_pct` (0.01), and
    if you have it `mark_price`."""
    got: Dict[float, Tuple[float, Optional[float]]] = {}
    for line, row in _rows(path):
        try:
            if not row.get("time", "").strip():
                raise CostError("no value for time")
            pct, frac = row.get("rate_pct", "").strip(), row.get("rate", "").strip()
            if bool(pct) == bool(frac):
                raise CostError("give the rate in one column, rate or rate_pct")
            rate = _number("rate", pct) if pct else _number("rate", frac) * 100
            _number("rate in percent", rate, -100, 100)
            price = row.get("mark_price", "").strip()
            t = parse_time(row["time"])
            got[t] = (rate, _number("mark_price", price, 0, low_open=True) if price else None)
        except CostError as e:
            raise CostError(f"{path}, line {line}: {e}") from None
    if not got:
        raise CostError(f"{path}: no rates in it")
    ts = sorted(got)
    return Rates(ts, [got[t][0] for t in ts], [got[t][1] for t in ts])


def read_book(path: str) -> Tuple[list, list]:
    """`bids` and `asks` from a JSON file, as most exchanges' public depth endpoints return them."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except ValueError:
        raise CostError(f"{path}: not a JSON file") from None
    if not isinstance(d, dict) or not isinstance(d.get("bids"), list) or not isinstance(d.get("asks"), list):
        raise CostError(f"{path}: needs an object with bids and asks")
    return d["bids"], d["asks"]


def settlements_of(t: Trade, rate: float = 0.0, every_hours: float = 8,
                   rates: Optional[Rates] = None) -> List[Settlement]:
    """The funding settlements a trade met: past rates when given, else one rate for all.

    Without a mark price the position is valued at its entry price.
    """
    if rates is None and not rate:
        return []
    if t.opened is None or t.closed is None:
        raise CostError("funding needs opened_at and closed_at for every trade")
    if rates is None:
        return [Settlement(rate, t.entry) for _ in settlements_between(t.opened, t.closed, every_hours)]
    if t.opened < rates.times[0] - every_hours * 3600 or t.closed > rates.times[-1] + every_hours * 3600:
        raise CostError("the funding rates do not cover the whole time of the trades")
    lo, hi = bisect_right(rates.times, t.opened), bisect_right(rates.times, t.closed)
    return [Settlement(rates.rates[i], rates.prices[i] or t.entry) for i in range(lo, hi)]


class Summary(NamedTuple):
    gross: float
    fees: float
    slippage: float
    funding: float
    net: float
    wins: int
    profit_factor: Optional[float]  # None when no trade lost


def summarize(trades: List[Trade], settlements: List[List[Settlement]], costs: Costs,
              factor: float = 1.0) -> Summary:
    """All trades together with costs `factor` times as high."""
    rs: List[TradeResult] = [trade(t.side, t.quantity, t.entry, t.exit, costs, s, factor)
                             for t, s in zip(trades, settlements)]
    won = fsum(r.net for r in rs if r.net > 0)
    lost = -fsum(r.net for r in rs if r.net < 0)
    return Summary(fsum(r.gross for r in rs), fsum(r.fees for r in rs),
                   fsum(r.slippage for r in rs), fsum(r.funding for r in rs), fsum(r.net for r in rs),
                   sum(1 for r in rs if r.net > 0), won / lost if lost > 0 else None)
