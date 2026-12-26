"""Command line: tradecosts trade | edge | trades | book."""

from __future__ import annotations

import argparse
import json
import sys
from math import fsum
from typing import List, Optional

from . import __version__
from .core import (CostError, Costs, Settlement, _number, break_even_move, edge, slippage_from_book,
                   trade)
from .files import Trade, parse_time, read_book, read_rates, read_trades, settlements_of, summarize

LEVELS = (1.0, 1.5, 2.0)


def _money(x: float) -> str:
    return f"{x + 0.0:,.2f}" if round(x, 2) else "0.00"


def _pct(x: float, digits: int = 3) -> str:
    return f"{x:.{digits}f}%" if round(x, digits) else f"{0:.{digits}f}%"


def _table(rows: List[tuple]) -> str:
    widths = [max(len(str(r[i])) for r in rows) for i in range(len(rows[0]))]
    return "\n".join(
        (str(r[0]).ljust(widths[0]) + "".join("  " + str(c).rjust(w) for c, w in zip(r[1:], widths[1:]))).rstrip()
        for r in rows)


def _costs(a: argparse.Namespace) -> Costs:
    def pick(one: Optional[float], both: float) -> float:
        return both if one is None else one

    return Costs(pick(a.entry_fee, a.fee), pick(a.exit_fee, a.fee),
                 pick(a.entry_slippage, a.slippage), pick(a.exit_slippage, a.slippage))


def cmd_trade(a: argparse.Namespace) -> dict:
    c = _costs(a)
    if (a.quantity is None) == (a.notional is None):
        raise CostError("give either --quantity or --notional")
    _number("entry price", a.entry, 0, low_open=True)
    q = a.quantity if a.quantity is not None else a.notional / a.entry
    settlements: List[Settlement] = []
    count = 0.0
    if a.funding_rate:
        if (a.hours is None) == (a.opened is None and a.closed is None):
            raise CostError("funding needs either --hours or both --opened and --closed")
        if a.hours is not None:
            if a.hours < 0 or a.funding_every <= 0:
                raise CostError("--hours must be at least 0 and --funding-every above 0")
            # Without the times this is the average: 12 hours meet one settlement or two.
            count = a.hours / a.funding_every
            settlements = [Settlement(a.funding_rate * count, a.entry)]
        else:
            if a.opened is None or a.closed is None:
                raise CostError("give both --opened and --closed")
            t = Trade(a.side, q, a.entry, a.exit, parse_time(a.opened), parse_time(a.closed))
            settlements = settlements_of(t, a.funding_rate, a.funding_every)
            count = len(settlements)
    r = trade(a.side, q, a.entry, a.exit, c, settlements)
    be = break_even_move(a.side, c, 100 * r.funding / r.notional)
    if not a.json:
        def row(name: str, x: float) -> tuple:
            return (name, _money(x), _pct(100 * x / r.notional))

        print(_table([("", "amount", "of position"), row("Before costs", r.gross), row("Fees", -r.fees),
                      row("Slippage", -r.slippage), row("Funding", -r.funding), row("After costs", r.net)]))
        print(f"\nPosition: {_money(r.notional)}. Funding settlements: {count:g}.")
        print(f"The price has to move {_pct(be)} your way before this trade breaks even.")
    return {"notional": r.notional, "gross": r.gross, "fees": r.fees, "slippage": r.slippage,
            "funding": r.funding, "net": r.net, "funding_settlements": count, "break_even_move_pct": be}


def cmd_edge(a: argparse.Namespace) -> dict:
    c = _costs(a)
    by_wins = [a.win_rate, a.avg_win, a.avg_loss]
    if (a.avg is None) == (by_wins == [None] * 3):
        raise CostError("give either --avg, or --win-rate with --avg-win and --avg-loss")
    if a.avg is None:
        if None in by_wins:
            raise CostError("--win-rate, --avg-win and --avg-loss go together")
        if not 0 <= a.win_rate <= 100:
            raise CostError("--win-rate must be between 0 and 100")
        gross = (a.win_rate * a.avg_win - (100 - a.win_rate) * a.avg_loss) / 100
    else:
        gross = a.avg
    if a.trades < 1:
        raise CostError("--trades must be at least 1")
    e = edge(gross, c, a.side, a.funding, a.avg_win, a.avg_loss)
    hard = edge(gross, c.scaled(1.5), a.side, max(a.funding, a.funding * 1.5))
    if not a.json:
        n = a.trades

        def row(name: str, x: float) -> tuple:
            return (name, _pct(x), _pct(x * n, 1))

        print(_table([("In percent of the position", "per trade", f"{n} trades"), row("Before costs", e.gross),
                      row("Fees", -e.fees), row("Slippage", -e.slippage), row("Funding", -e.funding),
                      row("After costs", e.net)]))
        print()
        if e.gross > 0:
            print(f"Costs take {_pct(100 * (e.gross - e.net) / e.gross, 0)} of what the strategy earns before them.")
        print(f"An average trade has to earn {_pct(e.break_even)} before costs to break even.")
        if e.max_slippage is None:
            print("Even with no slippage at all, the other costs are more than it earns.")
        else:
            print(f"With these fees, slippage above {_pct(e.max_slippage)} per side turns it into a loss.")
        if e.win_rate_needed is not None:
            need = ("no win rate is high enough" if e.win_rate_needed > 100
                    else f"it needs to win {_pct(e.win_rate_needed, 1)} of its trades")
            print(f"With these wins and losses {need} ({_pct(e.win_rate_needed_free, 1)} without costs).")
        print(f"With costs 50% higher, the average trade is {_pct(hard.net)}.")
        print("\nThe totals add trades up; they do not compound.")
    out = dict(vars(e))
    out.update(trades=a.trades, net_total=e.net * a.trades, net_costs_50_higher=hard.net)
    return out


