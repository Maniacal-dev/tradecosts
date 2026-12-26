import contextlib
import io
import json
import re
import shlex
import tempfile
import unittest
from pathlib import Path

from tradecosts import CostError
from tradecosts.cli import main
from tradecosts.files import parse_time, read_rates, read_trades, settlements_of

ROOT = Path(__file__).resolve().parent.parent


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class FileCase(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def file(self, name, text):
        p = self.dir / name
        p.write_text(text, encoding="utf-8")
        return str(p)


class ReadTest(FileCase):
    def test_times(self):
        self.assertEqual(parse_time("1970-01-01T01:00Z"), 3600)
        self.assertEqual(parse_time("1970-01-01 01:00"), 3600)
        self.assertEqual(parse_time("1970-01-01T01:00:00+01:00"), 0)
        self.assertEqual(parse_time("1767225600"), parse_time("1767225600000"))
        with self.assertRaises(CostError):
            parse_time("yesterday")

    def test_other_column_names_and_byte_order_mark(self):
        t = read_trades(self.file("a.csv", "\ufeffDirection,Qty,Entry,Exit\nBUY,1,10,11\n\nsell,2,10,9\n"))
        self.assertEqual([(x.side, x.quantity) for x in t], [("long", 1), ("short", 2)])

    def test_errors_name_the_line(self):
        head = "side,quantity,entry_price,exit_price,opened_at,closed_at\n"
        for row, word in [("long,1,10,,,", "exit_price"), ("flat,1,10,11,,", "side"), ("long,0,10,11,,", "quantity"),
                          ('long,"1,5",10,11,,', "not a number"), ("long,1,10,11,2026-01-02,2026-01-01", "before")]:
            with self.assertRaisesRegex(CostError, "line 3.*" + word):
                read_trades(self.file("a.csv", head + "long,1,10,11,,\n" + row + "\n"))
        for text in ("", head):
            with self.assertRaises(CostError):
                read_trades(self.file("a.csv", text))

    def test_rates(self):
        r = read_rates(self.file("r.csv", "time,rate,mark_price\n28800,0.0001,20\n0,-0.0002,\n"))
        self.assertEqual(r.times, [0, 28800])
        self.assertAlmostEqual(r.rates[1], 0.01)
        self.assertEqual(r.prices, [None, 20])
        pct = read_rates(self.file("p.csv", "time,rate_pct\n0,0.01\n"))
        self.assertEqual(pct.rates, [0.01])

    def test_rates_reach_the_right_trade(self):
        r = read_rates(self.file("r.csv", "time,rate,mark_price\n0,1,1\n28800,0.0001,20\n57600,0.0002,\n"))
        t = read_trades(self.file("t.csv", "side,quantity,entry,exit,open_time,close_time\nlong,1,10,11,0,57600\n"))[0]
        self.assertEqual([(round(s.rate, 9), s.price) for s in settlements_of(t, rates=r)], [(0.01, 20), (0.02, 10)])

    def test_rates_that_do_not_cover_the_trades(self):
        r = read_rates(self.file("r.csv", "time,rate\n28800,0.0001\n"))
        t = read_trades(self.file("t.csv", "side,quantity,entry,exit,open_time,close_time\nlong,1,10,11,0,999999\n"))[0]
        with self.assertRaisesRegex(CostError, "do not cover"):
            settlements_of(t, rates=r)


class CliTest(FileCase):
    def test_json_matches_the_text_command(self):
        code, out, _ = run("trades", ROOT / "examples/trades.csv", "--fee", 0.05, "--slippage", 0.02, "--json")
        d = json.loads(out)
        self.assertEqual((code, d["trades"]), (0, 120))
        self.assertAlmostEqual(d["levels"]["x1"]["net"],
                               d["levels"]["none"]["net"] - d["levels"]["x1"]["fees"] - d["levels"]["x1"]["slippage"])

    def test_one_side_only(self):
        both = json.loads(run("trade", "long", "--entry", 100, "--exit", 101, "--quantity", 1, "--fee", 0.05,
                              "--entry-fee", 0, "--json")[1])
        self.assertAlmostEqual(both["fees"], 101 * 0.0005)

    def test_errors_are_one_line(self):
        cases = [("trades", self.dir / "none.csv"), ("trade", "long", "--entry", 1, "--exit", 1),
                 ("trade", "long", "--entry", "nan", "--exit", 1, "--notional", 1),
                 ("trade", "long", "--entry", 1, "--exit", 1, "--notional", 1, "--funding-rate", 0.01),
                 ("edge",), ("edge", "--avg", 1, "--win-rate", 40), ("edge", "--win-rate", 40, "--avg-win", 1),
                 ("edge", "--avg", 1, "--trades", 0), ("book", self.file("b.json", "[]"), "--side", "buy"),
                 ("book", self.file("c.json", "{"), "--side", "buy"),
                 ("trades", ROOT / "examples/trades.csv", "--funding-rate", 0.01, "--funding-every", 0)]
        for c in cases:
            code, out, err = run(*c)
            self.assertEqual((code, out), (2, ""), c)
            self.assertEqual(err.count("\n"), 1, c)

    def test_readme_examples(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        blocks = re.findall(r"```console\n\$ tradecosts (.*?)\n(.*?)```", text, re.S)
        self.assertGreaterEqual(len(blocks), 4)
        for command, expected in blocks:
            args = [str(ROOT / a) if a.startswith("examples/") else a for a in shlex.split(command)]
            code, out, err = run(*args)
            self.assertEqual((code, err), (0, ""), command)
            self.assertEqual(out.strip(), expected.strip(), command)

    def test_readme_python_example(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        for block in re.findall(r"```python\n(.*?)```", text, re.S):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                exec(block, {})
            self.assertEqual(out.getvalue().split(), re.findall(r"# prints (\S+)", block))


if __name__ == "__main__":
    unittest.main()
