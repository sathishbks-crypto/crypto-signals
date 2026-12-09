#!/usr/bin/env python3
"""
NSE MORNING 3% INTRADAY STRATEGY (for Kotak Neo MIS intraday) - backtest

    python3 nse_morning_intraday.py          -> last 60 days, exact 9:30 / 10:30 times (5-minute candles)
    add tp1.5 for 1:3 (stop 0.5%, target 1.5%):  python3 nse_morning_intraday.py tp1.5   /  ... year tp1.5
    add  all  to check ALL NSE stocks (EQ series, price >= Rs 1,000; 5x assumed for all):
         python3 nse_morning_intraday.py all
    python3 nse_morning_intraday.py year     -> last 1 year, approximate: 10:15 / 11:15 (1-hour candles)
       (free intraday data: 5-minute only for the last 60 days, 1-hour for longer)

RULES
 1. Stocks: Nifty 500 stocks that are in the F&O list (these normally get 5x intraday leverage)
    and whose price (previous close) is Rs 1,000 or more.
 2. Watchlist at 9:30 AM: stocks that are +3.00% to +3.99% above the previous day's close.
 3. At 10:30 AM, same stocks: change below 3.50% -> SELL (short), 3.50% and above -> BUY.
 4. Entry at the 10:30 price. Stop-loss 0.5%, target 1% (of stock price).
    If neither is hit, the trade is closed at 3:20 PM (intraday square-off).
    If stop and target are both touched in the same candle -> counted as stop.
 5. Money: Rs 1,00,000 wallet. Margin per trade = 5% of the wallet that morning (Rs 5,000 at start),
    leverage 5x -> Rs 25,000 position. Max 20 trades a day.
 6. Charges: statutory charges (STT, exchange, stamp, GST, SEBI) ~0.035% + brokerage
    BROKERAGE_PER_ORDER on each buy and sell. Change it below to match your Kotak Neo plan.
"""
import csv, json, os, sys, time, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timezone, timedelta

YEAR_MODE = "year" in sys.argv[1:]
ALL_MODE = "all" in sys.argv[1:]     # all NSE stocks (EQ series), not only Nifty 500 F&O stocks
LETTER = ""                          # letter=S -> only stocks whose symbol starts with S (all NSE stocks)
for _a in sys.argv[1:]:
    if _a.lower().startswith("letter="):
        LETTER = _a.split("=", 1)[1].upper()
        ALL_MODE = True
START = 100000.0
MARGIN_PCT = 5.0
LEV = 5
MAX_PER_DAY = 20
MIN_PRICE = 1000.0
WATCH_MIN, WATCH_MAX, SPLIT = 3.00, 3.99, 3.50
SL, TP = 0.005, 0.010
# change from the command line, e.g.  python3 nse_morning_intraday.py tp1.5   (SL 0.5%, TP 1.5% = 1:3)
for _a in sys.argv[1:]:
    if _a.startswith("tp"):
        TP = float(_a[2:]) / 100
    if _a.startswith("sl"):
        SL = float(_a[2:]) / 100
STAT_COST = 0.00035
BROKERAGE_PER_ORDER = 20.0          # Rs per order (set 0 if your Kotak Neo plan has zero intraday brokerage)

IST = timezone(timedelta(hours=5, minutes=30))
CACHE = "nse_intraday_1h" if YEAR_MODE else "nse_intraday_5m"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36", "Referer": "https://www.nseindia.com/"}
OUT = []
if YEAR_MODE:
    INTERVAL, RANGE, STEP = "60m", "1y", 60
    WATCH_T, DECIDE_T, LAST_T = "09:15", "10:15", "15:15"     # candle START times (1h): closes 10:15 / 11:15
else:
    INTERVAL, RANGE, STEP = "5m", "60d", 5
    WATCH_T, DECIDE_T, LAST_T = "09:25", "10:25", "15:15"     # candle START times (5m): closes 9:30 / 10:30 / 3:20


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def fetch(url):
    last = None
    for a in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (400, 404, 422):          # no data for this stock -> don't retry
                raise RuntimeError(f"{url} -> {e}")
            last = e
            time.sleep(2 * (a + 1))
        except Exception as e:
            last = e
            time.sleep(2 * (a + 1))
    raise RuntimeError(f"{url} -> {last}")


