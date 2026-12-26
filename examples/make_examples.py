"""Makes the example files. The trades, rates and order book are invented, not market data."""
import csv
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).parent
rnd = random.Random(7)
start = datetime(2026, 1, 1, tzinfo=timezone.utc)

with open(HERE / "trades.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["side", "quantity", "entry_price", "exit_price", "opened_at", "closed_at"])
    t, price = start, 3000.0
    for _ in range(120):
        t += timedelta(minutes=rnd.randrange(60, 900, 5))
        price *= 1 + rnd.gauss(0, 0.01)
        side = rnd.choice(["long", "short"])
        move = rnd.gauss(0.0014, 0.006) * (1 if side == "long" else -1)
        closed = t + timedelta(minutes=rnd.randrange(30, 1500, 5))
        w.writerow([side, 0.5, round(price, 2), round(price * (1 + move), 2),
                    t.strftime("%Y-%m-%dT%H:%MZ"), closed.strftime("%Y-%m-%dT%H:%MZ")])
        t = closed

with open(HERE / "funding.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["time", "rate"])
    day = start
    while day <= t + timedelta(hours=8):
        w.writerow([day.strftime("%Y-%m-%dT%H:%MZ"), f"{rnd.gauss(0.0001, 0.00008):.6f}"])
        day += timedelta(hours=8)

bids, asks = [], []
for i in range(40):
    bids.append([f"{0.4120 - 0.0001 * i:.4f}", str(rnd.randrange(800, 9000, 100))])
    asks.append([f"{0.4121 + 0.0001 * i:.4f}", str(rnd.randrange(800, 9000, 100))])
with open(HERE / "book.json", "w", encoding="utf-8") as f:
    json.dump({"bids": bids, "asks": asks}, f, indent=1)
    f.write("\n")
