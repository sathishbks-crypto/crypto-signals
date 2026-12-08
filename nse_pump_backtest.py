#!/usr/bin/env python3
"""
NSE PUMP STRATEGY - Indian stocks (Nifty 500), DELIVERY (1x), LONG only - 1 year backtest
Same idea as the crypto pump strategy: big move up with big volume -> healthy correction ->
buy when it breaks up again.

    python3 nse_pump_backtest.py          (last 1 year)
    python3 nse_pump_backtest.py prev     (the year before)

Data: Yahoo Finance daily candles (free, no login). Stock list: Nifty 500 (from niftyindices.com).
If the list download fails, put stock symbols (one per line, e.g. RELIANCE) in  nse_stocks.txt

MONEY (Rs 2,00,000 wallet):
 - Rs 10,000 per trade (5% of wallet). Delivery, no leverage.
 - DCA: add Rs 2,000 when price is -10%, -12%, -14%, -16%, -18% below first buy (max 5 adds,
   max Rs 20,000 in one stock).
 - Stop-loss: close all if price falls 25% below the first buy price.
 - At +100% (price doubles from average buy price) sell half, stop moves to average price (no loss).
 - Remaining half runs until +500% (sell all) or back to average price. No time exit.
 - Costs: 0.25% on every buy and sell (STT, exchange, stamp duty, GST, DP charges - approx).

SIGNAL (daily candles), two levels:
 1. Impulse: price rose >= 30% (NORMAL) / >= 50% (STRICT) from its 10-day low.
 2. Volume: last 10 days average volume >= 3x the 60-day average before it, and
    average daily traded value >= Rs 5 crore (enough liquidity).
 3. Correction: price gives back 30%-65% of the move, for at least 3 days, on lower volume
    (correction volume <= 60% of the impulse volume). Deeper than 65% -> failed.
 4. Trigger: green candle closes above the highest high of the last 5 days, with volume
    >= 1.5x the correction average.
 5. Market: Nifty 50 above its 50-day average.
 6. One trade per stock, then 30 trading days cooldown. Setup cancelled 30 trading days after impulse.
Buy at the next day's open.
"""
import csv, heapq, json, os, sys, time, urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta

START_BALANCE = 200000.0
FIRST_BUY = 10000.0
DCA_ADD = 2000.0
DCA_DROPS = [0.10, 0.12, 0.14, 0.16, 0.18]
STOP_DROP = 0.25
TP1, TP_MAX = 1.00, 5.00
COST = 0.0025
RESERVE = FIRST_BUY + DCA_ADD * len(DCA_DROPS)

LEVELS = {"NORMAL": 0.30, "STRICT": 0.50}
IMP_WIN = 10
VOL_X = 3.0
VOL_BASE = 60
MIN_VALUE = 5e7                 # Rs 5 crore per day
RET_MIN, RET_MAX = 0.30, 0.65
PULL_MIN = 3
PULL_VOL = 0.6
TRIG_LB = 5
TRIG_VOL = 1.5
TIMEOUT = 30
COOLDOWN = 30

PREV = "prev" in sys.argv[1:]
CACHE = "nse_data"
IST = timezone(timedelta(hours=5, minutes=30))
OUT = []
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def day(ts):
    return datetime.fromtimestamp(ts, IST).strftime("%Y-%m-%d")


def fetch(url):
    for a in range(4):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except Exception as e:
            err = e
            time.sleep(2 * (a + 1))
    raise RuntimeError(f"{url} -> {err}")


def stock_list():
    if os.path.exists("nse_stocks.txt"):
        with open("nse_stocks.txt") as f:
            return [x.strip().upper() for x in f if x.strip()]
    for url in ("https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv",
                "https://archives.nseindia.com/content/indices/ind_nifty500list.csv"):
        try:
            rows = fetch(url).decode("utf-8", "ignore").splitlines()
            syms = [r.split(",")[2].strip() for r in rows[1:] if r.count(",") >= 3]
            if len(syms) > 100:
                with open("nse_stocks.txt", "w") as f:
                    f.write("\n".join(syms) + "\n")
                return syms
        except Exception as e:
            print("list download failed:", e)
    raise SystemExit("Could not get the Nifty 500 list. Put symbols in nse_stocks.txt (one per line).")


def candles(yahoo_sym):
    """Daily [ts, open, high, low, close, volume] for the last 3 years (cached)."""
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, yahoo_sym.replace("^", "_") + ".json")
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < 20 * 3600:
        with open(p) as f:
            return json.load(f)
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/" + urllib.parse.quote(yahoo_sym)
           + "?range=3y&interval=1d")
    d = json.loads(fetch(url))["chart"]["result"][0]
    q = d["indicators"]["quote"][0]
    out = []
    for i, ts in enumerate(d.get("timestamp") or []):
        o, h, l, c, v = q["open"][i], q["high"][i], q["low"][i], q["close"][i], q["volume"][i]
        if None in (o, h, l, c) or o <= 0:
            continue
        out.append([ts, o, h, l, c, v or 0])
    with open(p, "w") as f:
        json.dump(out, f)
    time.sleep(0.4)
    return out


