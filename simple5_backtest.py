#!/usr/bin/env python3
"""
SIMPLE 5% - new clean test (old rules not used)

    python3 simple5_backtest.py          (last ~13 months, each month separately)
    python3 simple5_backtest.py prev     (the year before)

Uses the 15m data already downloaded by mtf_backtest.py (folders mtf_data / mtf_data_prev).

RULES (user's)
 - Every month starts FRESH with $1000 on the 1st (5:30 AM IST) and is reported separately.
 - $100 per trade (fixed). Leverage 5x and 10x tested separately.
 - DAILY TARGET: day starts 5:30 AM IST. When wallet value (cash + open trades' profit/loss)
   is +5% over the day's start -> close ALL trades, no new trades until next 5:30 AM IST.
 - Take-profit +100% of the trade money (+$100), stop-loss -200% (-$200, cross margin).
   5x: price +20% / -40%.  10x: price +10% / -20%.

SETUP (chosen by Claude)
 - Trend: 4h EMA20 above EMA50 and 4h close above EMA50 (LONG) / opposite (SHORT).
 - BTC filter: BTC 4h close above its EMA50 -> only LONG; below -> only SHORT.
 - Trigger (checked every 1h close): 1h RSI was below 35 on the previous 1h candle and is back
   above 35 now, with a green 1h candle (LONG). SHORT: RSI above 65 then back below 65, red candle.
 - Entry at the next 15m candle open. One trade per coin, 24h cooldown per coin.
 - Max 3 trades open at the same time.
 - Fees 0.05% per side. Checked on 15m candles (stop counted first).
"""
import bisect, json, os, sys
from array import array
from datetime import datetime, timezone

import mtf_backtest as mb

START = 1000.0
LEVS = [5, 10]
TRADE_USD = 100.0
MAX_OPEN = 3
TP_ROI = 1.0                        # take-profit: +100% of the trade money (5x: price +20%, 10x: +10%)
SL_ROI = 2.0                        # stop-loss: -200% of the trade money (5x: price -40%, 10x: -20%)
                                    # (needs CROSS margin - wallet covers loss beyond the $100)
DAY_TARGET = 0.05
FEE = 0.0005
DAYS = 400                          # ~13 months of data -> each calendar month tested
M15, H1, H4 = mb.M15, mb.H1, mb.H4
DAY = 86_400_000
COOL = DAY
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def ist(ms, fmt="%Y-%m-%d"):
    return datetime.fromtimestamp(ms / 1000, mb.IST).strftime(fmt)


def month_of(ms):
    """trading month: a trading day runs 5:30 AM IST -> 5:30 AM IST next day (= UTC day)"""
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m")


def find_signals(c15, btc4, start):
    f1, f4 = mb.frame(mb.aggregate(c15, H1)), mb.frame(mb.aggregate(c15, H4))
    out, cool_until = [], 0
    for j1 in range(60, len(f1["c"])):
        t_close = f1["c"][j1][0] + H1                       # moment this 1h candle is closed
        if t_close < start or t_close < cool_until:
            continue
        j4 = mb.last_closed(f4, t_close, H4)
        if j4 is None or j4 < 60:
            continue
        b4 = mb.last_closed(btc4, t_close, H4) if btc4 else None
        btc_up = (btc4["c"][b4][4] > btc4["e50"][b4]) if b4 is not None else None
        k4 = f4["c"][j4][4]
        e20, e50 = f4["e20"][j4], f4["e50"][j4]
        o1, c1 = f1["c"][j1][1], f1["c"][j1][4]
        r0, r1 = f1["rsi"][j1 - 1], f1["rsi"][j1]
        side = 0
        if e20 > e50 and k4 > e50 and btc_up is not False and r0 < 35 <= r1 and c1 > o1:
            side = 1
        elif e20 < e50 and k4 < e50 and btc_up is not True and r0 > 65 >= r1 and c1 < o1:
            side = -1
        if side:
            out.append((t_close, side))
            cool_until = t_close + COOL
    return out


