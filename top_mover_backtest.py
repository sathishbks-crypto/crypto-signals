# =============================================================
#  TOP GAINER / TOP LOSER  30-DAY BACKTEST  (Binance USDT Futures)
#
#  Every HOUR (24 checks a day) for the last 30 days:
#    - rolling 24h change of every coin
#    - #1 gainer, only if its 24h change >= +50%  -> trade it during that hour
#    - #1 loser,  only if its 24h change <= -50%  -> trade it during that hour
#    - no coin past the limit -> no new trade that hour
#  Two separate reports: TOP GAINER and TOP LOSER (never merged).
#
#  Rules: $100 margin x 10x, wallet $1000, one trade at a time,
#         fees + funding included, 2-stage SL/TP ladder:
#           Start      : SL -100%  TP +200%
#           Loss  -95% : +$100 margin -> SL -200%  TP +300%
#           Loss -195% : +$100 margin -> SL -300%  TP +400%  (last)
#
#  Run:  python3 top_mover_backtest.py
#        python3 top_mover_backtest.py trades     (trade lists too)
# =============================================================
import sys
import time
import requests
import numpy as np
import pandas as pd
from datetime import datetime, timezone, timedelta

DAYS     = 30
MARGIN   = 100
LEVERAGE = 10
WALLET   = 1000
FEE_PCT  = 0.05
FUNDING_PCT_8H = 0.01
SL_STAGES      = [100, 200, 300]
TP_STAGES      = [200, 300, 400]
STAGE_TRIGGERS = [95, 195]
GAINER_MIN_PCT = 50     # top gainer must be up at least this much in 24h
LOSER_MIN_PCT  = 50     # top loser must be down at least this much in 24h

BASE = "https://fapi.binance.com"
IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime.now(timezone.utc)
TODAY = NOW.replace(hour=0, minute=0, second=0, microsecond=0)   # 05:30 IST
SHOW_TRADES = len(sys.argv) > 1 and sys.argv[1] == "trades"


# ----------------------------- DATA -----------------------------
def get(path, params):
    for _ in range(5):
        r = requests.get(BASE + path, params=params, timeout=20)
        if r.status_code == 200:
            return r.json()
        if r.status_code in (418, 429):
            time.sleep(10)
            continue
        raise SystemExit(f"Binance error {r.status_code}: {r.text[:200]}")
    raise SystemExit("Binance rate limit, try again later")


def get_symbols():
    info = get("/fapi/v1/exchangeInfo", {})
    return [s["symbol"] for s in info["symbols"]
            if s["contractType"] == "PERPETUAL" and s["quoteAsset"] == "USDT"
            and s["status"] == "TRADING"]


_cache = {}
def fetch(symbol, interval, days_back):
    key = (symbol, interval)
    if key in _cache:
        return _cache[key]
    start = int((NOW - timedelta(days=days_back)).timestamp() * 1000)
    end = int(NOW.timestamp() * 1000)
    rows, cur = [], start
    while cur < end:
        data = get("/fapi/v1/klines", {"symbol": symbol, "interval": interval,
                                       "startTime": cur, "endTime": end, "limit": 1500})
        if not data:
            break
        rows += data
        cur = data[-1][0] + 1
        time.sleep(0.1)
    if not rows:
        _cache[key] = None
        return None
    df = pd.DataFrame(rows).iloc[:, :7]
    df.columns = ["t", "o", "h", "l", "c", "v", "ct"]
    df[["o", "h", "l", "c", "v"]] = df[["o", "h", "l", "c", "v"]].astype(float)
    df["open_time"] = pd.to_datetime(df["t"], unit="ms", utc=True)
    df["close_time"] = pd.to_datetime(df["ct"] + 1, unit="ms", utc=True)
    df = df.drop_duplicates("t")
    df = df[df["close_time"] <= NOW].reset_index(drop=True)
    _cache[key] = df
    return df


def hourly_top_movers(symbols):
    """Every hour of the last DAYS days: #1 gainer (>= +50%) and #1 loser (<= -50%)
    by rolling 24h change, using only candles already closed at that hour."""
    print(f"Scanning {len(symbols)} coins every hour for the last {DAYS} days ...")
    closes = {}
    for n, s in enumerate(symbols, 1):
        df = fetch(s, "1h", DAYS + 15)
        if df is not None and len(df) > 25:
            closes[s] = df.set_index("close_time")["c"]
        if n % 100 == 0:
            print(f"  {n} coins done")
    allc = pd.DataFrame(closes)
    change24 = (allc / allc.shift(24) - 1) * 100       # rolling 24h change at each hour
    start = NOW - timedelta(days=DAYS)
    gainers, losers = [], []
    for hour, row in change24[change24.index >= start].iterrows():
        row = row.dropna()
        if row.empty:
            continue
        g, l = row.idxmax(), row.idxmin()
        if row[g] >= GAINER_MIN_PCT:
            gainers.append((hour, g, row[g]))
        if row[l] <= -LOSER_MIN_PCT:
            losers.append((hour, l, row[l]))
    return gainers, losers


