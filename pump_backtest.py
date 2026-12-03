#!/usr/bin/env python3
"""
PUMP COIN BACKTEST - last 1 year - LONG only
Binance USDT-M Futures, 1h candles. No extra packages needed.

Run:   python3 pump_backtest.py
Result is printed and also saved to pump_result.txt + trades_<lev>x.csv
"""
import json, os, time, csv, heapq, urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta

# ================= SETTINGS =================
START_BALANCE = 1000.0          # wallet $
MARGIN_PER_TRADE = 50.0         # $ per trade
LEVERAGES = [5, 10, 20]         # tested one by one
SL_PCT_OF_MARGIN = 100.0        # stop-loss = -100% of margin
TP_STEP_PCT_OF_MARGIN = 1000.0  # every +1000% of margin -> close 50% of what is left
DAYS = 365
FEE_RATE = 0.0005               # Binance taker fee per side
SLIPPAGE = 0.001                # 0.1% worse price on entry and stop exits

# ---- pump signal rules (on a closed 1h candle) ----
VOL_MULT = 5.0                  # hour volume >= 5x average of previous 24 hours
VOL_LOOKBACK = 24
BREAKOUT_LOOKBACK = 48          # close above highest high of previous 48 hours
MIN_CANDLE_GAIN = 0.03          # candle closed at least +3%
MIN_CANDLE_QUOTE_VOL = 1_000_000  # at least $1M traded in that hour

BASE = "https://fapi.binance.com"
CACHE_DIR = "pump_data"
IST = timezone(timedelta(hours=5, minutes=30))
HOUR_MS = 3600_000
OUT_LINES = []


def say(s=""):
    print(s, flush=True)
    OUT_LINES.append(s)


def ist(ms):
    return datetime.fromtimestamp(ms / 1000, IST).strftime("%Y-%m-%d %H:%M")


# ================= DATA =================
def get(path, params):
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    for attempt in range(6):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.loads(r.read())
        except Exception as e:
            print(f"   retry {attempt + 1}: {e}", flush=True)
            time.sleep(5 * (attempt + 1))
    raise RuntimeError("Download failed: " + url)


def get_symbols():
    info = get("/fapi/v1/exchangeInfo", None)
    return sorted(s["symbol"] for s in info["symbols"]
                  if s.get("contractType") == "PERPETUAL" and s.get("quoteAsset") == "USDT")


def get_klines(sym, start_ms, end_ms):
    fn = os.path.join(CACHE_DIR, sym + ".json")
    if os.path.exists(fn):
        with open(fn) as f:
            return json.load(f)
    out, t = [], start_ms
    while t < end_ms:
        data = get("/fapi/v1/klines", {"symbol": sym, "interval": "1h",
                                       "startTime": t, "endTime": end_ms, "limit": 1500})
        if not data:
            break
        for k in data:
            # open_time, open, high, low, close, quote_volume
            out.append([k[0], float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[7])])
        t = data[-1][0] + HOUR_MS
        if len(data) < 1500:
            break
        time.sleep(0.3)
    with open(fn, "w") as f:
        json.dump(out, f)
    time.sleep(0.2)
    return out


# ================= SIGNALS =================
def find_signals(c):
    """Return candle indexes where we ENTER (open of the candle after the pump candle)."""
    sig = []
    start = max(VOL_LOOKBACK, BREAKOUT_LOOKBACK)
    for i in range(start, len(c) - 1):
        _, o, h, l, cl, qv = c[i]
        if o <= 0 or cl / o - 1 < MIN_CANDLE_GAIN or qv < MIN_CANDLE_QUOTE_VOL:
            continue
        avg = sum(x[5] for x in c[i - VOL_LOOKBACK:i]) / VOL_LOOKBACK
        if avg <= 0 or qv < VOL_MULT * avg:
            continue
        if cl <= max(x[2] for x in c[i - BREAKOUT_LOOKBACK:i]):
            continue
        sig.append(i + 1)
    return sig


# ================= ONE TRADE =================
def simulate(c, ei, lev):
    entry = c[ei][1] * (1 + SLIPPAGE)
    notional = MARGIN_PER_TRADE * lev
    qty = notional / entry
    pnl = -notional * FEE_RATE                      # entry fee
    step = TP_STEP_PCT_OF_MARGIN / 100 / lev        # price move for each ladder step
    stop = entry * (1 - SL_PCT_OF_MARGIN / 100 / lev)
    remaining, k = 1.0, 1
    for j in range(ei, len(c)):
        _, o, h, l, cl, _ = c[j]
        # 1) stop first (safe assumption when both are touched in the same hour)
        if l <= stop:
            px = min(stop, o) if j > ei else stop
            px *= (1 - SLIPPAGE)
            part = qty * remaining * (px - entry)
            part = max(part, -MARGIN_PER_TRADE * remaining)   # isolated margin: can't lose more
            pnl += part - qty * remaining * px * FEE_RATE
            return {"exit": j, "pnl": pnl, "steps": k - 1, "end": "STOP"}
        # 2) ladder take-profit
        while h >= entry * (1 + k * step):
            px = entry * (1 + k * step)
            close = remaining * 0.5
            pnl += qty * close * (px - entry) - qty * close * px * FEE_RATE
            remaining -= close
            stop = entry * (1 + (k - 1) * step)   # step 1 -> breakeven, step 2 -> step-1 price ...
            k += 1
    px = c[-1][4]
    pnl += qty * remaining * (px - entry) - qty * remaining * px * FEE_RATE
    return {"exit": len(c) - 1, "pnl": pnl, "steps": k - 1, "end": "STILL OPEN"}


