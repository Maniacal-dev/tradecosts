# tradecosts

What exchange fees, slippage and funding take from a trade or a trading strategy.

A backtest without costs often looks good for the wrong reason: it trades a lot, and every
trade is free. This tool does the sums that show it, from the command line or from Python.
It has no dependencies beyond Python 3.9.

* `edge`: what is left of a strategy's average trade, and the win rate it really needs
* `trades`: a CSV file of closed trades, with and without costs
* `trade`: one round trip, cost by cost
* `book`: the slippage a market order would have had on a saved order book

**Every rate is in percent: `0.05` means 0.05%, not 5%.**

## Install

From a copy of this repository:

```sh
pip install .
```

Or run it without installing, with `PYTHONPATH=src python -m tradecosts` in place of `tradecosts`.

## Examples

### A strategy that earns 0.18% per trade

It makes 400 trades a year, pays 0.05% per side and slips 0.02% per side:

```console
$ tradecosts edge --avg 0.18 --trades 400 --fee 0.05 --slippage 0.02
In percent of the position  per trade  400 trades
Before costs                   0.180%       72.0%
Fees                          -0.100%      -40.0%
Slippage                      -0.040%      -16.0%
Funding                        0.000%        0.0%
After costs                    0.040%       15.9%

Costs take 78% of what the strategy earns before them.
An average trade has to earn 0.140% before costs to break even.
With these fees, slippage above 0.040% per side turns it into a loss.
With costs 50% higher, the average trade is -0.030%.

The totals add trades up; they do not compound.
```

With win rate, average win and average loss in place of `--avg`, it also says how often the
strategy has to win:

```console
$ tradecosts edge --win-rate 45 --avg-win 1.2 --avg-loss 0.8 --fee 0.05 --slippage 0.02
In percent of the position  per trade  100 trades
Before costs                   0.100%       10.0%
Fees                          -0.100%      -10.0%
Slippage                      -0.040%       -4.0%
Funding                        0.000%        0.0%
After costs                   -0.040%       -4.0%

Costs take 140% of what the strategy earns before them.
An average trade has to earn 0.140% before costs to break even.
Even with no slippage at all, the other costs are more than it earns.
With these wins and losses it needs to win 47.0% of its trades (40.0% without costs).
With costs 50% higher, the average trade is -0.110%.

The totals add trades up; they do not compound.
```

### A file of trades

`examples/trades.csv` holds 120 invented trades. They earn money until they are charged for:

```console
$ tradecosts trades examples/trades.csv --fee 0.05 --slippage 0.02
120 trades, 174,243.24 traded in.

               amount
Before costs   102.31
Fees          -174.22
Slippage       -69.69
Funding          0.00
After costs   -141.59

Costs turn 12 winning trades into a loss.

Costs   result    won  profit factor
none    102.31  52.5%           1.33
x 1    -141.59  42.5%           0.68
x 1.5  -263.55  35.0%           0.49
x 2    -385.50  30.0%           0.35
```

The file needs the columns `side`, `quantity`, `entry_price` and `exit_price`, and for funding
also `opened_at` and `closed_at` (`2026-01-31T14:00Z` or a Unix time; no offset means UTC).
Common other names such as `qty` or `entry_time` work too.

For perpetual futures, add `--funding-rate 0.01` for one rate throughout, or
`--funding-rates examples/funding.csv` for past rates. That file has `time`, then `rate` as
exchanges give it (`0.0001`) or `rate_pct` (`0.01`), and `mark_price` if you have it.
It must cover the whole time of the trades; a gap in the middle is not noticed.

### One trade

```console
$ tradecosts trade long --entry 60000 --exit 60600 --notional 5000 --fee 0.05 --slippage 0.02 --funding-rate 0.01 --opened "2026-01-05 09:30" --closed "2026-01-06 21:00"
              amount  of position
Before costs   50.00       1.000%
Fees           -5.02      -0.100%
Slippage       -2.01      -0.040%
Funding        -2.00      -0.040%
After costs    40.97       0.819%

Position: 5,000.00. Funding settlements: 4.
The price has to move 0.180% your way before this trade breaks even.
```

### How much slippage should I assume?

Save the order book of your market when you would trade, as JSON with `bids` and `asks`, and
walk your order through it. The example book is invented:

```console
$ tradecosts book examples/book.json --side buy --notional 10000
Average fill 0.4123538248, middle of the spread 0.41205, 6 price levels used.
Slippage: 0.0737%. Half the spread is in it.
```

It is a snapshot of one moment: books get thinner in fast markets, which is when stops fill.

Add `--json` to any command for unrounded numbers, and `--help` for all options.

## From Python

```python
from tradecosts import Costs, break_even_move, trade

costs = Costs.per_side(fee=0.05, slippage=0.02)
r = trade("short", quantity=0.5, entry=3000, exit=2970, costs=costs)
print(round(r.net, 2))                              # prints 12.91
print(round(break_even_move("short", costs), 3))    # prints 0.14
```

`Costs(entry_fee=0.02, exit_fee=0.05, exit_slippage=0.02)` describes a limit order in and a
market order out. A negative fee is a maker rebate.

## How it counts

| Cost | Sum |
|---|---|
| Slippage | Moves each fill against you: a buy fills at `price x (1 + s)`, a sell at `price x (1 - s)` |
| Fee | A percentage of the value of each fill, after slippage |
| Funding | `quantity x price x rate` at every settlement the position is open for; longs pay a positive rate, shorts receive it |

* **Prices are quoted prices**, the ones a chart shows. If yours are real fills, slippage is
  already in them: leave `--slippage` at 0.
* **Leverage does not change these sums.** Costs follow the size of the position. At 5x, a cost
  of 0.14% of the position is 0.7% of your margin.
* **Settlements** are every 8 hours from 00:00 UTC unless you set `--funding-every`. One at the
  moment of opening is not counted, one at the moment of closing is. Some markets settle more often.
* **Without a mark price** the position is valued at its entry price for funding.
* **`x 1.5` and `x 2`** raise fees, slippage and the funding you pay. Rebates and funding you
  receive stay as they are.
* **Totals do not compound**, and position sizes stay the same in every scenario.

What it leaves out: price impact that lasts longer than your order, orders that never fill,
withdrawal and borrowing fees, and taxes. Fees differ by exchange, market and account level, so
take yours from the exchange's own fee page.

## Tests

```sh
PYTHONPATH=src python -m unittest discover -s tests
```

They also run every example in this file and compare the output.

## Who made this

Maniacal, an independent developer who also makes [ManiaTrade](https://maniatrade.com/), a
service for designing and backtesting crypto trading bots. The tool works without it: it sends
nothing anywhere and needs no account. On the same 2,276 made-up trades, its results match those
of ManiaTrade's backtest engine to within rounding. The code was written with the help of an AI
assistant.

This is a calculator, not investment advice. Licence: [MIT](LICENSE).