# --------------------------- INDICATORS ---------------------------
def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rsi(s, n=14):
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn)


def add_trend(low_df, high_df):
    h = high_df[["close_time"]].copy()
    up = ema(high_df["c"], 50) > ema(high_df["c"], 200)
    enough = np.arange(len(high_df)) >= 200            # need 200 candles for a real trend
    h["trend"] = np.where(~enough, 0, np.where(up, 1, -1))
    return pd.merge_asof(low_df.sort_values("close_time"), h.sort_values("close_time"),
                         on="close_time", direction="backward")


def cross_up(a, b):
    return (a > b) & (a.shift(1) <= b.shift(1))


def cross_dn(a, b):
    return (a < b) & (a.shift(1) >= b.shift(1))


def to_signals(df, long_mask, short_mask):
    out = []
    for i in df.index[long_mask.fillna(False)]:
        out.append((df.at[i, "close_time"], "LONG", df.at[i, "c"]))
    for i in df.index[short_mask.fillna(False)]:
        out.append((df.at[i, "close_time"], "SHORT", df.at[i, "c"]))
    return out


# --------------------------- STRATEGIES ---------------------------
def s1_4h_ema_trend(h4, h1, m15):
    c, e20 = h4["c"], ema(h4["c"], 20)
    up = ema(c, 50) > ema(c, 200)
    ok = pd.Series(np.arange(len(h4)) >= 200, index=h4.index)
    return to_signals(h4, ok & up & cross_up(c, e20), ok & ~up & cross_dn(c, e20))


def s2_4h_donchian(h4, h1, m15):
    hi = h4["h"].rolling(20).max().shift(1)
    lo = h4["l"].rolling(20).min().shift(1)
    return to_signals(h4, cross_up(h4["c"], hi), cross_dn(h4["c"], lo))


def s3_1h_rsi_pullback(h4, h1, m15):
    d = add_trend(h1.copy(), h4)
    r = rsi(d["c"])
    return to_signals(d, (d["trend"] == 1) & cross_up(r, pd.Series(35, index=d.index)),
                      (d["trend"] == -1) & cross_dn(r, pd.Series(65, index=d.index)))


def s4_1h_macd(h4, h1, m15):
    d = add_trend(h1.copy(), h4)
    macd = ema(d["c"], 12) - ema(d["c"], 26)
    sig = ema(macd, 9)
    return to_signals(d, (d["trend"] == 1) & cross_up(macd, sig) & (macd < 0),
                      (d["trend"] == -1) & cross_dn(macd, sig) & (macd > 0))


def s5_15m_breakout(h4, h1, m15):
    d = add_trend(m15.copy(), h1)
    hi = d["h"].rolling(20).max().shift(1)
    lo = d["l"].rolling(20).min().shift(1)
    vol_ok = d["v"] > d["v"].rolling(20).mean() * 1.5
    return to_signals(d, (d["trend"] == 1) & cross_up(d["c"], hi) & vol_ok,
                      (d["trend"] == -1) & cross_dn(d["c"], lo) & vol_ok)


def s6_15m_bollinger(h4, h1, m15):
    d = m15.copy()
    mid = d["c"].rolling(20).mean()
    sd = d["c"].rolling(20).std()
    r = rsi(d["c"])
    return to_signals(d, (d["c"] < mid - 2 * sd) & (r < 30),
                      (d["c"] > mid + 2 * sd) & (r > 70))


STRATEGIES = [
    ("4H EMA trend",           s1_4h_ema_trend),
    ("4H Donchian breakout",   s2_4h_donchian),
    ("1H RSI pullback",        s3_1h_rsi_pullback),
    ("1H MACD + 4H trend",     s4_1h_macd),
    ("15m breakout + volume",  s5_15m_breakout),
    ("15m Bollinger reversal", s6_15m_bollinger),
]


# --------------------------- SIMULATION ---------------------------
def run_trade(m15, t, side, entry):
    notional = MARGIN * LEVERAGE
    fee = notional * FEE_PCT / 100 * 2
    times = m15["open_time"].values
    H, L, C = m15["h"].values, m15["l"].values, m15["c"].values
    k = np.searchsorted(times, np.datetime64(t.tz_convert(None)))
    if k >= len(m15):
        return None
    stage, result, exit_k, pnl_pct = 0, "RUNNING", None, 0.0
    for j in range(k, len(m15)):
        if side == "LONG":
            worst = (L[j] - entry) / entry * LEVERAGE * 100
            best = (H[j] - entry) / entry * LEVERAGE * 100
        else:
            worst = (entry - H[j]) / entry * LEVERAGE * 100
            best = (entry - L[j]) / entry * LEVERAGE * 100
        while stage < 2 and worst <= -STAGE_TRIGGERS[stage]:
            stage += 1
        if worst <= -SL_STAGES[stage]:
            result, exit_k, pnl_pct = "LOSS", j, -SL_STAGES[stage]
            break
        if best >= TP_STAGES[stage]:
            result, exit_k, pnl_pct = "WIN", j, TP_STAGES[stage]
            break
    if exit_k is None:
        exit_k = len(m15) - 1
        last = C[-1]
        pnl_pct = ((last - entry) if side == "LONG" else (entry - last)) / entry * LEVERAGE * 100
    hours = (exit_k - k + 1) * 0.25
    funding = notional * FUNDING_PCT_8H / 100 * (hours / 8)
    exit_time = pd.Timestamp(times[exit_k]).tz_localize("UTC") + timedelta(minutes=15)
    return stage, result, exit_time, hours, MARGIN * pnl_pct / 100 - fee - funding


