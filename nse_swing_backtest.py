#!/usr/bin/env python3
"""
NSE PRO SWING STRATEGY (trend pullback, like crypto Rule J) - Nifty 500, delivery, LONG only

    python3 nse_swing_backtest.py          (last 1 year)
    python3 nse_swing_backtest.py prev     (the year before)

Uses the same daily data as nse_pump_backtest.py (folder nse_data).

SETUP - what a professional swing trader waits for (daily candles):
 1. Strong uptrend: close > 50-day avg > 200-day avg, 50-day avg rising,
    price within 15% of its 52-week high.
 2. Healthy pullback: price came down 4%-15% from its 20-day high and touched the 20-day EMA
    (low within 1% of it) in the last 5 days, without closing below the 50-day avg.
 3. Sellers are weak: last 3 days' average volume is below the 20-day average volume.
 4. Not overheated: RSI(14) of the previous day between 40 and 65.
 5. Trigger: green candle that closes above the previous day's high, volume >= 20-day average.
 6. Liquid: 20-day average traded value >= Rs 10 crore.
 7. Market: Nifty 50 above its 50-day average.
Buy at the next day's open.

MONEY (Rs 2,00,000, compounding):
 - Stop-loss: 0.5% below the lowest low of the last 5 days (skip if stop is <2% or >8% away).
 - Risk 1% of the current wallet per trade -> quantity = risk / (entry - stop).
   One stock max 20% of wallet. Delivery, no leverage. Max 10 stocks at a time.
 - Take-profit at 1:2 and at 1:3 (both tested). No time exit.
 - Costs 0.25% on every buy and sell. If target and stop are both touched the same day -> stop.
"""
import csv, os, sys, time
import nse_pump_backtest as nb
from nse_pump_backtest import candles, stock_list, day

START = 200000.0
RISK_PCT = 1.0
MAX_POS_PCT = 20.0
MAX_OPEN = 10
COST = 0.0025
RRS = [2, 3]
PREV = "prev" in sys.argv[1:]
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def sma(a, i, n):
    return sum(a[i - n + 1:i + 1]) / n


def indicators(c):
    cl = [x[4] for x in c]
    ema20, e = [], cl[0]
    for x in cl:
        e = e + (x - e) * 2 / 21
        ema20.append(e)
    rsi = [50.0] * len(c)
    g = l = 0.0
    for i in range(1, len(c)):
        ch = cl[i] - cl[i - 1]
        g = (g * 13 + max(ch, 0)) / 14
        l = (l * 13 + max(-ch, 0)) / 14
        rsi[i] = 100 - 100 / (1 + g / l) if l > 0 else 100
    return cl, ema20, rsi


def find_signals(c, start_i, nifty_ok):
    cl, ema20, rsi = indicators(c)
    vol = [x[5] for x in c]
    out = []
    for i in range(max(start_i, 260), len(c) - 1):
        o, h, l, x = c[i][1], c[i][2], c[i][3], c[i][4]
        if not (x > o and x > c[i - 1][2]):
            continue
        m50, m200 = sma(cl, i, 50), sma(cl, i, 200)
        if not (x > m50 > m200 and m50 > sma(cl, i - 10, 50)):
            continue
        if x < 0.85 * max(y[2] for y in c[i - 251:i + 1]):
            continue
        v20 = sma(vol, i - 1, 20)
        if v20 <= 0 or vol[i] < v20 or sum(vol[i - 3:i]) / 3 >= v20:
            continue
        if sum(cl[k] * vol[k] for k in range(i - 19, i + 1)) / 20 < 1e8:
            continue
        hi20 = max(y[2] for y in c[i - 20:i])
        lo5 = min(y[3] for y in c[i - 5:i])
        if not (0.04 <= 1 - lo5 / hi20 <= 0.15):
            continue
        if not any(c[k][3] <= ema20[k] * 1.01 for k in range(i - 5, i)):
            continue
        if any(cl[k] < sma(cl, k, 50) for k in range(i - 5, i)):
            continue
        if not (40 <= rsi[i - 1] <= 65):
            continue
        if not nifty_ok(c[i][0]):
            continue
        stop = min(y[3] for y in c[i - 4:i + 1]) * 0.995
        out.append((i + 1, stop))
    return out


def simulate(c, ei, stop, rr):
    entry = c[ei][1]
    if entry <= stop:
        return None
    r = entry - stop
    if not (0.02 <= r / entry <= 0.08):
        return None
    tp = entry + rr * r
    for j in range(ei, len(c)):
        o, h, l = c[j][1], c[j][2], c[j][3]
        if l <= stop:
            px = min(stop, o) if j > ei else stop
            return {"exit": j, "px": px, "entry": entry, "stop": stop, "end": "SL"}
        if h >= tp:
            px = max(tp, o) if j > ei else tp
            return {"exit": j, "px": px, "entry": entry, "stop": stop, "end": "TP"}
    return {"exit": len(c) - 1, "px": c[-1][4], "entry": entry, "stop": stop, "end": "OPEN"}


