#!/usr/bin/env python3
"""
FINAL TEST - multi-timeframe signals + DAILY +5% CLOSE-ALL rule
12 combinations: trade size $50 / $100 / $150 / $200  x  leverage 5x / 10x / 20x

    python3 daily5_backtest.py          (last 30 days)
    python3 daily5_backtest.py year     (last 1 year)
    add  pct   -> trade size = 5% / 10% / 15% / 20% of the CURRENT wallet (grows and shrinks with it)
               ($50/$100/$150/$200 are 5/10/15/20% of $1000)
    add  prev  -> the year before (data from mtf_backtest.py prev)
    add  monthly   -> start FRESH with $1000 on the 1st of every month (5:30 AM IST), each month
                      reported separately (last 12 months)
    add  full      -> take profit: close the whole trade at +100% (no half-close, no ladder)
    add  sl50      -> stop-loss at -50% of the trade's money (default -100%)
    add  night     -> every day just before 5:30 AM IST close ALL open trades (no trade goes to the next day)
    add  nightloss -> every day just before 5:30 AM IST close only the trades that are in LOSS

Uses the 15m data already downloaded by mtf_backtest.py (folder mtf_data).

RULES
 - Wallet $1000. Signals: same 4h trend + 1h pullback + 15m trigger as mtf_backtest.py
   (top 100 coins, LONG and SHORT, BTC filter, 24h cooldown per coin).
 - Every signal is taken if there is free balance (no limit on number of trades).
   One trade per coin at a time.
 - Per trade: stop -100% of margin, at +100% close half and move stop to entry, at +200% close the rest.
 - DAILY TARGET: the day starts at 5:30 AM IST. When wallet value (cash + open trades' profit/loss)
   reaches +5% over the day's starting value, ALL trades are closed at market and no new trades
   are taken until 5:30 AM IST next day.
 - Fees 0.05% per side. Checked on 15-minute candles (stop counted first if both touched).
"""
import bisect, json, os, sys, time
from array import array
from datetime import datetime, timezone, timedelta
import mtf_backtest as mb

START = 1000.0
SIZES = [50, 100, 150, 200]
LEVS = [5, 10, 20]
DAY_TARGET = 0.05
FEE = 0.0005
YEAR = "year" in sys.argv[1:]
PCT = "pct" in sys.argv[1:]
SL_ROI = 1.0                      # stop-loss as part of margin: 1.0 = -100%, sl50 -> 0.5 = -50%
for _a in sys.argv[1:]:
    if _a.startswith("sl") and _a[2:].isdigit():
        SL_ROI = int(_a[2:]) / 100
FULL_TP = "full" in sys.argv[1:]      # full -> close the WHOLE trade at +100% (no half / ladder)
NIGHT = "nightloss" if "nightloss" in sys.argv[1:] else ("night" if "night" in sys.argv[1:] else "")
MONTHLY = "monthly" in sys.argv[1:]   # fresh $1000 on the 1st of every month, each month separate
DAYS = 400 if MONTHLY else (365 if YEAR else 30)
M15, DAY = mb.M15, 86_400_000
IST = timezone(timedelta(hours=5, minutes=30))
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def ist(ms):
    return datetime.fromtimestamp(ms / 1000, IST).strftime("%Y-%m-%d")


