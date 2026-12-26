import math
import random
import unittest

from tradecosts import (CostError, Costs, Settlement, break_even_move, edge, funding_cost,
                        settlements_between, slippage_from_book, trade)


class TradeTest(unittest.TestCase):
    def test_long_by_hand(self):
        # Bought at 100.10 after 0.1% slippage, sold at 109.89; 0.1% of each fill is the fee.
        r = trade("long", 2, 100, 110, Costs.per_side(0.1, 0.1))
        self.assertAlmostEqual(r.gross, 20)
        self.assertAlmostEqual(r.slippage, 0.2 + 0.22)
        self.assertAlmostEqual(r.fees, 2 * 100.10 * 0.001 + 2 * 109.89 * 0.001)
        self.assertAlmostEqual(r.net, 2 * (109.89 - 100.10) - r.fees)

    def test_short_by_hand(self):
        r = trade("short", 2, 100, 90, Costs.per_side(0.1, 0.1))
        self.assertAlmostEqual(r.net, 2 * (99.90 - 90.09) - 2 * (99.90 + 90.09) * 0.001)

    def test_parts_add_up(self):
        rnd = random.Random(1)
        for _ in range(500):
            side = rnd.choice(["long", "short"])
            c = Costs(rnd.uniform(-0.02, 1), rnd.uniform(-0.02, 1), rnd.uniform(0, 1), rnd.uniform(0, 1))
            s = [Settlement(rnd.uniform(-0.1, 0.1), rnd.uniform(50, 150)) for _ in range(3)]
            r = trade(side, rnd.uniform(0.01, 10), rnd.uniform(50, 150), rnd.uniform(50, 150), c, s)
            self.assertAlmostEqual(r.net, r.gross - r.costs)

    def test_no_costs(self):
        r = trade("long", 1, 100, 101)
        self.assertEqual((r.gross, r.net, r.costs), (1, 1, 0))

    def test_rebate_is_not_raised(self):
        c = Costs(-0.01, 0.05).scaled(2)
        self.assertEqual((c.entry_fee, c.exit_fee), (-0.01, 0.1))

    def test_bad_input(self):
        for bad in [("up", 1, 1, 1), ("long", 0, 1, 1), ("long", 1, -1, 1), ("long", 1, 1, math.nan),
                    ("long", math.inf, 1, 1), ("long", "x", 1, 1)]:
            with self.assertRaises(CostError):
                trade(*bad)
        for bad in [(100, 0), (0, -0.1), (0, 100), (-2, 0)]:
            with self.assertRaises(CostError):
                Costs.per_side(*bad)
        with self.assertRaises(CostError):
            trade("long", 1, 1, 1, Costs.per_side(0, 60), factor=2)


class FundingTest(unittest.TestCase):
    def test_who_pays(self):
        s = [Settlement(0.01, 1000)]
        self.assertAlmostEqual(funding_cost("long", 2, s), 0.2)
        self.assertAlmostEqual(funding_cost("short", 2, s), -0.2)
        self.assertAlmostEqual(funding_cost("short", 2, [Settlement(-0.01, 1000)]), 0.2)

    def test_factor_raises_only_payments(self):
        s = [Settlement(0.01, 1000), Settlement(-0.01, 1000)]
        self.assertAlmostEqual(funding_cost("long", 1, s, 1.5), 0.15 - 0.1)

    def test_edges_of_the_interval(self):
        h = 3600
        self.assertEqual(settlements_between(0, 8 * h), [8 * h])
        self.assertEqual(settlements_between(8 * h, 8 * h + 60), [])
        self.assertEqual(settlements_between(8 * h - 1, 24 * h), [8 * h, 16 * h, 24 * h])
        self.assertEqual(settlements_between(0, 4 * h, 1), [h, 2 * h, 3 * h, 4 * h])
        with self.assertRaises(CostError):
            settlements_between(10, 5)
        with self.assertRaises(CostError):
            settlements_between(0, 1.7e12)


