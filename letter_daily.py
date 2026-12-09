#!/usr/bin/env python3
"""
Date-wise Profit / Loss for ONE letter (last 60 days, morning 3% strategy).
Uses the trade files already made by letters_table.py.

    python3 letter_daily.py S          (stocks starting with S)
    python3 letter_daily.py B

Shows every trading day: number of trades, and P/L for 1:1, 1:2 and 1:3,
plus the running total. Also saved to letter_daily_<LETTER>.txt
"""
import csv, os, sys

RATIOS = [("1:1", "_sl0.5_tp0.5"), ("1:2", ""), ("1:3", "_sl0.5_tp1.5")]


def load(letter, suffix):
    fn = f"nse_morning_trades_60d_letter{letter}{suffix}.csv"
    if not os.path.exists(fn):
        return None
    days = {}
    with open(fn) as f:
        for r in csv.DictReader(f):
            d = days.setdefault(r["date"], {"n": 0, "pnl": 0.0, "stocks": []})
            d["n"] += 1
            d["pnl"] += float(r["pnl_rs"])
            d["stocks"].append(f"{r['stock']}({'B' if r['side'] == 'BUY' else 'S'})")
    return days


def main():
    if len(sys.argv) < 2:
        print("Give a letter, e.g.:  python3 letter_daily.py S")
        return
    L = sys.argv[1].upper()
    data = {name: load(L, suf) for name, suf in RATIOS}
    if all(v is None for v in data.values()):
        print(f"No trade files for letter {L}. Run  python3 letters_table.py  first.")
        return
    dates = sorted({d for v in data.values() if v for d in v})
    run = {name: 0.0 for name, _ in RATIOS}
    out = ["", f"DATE-WISE P/L - stocks starting with '{L}' - last 60 days (morning 3% strategy)", "",
           f"{'Date':<12}{'Trades':>7}{'1:1 P/L':>10}{'1:2 P/L':>10}{'1:3 P/L':>10}"
           f"{'1:1 total':>11}{'1:2 total':>11}{'1:3 total':>11}   Stocks (B=buy S=sell)",
           "-" * 110]
    plus = {name: 0 for name, _ in RATIOS}
    for d in dates:
        row = f"{d:<12}"
        n = max((data[name][d]["n"] for name, _ in RATIOS if data[name] and d in data[name]), default=0)
        row += f"{n:>7}"
        for name, _ in RATIOS:
            v = data[name][d]["pnl"] if data[name] and d in data[name] else 0.0
            run[name] += v
            plus[name] += v > 0
            row += f"{v:>+10,.0f}"
        for name, _ in RATIOS:
            row += f"{run[name]:>+11,.0f}"
        first = next((data[name][d] for name, _ in RATIOS if data[name] and d in data[name]), None)
        row += "   " + (" ".join(first["stocks"]) if first else "")
        out.append(row)
    out.append("-" * 110)
    out.append(f"{'TOTAL':<12}{'':>7}" + "".join(f"{run[n]:>+10,.0f}" for n, _ in RATIOS))
    out.append(f"{'Plus days':<12}{'':>7}" + "".join(f"{plus[n]:>10}" for n, _ in RATIOS)
               + f"   (out of {len(dates)} days with trades)")
    text = "\n".join(out)
    print(text)
    with open(f"letter_daily_{L}.txt", "w") as f:
        f.write(text + "\n")
    print(f"\nSaved: letter_daily_{L}.txt")


if __name__ == "__main__":
    main()