def report(title, picks_for_report):
    """picks_for_report: list of (trade_day, symbol, change%)"""
    print("\n" + "=" * 70)
    print(f"  {title}")
    print("=" * 70)
    if not picks_for_report:
        print("No coin crossed the limit in the last 30 days. No trades.")
        return
    p = pd.DataFrame(picks_for_report, columns=["hour", "coin", "chg"])
    p["day"] = p["hour"].dt.tz_convert(IST).dt.strftime("%d-%m")
    print(f"Hours with a qualifying coin: {len(p)} of {DAYS * 24}")
    print("Coins picked (day, coin, hours on top, max 24h change %):")
    agg = "min" if title.startswith("TOP LOSER") else "max"
    g = p.groupby(["day", "coin"], sort=False).agg(first=("hour", "min"), hours=("hour", "count"),
                                                   max_chg=("chg", agg)).reset_index()
    g = g.sort_values("first").drop(columns="first")
    g["max_chg"] = g["max_chg"].round(1)
    print(g.to_string(index=False))

    rows, lists = [], {}
    for name, fn in STRATEGIES:
        # signals only on the picked coin, only inside the hour it was on top
        signals = []
        sig_cache = {}
        for hour, sym, _ in picks_for_report:
            if sym not in sig_cache:
                h4, h1, m15 = fetch(sym, "4h", DAYS + 45), fetch(sym, "1h", DAYS + 15), fetch(sym, "15m", DAYS + 3)
                ok = not (h4 is None or h1 is None or m15 is None or len(m15) < 50)
                sig_cache[sym] = fn(h4, h1, m15) if ok else []
            for (t, side, price) in sig_cache[sym]:
                if hour <= t < hour + timedelta(hours=1):
                    signals.append((t, side, price, sym))
        signals.sort()

        trades, busy_until, wallet = [], None, WALLET
        for (t, side, entry, sym) in signals:
            if busy_until is not None and t < busy_until:
                continue                                    # one trade at a time
            if wallet < MARGIN * 3:                         # not enough for all 3 stages
                break
            res = run_trade(_cache[(sym, "15m")], t, side, entry)
            if res is None:
                continue
            stage, result, exit_time, hours, pnl = res
            busy_until = exit_time if result != "RUNNING" else pd.Timestamp.max.tz_localize("UTC")
            if result != "RUNNING":
                wallet += pnl
            trades.append({"coin": sym, "entry": t.astimezone(IST).strftime("%d-%m %H:%M"),
                           "side": side, "price": entry, "stage": stage, "result": result,
                           "exit": exit_time.astimezone(IST).strftime("%d-%m %H:%M") if result != "RUNNING" else "-",
                           "days": round(hours / 24, 1), "pnl": round(pnl, 2)})
        lists[name] = trades
        closed = [x for x in trades if x["result"] != "RUNNING"]
        run = [x for x in trades if x["result"] == "RUNNING"]
        realized = sum(x["pnl"] for x in closed)
        rows.append({"Strategy": name, "Trades": len(trades),
                     "Win": sum(x["result"] == "WIN" for x in trades),
                     "Loss": sum(x["result"] == "LOSS" for x in trades),
                     "Running": len(run),
                     "Stage1": sum(x["stage"] >= 1 for x in trades),
                     "Stage2": sum(x["stage"] == 2 for x in trades),
                     "Closed P/L $": round(realized, 2),
                     "Open P/L $": round(sum(x["pnl"] for x in run), 2),
                     "Wallet $": round(WALLET + realized, 2)})

    print(f"\n--- SUMMARY: {title} ---")
    print(pd.DataFrame(rows).to_string(index=False))
    if SHOW_TRADES:
        for name, t in lists.items():
            print(f"\n----- {title} | {name} -----")
            print(pd.DataFrame(t).to_string(index=False) if t else "No trades")


# ------------------------------ RUN ------------------------------
print(f"$100 x {LEVERAGE}x | wallet ${WALLET} | one trade at a time | 2-stage SL/TP | fees + funding included")
symbols = get_symbols()
gainers, losers = hourly_top_movers(symbols)
print("Downloading candles for the picked coins ...")

report(f"TOP GAINER REPORT (24h change >= +{GAINER_MIN_PCT}%)", gainers)
report(f"TOP LOSER REPORT (24h change <= -{LOSER_MIN_PCT}%)", losers)

print("\nStage1/Stage2 = trades that needed the extra $100 / $200 margin.")
print("Wallet $ = $1000 + closed trades only (running trades not counted).")