def trades_for_symbol(sym, c, lev):
    res, busy_until = [], -1
    for ei in find_signals(c):
        if ei <= busy_until:          # one trade per coin at a time
            continue
        r = simulate(c, ei, lev)
        busy_until = r["exit"]
        res.append({"sym": sym, "t_in": c[ei][0], "t_out": c[r["exit"]][0],
                    "entry": c[ei][1], **r})
    return res


# ================= WALLET =================
def run_wallet(trades):
    trades.sort(key=lambda x: x["t_in"])
    cash, open_heap, taken, skipped = START_BALANCE, [], [], 0
    peak, max_dd, uid = START_BALANCE, 0.0, 0

    def settle(upto):
        nonlocal cash, peak, max_dd
        while open_heap and open_heap[0][0] <= upto:
            _, _, tr = heapq.heappop(open_heap)
            cash += MARGIN_PER_TRADE + tr["pnl"]
            eq = cash + MARGIN_PER_TRADE * len(open_heap)
            peak = max(peak, eq)
            max_dd = max(max_dd, (peak - eq) / peak * 100 if peak > 0 else 0)

    for tr in trades:
        settle(tr["t_in"])
        if cash < MARGIN_PER_TRADE:
            skipped += 1
            continue
        cash -= MARGIN_PER_TRADE
        uid += 1
        heapq.heappush(open_heap, (tr["t_out"], uid, tr))
        taken.append(tr)
    settle(float("inf"))
    return cash, taken, skipped, max_dd


# ================= MAIN =================
def main():
    os.makedirs(CACHE_DIR, exist_ok=True)
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - DAYS * 24 * HOUR_MS
    syms = get_symbols()
    say(f"Coins to download: {len(syms)} (first run takes 15-30 min, next runs are fast)")
    data = {}
    for n, s in enumerate(syms, 1):
        try:
            c = get_klines(s, start_ms, end_ms)
            if len(c) > BREAKOUT_LOOKBACK + 2:
                data[s] = c
        except Exception as e:
            print("skip", s, e)
        if n % 25 == 0:
            print(f"  downloaded {n}/{len(syms)}", flush=True)

    say("")
    say(f"PUMP BACKTEST  {ist(start_ms)} -> {ist(end_ms)} IST   LONG only")
    say(f"Start ${START_BALANCE:.0f}, ${MARGIN_PER_TRADE:.0f} per trade, SL -100%, "
        f"ladder: close 50% at every +1000%")
    for lev in LEVERAGES:
        all_tr = []
        for s, c in data.items():
            all_tr += trades_for_symbol(s, c, lev)
        cash, taken, skipped, dd = run_wallet(all_tr)
        stops = [t for t in taken if t["steps"] == 0 and t["end"] == "STOP"]
        tp = [t for t in taken if t["steps"] >= 1]
        openn = [t for t in taken if t["steps"] == 0 and t["end"] != "STOP"]
        say("")
        say(f"========== LEVERAGE {lev}x  (SL = -{100 / lev:.1f}% price, "
            f"first TP = +{1000 / lev:.0f}% price) ==========")
        say(f"Signals found        : {len(all_tr)}")
        say(f"Trades taken         : {len(taken)}   (skipped - no free balance: {skipped})")
        say(f"Hit +1000% (1st TP)  : {len(tp)}")
        say(f"Hit stop-loss        : {len(stops)}")
        say(f"Still open (no exit) : {len(openn)}")
        if taken:
            say(f"Win rate (TP / taken): {len(tp) / len(taken) * 100:.1f}%")
        say(f"FINAL BALANCE        : ${cash:,.2f}   ({(cash / START_BALANCE - 1) * 100:+.1f}%)")
        say(f"Max drawdown         : {dd:.1f}%")
        best = sorted(taken, key=lambda t: t["pnl"], reverse=True)[:5]
        say("Top 5 trades:")
        for t in best:
            say(f"   {t['sym']:<16} in {ist(t['t_in'])}  out {ist(t['t_out'])}  "
                f"steps {t['steps']}  P/L ${t['pnl']:,.2f}")
        with open(f"trades_{lev}x.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["coin", "entry_time_IST", "exit_time_IST", "entry_price",
                        "ladder_steps", "exit", "pnl_usd"])
            for t in taken:
                w.writerow([t["sym"], ist(t["t_in"]), ist(t["t_out"]), t["entry"],
                            t["steps"], t["end"], round(t["pnl"], 2)])
    with open("pump_result.txt", "w") as f:
        f.write("\n".join(OUT_LINES) + "\n")
    say("")
    say("Saved: pump_result.txt and trades_<lev>x.csv")


if __name__ == "__main__":
    main()