def load():
    if not os.path.isdir(mb.CACHE) or not os.listdir(mb.CACHE):
        print("No data. Run  python3 mtf_backtest.py  first.")
        sys.exit()
    syms = sorted(f[:-5] for f in os.listdir(mb.CACHE) if f.endswith(".json"))
    with open(os.path.join(mb.CACHE, "BTCUSDT.json")) as f:
        btc = json.load(f)
    end = btc[-1][0] + M15
    start = end - DAYS * DAY
    start -= start % DAY                                    # start at a 5:30 IST day boundary
    btc4 = mb.frame(mb.aggregate(btc, mb.H4))
    bars, signals = {}, {}
    print(f"Finding signals in {len(syms)} coins ({DAYS} days) ...", flush=True)
    for n, s in enumerate(syms, 1):
        with open(os.path.join(mb.CACHE, s + ".json")) as f:
            c = json.load(f)
        if len(c) < 5000:
            continue
        for ei, side in mb.find_signals(c, btc4 if s != "BTCUSDT" else None, start):
            if c[ei][0] >= start:
                signals.setdefault(c[ei][0], []).append((s, side))
        k = next((i for i, x in enumerate(c) if x[0] >= start), len(c))
        rows = c[k:]
        if rows:
            bars[s] = (rows[0][0], array("d", [x[0] for x in rows]), array("d", [x[1] for x in rows]),
                       array("d", [x[2] for x in rows]), array("d", [x[3] for x in rows]),
                       array("d", [x[4] for x in rows]))
        if n % 20 == 0:
            print(f"  {n}/{len(syms)} coins", flush=True)
    return bars, signals, start, end


def bar(bars, s, t):
    b = bars.get(s)
    if not b:
        return None
    i = int((t - b[0]) // M15)
    if 0 <= i < len(b[1]) and b[1][i] == t:
        return b[2][i], b[3][i], b[4][i], b[5][i]
    return None


def simulate(bars, signals, start, end, size, lev):
    cash, pos = START, []
    day_start, day_done = START, False
    peak, dd = START, 0.0
    stats = {"trades": 0, "SL": 0, "TP2": 0, "BE": 0, "DAY": 0, "NIGHT": 0, "OPEN": 0, "days_hit": 0, "days": 0}
    month = {}

    def close(p, px, why):
        nonlocal cash
        pnl = p["side"] * p["qty"] * (px - p["e"]) - p["qty"] * px * FEE
        pnl = max(pnl, -p["m"])                               # liquidation: never lose more than margin
        cash += p["m"] + pnl
        p["pnl"] += pnl
        stats[why] += 1

    t = start
    last_eq = START
    while t < end:
        if t % DAY == 0:                                      # 5:30 AM IST
            day_start, day_done = last_eq, False
            stats["days"] += 1
        # new trades at this candle's open
        if not day_done:
            for s, side in signals.get(t, []):
                amt = max(0.0, last_eq) * size / 100 if PCT else size
                if any(p["s"] == s for p in pos) or cash < amt or amt < 1:
                    continue
                b = bar(bars, s, t)
                if not b:
                    continue
                e = b[0]
                qty = amt * lev / e
                cash -= amt + amt * lev * FEE
                pos.append({"s": s, "side": side, "e": e, "qty": qty, "m": float(amt), "half": False,
                            "sl": e * (1 - side * SL_ROI / lev), "tp1": e * (1 + side / lev),
                            "tp2": e * (1 + side * 2 / lev), "pnl": -amt * lev * FEE})
                stats["trades"] += 1
        # manage open trades
        eq = cash
        still = []
        for p in pos:
            b = bar(bars, p["s"], t)
            if not b:
                still.append(p)
                eq += p["m"]
                continue
            o, h, l, c = b
            sd = p["side"]
            if (l <= p["sl"]) if sd == 1 else (h >= p["sl"]):
                px = p["sl"] if ((o >= p["sl"]) if sd == 1 else (o <= p["sl"])) else o
                close(p, px, "BE" if p["half"] else "SL")
                continue
            if FULL_TP and ((h >= p["tp1"]) if sd == 1 else (l <= p["tp1"])):
                close(p, p["tp1"], "TP2")                     # whole trade closed at +100%
                continue
            if not p["half"] and ((h >= p["tp1"]) if sd == 1 else (l <= p["tp1"])):
                hq = p["qty"] / 2
                part = sd * hq * (p["tp1"] - p["e"]) - hq * p["tp1"] * FEE
                cash += p["m"] / 2 + part                     # close half at +100%
                p["pnl"] += part
                p["qty"] = hq
                p["m"] /= 2
                p["half"] = True
                p["sl"] = p["e"]                              # rest: stop at entry
            if p["half"] and ((h >= p["tp2"]) if sd == 1 else (l <= p["tp2"])):
                close(p, p["tp2"], "TP2")
                continue
            still.append(p)
            eq += p["m"] + max(-p["m"], sd * p["qty"] * (c - p["e"]))
        pos = still
        # daily +5% target -> close everything at this candle's close
        if not day_done and eq >= day_start * (1 + DAY_TARGET):
            for p in pos:
                close(p, bar(bars, p["s"], t)[3] if bar(bars, p["s"], t) else p["e"], "DAY")
            pos = []
            eq = cash
            day_done = True
            stats["days_hit"] += 1
        # night close: last 15m candle before 5:30 AM IST
        if NIGHT and (t + M15) % DAY == 0 and pos:
            keep = []
            for p in pos:
                b = bar(bars, p["s"], t)
                px = b[3] if b else p["e"]
                if NIGHT == "night" or p["side"] * (px - p["e"]) < 0:
                    close(p, px, "NIGHT")
                else:
                    keep.append(p)
            pos = keep
            eq = cash + sum(p["m"] + max(-p["m"], p["side"] * p["qty"] *
                            ((bar(bars, p["s"], t) or (0, 0, 0, p["e"]))[3] - p["e"])) for p in pos)
        last_eq = eq
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak * 100)
        month[ist(t)[:7]] = eq
        t += M15
    for p in pos:                                             # still open at the end -> close at the
        b = bars[p["s"]]                                      # last price BEFORE 'end' (not later data)
        i = bisect.bisect_left(b[1], end) - 1
        close(p, b[5][i] if i >= 0 else p["e"], "OPEN")
    return cash, stats, dd, month


