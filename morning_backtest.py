#!/usr/bin/env python3
"""
MORNING 3% STRATEGY - last 30 days - Binance USDT-M Futures

    python3 morning_backtest.py            (last 30 days, about 10-20 min first time)
    python3 morning_backtest.py 365        (last 1 year, about 1-1.5 hours first time)
    add top50 -> only coins that are in the TOP 50 by 24h trading volume at 5:30 AM that day:
    python3 morning_backtest.py top50      /   python3 morning_backtest.py 365 top50

Rules (times in IST, daily candle opens 5:30 AM IST):
 1. Watchlist: coins whose price at 9:30 AM is +3.00% to +3.99% above the 5:30 AM day open.
 2. At 10:30 AM check the same coins again (change from 5:30 AM open):
      below 3.50%       -> SHORT
      3.51% and above   -> LONG
      (exactly 3.50-3.51 -> no trade)
 3. Entry at the 10:30 AM price. Three stop/target sets tested on coin price:
    SL 1% / TP 2%,  SL 2% / TP 4%,  SL 3% / TP 6%. No time exit (trade runs until TP or SL).
 4. $1000 wallet, $50 margin per trade, tested with 5x and 10x.
    Binance taker fee 0.05% on entry and exit is included.
 5. TP/SL checked on 1-minute candles. If both are touched in the same minute -> counted as SL.
"""
import csv, json, os, sys, time, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timezone, timedelta

DAYS = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 30
TOP_N = 0
for _a in sys.argv[1:]:
    if _a.startswith("top") and _a[3:].isdigit():
        TOP_N = int(_a[3:])
TAG = ("" if DAYS == 30 else f"_{DAYS}d") + (f"_top{TOP_N}" if TOP_N else "")
START_BALANCE = 1000.0
MARGIN = 50.0
LEVERAGES = [5, 10]
WATCH_MIN, WATCH_MAX = 3.00, 3.99
SPLIT_SHORT_BELOW, SPLIT_LONG_FROM = 3.50, 3.51
SETS = [(1.0, 2.0), (2.0, 4.0), (3.0, 6.0)]     # (stop-loss %, take-profit %) of coin price
FEE = 0.0005
MAX_WAIT_MIN = 7 * 1440            # stop following a trade after 7 days (should never be needed)

BASE = "https://fapi.binance.com"
CACHE = "morning_data"
IST = timezone(timedelta(hours=5, minutes=30))
H = 3600_000
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def ist(ms):
    return datetime.fromtimestamp(ms / 1000, IST).strftime("%Y-%m-%d %H:%M")


def get(path, params):
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    for attempt in range(5):
        try:
            time.sleep(0.3)                    # stay under Binance request limit
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 400:
                raise
            time.sleep(3 * (attempt + 1))
        except Exception:
            time.sleep(3 * (attempt + 1))
    raise RuntimeError("download failed " + url)


def cached(name, fn):
    p = os.path.join(CACHE, name + ".json")
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)
    data = fn()
    with open(p, "w") as f:
        json.dump(data, f)
    return data


def klines(sym, interval, start, end, limit=1500):
    out, t = [], start
    while t < end:
        d = get("/fapi/v1/klines", {"symbol": sym, "interval": interval, "startTime": t,
                                    "endTime": end - 1, "limit": limit})
        if not d:
            break
        if interval == "1h":     # keep quote volume too (for the top-N filter)
            out += [[k[0], float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[7])] for k in d]
        else:
            out += [[k[0], float(k[1]), float(k[2]), float(k[3]), float(k[4])] for k in d]
        t = d[-1][0] + (H if interval == "1h" else 60_000)
        if len(d) < limit:
            break
    return out


def symbols():
    info = get("/fapi/v1/exchangeInfo", None)
    return sorted(s["symbol"] for s in info["symbols"]
                  if s.get("contractType") == "PERPETUAL" and s.get("quoteAsset") == "USDT"
                  and s.get("status") == "TRADING")


