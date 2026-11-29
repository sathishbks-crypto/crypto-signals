#!/usr/bin/env python3
"""
Fixed-level LONG ladder backtest - Binance USDT-M Futures (1-minute candles)

Rules (all prices frozen from the day's opening price = "base"):
  Entry  : base +1%, +2%, ... +10%          (LONG only)
  Target : entry level + 0.5% of base       (e.g. 10,000 -> 10,100 entry, 10,150 TP)
  Stop   : entry level - 0.25% of base      (e.g. 10,000 -> 10,100 entry, 10,075 SL)
  A level can be traded again whenever price touches it again after its
  previous trade has closed. No fees.

Run:
  python3 ladder_backtest.py                  -> yesterday (IST), BTCUSDT
  python3 ladder_backtest.py 2026-11-28       -> a specific day
  python3 ladder_backtest.py 2026-11-28 ETHUSDT
"""
import sys, json, csv, urllib.request
from datetime import datetime, timedelta, timezone

# ---------------- settings ----------------
SYMBOL    = "BTCUSDT"
WALLET    = 1000.0   # USDT
MARGIN    = 100.0    # USDT per trade
LEVERAGE  = 10
STEPS     = 10       # +1% ... +10%
STEP_PCT  = 1.0
TP_PCT    = 0.5
SL_PCT    = 0.25
# ------------------------------------------

IST = timezone(timedelta(hours=5, minutes=30))
NOTIONAL = MARGIN * LEVERAGE


def fetch_candles(symbol, day):
    """1-minute futures candles for one Binance day (05:30 IST -> 05:29 IST next day)."""
    start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    start_ms = int(start.timestamp() * 1000)
    end_ms = start_ms + 86_400_000 - 1
    url = ("https://fapi.binance.com/fapi/v1/klines"
           f"?symbol={symbol}&interval=1m&startTime={start_ms}&endTime={end_ms}&limit=1500")
    with urllib.request.urlopen(url, timeout=30) as r:
        data = json.load(r)
    return [(int(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4])) for k in data]


def build_levels(base):
    levels = []
    for i in range(1, STEPS + 1):
        levels.append({
            "step": i,
            "entry": base * (1 + i * STEP_PCT / 100),
            "tp":    base * (1 + (i * STEP_PCT + TP_PCT) / 100),
            "sl":    base * (1 + (i * STEP_PCT - SL_PCT) / 100),
        })
    return levels


def ist(ms):
    return datetime.fromtimestamp(ms / 1000, IST).strftime("%d-%b %H:%M")


def close_trade(tr, lv, t, result):
    tr["exit_time"] = t
    tr["result"] = result
    win = NOTIONAL * (lv["tp"] / lv["entry"] - 1)
    loss = NOTIONAL * (lv["sl"] / lv["entry"] - 1)
    if result == "TP":
        tr["pnl_worst"] = tr["pnl_best"] = win
    elif result == "SL":
        tr["pnl_worst"] = tr["pnl_best"] = loss
    else:  # BOTH touched inside one minute - order unknown
        tr["pnl_worst"], tr["pnl_best"] = loss, win


def simulate(candles, levels):
    open_tr, trades, max_open = {}, [], 0
    for (t, o, h, l, c) in candles:
        closed_now = set()
        # 1) exits for trades opened in earlier minutes
        for step, tr in list(open_tr.items()):
            lv = levels[step - 1]
            hit_tp, hit_sl = h >= lv["tp"], l <= lv["sl"]
            if hit_tp or hit_sl:
                close_trade(tr, lv, t, "BOTH" if (hit_tp and hit_sl) else ("TP" if hit_tp else "SL"))
                del open_tr[step]
                closed_now.add(step)
        # 2) new entries when price touches a free level
        for lv in levels:
            s = lv["step"]
            if s in open_tr or s in closed_now:
                continue
            if l <= lv["entry"] <= h:
                tr = {"step": s, "entry_time": t, "entry": lv["entry"], "tp": lv["tp"], "sl": lv["sl"]}
                trades.append(tr)
                # exit inside the same minute: count only moves that happen AFTER entry
                if o <= lv["entry"]:   # price rose up to entry -> high came after, low before
                    hit_tp, hit_sl = h >= lv["tp"], c <= lv["sl"]
                else:                  # price fell down to entry -> low came after, high before
                    hit_tp, hit_sl = c >= lv["tp"], l <= lv["sl"]
                if hit_tp or hit_sl:
                    close_trade(tr, lv, t, "BOTH" if (hit_tp and hit_sl) else ("TP" if hit_tp else "SL"))
                else:
                    open_tr[s] = tr
        max_open = max(max_open, len(open_tr))
    # still open at day end -> value at last close
    last_t, last_c = candles[-1][0], candles[-1][4]
    for step, tr in open_tr.items():
        tr["exit_time"] = last_t
        tr["result"] = "OPEN"
        tr["pnl_worst"] = tr["pnl_best"] = NOTIONAL * (last_c / tr["entry"] - 1)
    return trades, max_open