def lab(size):
    return f"{size}%" if PCT else f"${size}"


def month_starts(start, end):
    """1st of each month at 00:00 UTC (= 5:30 AM IST) between start and end."""
    d = datetime.fromtimestamp(start / 1000, timezone.utc)
    d = datetime(d.year, d.month, 1, tzinfo=timezone.utc)
    out = []
    while True:
        ms = int(d.timestamp() * 1000)
        if ms >= end:
            break
        out.append(ms)
        d = datetime(d.year + (d.month == 12), d.month % 12 + 1, 1, tzinfo=timezone.utc)
    return out


def monthly_report(bars, signals, start, end):
    first_ok = start + 35 * DAY                      # indicators need ~35 days of history
    ms_list = [m for m in month_starts(start, end) if m >= first_ok - 31 * DAY][-13:]
    say("")
    say(f"{'YEAR BEFORE - ' if mb.PREV else ''}MONTH BY MONTH - fresh $1000 every 1st (5:30 AM IST) | "
        f"{'size % of wallet' if PCT else 'fixed $ size'} | SL -{int(SL_ROI * 100)}% | "
        f"{'+100% close all' if FULL_TP else '+100% half, +200% rest'} | daily +5% close-all"
        f"{' | ' + NIGHT if NIGHT else ''}")
    names = []
    for m in ms_list:
        nxt = month_starts(m + 32 * DAY, m + 33 * DAY)[0]
        mark = "*" if nxt > end else ("~" if m < first_ok else "")
        names.append((m, min(nxt, end), datetime.fromtimestamp(m / 1000, IST).strftime("%y-%m") + mark))
    say("Return % for each month (each month starts again from $1000):")
    say(f"{'':>10}" + "".join(f"{n:>8}" for _, _, n in names) + f"{'plus':>6}{'avg':>8}{'worst':>8}")
    for size in ([5, 10, 15, 20] if PCT else SIZES):
        for lev in LEVS:
            rets = []
            for m, me, n in names:
                cash, st, dd, _ = simulate(bars, signals, m, me, size, lev)
                rets.append((cash / START - 1) * 100)
            say(f"{lab(size) + ' ' + str(lev) + 'x':>10}" + "".join(f"{r:>+8.0f}" for r in rets)
                + f"{sum(r > 0 for r in rets):>4}/{len(rets):<2}{sum(rets) / len(rets):>+7.0f}%{min(rets):>+7.0f}%")
            print(f"  done {lab(size)} {lev}x", flush=True)
    say("* = month not complete (data ends there). ~ = first days of the month had no signals yet "
        "(indicators warming up). plus = months in profit.")