# ---------------- signal ----------------
def find_setups(c, imp, start_i, nifty_ok):
    n = len(c)
    out, j = [], max(start_i, VOL_BASE + IMP_WIN + 1)
    while j < n - 1:
        win = c[j - IMP_WIN + 1:j + 1]
        k0 = min(range(len(win)), key=lambda i: win[i][3])
        low0, hi = win[k0][3], c[j][2]
        v10 = sum(x[5] for x in c[j - IMP_WIN + 1:j + 1]) / IMP_WIN
        vbase = sum(x[5] for x in c[j - IMP_WIN - VOL_BASE + 1:j - IMP_WIN + 1]) / VOL_BASE
        value = sum(x[4] * x[5] for x in c[j - IMP_WIN + 1:j + 1]) / IMP_WIN
        if (k0 < len(win) - 1 and low0 > 0 and hi / low0 - 1 >= imp and vbase > 0
                and v10 >= VOL_X * vbase and value >= MIN_VALUE):
            imp_vol = v10
            e = track(c, j, low0, hi, imp_vol, nifty_ok)
            if e:
                out.append(e)
                j = e + COOLDOWN
                continue
            j += IMP_WIN
            continue
        j += 1
    return out


def track(c, j, base, top, imp_vol, nifty_ok):
    state, plow, pstart = "RUN", None, None
    for k in range(j + 1, min(len(c) - 1, j + TIMEOUT)):
        _, o, h, l, cl, v = c[k]
        rng = top - base
        if state == "RUN":
            if h > top:
                top = h
                continue
            if top - l >= RET_MIN * rng:
                state, plow, pstart = "PULL", l, k
        else:
            if h > top:
                state, top = "RUN", h
                continue
            plow = min(plow, l)
            if top - plow > RET_MAX * rng:
                return None
            if k - pstart < PULL_MIN:
                continue
            pv = sum(x[5] for x in c[pstart:k]) / max(1, k - pstart)
            if pv > PULL_VOL * imp_vol or v < TRIG_VOL * pv:
                continue
            if cl > o and cl > max(x[2] for x in c[k - TRIG_LB:k]) and nifty_ok(c[k][0]):
                return k + 1
    return None


# ---------------- trade ----------------
def simulate(c, ei):
    first = c[ei][1]
    qty = FIRST_BUY / first
    cost_in = FIRST_BUY
    pnl = -FIRST_BUY * COST
    adds, tp_done = 0, False
    stop = first * (1 - STOP_DROP)
    for j in range(ei, len(c)):
        _, o, h, l, cl, _ = c[j]
        avg = cost_in / qty
        if not tp_done:
            while adds < len(DCA_DROPS) and l <= first * (1 - DCA_DROPS[adds]):
                px = min(o, first * (1 - DCA_DROPS[adds])) if j > ei else first * (1 - DCA_DROPS[adds])
                qty += DCA_ADD / px
                cost_in += DCA_ADD
                pnl -= DCA_ADD * COST
                adds += 1
            avg = cost_in / qty
            if l <= stop:
                px = min(stop, o) if j > ei else stop
                pnl += qty * (px - avg) - qty * px * COST
                return {"exit": j, "pnl": pnl, "adds": adds, "money": cost_in, "end": "STOP"}
        else:
            if l <= avg:
                px = min(avg, o)
                pnl += qty * (px - avg) - qty * px * COST
                return {"exit": j, "pnl": pnl, "adds": adds, "money": cost_in, "end": "TP1 then BE"}
        if not tp_done and h >= avg * (1 + TP1):
            px = avg * (1 + TP1)
            half = qty / 2
            pnl += half * (px - avg) - half * px * COST
            qty -= half
            cost_in -= half * avg
            tp_done = True
        if tp_done and h >= avg * (1 + TP_MAX):
            px = avg * (1 + TP_MAX)
            pnl += qty * (px - avg) - qty * px * COST
            return {"exit": j, "pnl": pnl, "adds": adds, "money": cost_in, "end": "MAX TARGET"}
    avg = cost_in / qty
    px = c[-1][4]
    pnl += qty * (px - avg) - qty * px * COST
    return {"exit": len(c) - 1, "pnl": pnl, "adds": adds, "money": cost_in,
            "end": "OPEN (TP1 done)" if tp_done else "OPEN"}


def run_wallet(trades):
    trades = sorted(trades, key=lambda x: x["t_in"])
    cash, heap, taken, skipped, uid = START_BALANCE, [], [], 0, 0
    peak, maxdd, months = START_BALANCE, 0.0, {}

    def settle(upto):
        nonlocal cash, peak, maxdd
        while heap and heap[0][0] <= upto:
            t_out, _, tr = heapq.heappop(heap)
            cash += RESERVE + tr["pnl"]
            eq = cash + RESERVE * len(heap)
            peak = max(peak, eq)
            maxdd = max(maxdd, (peak - eq) / peak * 100)
            months[day(t_out)[:7]] = eq

    for tr in trades:
        settle(tr["t_in"])
        if cash < RESERVE:
            skipped += 1
            continue
        cash -= RESERVE
        uid += 1
        heapq.heappush(heap, (tr["t_out"], uid, tr))
        taken.append(tr)
    settle(float("inf"))
    return cash, taken, skipped, maxdd, months


