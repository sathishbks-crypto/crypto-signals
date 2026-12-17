# S11 "Big trade" only | 5x | wallet $2000 | $50 per trade | last 2 years | SHORT | 4 exit methods, reported separately
# A = SL/TP in margin ROI: SL -100% of margin (price move 100/5 = 20%), TP +100% (1:1) or +200% (1:2) (price 20% / 40%)
# B = SL/TP in price: SL 2.5% (-12.5% of margin), TP 2.5% (1:1) or 5% (1:2)
# Uses footprint12_backtest.py (same folder) for data, signals and trade engine.
from datetime import datetime, timedelta, timezone
import os
import footprint12_backtest as fp

fp.WALLET, fp.MARGIN, fp.LEV = 2000.0, 50.0, 5
SETUP, SIDE = "S11 Big trade", -1
LEV = fp.LEV
EXITS = (
    ("A 1:1", 1.0 / LEV, 1.0 / LEV),          # SL -100% margin, TP +100% margin
    ("A 1:2", 1.0 / LEV, 2.0 / LEV),          # SL -100% margin, TP +200% margin
    ("B 1:1", 0.025, 0.025),                  # SL price 2.5%, TP price 2.5%
    ("B 1:2", 0.025, 0.05),                   # SL price 2.5%, TP price 5%
)

def main():
    os.makedirs(fp.CACHE, exist_ok=True)
    today = datetime.now(timezone.utc).date()
    days = [(today - timedelta(days=k)).isoformat() for k in range(fp.DAYS, 0, -1)]
    C = []
    for n, d in enumerate(days, 1):
        r = fp.process_day(d)
        if r is None:
            print(f"  {n}/{len(days)} {d}: no file (skipped)", flush=True)
            continue
        C += r
        if n % 50 == 0:
            print(f"  {n}/{len(days)} days loaded", flush=True)
    if len(C) < 500:
        print("Not enough data. Check that the server can reach data.binance.vision")
        return
    C.sort()
    sig = fp.signals(C)
    T = fp.Table([r[2] for r in C], [r[3] for r in C])
    first = datetime.fromtimestamp(C[0][0] / 1000, fp.IST)
    last = datetime.fromtimestamp(C[-1][0] / 1000, fp.IST)
    print()
    print(f"S11 BIG TRADE | SHORT | {first:%d-%m-%Y} -> {last:%d-%m-%Y} | Wallet $2000 | $50 per trade | 5x | fees included")
    print("=" * 92)
    lines = []
    for name, sl, tp in EXITS:
        r = fp.run(C, T, sig, SETUP, SIDE, sl, tp)
        tr = r["TP"] + r["SL"] + r["OPEN"]
        block = [
            f"\n[{name}]  SL {sl*100:.1f}% price  |  TP {tp*100:.1f}% price",
            f"  Signals {r['signals']} | Trades {tr} | Skipped {r['skipped']}",
            f"  TP {r['TP']} | SL {r['SL']} | Open {r['OPEN']} | Win rate {(r['win']/tr*100 if tr else 0):.0f}%",
            f"  Net ${r['net']:+.2f} | Final wallet ${fp.WALLET + r['net']:,.2f}",
        ]
        for b in block:
            print(b)
        lines += block
    with open(f"bigtrade_5x_2yr_result.txt", "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\nSaved: bigtrade_5x_2yr_result.txt")

if __name__ == "__main__":
    main()
