#!/usr/bin/env python3
"""
VOLUME SURGE BREAKOUT - LONG only - 1 year backtest
Money rules are the same as pro_pump_backtest.py:
  5x, $1000 wallet, $50 per trade, DCA 5 x $10 when deep in loss, stop at -$100 (-200%),
  at +1000% close half and move stop to entry, at +5000% close all. No time exit.

    python3 vol_breakout_backtest.py          (last year)
    python3 vol_breakout_backtest.py prev     (the year before)
    add  dca0  for no DCA (stop at -100% = -$50):   python3 vol_breakout_backtest.py dca0
    add  short to SHORT the same breakout signal (bet that the spike falls back):
         python3 vol_breakout_backtest.py short      /   ... short dca0
    SHORT targets: +250% close half, +450% close all (5x short can not reach +1000%).

SIGNAL (checked on every closed 1h candle):
 1. Volume surge: last 24h volume >= 5x (NORMAL) / 10x (STRICT) the coin's 30-day daily average,
    and at least $20M traded in 24h.
 2. Breakout: the candle closes above the highest high of the last 7 days (NORMAL) / 30 days (STRICT).
 3. Strong candle: green, closes in the top 30% of its range, and its volume >= 3x the
    average hourly volume of the previous 24h.
 4. Not too late: price up between +10% and +60% in the last 24h (not already a vertical spike).
 5. Uptrend: price above its 200-hour average.
 6. Market: BTC not down more than 3% in the last 24h.
 7. One trade per coin, then 14 days cooldown.
Entry at the open of the next candle.
News can not be backtested (no historical news data).
"""
import csv, os, time
import pro_pump_backtest as pp
from pro_pump_backtest import say, get_klines, ist, HOUR_MS, DAYS

LEVELS = {"NORMAL": (5.0, 168), "STRICT": (10.0, 720)}   # (volume surge x, breakout lookback hours)
MIN_24H_QVOL = 20e6
VOL_BASE_H = 720
CANDLE_VOL_X = 3.0
TOP_OF_RANGE = 0.70
MIN_24H_UP, MAX_24H_UP = 0.10, 0.60
TREND_H = 200
COOLDOWN = 336


def find_signals(c, surge, lookback):
    n = len(c)
    P = [0.0]
    for x in c:
        P.append(P[-1] + x[5])
    start = max(VOL_BASE_H + 24, lookback, TREND_H) + 1
    out, j = [], start
    while j < n - 1:
        _, o, h, l, cl, qv = c[j]
        vol24 = P[j + 1] - P[j - 23]
        base = (P[j - 23] - P[j - 23 - VOL_BASE_H]) / 30
        ok = (vol24 >= MIN_24H_QVOL and base > 0 and vol24 >= surge * base
              and cl > o and h > l and (cl - l) / (h - l) >= TOP_OF_RANGE
              and qv >= CANDLE_VOL_X * (P[j] - P[j - 24]) / 24)
        if ok:
            prev = c[j - 24][4]
            ok = prev > 0 and MIN_24H_UP <= cl / prev - 1 <= MAX_24H_UP
        if ok:
            ok = cl > max(x[2] for x in c[j - lookback:j])
        if ok:
            ok = cl > sum(x[4] for x in c[j - TREND_H:j]) / TREND_H
        if ok and pp.btc_ok(c[j][0], 1):
            out.append(j + 1)
            j += COOLDOWN
            continue
        j += 1
    return out


def main():
    if not pp.PREV and (not os.path.isdir(pp.CACHE_DIR) or len(os.listdir(pp.CACHE_DIR)) < 50):
        print("Data not found. Run  python3 pump_backtest.py  first.")
        return
    pp.load_btc()
    end_ms = int(time.time() * 1000) - pp.OFFSET_DAYS * 24 * HOUR_MS
    start_ms = end_ms - DAYS * 24 * HOUR_MS
    trades = {lv: [] for lv in LEVELS}
    syms = pp.get_symbols()
    print(f"Checking {len(syms)} coins ... (BTC filter {'ON' if pp.BTC else 'OFF'})", flush=True)
    for n, s in enumerate(syms, 1):
        if not os.path.exists(os.path.join(pp.CACHE_DIR, s + ".json")):
            continue
        try:
            c = get_klines(s, start_ms, end_ms)
        except Exception as ex:
            print("skip", s, ex, flush=True)
            continue
        if len(c) > VOL_BASE_H + 100:
            for lv, (surge, lb) in LEVELS.items():
                busy = -1
                for ei in find_signals(c, surge, lb):
                    if ei <= busy:
                        continue
                    r = pp.simulate(c, ei, pp.SIDE)
                    busy = r["exit"]
                    trades[lv].append({"sym": s, "side": pp.SIDE_NAME, "t_in": c[ei][0],
                                       "t_out": c[r["exit"]][0], "entry": c[ei][1], **r})
        del c
        if n % 50 == 0:
            print(f"  checked {n}/{len(syms)}", flush=True)

    say(f"{'YEAR BEFORE - ' if pp.PREV else ''}VOLUME SURGE BREAKOUT {ist(start_ms)} -> {ist(end_ms)} IST | "
        f"{pp.LEV}x | ${pp.START_BALANCE:.0f} | $50 + DCA {pp.N_DCA}x$10 | stop -${pp.MAX_LOSS:.0f}")
    rows = [pp.report(f"{lv} - {pp.SIDE_NAME} only", trades[lv]) for lv in LEVELS]
    tag = ("_prev" if pp.PREV else "") + ("_short" if pp.SHORT_MODE else "") + ("" if pp.N_DCA == 5 else f"_dca{pp.N_DCA}")
    with open(f"vol_trades{tag}.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["level", "coin", "entry_IST", "exit_IST", "entry_price", "dca_adds",
                    "money_in_trade", "result", "pnl_usd"])
        for lv, lst in trades.items():
            for t in sorted(lst, key=lambda x: x["t_in"]):
                w.writerow([lv, t["sym"], ist(t["t_in"]), ist(t["t_out"]), t["entry"],
                            t["adds"], t["money"], t["end"], round(t["pnl"], 2)])
    say("")
    say("======================== SUMMARY ========================")
    say(f"{'setup':<30} {'trades':>6} {'wins':>5} {'win%':>6} {'final $':>10} {'max DD':>7}")
    for name, n, wn, cash, dd in rows:
        say(f"{name:<30} {n:>6} {wn:>5} {wn / max(1, n) * 100:>5.0f}% {cash:>10,.0f} {dd:>6.1f}%")
    with open(f"vol_result{tag}.txt", "w") as f:
        f.write("\n".join(pp.OUT) + "\n")
    say(f"Saved: vol_result{tag}.txt and vol_trades{tag}.csv")


if __name__ == "__main__":
    main()
