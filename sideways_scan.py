#!/usr/bin/env python3
"""
SIDEWAYS (RANGE) COIN SCANNER - LONG near the bottom of the range  (live, right now)

    python3 sideways_scan.py            (last 5 days of 1h candles)
    python3 sideways_scan.py days=7     (look at the last 7 days)

What it looks for (Binance USDT futures, 24h volume >= $20M):
 1. SIDEWAYS: in the last N days the price stayed inside a box
      - box height (high - low) is 4% to 15% of the price
      - price touched the TOP of the box at least 2 times and the BOTTOM at least 2 times
      - no clear trend: start and end of the period are close (less than 35% of the box apart)
 2. LONG SETUP: the price right now is in the bottom 25% of the box
      - Entry : now (or a limit near the box bottom)
      - SL    : 1% below the box bottom
      - TP    : near the top of the box (90% of the box)
 Coins that are sideways but in the middle of the box are listed as "WATCH" (wait for the bottom).

This only FINDS the setups - it does not place any order.
"""
import json, sys, time, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timezone, timedelta

ARGS = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
DAYS = int(ARGS.get("days", 5))
BARS = DAYS * 24
MIN_VOL = 20e6
BOX_MIN, BOX_MAX = 0.04, 0.15
ZONE = 0.20           # top / bottom 20% of the box = touch zone
TREND_MAX = 0.35
BUY_ZONE = 0.25
BASE = "https://fapi.binance.com"
STABLE = {"USDCUSDT", "FDUSDUSDT", "TUSDUSDT", "BUSDUSDT", "USDPUSDT", "DAIUSDT"}
IST = timezone(timedelta(hours=5, minutes=30))
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def get(path, params=None):
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    for a in range(5):
        try:
            time.sleep(0.1)
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (400, 404, 422):
                raise
            time.sleep(3 * (a + 1))
        except Exception:
            time.sleep(3 * (a + 1))
    raise RuntimeError("download failed " + url)


def touches(bars, lo_line, hi_line):
    """count separate visits to the bottom zone and the top zone"""
    bot = top = 0
    where = None
    for o, h, l, c in bars:
        if l <= lo_line and where != "bot":
            bot += 1
            where = "bot"
        elif h >= hi_line and where != "top":
            top += 1
            where = "top"
    return bot, top


def check(sym):
    k = get("/fapi/v1/klines", {"symbol": sym, "interval": "1h", "limit": BARS + 1})
    bars = [(float(x[1]), float(x[2]), float(x[3]), float(x[4])) for x in k[:-1]]   # closed candles only
    now = float(k[-1][4])
    if len(bars) < BARS:
        return None
    hi = max(b[1] for b in bars)
    lo = min(b[2] for b in bars)
    box = hi - lo
    mid = (hi + lo) / 2
    if not (BOX_MIN <= box / mid <= BOX_MAX):
        return None
    if abs(bars[-1][3] - bars[0][0]) / box > TREND_MAX:
        return None
    bot, top = touches(bars, lo + ZONE * box, hi - ZONE * box)
    if bot < 2 or top < 2:
        return None
    pos = (now - lo) / box
    if pos < 0 or pos > 1:
        return None                                  # already broke out of the box
    sl = lo * 0.99
    tp = lo + 0.9 * box
    rr = (tp - now) / (now - sl) if now > sl else 0
    return {"s": sym, "lo": lo, "hi": hi, "box": box / mid * 100, "now": now, "pos": pos * 100,
            "bot": bot, "top": top, "sl": sl, "tp": tp, "rr": rr,
            "slp": (now - sl) / now * 100, "tpp": (tp - now) / now * 100}


def fmt(x):
    return f"{x:.6g}"


def main():
    info = get("/fapi/v1/exchangeInfo")
    ok = {s["symbol"] for s in info["symbols"] if s.get("contractType") == "PERPETUAL"
          and s.get("quoteAsset") == "USDT" and s.get("status") == "TRADING"}
    tick = [t for t in get("/fapi/v1/ticker/24hr") if t["symbol"] in ok and t["symbol"] not in STABLE
            and float(t["quoteVolume"]) >= MIN_VOL]
    syms = [t["symbol"] for t in sorted(tick, key=lambda t: float(t["quoteVolume"]), reverse=True)]
    print(f"Checking {len(syms)} coins ...", flush=True)
    found = []
    for n, s in enumerate(syms, 1):
        try:
            r = check(s)
        except Exception:
            r = None
        if r:
            found.append(r)
        if n % 25 == 0:
            print(f"  {n}/{len(syms)}", flush=True)
    buy = sorted([r for r in found if r["pos"] <= BUY_ZONE * 100], key=lambda r: -r["rr"])
    watch = sorted([r for r in found if r["pos"] > BUY_ZONE * 100], key=lambda r: r["pos"])
    say("")
    say(f"SIDEWAYS SCAN | {datetime.now(IST):%d-%m-%Y %H:%M} IST | last {DAYS} days, 1h candles | "
        f"{len(syms)} coins with 24h volume >= $20M | {len(found)} sideways")
    say("")
    say("LONG SETUPS NOW (price in the bottom 25% of the box):")
    if not buy:
        say("   none right now")
    else:
        say(f"{'Coin':<14}{'Now':>11}{'Box low':>11}{'Box high':>11}{'Box%':>6}{'Where%':>7}{'Touch B/T':>10}"
            f"{'SL':>11}{'SL%':>6}{'TP':>11}{'TP%':>6}{'R:R':>6}")
        for r in buy:
            say(f"{r['s']:<14}{fmt(r['now']):>11}{fmt(r['lo']):>11}{fmt(r['hi']):>11}{r['box']:>5.1f}%{r['pos']:>6.0f}%"
                f"{str(r['bot']) + '/' + str(r['top']):>10}{fmt(r['sl']):>11}{r['slp']:>5.1f}%{fmt(r['tp']):>11}"
                f"{r['tpp']:>5.1f}%{r['rr']:>6.1f}")
    say("")
    say("WATCH (sideways, but price is in the middle / top - wait for it to come to the box bottom):")
    if not watch:
        say("   none")
    else:
        say(f"{'Coin':<14}{'Now':>11}{'Box low':>11}{'Box high':>11}{'Box%':>6}{'Where%':>7}{'Touch B/T':>10}")
        for r in watch[:15]:
            say(f"{r['s']:<14}{fmt(r['now']):>11}{fmt(r['lo']):>11}{fmt(r['hi']):>11}{r['box']:>5.1f}%{r['pos']:>6.0f}%"
                f"{str(r['bot']) + '/' + str(r['top']):>10}")
    say("")
    say("Where% = where the price is inside the box (0% = bottom, 100% = top).")
    say("Touch B/T = how many times it touched the bottom / top of the box.")
    say("SL = 1% under the box bottom. TP = 90% of the box. R:R = reward / risk from the price now.")
    say("Check the chart yourself before any trade. A box can break down - always keep the SL.")
    with open("sideways_result.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say("Saved: sideways_result.txt")


if __name__ == "__main__":
    main()