def stock_list():
    if ALL_MODE:
        p = "nse_all_stocks.txt"
        if not os.path.exists(p):
            rows = fetch("https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv").decode(
                "utf-8", "ignore").splitlines()
            syms = [r.split(",")[0].strip().upper() for r in rows[1:]
                    if r.count(",") >= 2 and r.split(",")[2].strip() == "EQ"]
            with open(p, "w") as f:
                f.write("\n".join(syms) + "\n")
        with open(p) as f:
            return [x.strip() for x in f if x.strip()], False
    if os.path.exists("nse_stocks.txt"):
        with open("nse_stocks.txt") as f:
            n500 = [x.strip().upper() for x in f if x.strip()]
    else:
        rows = fetch("https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv").decode().splitlines()
        n500 = [r.split(",")[2].strip() for r in rows[1:] if r.count(",") >= 3]
    fo = set()
    try:
        rows = fetch("https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv").decode("utf-8", "ignore").splitlines()
        fo = {r.split(",")[1].strip().upper() for r in rows[1:] if r.count(",") >= 2}
    except Exception as e:
        print("F&O list not available, using all Nifty 500 stocks:", e)
    syms = [s for s in n500 if not fo or s in fo]
    return syms, bool(fo)


def candles(sym):
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, sym + ".json")
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < 12 * 3600:
        with open(p) as f:
            return json.load(f)
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}.NS"
           f"?interval={INTERVAL}&range={RANGE}")
    d = json.loads(fetch(url))["chart"]["result"][0]
    q = d["indicators"]["quote"][0]
    out = []
    for i, ts in enumerate(d.get("timestamp") or []):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c) or o <= 0:
            continue
        dt = datetime.fromtimestamp(ts, IST)
        out.append([dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M"), o, h, l, c])
    with open(p, "w") as f:
        json.dump(out, f)
    time.sleep(0.3)
    return out


def by_day(c):
    days = {}
    for k in c:
        days.setdefault(k[0], []).append(k)
    return days


def run_day(bars, prev_close):
    """returns signal dict or None"""
    t = {b[1]: b for b in bars}
    w, d = t.get(WATCH_T), t.get(DECIDE_T)
    if not w or not d or prev_close <= 0:
        return None
    ch_w = (w[5] / prev_close - 1) * 100
    if not (WATCH_MIN <= ch_w <= WATCH_MAX):
        return None
    ch_d = (d[5] / prev_close - 1) * 100
    side = -1 if ch_d < SPLIT else 1
    entry = d[5]
    sl, tp = entry * (1 - side * SL), entry * (1 + side * TP)
    after = [b for b in bars if b[1] > DECIDE_T and b[1] <= LAST_T]
    for b in after:
        hit_sl = b[4] <= sl if side == 1 else b[3] >= sl
        hit_tp = b[3] >= tp if side == 1 else b[4] <= tp
        if hit_sl:
            return {"side": side, "ch930": ch_w, "ch1030": ch_d, "entry": entry, "exit": sl, "res": "SL", "t": b[1]}
        if hit_tp:
            return {"side": side, "ch930": ch_w, "ch1030": ch_d, "entry": entry, "exit": tp, "res": "TP", "t": b[1]}
    if not after:
        return None
    return {"side": side, "ch930": ch_w, "ch1030": ch_d, "entry": entry, "exit": after[-1][5],
            "res": "3:20 CLOSE", "t": after[-1][1]}


def main():
    syms, fo_ok = stock_list()
    if LETTER:
        syms = [x for x in syms if x.startswith(LETTER)]
    print(f"Checking {len(syms)} stocks ({'ALL NSE' if ALL_MODE else ('F&O list' if fo_ok else 'Nifty 500')}) ...", flush=True)
    signals = {}
    for n, s in enumerate(syms, 1):
        try:
            c = candles(s)
        except Exception as e:
            print("skip", s, e, flush=True)
            continue
        days = by_day(c)
        dates = sorted(days)
        for i in range(1, len(dates)):
            prev_close = days[dates[i - 1]][-1][5]
            if prev_close < MIN_PRICE:
                continue
            r = run_day(days[dates[i]], prev_close)
            if r:
                signals.setdefault(dates[i], []).append(dict(r, sym=s))
        if n % 50 == 0:
            print(f"  checked {n}/{len(syms)}", flush=True)

    bal, peak, dd, taken, months, skipped = START, START, 0.0, [], {}, 0
    for day in sorted(signals):
        margin = bal * MARGIN_PCT / 100
        lst = sorted(signals[day], key=lambda x: -abs(x["ch1030"] - SPLIT))
        skipped += max(0, len(lst) - MAX_PER_DAY)
        day_pnl = 0.0
        for t in lst[:MAX_PER_DAY]:
            qty = int(margin * LEV // t["entry"])
            if qty <= 0:
                continue
            gross = t["side"] * qty * (t["exit"] - t["entry"])
            cost = qty * (t["entry"] + t["exit"]) * STAT_COST + 2 * BROKERAGE_PER_ORDER
            t.update(day=day, qty=qty, pnl=gross - cost)
            day_pnl += t["pnl"]
            taken.append(t)
        bal += day_pnl
        peak = max(peak, bal)
        dd = max(dd, (peak - bal) / peak * 100)
        months[day[:7]] = months.get(day[:7], 0) + day_pnl

    say("")
    say(f"NSE MORNING 3% INTRADAY  {'1 YEAR (approx 10:15 / 11:15, 1h candles)' if YEAR_MODE else 'LAST 60 DAYS (exact 9:30 / 10:30, 5m candles)'}")
    say(f"{('NSE stocks starting with ' + LETTER) if LETTER else ('ALL NSE stocks' if ALL_MODE else 'Nifty 500 F&O stocks')} >= Rs {MIN_PRICE:,.0f} | watch +{WATCH_MIN}..+{WATCH_MAX}% | <{SPLIT}% SELL, >={SPLIT}% BUY | "
        f"SL {SL * 100}% TP {TP * 100}% | Rs 1,00,000, 5% margin x {LEV}x | brokerage Rs {BROKERAGE_PER_ORDER:.0f}/order")
    for name, sd in (("BUY", 1), ("SELL", -1)):
        g = [t for t in taken if t["side"] == sd]
        tp = sum(t["res"] == "TP" for t in g)
        sl = sum(t["res"] == "SL" for t in g)
        say(f"{name:<5}: {len(g):>4} trades | TP {tp:>4} | SL {sl:>4} | 3:20 close {len(g) - tp - sl:>4} | "
            f"profit trades {sum(t['pnl'] > 0 for t in g) / max(1, len(g)) * 100:5.1f}% | P/L Rs {sum(t['pnl'] for t in g):,.0f}")
    say(f"TOTAL: {len(taken)} trades on {len({t['day'] for t in taken})} days (skipped over {MAX_PER_DAY}/day: {skipped})")
    say(f"Charges paid: Rs {sum(qty_cost(t) for t in taken):,.0f}")
    say(f"FINAL BALANCE: Rs {bal:,.0f}   ({(bal / START - 1) * 100:+.1f}%)   max drawdown {dd:.1f}%")
    say("Monthly P/L  : " + "  ".join(f"{m[2:]}:{v:+,.0f}" for m, v in sorted(months.items())))
    tag = ("_1y" if YEAR_MODE else "_60d") + (f"_letter{LETTER}" if LETTER else ("_all" if ALL_MODE else "")) + ("" if (SL, TP) == (0.005, 0.010) else f"_sl{SL * 100:g}_tp{TP * 100:g}")
    with open(f"nse_morning_trades{tag}.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "stock", "side", "chg_watch_pct", "chg_decide_pct", "entry", "exit", "exit_time",
                    "result", "qty", "pnl_rs"])
        for t in taken:
            w.writerow([t["day"], t["sym"], "BUY" if t["side"] == 1 else "SELL", round(t["ch930"], 2),
                        round(t["ch1030"], 2), round(t["entry"], 2), round(t["exit"], 2), t["t"], t["res"],
                        t["qty"], round(t["pnl"])])
    with open(f"nse_morning_result{tag}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: nse_morning_result{tag}.txt and nse_morning_trades{tag}.csv")


def qty_cost(t):
    return t["qty"] * (t["entry"] + t["exit"]) * STAT_COST + 2 * BROKERAGE_PER_ORDER


if __name__ == "__main__":
    main()
