#!/usr/bin/env python3
"""
MULTI-TIMEFRAME PRO STRATEGY (4h trend + 1h setup + 15m trigger) - LONG and SHORT
Binance USDT-M Futures, top 100 coins by volume, last 1 year.

    python3 mtf_backtest.py          (last 1 year; first run downloads 15m data, about 15-25 min)
    python3 mtf_backtest.py prev     (the year before; downloads that year's data first time)
Tests leverage 5x, 10x and 20x with the same signals. Stop / targets stay in % of margin
(-100% / +100% / +200%), so price distances are 20/20/40% at 5x, 10/10/20% at 10x, 5/5/10% at 20x.
Also prints "ALL SIGNALS": how every signal ended if each one had been taken with $100
(no wallet limit) - shows whether the strategy works on all signals, not only the ones taken.

MONEY
 - Wallet $2000. Margin per trade = 5% of the wallet at that moment ($100 at $2000, $200 at $4000).
 - Leverage 5x. Max 10 trades open at the same time.
 - Stop-loss -100% of margin (price 20% against us).
 - At +100% (price +20% for us) close half, stop moves to entry (no loss after that).
 - At +200% (price +40%) close the rest. No time exit.
 - Fees 0.05% per side and funding 0.01% every 8h are charged.

SETUP (what a professional trader checks, all three timeframes must agree)
 4h  TREND  : LONG  -> EMA20 > EMA50 > EMA200 and close above EMA50
              SHORT -> EMA20 < EMA50 < EMA200 and close below EMA50
 1h  SETUP  : pullback to value - in the last 6 hours price touched the 1h EMA50
              (LONG: low <= EMA50 x 1.003 / SHORT: high >= EMA50 x 0.997)
              and 1h RSI(14) cooled down (LONG: went below 45 / SHORT: went above 55),
              but 1h close never broke the 1h EMA200 against the trend.
 15m TRIGGER: momentum returns - 15m candle closes above the highest high of the last 8 candles
              (SHORT: below the lowest low), above/below the 15m EMA20, 15m RSI > 50 (SHORT < 50),
              volume >= 1.5x the 20-candle average.
 MARKET     : LONG only when BTC 4h close > BTC 4h EMA50, SHORT only when below.
 One trade per coin at a time, then 24h cooldown on that coin.
Entry at the next 15m candle open. TP/SL checked on 15m candles (both in the same candle -> SL).
"""
import csv, json, os, sys, time, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timezone, timedelta

START = 2000.0
MARGIN_PCT = 5.0
LEVERAGES = [5, 10, 20]
PREV = "prev" in sys.argv[1:]
SL_ROI, TP1_ROI, TP2_ROI = 1.0, 1.0, 2.0
FEE = 0.0005
FUNDING_8H = 0.0001
MAX_OPEN = 10
TOP_N = 100
DAYS = 365
WARMUP_DAYS = 40
COOLDOWN_BARS = 96

BASE = "https://fapi.binance.com"
CACHE = "mtf_data_prev" if PREV else "mtf_data"
M15, H1, H4 = 900_000, 3_600_000, 14_400_000
IST = timezone(timedelta(hours=5, minutes=30))
STABLE = {"USDCUSDT", "FDUSDUSDT", "TUSDUSDT", "BUSDUSDT", "USDPUSDT", "DAIUSDT"}
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def ist(ms):
    return datetime.fromtimestamp(ms / 1000, IST).strftime("%Y-%m-%d %H:%M")


def get(path, params):
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    for a in range(5):
        try:
            time.sleep(0.3)
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 400:
                raise
            time.sleep(3 * (a + 1))
        except Exception:
            time.sleep(3 * (a + 1))
    raise RuntimeError("download failed " + url)


def top_symbols():
    info = get("/fapi/v1/exchangeInfo", None)
    ok = {s["symbol"] for s in info["symbols"] if s.get("contractType") == "PERPETUAL"
          and s.get("quoteAsset") == "USDT" and s.get("status") == "TRADING"}
    tick = get("/fapi/v1/ticker/24hr", None)
    tick = [t for t in tick if t["symbol"] in ok and t["symbol"] not in STABLE]
    tick.sort(key=lambda t: float(t["quoteVolume"]), reverse=True)
    syms = [t["symbol"] for t in tick[:TOP_N]]
    if "BTCUSDT" not in syms:
        syms.append("BTCUSDT")
    return syms