def wallet(trades):
    trades = sorted(trades, key=lambda t: (t["t_in"], t["sym"]))
    cash, opn, taken, skipped = START, [], [], 0
    peak, dd, months = START, 0.0, {}

    def close_until(t):
        nonlocal cash, peak, dd
        for p in sorted([p for p in opn if p["t_out"] <= t], key=lambda p: p["t_out"]):
            cash += p["qty"] * p["px"] * (1 - COST)
            opn.remove(p)
            eq = cash + sum(q["cost"] for q in opn)
            peak = max(peak, eq)
            dd = max(dd, (peak - eq) / peak * 100)
            months[day(p["t_out"])[:7]] = eq

    for t in trades:
        close_until(t["t_in"])
        eq = cash + sum(q["cost"] for q in opn)
        qty = eq * RISK_PCT / 100 / (t["entry"] - t["stop"])
        qty = min(qty, eq * MAX_POS_PCT / 100 / t["entry"])
        cost = qty * t["entry"] * (1 + COST)
        if len(opn) >= MAX_OPEN or cost > cash or qty <= 0:
            skipped += 1
            continue
        cash -= cost
        p = dict(t, qty=qty, cost=cost)
        p["pnl"] = qty * t["px"] * (1 - COST) - cost
        opn.append(p)
        taken.append(p)
    close_until(float("inf"))
    return cash, taken, skipped, dd, months


def main():
    now = time.time()
    end_ts = now - (365 * 86400 if PREV else 0)
    start_ts = end_ts - 365 * 86400
    nifty = candles("^NSEI")
    ncl = [x[4] for x in nifty]
    nok = {day(nifty[i][0]): ncl[i] > sum(ncl[i - 50:i]) / 50 for i in range(50, len(nifty))}
    syms = stock_list()
    print(f"Checking {len(syms)} NSE stocks ...", flush=True)
    trades = {rr: [] for rr in RRS}
    for n, s in enumerate(syms, 1):
        try:
            c = candles(s + ".NS")
        except Exception as e:
            print("skip", s, e, flush=True)
            continue
        c = [x for x in c if x[0] < end_ts]
        if len(c) < 300:
            continue
        si = next((i for i, x in enumerate(c) if x[0] >= start_ts), len(c))
        sig = find_signals(c, si, lambda ts: nok.get(day(ts), True))
        for rr in RRS:
            busy = -1
            for ei, stop in sig:
                if ei <= busy:
                    continue
                r = simulate(c, ei, stop, rr)
                if not r:
                    continue
                busy = r["exit"]
                trades[rr].append({"sym": s, "t_in": c[ei][0], "t_out": c[r["exit"]][0], **r})
        if n % 50 == 0:
            print(f"  checked {n}/{len(syms)}", flush=True)

    say("")
    say(f"{'YEAR BEFORE - ' if PREV else ''}NSE PRO SWING (trend pullback) {day(start_ts)} -> {day(end_ts)} | "
        f"Rs 2,00,000 | risk 1% per trade (compounding) | delivery | max {MAX_OPEN} stocks")
    rows = []
    for rr in RRS:
        cash, taken, skipped, dd, months = wallet(trades[rr])
        w = sum(t["end"] == "TP" for t in taken)
        l = sum(t["end"] == "SL" for t in taken)
        say("")
        say(f"========== Target 1:{rr} ==========")
        say(f"Trades taken   : {len(taken)}   (skipped - wallet busy / max {MAX_OPEN}: {skipped})")
        say(f"Target hit     : {w}   Stop hit: {l}   Still open: {len(taken) - w - l}   "
            f"win rate {w / max(1, w + l) * 100:.1f}%")
        say(f"FINAL BALANCE  : Rs {cash:,.0f}   ({(cash / START - 1) * 100:+.1f}%)   max drawdown {dd:.1f}%")
        say("Month end      : " + "  ".join(f"{m[2:]}:{v / 1000:,.0f}k" for m, v in sorted(months.items())))
        say("Best 5 trades  : " + "  ".join(f"{t['sym']} Rs{t['pnl']:,.0f}"
                                          for t in sorted(taken, key=lambda t: -t["pnl"])[:5]))
        rows.append((rr, len(taken), w, l, cash, dd))
        tag = ("_prev" if PREV else "") + f"_1to{rr}"
        with open(f"swing_trades{tag}.csv", "w", newline="") as f:
            wr = csv.writer(f)
            wr.writerow(["stock", "buy_date", "exit_date", "buy", "stop", "exit", "result", "qty", "pnl_rs"])
            for t in taken:
                wr.writerow([t["sym"], day(t["t_in"]), day(t["t_out"]), round(t["entry"], 2),
                             round(t["stop"], 2), round(t["px"], 2), t["end"], round(t["qty"]),
                             round(t["pnl"])])
    say("")
    say("================ SUMMARY ================")
    say(f"{'target':>7} {'trades':>7} {'TP':>5} {'SL':>5} {'win%':>6} {'final Rs':>12} {'max DD':>7}")
    for rr, n, w, l, cash, dd in rows:
        say(f"{'1:' + str(rr):>7} {n:>7} {w:>5} {l:>5} {w / max(1, w + l) * 100:>5.1f}% "
            f"{cash:>12,.0f} {dd:>6.1f}%")
    tag = "_prev" if PREV else ""
    with open(f"swing_result{tag}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: swing_result{tag}.txt and swing_trades{tag}_1to2.csv / _1to3.csv")


if __name__ == "__main__":
    main()
