#!/usr/bin/env python3
"""
Runs nse_morning_intraday.py (last 60 days, same rules) separately for stocks starting with
each letter A..Z, for 1:1, 1:2 and 1:3, and prints one Profit/Loss table.

    python3 letters_table.py        (uses the already downloaded data; about 5-15 minutes)

Result is also saved to letters_table.txt
"""
import os, re, string, subprocess, sys

RATIOS = [("1:1", ["tp0.5"], "_sl0.5_tp0.5"), ("1:2", [], ""), ("1:3", ["tp1.5"], "_sl0.5_tp1.5")]
START = 100000.0


def run(letter, args, suffix):
    subprocess.run([sys.executable, "nse_morning_intraday.py", f"letter={letter}"] + args,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    fn = f"nse_morning_result_60d_letter{letter}{suffix}.txt"
    if not os.path.exists(fn):
        return None, None
    txt = open(fn).read()
    bal = re.search(r"FINAL BALANCE: Rs ([\d,\-]+)", txt)
    tr = re.search(r"TOTAL: (\d+) trades", txt)
    if not bal:
        return None, None
    return float(bal.group(1).replace(",", "")) - START, int(tr.group(1)) if tr else 0


def main():
    rows, tot = [], {r[0]: 0.0 for r in RATIOS}
    for L in string.ascii_uppercase:
        res, trades = {}, 0
        for name, args, suffix in RATIOS:
            pnl, n = run(L, args, suffix)
            res[name] = pnl
            trades = n if n is not None else trades
            if pnl is not None:
                tot[name] += pnl
        rows.append((L, trades, res))
        print(f"  {L} done", flush=True)

    out = ["", "MORNING 3% STRATEGY - last 60 days - Profit / Loss by first letter of stock name",
           "Rs 1,00,000 wallet for each letter | price >= Rs 1,000 | charges included", "",
           f"{'Letter':<7}{'Trades':>7}{'1:1 P/L':>12}{'1:2 P/L':>12}{'1:3 P/L':>12}",
           "-" * 50]
    for L, n, res in rows:
        cells = "".join(f"{res[r]:>+12,.0f}" if res[r] is not None else f"{'-':>12}" for r, _, _ in RATIOS)
        out.append(f"{L:<7}{n:>7}{cells}")
    out.append("-" * 50)
    out.append(f"{'TOTAL':<7}{sum(n for _, n, _ in rows):>7}" + "".join(f"{tot[r]:>+12,.0f}" for r, _, _ in RATIOS))
    prof = {r: sum(1 for _, _, res in rows if res[r] is not None and res[r] > 0) for r, _, _ in RATIOS}
    out.append(f"{'Letters in profit':<14}" + "".join(f"{prof[r]:>12}" for r, _, _ in RATIOS))
    text = "\n".join(out)
    print(text)
    with open("letters_table.txt", "w") as f:
        f.write(text + "\n")
    print("\nSaved: letters_table.txt")


if __name__ == "__main__":
    main()