def cmd_trades(a: argparse.Namespace) -> dict:
    c = _costs(a)
    ts = read_trades(a.file)
    if a.funding_rate and a.funding_rates:
        raise CostError("give either --funding-rate or --funding-rates")
    rates = read_rates(a.funding_rates) if a.funding_rates else None
    st = [settlements_of(t, a.funding_rate, a.funding_every, rates) for t in ts]
    # Without costs there is no funding either, not even what was received.
    levels = {"none": summarize(ts, [[] for _ in ts], Costs())}
    levels.update((f"x {k:g}", summarize(ts, st, c, k)) for k in LEVELS)
    one = levels["x 1"]
    flipped = sum(1 for t, s in zip(ts, st)
                  if trade(t.side, t.quantity, t.entry, t.exit).net > 0
                  >= trade(t.side, t.quantity, t.entry, t.exit, c, s).net)
    if not a.json:
        n = len(ts)
        print(f"{n} trades, {_money(fsum(t.quantity * t.entry for t in ts))} traded in.\n")
        print(_table([("", "amount")] + [(k, _money(v)) for k, v in (
            ("Before costs", one.gross), ("Fees", -one.fees), ("Slippage", -one.slippage),
            ("Funding", -one.funding), ("After costs", one.net))]))
        print(f"\nCosts turn {flipped} winning trade{'' if flipped == 1 else 's'} into a loss.\n")
        print(_table([("Costs", "result", "won", "profit factor")] + [
            (k, _money(s.net), _pct(100 * s.wins / n, 1),
             "-" if s.profit_factor is None else f"{s.profit_factor:.2f}") for k, s in levels.items()]))
    return {"trades": len(ts), "turned_into_loss": flipped,
            "levels": {k.replace(" ", ""): s._asdict() for k, s in levels.items()}}


def cmd_book(a: argparse.Namespace) -> dict:
    bids, asks = read_book(a.file)
    f = slippage_from_book(bids, asks, a.side, a.quantity, a.notional)
    if not a.json:
        print(f"Average fill {f.average_price:.10g}, middle of the spread {f.mid:.10g}, {f.levels} price levels used.")
        print(f"Slippage: {_pct(f.slippage, 4)}. Half the spread is in it.")
    return f._asdict()


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tradecosts", description="What fees, slippage and funding take from a trade "
                                "or a strategy. Every rate is in percent: 0.05 means 0.05%%.")
    p.add_argument("--version", action="version", version=f"tradecosts {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(name: str, func, text: str, costs: bool = True) -> argparse.ArgumentParser:
        s = sub.add_parser(name, help=text, description=text)
        s.set_defaults(func=func)
        s.add_argument("--json", action="store_true", help="print JSON with unrounded numbers")
        if costs:
            g = s.add_argument_group("costs, in percent of each fill")
            g.add_argument("--fee", type=float, default=0.0, help="exchange fee per side (0.05 = 0.05%%)")
            g.add_argument("--slippage", type=float, default=0.0, help="slippage per side; 0 if the prices are real fills")
            for w in ("entry", "exit"):
                g.add_argument(f"--{w}-fee", type=float, help=f"fee of the {w} only, for example a maker fee")
                g.add_argument(f"--{w}-slippage", type=float, help=f"slippage of the {w} only")
        return s

    def funding(s: argparse.ArgumentParser) -> None:
        g = s.add_argument_group("funding, for perpetual futures")
        g.add_argument("--funding-rate", type=float, default=0.0, help="rate per settlement; longs pay a positive one")
        g.add_argument("--funding-every", type=float, default=8.0, metavar="HOURS", help="default: 8")

    s = add("trade", cmd_trade, "One round trip, cost by cost.")
    s.add_argument("side", choices=("long", "short"))
    s.add_argument("--entry", type=float, required=True, help="quoted entry price")
    s.add_argument("--exit", type=float, required=True, help="quoted exit price")
    s.add_argument("--quantity", type=float, help="size in the base currency")
    s.add_argument("--notional", type=float, help="size in the quote currency, leverage included")
    funding(s)
    s.add_argument("--hours", type=float, help="how long it was open; counts the average number of settlements")
    s.add_argument("--opened", help="opening time, for the exact settlements (UTC if it has no offset)")
    s.add_argument("--closed", help="closing time")

    s = add("edge", cmd_edge, "What costs leave of a strategy's average trade.")
    s.add_argument("--avg", type=float, help="average result per trade before costs")
    s.add_argument("--win-rate", type=float, help="percent of trades won")
    s.add_argument("--avg-win", type=float, help="average winning move")
    s.add_argument("--avg-loss", type=float, help="average losing move, as a positive number")
    s.add_argument("--trades", type=int, default=100, help="number of trades to add up (default: 100)")
    s.add_argument("--side", choices=("long", "short"), default="long")
    s.add_argument("--funding", type=float, default=0.0, help="funding per trade; negative if received")

    s = add("trades", cmd_trades, "A CSV file of closed trades, with and without costs.")
    s.add_argument("file")
    funding(s)
    s.add_argument("--funding-rates", metavar="CSV", help="past rates: time, rate or rate_pct, mark_price if known")

    s = add("book", cmd_book, "The slippage of a market order on a saved order book.", costs=False)
    s.add_argument("file", help="JSON with bids and asks, each a list of [price, quantity]")
    s.add_argument("--side", choices=("buy", "sell"), required=True)
    s.add_argument("--quantity", type=float)
    s.add_argument("--notional", type=float)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    a = parser().parse_args(argv)
    try:
        out = a.func(a)
    except CostError as e:
        print(f"tradecosts: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"tradecosts: {e.filename}: {e.strerror}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(out, indent=2, allow_nan=False))
    return 0