def load():
    if not os.path.isdir(mb.CACHE) or not os.listdir(mb.CACHE):
        print("No data. Run  python3 mtf_backtest.py" + (" prev" if mb.PREV else "") + "  first.")
        sys.exit()
    syms = sorted(f[:-5] for f in os.listdir(mb.CACHE) if f.endswith(".json"))
    with open(os.path.join(mb.CACHE, "BTCUSDT.json")) as f:
        btc = json.load(f)
    end = btc[-1][0] + M15
    start = end - DAYS * DAY
    start -= start % DAY                                    # 00:00 UTC = 5:30 AM IST
    btc4 = mb.frame(mb.aggregate(btc, H4))
    bars, signals = {}, {}
    print(f"Finding signals in {len(syms)} coins ...", flush=True)
    for n, s in enumerate(syms, 1):
        with open(os.path.join(mb.CACHE, s + ".json")) as f:
            c = json.load(f)
        if len(c) < 5000:
            continue
        for t, side in find_signals(c, btc4 if s != "BTCUSDT" else None, start):
            signals.setdefault(t, []).append((s, side))
        rows = [x for x in c if x[0] >= start]
        if rows:
            bars[s] = (array("d", [x[0] for x in rows]), array("d", [x[1] for x in rows]),
                       array("d", [x[2] for x in rows]), array("d", [x[3] for x in rows]),
                       array("d", [x[4] for x in rows]))
        if n % 20 == 0:
            print(f"  {n}/{len(syms)} coins", flush=True)
    return bars, signals, start, end


def bar(bars, s, t):
    b = bars.get(s)
    if not b:
        return None
    i = int((t - b[0][0]) // M15)
    if 0 <= i < len(b[0]) and b[0][i] == t:
        return b[1][i], b[2][i], b[3][i], b[4][i]
    i = bisect.bisect_left(b[0], t)
    if i < len(b[0]) and b[0][i] == t:
        return b[1][i], b[2][i], b[3][i], b[4][i]
    return None


def last_price(bars, p, t):
    b = bars[p["s"]]
    i = bisect.bisect_right(b[0], t) - 1
    return b[4][i] if i >= 0 else p["e"]


def run(bars, signals, start, end, lev):
    cash, pos = START, []
    day_start, day_done = START, False
    eq, peak, dd = START, START, 0.0
    st = {"trades": 0, "SL": 0, "TP": 0, "DAY": 0, "OPEN": 0, "days": 0, "days_hit": 0, "worst_day": 0.0}
    month_end, month_start = {}, {}

    def upnl(p, px):
        return max(-p["m"] * SL_ROI, p["side"] * p["qty"] * (px - p["e"]))

    def close(p, px, why):
        nonlocal cash
        pnl = max(-p["m"] * SL_ROI, p["side"] * p["qty"] * (px - p["e"]) - p["qty"] * px * FEE)
        cash += p["m"] + pnl
        st[why] += 1

    t = start
    while t < end:
        if t % DAY == 0:                                     # new day 5:30 AM IST
            if st["days"]:
                st["worst_day"] = min(st["worst_day"], (eq / day_start - 1) * 100)
            day_start, day_done = eq, False
            st["days"] += 1
            month_start.setdefault(month_of(t), eq)
        # new trades (signal at a 1h close -> enter at this 15m open)
        if not day_done:
            for s, side in signals.get(t, []):
                if len(pos) >= MAX_OPEN or any(p["s"] == s for p in pos):
                    continue
                b = bar(bars, s, t)
                if not b:
                    continue
                amt = TRADE_USD
                if cash < amt * (1 + lev * FEE):
                    continue
                e = b[0]
                cash -= amt + amt * lev * FEE
                pos.append({"s": s, "side": side, "e": e, "qty": amt * lev / e, "m": amt,
                            "sl": e * (1 - side * SL_ROI / lev), "tp": e * (1 + side * TP_ROI / lev)})
                st["trades"] += 1
        # stops
        keep = []
        for p in pos:
            b = bar(bars, p["s"], t)
            if b:
                o, h, l, c = b
                hit = (l <= p["sl"]) if p["side"] == 1 else (h >= p["sl"])
                if hit:
                    gap = (o < p["sl"]) if p["side"] == 1 else (o > p["sl"])
                    close(p, o if gap else p["sl"], "SL")
                    continue
                if (h >= p["tp"]) if p["side"] == 1 else (l <= p["tp"]):
                    gap = (o > p["tp"]) if p["side"] == 1 else (o < p["tp"])
                    close(p, o if gap else p["tp"], "TP")
                    continue
            keep.append(p)
        pos = keep
        eq = cash + sum(p["m"] + upnl(p, last_price(bars, p, t)) for p in pos)
        # daily +5% target -> close everything
        if not day_done and eq >= day_start * (1 + DAY_TARGET):
            for p in pos:
                close(p, last_price(bars, p, t), "DAY")
            pos = []
            eq = cash
            day_done = True
            st["days_hit"] += 1
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak * 100)
        month_end[month_of(t)] = eq
        t += M15
    for p in pos:
        close(p, last_price(bars, p, end), "OPEN")
    return cash, st, dd, month_start, month_end