def klines15(sym, start, end):
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, sym + ".json")
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)
    out, t = [], start
    while t < end:
        d = get("/fapi/v1/klines", {"symbol": sym, "interval": "15m", "startTime": t,
                                    "endTime": end - 1, "limit": 1500})
        if not d:
            break
        out += [[k[0], float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[7])] for k in d]
        t = d[-1][0] + M15
        if len(d) < 1500:
            break
    with open(p, "w") as f:
        json.dump(out, f)
    return out


def aggregate(c, size):
    out, cur = [], None
    for k in c:
        t0 = k[0] - k[0] % size
        if cur is None or cur[0] != t0:
            if cur:
                out.append(cur)
            cur = [t0, k[1], k[2], k[3], k[4], k[5]]
        else:
            cur[2] = max(cur[2], k[2]); cur[3] = min(cur[3], k[3]); cur[4] = k[4]; cur[5] += k[5]
    if cur:
        out.append(cur)
    return out


def ema(vals, n):
    out, e = [], None
    a = 2 / (n + 1)
    for v in vals:
        e = v if e is None else e + (v - e) * a
        out.append(e)
    return out


def rsi(vals, n=14):
    out, g, l = [50.0], 0.0, 0.0
    for i in range(1, len(vals)):
        ch = vals[i] - vals[i - 1]
        g = (g * (n - 1) + max(ch, 0)) / n
        l = (l * (n - 1) + max(-ch, 0)) / n
        out.append(100 - 100 / (1 + g / l) if l > 0 else 100.0)
    return out


def frame(c):
    cl = [x[4] for x in c]
    return {"t": {x[0]: i for i, x in enumerate(c)}, "c": c,
            "e20": ema(cl, 20), "e50": ema(cl, 50), "e200": ema(cl, 200), "rsi": rsi(cl)}


def last_closed(f, t_close, size):
    """index of the last candle of this timeframe that is closed at time t_close."""
    return f["t"].get(t_close - t_close % size - size)


def find_signals(c15, btc4, start_ms):
    f15, f1, f4 = frame(c15), frame(aggregate(c15, H1)), frame(aggregate(c15, H4))
    vol = [x[5] for x in c15]
    sig, cool = [], -1
    for i in range(250, len(c15) - 1):
        t_close = c15[i][0] + M15
        if t_close < start_ms or i < cool:
            continue
        j4, j1 = last_closed(f4, t_close, H4), last_closed(f1, t_close, H1)
        if j4 is None or j1 is None or j4 < 200 or j1 < 200:
            continue
        b4 = last_closed(btc4, t_close, H4) if btc4 else None
        btc_up = btc4["c"][b4][4] > btc4["e50"][b4] if b4 is not None else None
        k4 = f4["c"][j4][4]
        for side in (1, -1):
            if btc_up is not None and btc_up != (side == 1):
                continue
            e20, e50, e200 = f4["e20"][j4], f4["e50"][j4], f4["e200"][j4]
            if side == 1 and not (e20 > e50 > e200 and k4 > e50):
                continue
            if side == -1 and not (e20 < e50 < e200 and k4 < e50):
                continue
            ok = False
            for h in range(j1 - 5, j1 + 1):
                hc = f1["c"][h]
                if side == 1 and hc[3] <= f1["e50"][h] * 1.003 and f1["rsi"][h] < 45:
                    ok = True
                if side == -1 and hc[2] >= f1["e50"][h] * 0.997 and f1["rsi"][h] > 55:
                    ok = True
            if not ok:
                continue
            if any((f1["c"][h][4] < f1["e200"][h]) if side == 1 else (f1["c"][h][4] > f1["e200"][h])
                   for h in range(j1 - 5, j1 + 1)):
                continue
            o, hi, lo, cl, v = c15[i][1], c15[i][2], c15[i][3], c15[i][4], c15[i][5]
            avgv = sum(vol[i - 20:i]) / 20
            if avgv <= 0 or v < 1.5 * avgv:
                continue
            if side == 1 and not (cl > max(x[2] for x in c15[i - 8:i]) and cl > f15["e20"][i]
                                  and f15["rsi"][i] > 50):
                continue
            if side == -1 and not (cl < min(x[3] for x in c15[i - 8:i]) and cl < f15["e20"][i]
                                   and f15["rsi"][i] < 50):
                continue
            sig.append((i + 1, side))
            cool = i + COOLDOWN_BARS
            break
    return sig