def report(name, trades):
    cash, taken, skipped, dd, months = run_wallet(trades)
    won = [t for t in taken if t["end"] in ("TP1 then BE", "MAX TARGET", "OPEN (TP1 done)")]
    say("")
    say(f"========== {name} ==========")
    say(f"Trades taken       : {len(taken)}   (skipped - wallet busy: {skipped})")
    say(f"Hit +100% (sold half): {len(won)}   win rate {len(won) / max(1, len(taken)) * 100:.1f}%")
    say(f"Hit +500% (sold all) : {sum(t['end'] == 'MAX TARGET' for t in taken)}")
    say(f"Stop-loss          : {sum(t['end'] == 'STOP' for t in taken)}")
    say(f"Still open         : {sum(t['end'].startswith('OPEN') for t in taken)}")
    say(f"Trades with DCA    : {sum(t['adds'] > 0 for t in taken)}")
    say(f"FINAL BALANCE      : Rs {cash:,.0f}   ({(cash / START_BALANCE - 1) * 100:+.1f}%)")
    say(f"Max drawdown       : {dd:.1f}%")
    say("Month end balance  : " + "  ".join(f"{m[2:]}:{v / 1000:,.0f}k" for m, v in sorted(months.items())))
    say("All trades:" if len(taken) <= 30 else "Best 15 trades:")
    show = taken if len(taken) <= 30 else sorted(taken, key=lambda t: t["pnl"], reverse=True)[:15]
    for t in sorted(show, key=lambda t: t["t_in"]):
        say(f"   {t['sym']:<14} {day(t['t_in'])} -> {day(t['t_out'])}  DCA {t['adds']}  "
            f"{t['end']:<16} Rs {t['pnl']:,.0f}")
    return (name, len(taken), len(won), cash, dd)


def main():
    now = time.time()
    end_ts = now - (365 * 86400 if PREV else 0)
    start_ts = end_ts - 365 * 86400
    nifty = candles("^NSEI")
    nclose = [x[4] for x in nifty]
    nifty_ma = {}
    for i in range(50, len(nifty)):
        nifty_ma[day(nifty[i][0])] = nclose[i] > sum(nclose[i - 50:i]) / 50

    def nifty_ok(ts):
        return nifty_ma.get(day(ts), True)

    syms = stock_list()
    print(f"Checking {len(syms)} NSE stocks ...", flush=True)
    trades = {lv: [] for lv in LEVELS}
    for n, s in enumerate(syms, 1):
        try:
            c = candles(s + ".NS")
        except Exception as e:
            print("skip", s, e, flush=True)
            continue
        c = [x for x in c if x[0] < end_ts]
        if len(c) < VOL_BASE + 40:
            continue
        start_i = next((i for i, x in enumerate(c) if x[0] >= start_ts), len(c))
        for lv, imp in LEVELS.items():
            busy = -1
            for ei in find_setups(c, imp, start_i, nifty_ok):
                if ei <= busy or ei >= len(c):
                    continue
                r = simulate(c, ei)
                busy = r["exit"]
                trades[lv].append({"sym": s, "t_in": c[ei][0], "t_out": c[r["exit"]][0],
                                   "entry": c[ei][1], **r})
        if n % 50 == 0:
            print(f"  checked {n}/{len(syms)}", flush=True)

    say("")
    say(f"{'YEAR BEFORE - ' if PREV else ''}NSE PUMP STRATEGY {day(start_ts)} -> {day(end_ts)} | "
        f"Rs 2,00,000 | Rs 10,000 + DCA 5 x Rs 2,000 | delivery 1x | stop -25% | +100% half, +500% all")
    rows = [report(f"{lv} - LONG", trades[lv]) for lv in LEVELS]
    tag = "_prev" if PREV else ""
    with open(f"nse_trades{tag}.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["level", "stock", "buy_date", "exit_date", "buy_price", "dca_adds",
                    "money_in_trade", "result", "pnl_rs"])
        for lv, lst in trades.items():
            for t in sorted(lst, key=lambda x: x["t_in"]):
                w.writerow([lv, t["sym"], day(t["t_in"]), day(t["t_out"]), round(t["entry"], 2),
                            t["adds"], round(t["money"]), t["end"], round(t["pnl"])])
    say("")
    say("======================== SUMMARY ========================")
    say(f"{'setup':<16} {'trades':>6} {'wins':>5} {'final Rs':>12} {'max DD':>7}")
    for name, n, wn, cash, dd in rows:
        say(f"{name:<16} {n:>6} {wn:>5} {cash:>12,.0f} {dd:>6.1f}%")
    with open(f"nse_result{tag}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: nse_result{tag}.txt and nse_trades{tag}.csv")


if __name__ == "__main__":
    main()