def month_starts(start, end):
    out = []
    d = datetime.fromtimestamp(start / 1000, timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    while True:
        ms = int(d.timestamp() * 1000)
        if ms >= end:
            break
        if ms >= start:
            out.append(ms)
        d = d.replace(year=d.year + 1, month=1) if d.month == 12 else d.replace(month=d.month + 1)
    return out


def main():
    bars, signals, start, end = load()
    first_ok = start + 15 * DAY                              # indicators need some history
    months = [m for m in month_starts(start, end) if m >= first_ok]
    say("")
    say(f"{'YEAR BEFORE - ' if mb.PREV else ''}SIMPLE 5% - MONTH BY MONTH | fresh $1000 on every 1st (5:30 AM IST) | "
        f"$100 per trade | TP +100% | SL -200% (cross margin) | daily wallet +5% -> close all | max {MAX_OPEN} trades open")
    res = {}
    for lev in LEVS:
        for m in months:
            nxt = month_starts(m + 28 * DAY, m + 40 * DAY)[0]
            cash, st, dd, _, _ = run(bars, signals, m, min(nxt, end), lev)
            res[(lev, m)] = (cash, st)
        print(f"  done {lev}x", flush=True)
    say("")
    say(f"{'Month':<10}" + "".join(f"{str(l) + 'x end $':>12}{str(l) + 'x profit':>12}{'trades':>8}{'TP':>5}{'SL':>5}" for l in LEVS))
    tot = {l: 0.0 for l in LEVS}
    plus = {l: 0 for l in LEVS}
    for m in months:
        name = month_of(m) + ("*" if month_starts(m + 28 * DAY, m + 40 * DAY)[0] > end else "")
        row = f"{name:<10}"
        for l in LEVS:
            cash, st = res[(l, m)]
            row += f"{cash:>12,.0f}{cash - START:>+12,.0f}{st['trades']:>8}{st['TP']:>5}{st['SL']:>5}"
            tot[l] += cash - START
            plus[l] += cash > START
        say(row)
    say("-" * (10 + 42 * len(LEVS)))
    for l in LEVS:
        worst = min(res[(l, m)][0] - START for m in months)
        say(f"{l}x:  total profit ${tot[l]:+,.0f}   months in profit {plus[l]}/{len(months)}   worst month ${worst:+,.0f}")
    say("* = month not finished yet (data ends there). TP = closed at +100% ($+100), SL = closed at -200% ($-200).")
    tag = "_prev" if mb.PREV else ""
    with open(f"simple5_result{tag}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: simple5_result{tag}.txt")


if __name__ == "__main__":
    main()