def simulate(c, ei, side, LEV):
    """result per $1 of margin."""
    entry = c[ei][1]
    q = LEV / entry
    pnl = -LEV * FEE
    sl = entry * (1 - side * SL_ROI / LEV)
    tp1 = entry * (1 + side * TP1_ROI / LEV)
    tp2 = entry * (1 + side * TP2_ROI / LEV)
    half = False
    for j in range(ei, len(c)):
        o, h, l, cl = c[j][1], c[j][2], c[j][3], c[j][4]
        pnl -= q * cl * FUNDING_8H / 32
        adv = l <= sl if side == 1 else h >= sl
        if adv:
            px = sl if j == ei or (side == 1 and o >= sl) or (side == -1 and o <= sl) else o
            pnl += side * q * (px - entry) - q * px * FEE
            return {"exit": j, "pnl": max(pnl, -1.0), "end": "BE after TP1" if half else "SL"}
        if not half and (h >= tp1 if side == 1 else l <= tp1):
            pnl += side * q / 2 * (tp1 - entry) - q / 2 * tp1 * FEE
            q /= 2
            half = True
            sl = entry
        if half and (h >= tp2 if side == 1 else l <= tp2):
            pnl += side * q * (tp2 - entry) - q * tp2 * FEE
            return {"exit": j, "pnl": pnl, "end": "TP2"}
    pnl += side * q * (c[-1][4] - entry) - q * c[-1][4] * FEE
    return {"exit": len(c) - 1, "pnl": pnl, "end": "OPEN (TP1 done)" if half else "OPEN"}


def wallet(trades):
    trades = sorted(trades, key=lambda t: (t["t_in"], t["sym"]))
    cash, opn, taken, skipped = START, [], [], 0
    peak, dd, months = START, 0.0, {}

    def close_until(t):
        nonlocal cash, peak, dd
        for p in sorted([p for p in opn if p["t_out"] <= t], key=lambda p: p["t_out"]):
            cash += p["margin"] + p["usd"]
            opn.remove(p)
            eq = cash + sum(q["margin"] for q in opn)
            peak = max(peak, eq)
            dd = max(dd, (peak - eq) / peak * 100)
            months[ist(p["t_out"])[:7]] = eq

    for t in trades:
        close_until(t["t_in"])
        eq = cash + sum(q["margin"] for q in opn)
        m = eq * MARGIN_PCT / 100
        if len(opn) >= MAX_OPEN or m > cash or m < 1:
            skipped += 1
            continue
        cash -= m
        p = dict(t, margin=m, usd=t["pnl"] * m)
        opn.append(p)
        taken.append(p)
    close_until(float("inf"))
    return cash, taken, skipped, dd, months