def run_trade(sym, side, t_entry, SL_PCT, TP_PCT):
    """Returns dict with result using 1m candles from 10:30 IST."""
    m = cached(f"{sym}_1m_{t_entry}", lambda: klines(sym, "1m", t_entry, t_entry + 300 * 60_000, 300))
    if not m:
        return None
    entry = m[0][1]
    tp = entry * (1 + side * TP_PCT / 100)
    sl = entry * (1 - side * SL_PCT / 100)
    t, waited = t_entry, 0
    while True:
        for k in m:
            _, o, h, l, c = k
            hit_sl = l <= sl if side == 1 else h >= sl
            hit_tp = h >= tp if side == 1 else l <= tp
            if hit_sl:
                return {"entry": entry, "exit_px": sl, "t_out": k[0], "res": "SL"}
            if hit_tp:
                return {"entry": entry, "exit_px": tp, "t_out": k[0], "res": "TP"}
        waited += len(m)
        t = m[-1][0] + 60_000
        if waited >= MAX_WAIT_MIN or t > time.time() * 1000 - 60_000:
            return {"entry": entry, "exit_px": m[-1][4], "t_out": m[-1][0], "res": "OPEN"}
        m = cached(f"{sym}_1m_{t}", lambda: klines(sym, "1m", t, t + 1500 * 60_000))
        if not m:
            return {"entry": entry, "exit_px": entry, "t_out": t, "res": "OPEN"}


def pnl(tr, lev):
    notional = MARGIN * lev
    move = tr["side"] * (tr["exit_px"] / tr["entry"] - 1)
    return notional * move - notional * FEE - notional * (tr["exit_px"] / tr["entry"]) * FEE


def wallet(trades, lev):
    """$50 locked per open trade; skip if no free balance."""
    events, cash, taken, skipped = [], START_BALANCE, [], 0
    trades = sorted(trades, key=lambda x: (x["t_in"], x["sym"]))
    open_tr = []
    peak, maxdd = START_BALANCE, 0.0
    for tr in trades:
        for o in sorted([o for o in open_tr if o["t_out"] <= tr["t_in"]], key=lambda x: x["t_out"]):
            cash += MARGIN + o["pnl"]
            open_tr.remove(o)
            eq = cash + MARGIN * len(open_tr)
            peak = max(peak, eq)
            maxdd = max(maxdd, (peak - eq) / peak * 100)
        if cash < MARGIN:
            skipped += 1
            continue
        t = dict(tr)
        t["pnl"] = pnl(tr, lev)
        cash -= MARGIN
        open_tr.append(t)
        taken.append(t)
    for o in sorted(open_tr, key=lambda x: x["t_out"]):
        cash += MARGIN + o["pnl"]
        eq = cash + MARGIN * (len(open_tr) - 1)
        open_tr = [x for x in open_tr if x is not o]
        peak = max(peak, eq)
        maxdd = max(maxdd, (peak - eq) / peak * 100)
    return cash, taken, skipped, maxdd


