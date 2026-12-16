#!/usr/bin/env python3
"""
BTC TREND FOLLOWING BACKTEST - 2 years (uses the data already on the server)

    python3 trend_backtest.py
    python3 trend_backtest.py sym=ETHUSDT     (another coin from the saved data)

Rule (checked once a day, at the daily close, UTC):
 - BTC daily close ABOVE its average of the last N days  -> be LONG
 - BTC daily close BELOW its average                      -> be SHORT
   (the position is switched at the next day's open; N = 20, 50 or 100 days)
 Three ways:
   BOTH       : always in the market, LONG above the average, SHORT below
   LONG only  : LONG above the average, no trade below
   SHORT only : SHORT below the average, no trade above
 Money: wallet $1000, the whole wallet is used as margin each time (profits are re-used),
 5x, 10x and 20x leverage. If the price moves against the trade by 1/leverage (5x: 20%, 10x: 10%,
 20x: 5%) the wallet is liquidated (LIQ). Fees 0.05% per side. Funding fees are not included.
 Two separate years are tested with a fresh $1000 each: the year before, and the last year.
 Compared with simply buying and holding BTC.

Data: mtf_data (last ~400 days) and mtf_data_prev (the ~400 days before), 15-minute candles.
"""
import json, os, sys
from datetime import datetime, timezone

ARGS = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
SYM = ARGS.get("sym", "BTCUSDT").upper()
SMAS = (20, 50, 100)
LEVS = (5, 10, 20)
FEE = 0.0005
DAY = 86_400_000
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def load_days():
    raw = {}
    for folder in ("mtf_data_prev", "mtf_data"):
        p = os.path.join(folder, f"{SYM}.json")
        if os.path.exists(p):
            with open(p) as f:
                for k in json.load(f):
                    raw[k[0]] = k
    if not raw:
        print(f"No saved data for {SYM} in mtf_data / mtf_data_prev")
        sys.exit()
    days = {}
    for t in sorted(raw):
        k = raw[t]
        d = t - t % DAY
        if d not in days:
            days[d] = [d, k[1], k[2], k[3], k[4]]
        else:
            x = days[d]
            x[2] = max(x[2], k[2])
            x[3] = min(x[3], k[3])
            x[4] = k[4]
    out = [days[d] for d in sorted(days)]
    return out[:-1]                                     # drop the last (unfinished) day


def simulate(D, a, b, n, mode, lev):
    """days a..b-1, signal from closes before each day. returns final $, max drawdown %, trades, wins, liq date"""
    wallet, peak, dd = 1000.0, 1000.0, 0.0
    side, e = 0, 0.0
    trades = wins = 0
    liq = None
    for i in range(a, b):
        t, o, h, l, c = D[i]
        closes = [D[j][4] for j in range(i - n, i)]
        avg = sum(closes) / n
        prev = D[i - 1][4]
        want = 1 if prev > avg else -1
        if mode == "LONG only" and want == -1:
            want = 0
        if mode == "SHORT only" and want == 1:
            want = 0
        if want != side:
            if side:
                pnl = wallet * lev * side * (o - e) / e - wallet * lev * FEE * (1 + o / e)
                wallet += pnl
                trades += 1
                wins += pnl > 0
            side = want
            if side:
                e = o                                            # entry + exit fee are both taken at exit
        if side and lev > 1:
            worst = (l - e) / e if side == 1 else (e - h) / e
            if worst <= -1.0 / lev * 0.95:                       # liquidation (small safety margin)
                liq = datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%d-%m-%Y")
                trades += 1
                return 0.0, 100.0, trades, wins, liq
        eq = wallet + (wallet * lev * side * (c - e) / e if side else 0)
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak * 100 if peak > 0 else 0)
    if side:
        c = D[b - 1][4]
        pnl = wallet * lev * side * (c - e) / e - wallet * lev * FEE * (1 + c / e)
        wallet += pnl
        trades += 1
        wins += pnl > 0
    return wallet, dd, trades, wins, liq


def main():
    D = load_days()
    last = len(D)
    yb = (max(0, last - 365), last)
    ya = (max(0, last - 730), max(0, last - 365))
    fmt = lambda i: datetime.fromtimestamp(D[i][0] / 1000, timezone.utc).strftime("%d-%m-%Y")
    say("")
    say(f"{SYM} TREND FOLLOWING | daily close vs its N-day average | wallet $1000 | whole wallet used, "
        f"profits re-used | fees included | data {fmt(0)} -> {fmt(last - 1)}")
    for label, (a0, b0) in (("YEAR BEFORE", ya), ("LAST YEAR", yb)):
        if b0 - a0 < 60:
            continue
        say("")
        bh = 1000 * D[b0 - 1][4] / D[a0][1]
        say(f"=== {label}: {fmt(a0)} -> {fmt(b0 - 1)} | {SYM[:-4]} price {D[a0][1]:,.0f} -> {D[b0 - 1][4]:,.0f} | "
            f"BUY & HOLD (1x): $1000 -> ${bh:,.0f} ===")
        say(f"{'Average':<9}{'Mode':<12}{'Start':<12}{'Trades':>7}{'Win%':>6}"
            + "".join(f"{str(lv) + 'x final $':>16}" for lv in LEVS) + f"{'5x max DD':>11}")
        for n in SMAS:
            a = max(a0, n)
            if b0 - a < 30:
                continue
            for mode in ("BOTH", "LONG only", "SHORT only"):
                row, info = "", None
                for lv in LEVS:
                    w, dd, tr, wi, liq = simulate(D, a, b0, n, mode, lv)
                    row += f"{('LIQ ' + liq) if liq else f'{w:,.0f}':>16}"
                    if lv == LEVS[0]:
                        info = (tr, wi, dd)
                tr, wi, dd = info
                say(f"{str(n) + ' days':<9}{mode:<12}{fmt(a):<12}{tr:>7}{(wi / tr * 100 if tr else 0):>5.0f}%"
                    + row + f"{dd:>10.0f}%")
            say("")
    say("Trades = how many times a position was closed. Win% = closed trades in profit (5x).")
    say("LIQ = wallet liquidated (price moved 1/leverage against the trade) on that date.")
    say("5x max DD = the biggest fall of the wallet from its top (5x). LIQ shows 100%.")
    say("Start = first day of trading (later if the average needs more days of history).")
    with open(f"trend_result_{SYM}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: trend_result_{SYM}.txt")


if __name__ == "__main__":
    main()