def main():
    now = int(time.time() * 1000) - (365 * 86_400_000 if PREV else 0)
    start_ms = now - DAYS * 86_400_000
    dl_start = start_ms - WARMUP_DAYS * 86_400_000
    syms = top_symbols()
    print(f"Top {len(syms)} coins. Downloading / checking 15m data ...", flush=True)
    btc = klines15("BTCUSDT", dl_start, now)
    btc4 = frame(aggregate(btc, H4)) if btc else None
    trades = {lev: [] for lev in LEVERAGES}
    for n, s in enumerate(syms, 1):
        try:
            c = klines15(s, dl_start, now)
        except Exception as e:
            print("skip", s, e, flush=True)
            continue
        if len(c) < 5000:
            continue
        for ei, side in find_signals(c, btc4 if s != "BTCUSDT" else None, start_ms):
            for lev in LEVERAGES:
                r = simulate(c, ei, side, lev)
                trades[lev].append({"sym": s, "side": side, "t_in": c[ei][0], "t_out": c[r["exit"]][0],
                                    "entry": c[ei][1], **r})
        if n % 10 == 0:
            print(f"  checked {n}/{len(syms)}  (signals so far {len(trades[LEVERAGES[0]])})", flush=True)

    say("")
    say(f"{'YEAR BEFORE - ' if PREV else ''}MULTI-TIMEFRAME PRO STRATEGY {ist(start_ms)[:10]} -> "
        f"{ist(now)[:10]} | top {TOP_N} coins | $2000 | 5% per trade (compounding) | "
        f"SL -100% | +100% half, +200% rest")
    rows = []
    won_ends = ("TP2", "BE after TP1", "OPEN (TP1 done)")
    for lev in LEVERAGES:
        allt = trades[lev]
        cash, taken, skipped, dd, months = wallet(allt)
        say("")
        say(f"========== {lev}x  (price: stop {100 / lev:.0f}%, +100% at {100 / lev:.0f}%, "
            f"+200% at {200 / lev:.0f}%) ==========")
        for name, sd in (("LONG", 1), ("SHORT", -1)):
            g = [t for t in taken if t["side"] == sd]
            tp1 = sum(t["end"] in won_ends for t in g)
            say(f"{name:<6}: {len(g):>4} trades | hit +100%: {tp1:>4} | hit +200%: "
                f"{sum(t['end'] == 'TP2' for t in g):>4} | SL: {sum(t['end'] == 'SL' for t in g):>4} | "
                f"win {tp1 / max(1, len(g)) * 100:5.1f}% | P/L ${sum(t['usd'] for t in g):,.2f}")
        tp1 = sum(t["end"] in won_ends for t in taken)
        say(f"TOTAL : {len(taken)} trades (skipped - max {MAX_OPEN} open / no cash: {skipped}) | "
            f"win {tp1 / max(1, len(taken)) * 100:.1f}%")
        say(f"FINAL BALANCE : ${cash:,.2f}   ({(cash / START - 1) * 100:+.1f}%)   max drawdown {dd:.1f}%")
        say("Month end     : " + "  ".join(f"{m[2:]}:${v:,.0f}" for m, v in sorted(months.items())))
        # every signal, no wallet limit
        aw = sum(t["end"] in won_ends for t in allt)
        asl = sum(t["end"] == "SL" for t in allt)
        avg = sum(t["pnl"] for t in allt) / max(1, len(allt)) * 100
        say(f"ALL SIGNALS   : {len(allt)} signals | hit +100%: {aw} ({aw / max(1, len(allt)) * 100:.1f}%) | "
            f"SL: {asl} | average result per trade {avg:+.1f}% of margin | "
            f"if each took $100: ${sum(t['pnl'] for t in allt) * 100:,.0f}")
        rows.append((lev, len(taken), tp1 / max(1, len(taken)) * 100, cash, dd, len(allt),
                     aw / max(1, len(allt)) * 100, avg))
        tag = ("_prev" if PREV else "") + f"_{lev}x"
        with open(f"mtf_trades{tag}.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["coin", "side", "entry_IST", "exit_IST", "entry_price", "margin_usd", "result", "pnl_usd"])
            for t in taken:
                w.writerow([t["sym"], "LONG" if t["side"] == 1 else "SHORT", ist(t["t_in"]),
                            ist(t["t_out"]), t["entry"], round(t["margin"], 2), t["end"], round(t["usd"], 2)])
    say("")
    say("============================== SUMMARY ==============================")
    say(f"{'lev':>4} {'trades':>7} {'win%':>6} {'final $':>10} {'max DD':>7} | "
        f"{'ALL signals':>11} {'win%':>6} {'avg/trade':>10}")
    for lev, n, wr, cash, dd, na, wa, avg in rows:
        say(f"{lev:>3}x {n:>7} {wr:>5.1f}% {cash:>10,.0f} {dd:>6.1f}% | {na:>11} {wa:>5.1f}% {avg:>+9.1f}%")
    tag = "_prev" if PREV else ""
    with open(f"mtf_result{tag}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: mtf_result{tag}.txt and mtf_trades{tag}_5x/10x/20x.csv")


if __name__ == "__main__":
    main()