def main():
    os.makedirs(CACHE, exist_ok=True)
    now = int(time.time() * 1000)
    today0 = now - now % (24 * H)                     # today 00:00 UTC = 5:30 IST
    first_day = today0 - (DAYS - 1) * 24 * H
    if now < today0 + 5 * H + 60_000:                 # today's 10:30 IST not reached yet
        first_day -= 24 * H
        today0 -= 24 * H
    end_1h = today0 + 5 * H
    syms = symbols()
    print(f"Checking {len(syms)} coins for the last {DAYS} days ...", flush=True)
    # pass 1: for every coin and day keep 24h volume before 5:30, and the 9:30 / 10:30 change
    days = {}            # day -> list of (sym, vol24, ch930, ch1030)
    for n, s in enumerate(syms, 1):
        try:
            c = cached(f"{s}_1hv_{first_day}", lambda: klines(s, "1h", first_day - 24 * H, end_1h))
        except Exception as ex:
            print("skip", s, ex, flush=True)
            continue
        by_t = {k[0]: k for k in c}
        d = first_day
        while d <= today0:
            k0, k3, k4 = by_t.get(d), by_t.get(d + 3 * H), by_t.get(d + 4 * H)
            if k0 and k3 and k4 and k0[1] > 0:
                vol24 = sum(by_t[t][5] for t in range(d - 24 * H, d, H) if t in by_t)
                ch930 = (k3[4] / k0[1] - 1) * 100     # 9:30 IST = close of 03:00 UTC candle
                ch1030 = (k4[4] / k0[1] - 1) * 100    # 10:30 IST = close of 04:00 UTC candle
                days.setdefault(d, []).append((s, vol24, ch930, ch1030))
            d += 24 * H
        if n % 50 == 0:
            print(f"  checked {n}/{len(syms)}", flush=True)

    # pass 2: pick coins (all, or top N by volume that day) and run the trades on 1m candles
    trades = {}
    print("Running trades on 1-minute candles ...", flush=True)
    for d in sorted(days):
        rows_d = days[d]
        if TOP_N:
            rows_d = sorted(rows_d, key=lambda x: x[1], reverse=True)[:TOP_N]
        for s, vol24, ch930, ch1030 in rows_d:
            if not (WATCH_MIN <= ch930 <= WATCH_MAX):
                continue
            side = -1 if ch1030 < SPLIT_SHORT_BELOW else (1 if ch1030 >= SPLIT_LONG_FROM else 0)
            if not side:
                continue
            for st in SETS:
                try:
                    r = run_trade(s, side, d + 5 * H, st[0], st[1])
                except Exception as ex:
                    print("skip trade", s, ex, flush=True)
                    r = None
                if r:
                    trades.setdefault(st, []).append({"sym": s, "side": side, "day": ist(d)[:10],
                                                      "ch930": ch930, "ch1030": ch1030,
                                                      "t_in": d + 5 * H, **r})

    say("")
    say(f"MORNING 3% STRATEGY  {ist(first_day)[:10]} -> {ist(today0)[:10]}  ({DAYS} days)  "
        f"coins: {'TOP ' + str(TOP_N) + ' by 24h volume' if TOP_N else 'ALL'}")
    say(f"Watchlist +{WATCH_MIN}%..+{WATCH_MAX}% at 9:30 | 10:30: <{SPLIT_SHORT_BELOW}% SHORT, "
        f">={SPLIT_LONG_FROM}% LONG | $1000 wallet, $50 per trade")
    rows = []
    for SL_PCT, TP_PCT in SETS:
      for lev in LEVERAGES:
        cash, taken, skipped, dd = wallet(trades.get((SL_PCT, TP_PCT), []), lev)
        say("")
        say(f"===== SL {SL_PCT:g}% / TP {TP_PCT:g}%  {lev}x  (TP = +{TP_PCT * lev:.0f}% , "
            f"SL = -{SL_PCT * lev:.0f}% of $50) =====")
        for name, sd in (("LONG", 1), ("SHORT", -1)):
            g = [t for t in taken if t["side"] == sd]
            w = sum(t["res"] == "TP" for t in g)
            l = sum(t["res"] == "SL" for t in g)
            say(f"{name:<6}: {len(g):>4} trades | TP {w:>4} | SL {l:>4} | open {len(g) - w - l:>3} | "
                f"win {w / max(1, w + l) * 100:5.1f}% | P/L ${sum(t['pnl'] for t in g):,.2f}")
        w = sum(t["res"] == "TP" for t in taken)
        l = sum(t["res"] == "SL" for t in taken)
        say(f"TOTAL : {len(taken):>4} trades (skipped, no free balance: {skipped}) | "
            f"win {w / max(1, w + l) * 100:.1f}%")
        say(f"FINAL BALANCE : ${cash:,.2f}  ({(cash / START_BALANCE - 1) * 100:+.1f}%)   max drawdown {dd:.1f}%")
        if DAYS > 31:
            months = {}
            for t in taken:
                months[t["day"][:7]] = months.get(t["day"][:7], 0) + t["pnl"]
            say("Monthly P/L   : " + "  ".join(f"{k[2:]}:{v:+.0f}" for k, v in sorted(months.items())))
        rows.append((f"{SL_PCT:g}/{TP_PCT:g}", lev, len(taken), w, l, cash, dd))
        with open(f"morning_trades{TAG}_sl{SL_PCT:g}_{lev}x.csv", "w", newline="") as f:
            wr = csv.writer(f)
            wr.writerow(["day", "coin", "side", "chg_930_pct", "chg_1030_pct", "entry", "exit",
                         "exit_time_IST", "result", "pnl_usd"])
            for t in taken:
                wr.writerow([t["day"], t["sym"], "LONG" if t["side"] == 1 else "SHORT",
                             round(t["ch930"], 2), round(t["ch1030"], 2), t["entry"], t["exit_px"],
                             ist(t["t_out"]), t["res"], round(t["pnl"], 2)])
    say("")
    say("=================== SUMMARY ===================")
    say(f"{'SL/TP%':>7} {'lev':>4} {'trades':>7} {'TP':>5} {'SL':>5} {'win%':>6} {'final $':>10} {'max DD':>7}")
    for st, lev, n, w, l, cash, dd in rows:
        say(f"{st:>7} {lev:>3}x {n:>7} {w:>5} {l:>5} {w / max(1, w + l) * 100:>5.1f}% {cash:>10,.2f} {dd:>6.1f}%")
    with open(f"morning_result{TAG}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: morning_result{TAG}.txt and morning_trades{TAG}_*.csv")


if __name__ == "__main__":
    main()
