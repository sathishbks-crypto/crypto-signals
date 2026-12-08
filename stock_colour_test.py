#!/usr/bin/env python3
"""
TEST ONLY - places no trade.

Your crypto "time sheet / colour change" setup, applied to Indian stocks (NSE).

THE SETUP (same as the crypto sheet)
  Every trading day starts fresh at 9:15 AM. For every candle:
       running average = average of today's closes so far
       % row           = 1 - average / close       (your Excel formula)
       colour          = GREEN if % > 0, RED if % < 0
  Two ways to trade it (both tested):
    1) COLOUR   : at the FIRST colour change of the day -> trade that way
                  (red->green = BUY, green->red = SELL/short)
    2) WATCH    : after the first colour change, wait until the % row reaches
                  +0.5% (BUY) or -0.5% (SELL/short)
  One trade per stock per day. Intraday only (MIS): anything still open is
  closed at the last candle of the day (3:30 PM). Stop first if target and
  stop are touched in the same candle.
  Target / stop-loss pairs tested: 0.5/0.5, 1/1 (1:1), 1/0.5, 2/1 (1:2).

DATA (free Yahoo Finance — the only free source with this much history)
  - 1 YEAR with 1-hour candles   (7 candles a day; the only free 1-year intraday data)
  - last 60 DAYS with 15-minute candles (finer view, Yahoo keeps only 60 days)
  1-second or 1-minute data for a whole year is not available for free
  (it needs a paid broker data plan).

MONEY (assumed)
  Start Rs 2,00,000. Every trade risks 1% of the wallet (Rs 2,000 at the start).
  Position = risk / stop (e.g. stop 0.5% -> Rs 4,00,000 position = 2x wallet).
  All open positions together may not go above 5x the wallet (usual intraday
  margin), and at most 10 trades are open together; a signal that does not fit
  is skipped (counted).
  Costs (brokerage, STT, exchange, GST, stamp + slippage) 0.10% of the position.

Stocks: the first 50 in stocks_list.txt (Nifty 50). "all" = the whole list.

Run on the server (bot folder):
  python3 stock_colour_test.py          -> 1 year (1h) + 60 days (15m), Nifty 50
  python3 stock_colour_test.py all      -> the whole stocks_list.txt (slower)
The report goes to the STOCKS Telegram bot (STOCKS_BOT_TOKEN / STOCKS_CHAT_ID in
secrets.txt); if that is not set, to the normal bot.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
IST = timezone(timedelta(hours=5, minutes=30))
LIST_FILE = "stocks_list.txt"

START, RISK, MAX_OPEN, LEVER_CAP = 200000.0, 0.01, 10, 5.0
COST = 0.0010                       # 0.10% of the position, in + out
TRIGGER = 0.005                     # WATCH: % row must reach +/-0.5%
PAIRS = [(0.5, 0.5), (1.0, 1.0), (1.0, 0.5), (2.0, 1.0)]   # target %, stop %
RUNS = [("1 year, 1-hour candles", "60m", 365), ("60 days, 15-minute candles", "15m", 59)]

SECRETS = {}
if os.path.exists("secrets.txt"):
    with open("secrets.txt", encoding="utf-8") as f:
        for line in f:
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                SECRETS[k.strip().upper()] = v.strip()


def tg(text):
    print(text.replace("<b>", "").replace("</b>", ""))
    token = (SECRETS.get("STOCKS_BOT_TOKEN") or os.environ.get("STOCKS_BOT_TOKEN")
             or SECRETS.get("TELEGRAM_BOT_TOKEN", ""))
    chat = (SECRETS.get("STOCKS_CHAT_ID") or os.environ.get("STOCKS_CHAT_ID")
            or SECRETS.get("TELEGRAM_CHAT_ID", ""))
    if not token or not chat:
        return
    chunk = ""
    for line in text.split("\n") + [None]:
        if line is None or len(chunk) + len(line) + 1 > 3800:
            if chunk:
                body = urllib.parse.urlencode({"chat_id": chat, "text": chunk,
                                               "parse_mode": "HTML"}).encode()
                try:
                    urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage",
                                           body, timeout=20)
                except Exception as e:
                    print("[telegram]", e)
            chunk = ""
        if line is not None:
            chunk += ("\n" if chunk else "") + line


def http_json(url, tries=3):
    last = None
    for a in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (400, 404, 422):              # a wrong request will not work on retry
                break
            time.sleep(3 * (a + 1) if e.code == 429 else 1.5)
        except Exception as e:
            last = e
            time.sleep(1.5 * (a + 1))
    raise last


def candles(sym, interval, days):
    """Intraday candles grouped by day: {date: [(time_ms, h, l, c), ...]} (IST)."""
    q = urllib.parse.quote(sym + ".NS")
    err = None
    for host in ("query1", "query2"):
        try:
            # Yahoo keeps 15-minute candles for 60 days only: ask with range=60d
            # (asking even a few days further back gives "HTTP Error 422")
            span = ("range=60d" if interval != "60m" else
                    f"period1={int(time.time()) - days * 86400}&period2={int(time.time())}")
            j = http_json(f"https://{host}.finance.yahoo.com/v8/finance/chart/{q}"
                          f"?{span}&interval={interval}&includePrePost=false")
            res = j["chart"]["result"][0]
            break
        except Exception as e:
            err = e
    else:
        raise err
    ts = res.get("timestamp") or []
    qd = res["indicators"]["quote"][0]
    today = datetime.now(IST).date()
    out = {}
    for k, t in enumerate(ts):
        h, l, c = (qd.get(x, [None] * len(ts))[k] for x in ("high", "low", "close"))
        if None in (h, l, c) or c <= 0:
            continue
        d = datetime.fromtimestamp(t, IST)
        if d.date() == today:                         # today may be unfinished
            continue
        out.setdefault(d.strftime("%Y-%m-%d"), []).append((t * 1000, float(h), float(l), float(c)))
    for d in out:
        out[d].sort()
    return out


def load_list(all_stocks):
    out = []
    with open(LIST_FILE, encoding="utf-8") as f:
        for line in f:
            s = line.split("#")[0].strip().upper()
            if s:
                out.append(s)
    return out if all_stocks else out[:50]


# ---------------------------------------------------------------------------
def day_trade(bars, mode, tp, sl):
    """Your rule on one stock-day. Returns (entry_ms, exit_ms, move, side) or None."""
    total, col, changed, entry = 0.0, 0, None, None
    for k, (t, h, l, c) in enumerate(bars):
        if entry:
            e, side, ent_t = entry
            hit_sl = (l <= e * (1 - sl)) if side == 1 else (h >= e * (1 + sl))
            hit_tp = (h >= e * (1 + tp)) if side == 1 else (l <= e * (1 - tp))
            if hit_sl:
                return ent_t, t, -sl, side
            if hit_tp:
                return ent_t, t, tp, side
            continue
        total += c
        if k == 0 or k == len(bars) - 1:              # no % on the first candle; no entry on the last
            continue
        pct = 1 - (total / (k + 1)) / c
        new = 1 if pct > 0 else -1 if pct < 0 else 0
        if not new:
            continue
        if changed is None:
            if col and new != col:
                changed = k
                if mode == "COLOUR":
                    entry = (c, new, t)
            col = new
            continue
        if mode == "WATCH" and abs(pct) >= TRIGGER:
            entry = (c, 1 if pct > 0 else -1, t)
    if entry:                                         # square off at the day's last candle
        e, side, ent_t = entry
        return ent_t, bars[-1][0], (bars[-1][3] - e) / e * side, side
    return None


def money(trades, sl):
    """trades: [(entry_ms, stock_no, exit_ms, move, side, day)] -> balance results.
    Signals at the same moment are taken in stock-list order (never by their result)."""
    bal = peak = START
    dd, skipped, live, month = 0.0, 0, [], {}
    for ent, _, ex, move, side, day in sorted(trades, key=lambda x: (x[0], x[1])):
        for x in sorted(live):
            if x[0] <= ent:
                bal += x[1] * bal
                peak = max(peak, bal)
                dd = max(dd, (peak - bal) / peak * 100)
                month[x[2]] = month.get(x[2], 0.0) + x[1]
                live.remove(x)
        pos_share = RISK / sl                          # position as a share of the wallet
        if len(live) >= MAX_OPEN or sum(x[3] for x in live) + pos_share > LEVER_CAP:
            skipped += 1
            continue
        live.append((ex, pos_share * (move - COST), day[:7], pos_share))
    for x in sorted(live):
        bal += x[1] * bal
        peak = max(peak, bal)
        dd = max(dd, (peak - bal) / peak * 100)
        month[x[2]] = month.get(x[2], 0.0) + x[1]
    return bal, dd, skipped, month


def run(stocks, title, interval, days):
    data = {}
    for n, s in enumerate(stocks, 1):
        try:
            d = candles(s, interval, days + 5)
            if d:
                data[s] = d
        except Exception as e:
            print(f"[{interval}] {s}: {e}")
        if n % 10 == 0:
            print(f"[{interval}] {n}/{len(stocks)} stocks", flush=True)
        time.sleep(0.3)
    ndays = len({d for v in data.values() for d in v})
    lines = [f"<b>{title}</b> — {len(data)} stocks, {ndays} trading days"]
    best = None
    for mode in ("COLOUR", "WATCH"):
        for tp, sl in PAIRS:
            trades = []
            for no, (s, days_) in enumerate(data.items()):
                for day, bars in days_.items():
                    if len(bars) < 3:
                        continue
                    r = day_trade(bars, mode, tp / 100, sl / 100)
                    if r:
                        trades.append((r[0], no, r[1], r[2], r[3], day))
            if not trades:
                lines.append(f"{mode} {tp:g}/{sl:g}: no trades")
                continue
            bal, dd, sk, month = money(trades, sl / 100)
            wins = sum(1 for t in trades if t[3] > COST)
            r_total = sum((t[3] - COST) / (sl / 100) for t in trades)
            good_m = sum(1 for v in month.values() if v > 0)
            icon = "🟢" if bal > START else "🔴"
            lines.append(f"{icon} <b>{mode} {tp:g}% / {sl:g}%</b>: {len(trades)} trades, "
                         f"{wins / len(trades) * 100:.0f}% win, {r_total:+.0f}R | "
                         f"₹2,00,000 → <b>₹{bal:,.0f}</b> ({(bal / START - 1) * 100:+.1f}%) | "
                         f"fall -{dd:.0f}% | months 🟢{good_m}/{len(month)}"
                         + (f" | skipped {sk}" if sk else ""))
            if best is None or bal > best[0]:
                best = (bal, f"{mode} {tp:g}% / {sl:g}%", month)
    if best:
        lines.append(f"Best here: <b>{best[1]}</b> — month by month (% of wallet):")
        lines.append("  " + " | ".join(f"{m[2:]}: {v * 100:+.1f}%" for m, v in sorted(best[2].items())))
    return lines


def main():
    all_stocks = any(a.lower() == "all" for a in sys.argv[1:])
    stocks = load_list(all_stocks)
    head = [f"🇮🇳 <b>Colour-change setup on NSE stocks (test only)</b>",
            f"{len(stocks)} stocks. Day starts 9:15 AM; % row = 1 - day average / close. "
            "COLOUR = trade the first colour change; WATCH = after it, wait for the % row "
            f"to reach ±{TRIGGER * 100:.1f}%. One trade per stock per day, BUY or SELL (short), "
            "closed by target/stop or at 3:30 PM. Start ₹2,00,000, 1% risk per trade, "
            "max 10 open, costs 0.10%. R = the 1% risked.", ""]
    body = []
    for title, interval, days in RUNS:
        print(f"[test] {title}…", flush=True)
        body += run(stocks, title, interval, days) + [""]
    body.append("🟢 = wallet up, 🔴 = down. 1-hour candles are coarse (7 a day); the 15-minute "
                "test is closer to your sheet but covers only 60 days. Past results do not "
                "guarantee future results.")
    tg("\n".join(head + body))


if __name__ == "__main__":
    main()