def main():
    bars, signals, start, end = load()
    if MONTHLY:
        monthly_report(bars, signals, start, end)
        tag = "_monthly" + ("_prev" if mb.PREV else "") + ("_pct" if PCT else "") + \
              (f"_{NIGHT}" if NIGHT else "") + (f"_sl{int(SL_ROI * 100)}" if SL_ROI != 1.0 else "") + \
              ("_full" if FULL_TP else "")
        with open(f"daily5_result{tag}.txt", "w") as f:
            f.write("\n".join(OUT) + "\n")
        say(f"Saved: daily5_result{tag}.txt")
        return
    n_sig = sum(len(v) for v in signals.values())
    say("")
    say(f"{'YEAR BEFORE - ' if mb.PREV else ''}{'SIZE = % OF WALLET - ' if PCT else ''}"
        f"{'NIGHT CLOSE ALL - ' if NIGHT == 'night' else ('NIGHT CLOSE LOSSES - ' if NIGHT else '')}"
        f"{'SL -' + str(int(SL_ROI * 100)) + '% - ' if SL_ROI != 1.0 else ''}FINAL TEST {ist(start)} -> {ist(end)} ({DAYS} days) | $1000 | MTF signals ({n_sig} signals) | "
        f"SL -{int(SL_ROI * 100)}%, {'+100% close all' if FULL_TP else '+100% half, +200% rest'} | DAILY +5% -> close all, stop for the day")
    rows = []
    for size in ([5, 10, 15, 20] if PCT else SIZES):
        for lev in LEVS:
            cash, st, dd, month = simulate(bars, signals, start, end, size, lev)
            rows.append((size, lev, cash, st, dd, month))
            print(f"  done {lab(size)} {lev}x", flush=True)
    say("")
    say(f"{'size':>5} {'lev':>4} {'trades':>7} {'SL':>5} {'win':>5} {'BE':>4} {'day-close':>9} "
        f"{'night':>6} {'+5% days':>9} {'final $':>10} {'return':>8} {'max DD':>7}")
    for size, lev, cash, st, dd, month in rows:
        say(f"{lab(size):>5} {str(lev) + 'x':>4} {st['trades']:>7} {st['SL']:>5} {st['TP2']:>5} "
            f"{st['BE']:>4} {st['DAY']:>9} {st['NIGHT']:>6} {str(st['days_hit']) + '/' + str(st['days']):>9} "
            f"{cash:>10,.2f} {(cash / START - 1) * 100:>+7.1f}% {dd:>6.1f}%")
    if YEAR:
        say("")
        say("Month-end wallet ($):")
        months = sorted(rows[0][5])
        say(f"{'':>10}" + "".join(f"{m[2:]:>8}" for m in months))
        for size, lev, cash, st, dd, month in rows:
            say(f"{lab(size) + ' ' + str(lev) + 'x':>10}" + "".join(f"{month[m]:>8,.0f}" for m in months))
    say("")
    say(("win = closed at +100% (whole trade)" if FULL_TP else "win = closed at +200%") + " | BE = half at +100% then rest at entry | day-close = closed by the +5% day rule"
        " | night = closed before 5:30 AM IST")
    tag = ("_1y" if YEAR else "_30d") + ("_prev" if mb.PREV else "") + ("_pct" if PCT else "") + (f"_{NIGHT}" if NIGHT else "") + (f"_sl{int(SL_ROI * 100)}" if SL_ROI != 1.0 else "") + ("_full" if FULL_TP else "")
    with open(f"daily5_result{tag}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: daily5_result{tag}.txt")


if __name__ == "__main__":
    main()