class BreakEvenTest(unittest.TestCase):
    def test_trade_at_break_even_earns_nothing(self):
        rnd = random.Random(2)
        for _ in range(500):
            side, d = rnd.choice([("long", 1), ("short", -1)])
            c = Costs(rnd.uniform(-0.02, 1), rnd.uniform(0, 1), rnd.uniform(0, 1), rnd.uniform(0, 1))
            f = rnd.uniform(-0.5, 0.5)
            move = break_even_move(side, c, f)
            r = trade(side, 1, 100, 100 * (1 + d * move / 100), c)
            self.assertAlmostEqual(r.net - f, 0)


class EdgeTest(unittest.TestCase):
    costs = Costs.per_side(0.05, 0.02)

    def test_average_of_many_trades(self):
        # The average trade must give the same as averaging real wins and losses one by one.
        for side, d in (("long", 1), ("short", -1)):
            nets = [trade(side, 1, 100, 100 * (1 + d * m / 100), self.costs).net for m in [1.2] * 45 + [-0.8] * 55]
            self.assertAlmostEqual(edge(0.45 * 1.2 - 0.55 * 0.8, self.costs, side).net, sum(nets) / 100)

    def test_win_rate_needed(self):
        for side in ("long", "short"):
            p = edge(0.1, self.costs, side, 0.03, 1.2, 0.8).win_rate_needed / 100
            self.assertAlmostEqual(edge(p * 1.2 - (1 - p) * 0.8, self.costs, side, 0.03).net, 0)
        self.assertAlmostEqual(edge(0.1, self.costs, "long", 0, 1.2, 0.8).win_rate_needed_free, 40)
        self.assertGreater(edge(0, self.costs, "long", 0, 0.05, 1).win_rate_needed, 100)

    def test_max_slippage(self):
        s = edge(0.18, self.costs).max_slippage
        self.assertAlmostEqual(edge(0.18, Costs.per_side(0.05, s)).net, 0)
        self.assertIsNone(edge(0.05, self.costs).max_slippage)

    def test_break_even(self):
        for side in ("long", "short"):
            b = edge(1, self.costs, side, 0.02).break_even
            self.assertAlmostEqual(edge(b, self.costs, side, 0.02).net, 0)

    def test_win_and_loss_go_together(self):
        with self.assertRaises(CostError):
            edge(0.1, self.costs, avg_win=1)


class BookTest(unittest.TestCase):
    bids = [["99", "1"], ["98", "10"]]
    asks = [[101, 1], [103, 10]]

    def test_walks_the_levels(self):
        f = slippage_from_book(self.bids, self.asks, "buy", quantity=2)
        self.assertEqual((f.average_price, f.mid, f.levels), (102, 100, 2))
        self.assertAlmostEqual(f.slippage, 2)
        self.assertAlmostEqual(slippage_from_book(self.bids, self.asks, "sell", quantity=2).slippage, 1.5)

    def test_notional(self):
        f = slippage_from_book(self.bids, self.asks, "buy", notional=101 + 206)
        self.assertAlmostEqual(f.quantity, 3)
        self.assertAlmostEqual(f.average_price * f.quantity, 307)

    def test_order_of_levels_does_not_matter(self):
        a = slippage_from_book(self.bids[::-1], self.asks[::-1], "buy", quantity=2)
        self.assertEqual(a, slippage_from_book(self.bids, self.asks, "buy", quantity=2))

    def test_whole_book_and_more(self):
        self.assertEqual(slippage_from_book(self.bids, self.asks, "buy", quantity=11).levels, 2)
        with self.assertRaisesRegex(CostError, "50.0%"):
            slippage_from_book(self.bids, self.asks, "buy", quantity=22)

    def test_bad_books(self):
        for bids, asks in [([], self.asks), (self.asks, self.bids), ([[1]], self.asks), ([["x", 1]], self.asks)]:
            with self.assertRaises(CostError):
                slippage_from_book(bids, asks, "buy", quantity=1)
        with self.assertRaises(CostError):
            slippage_from_book(self.bids, self.asks, "buy")


if __name__ == "__main__":
    unittest.main()