def main():
    args = sys.argv[1:]
    if args and args[0][:2] == "20":
        day = datetime.strptime(args[0], "%Y-%m-%d").date()
        args = args[1:]
    else:
        day = (datetime.now(IST) - timedelta(days=1)).date()
    symbol = args[0].upper() if args else SYMBOL

    candles = fetch_candles(symbol, day)
    if not candles:
        print("No data received from Binance.")
        return
    base = candles[0][1]
    levels = build_levels(base)
    trades, max_open = simulate(candles, levels)

    print(f"\n=== {symbol} futures | {day} (05:30 IST start) | {len(candles)} one-minute candles ===")
    print(f"Base (opening price): {base:,.2f}   Day high: {max(c[2] for c in candles):,.2f}"
          f"   Day low: {min(c[3] for c in candles):,.2f}")
    print(f"Wallet ${WALLET:,.0f} | ${MARGIN:,.0f} margin x {LEVERAGE}x = ${NOTIONAL:,.0f} per trade\n")

    print("FROZEN LEVELS")
    print(f"{'Step':>4} {'Entry':>12} {'Target':>12} {'Stop':>12}")
    for lv in levels:
        print(f"{'+'+str(lv['step'])+'%':>4} {lv['entry']:>12,.2f} {lv['tp']:>12,.2f} {lv['sl']:>12,.2f}")

    if not trades:
        print(f"\nPrice never rose +{STEP_PCT}% from the opening price -> 0 trades.")
        return

    print("\nTRADES (time in IST)")
    print(f"{'#':>3} {'Step':>4} {'Entry time':>12} {'Exit time':>12} {'Result':>6} {'P/L $':>9}")
    for n, tr in enumerate(trades, 1):
        pl = f"{tr['pnl_worst']:+.2f}" if tr["result"] != "BOTH" else f"{tr['pnl_worst']:+.2f}/{tr['pnl_best']:+.2f}"
        print(f"{n:>3} {'+'+str(tr['step'])+'%':>4} {ist(tr['entry_time']):>12} {ist(tr['exit_time']):>12} "
              f"{tr['result']:>6} {pl:>9}")

    cnt = lambda r: sum(1 for tr in trades if tr["result"] == r)
    worst = sum(tr["pnl_worst"] for tr in trades)
    best = sum(tr["pnl_best"] for tr in trades)
    print("\nSUMMARY")
    print(f"Total trades     : {len(trades)}")
    print(f"Target hit (TP)  : {cnt('TP')}")
    print(f"Stop hit (SL)    : {cnt('SL')}")
    print(f"Unclear (BOTH)   : {cnt('BOTH')}  (TP and SL touched in the same minute)")
    print(f"Still open       : {cnt('OPEN')}")
    print(f"Max trades open together: {max_open}  (margin used ${max_open * MARGIN:,.0f})")
    print(f"Net P/L          : ${worst:+,.2f}  -> wallet ${WALLET + worst:,.2f}  (unclear trades counted as LOSS)")
    if cnt("BOTH"):
        print(f"Net P/L (best)   : ${best:+,.2f}  -> wallet ${WALLET + best:,.2f}  (unclear trades counted as WIN)")

    fname = f"ladder_{symbol}_{day}.csv"
    with open(fname, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["no", "step", "entry_time_IST", "exit_time_IST", "entry", "target", "stop",
                    "result", "pnl_worst", "pnl_best"])
        for n, tr in enumerate(trades, 1):
            w.writerow([n, tr["step"], ist(tr["entry_time"]), ist(tr["exit_time"]), round(tr["entry"], 2),
                        round(tr["tp"], 2), round(tr["sl"], 2), tr["result"],
                        round(tr["pnl_worst"], 2), round(tr["pnl_best"], 2)])
    print(f"\nTrade list saved: {fname}\n")


if __name__ == "__main__":
    main()
