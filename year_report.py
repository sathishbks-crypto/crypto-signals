# =============================================================
#  1-YEAR STRATEGY REPORT  (Binance USDT Futures)
#
#  3 separate reports (never merged):
#    BTC          : BTCUSDT only
#    TOP GAINER   : every hour, #1 coin up >= +50% in 24h, trade it that hour
#    TOP LOSER    : every hour, #1 coin down <= -50% in 24h, trade it that hour
#
#  8 strategies, each run two ways:
#    Ladder : SL -100% / TP +200%  -> at -95%  add $100: SL -200% / TP +300%
#                                   -> at -195% add $100: SL -300% / TP +400% (last)
#    Normal : SL -100% / TP +200% only
#  $100 margin x 10x, wallet $1000, one trade at a time, fees + funding.
#  Strategy stops trading if the wallet cannot pay the margin any more.
#
#  Shows per strategy: monthly profit/loss, total, max drawdown.
#
#  Run:  python3 year_report.py            (all 3 reports, 20-40 minutes)
#        python3 year_report.py btc        (only BTC, ~2 minutes)
#        python3 year_report.py gainer
#        python3 year_report.py loser
# =============================================================
import sys
import time
import requests
import numpy as np
import pandas as pd
from datetime import datetime, timezone, timedelta

MONTHS   = 12
MARGIN   = 100
LEVERAGE = 10
WALLET   = 1000
FEE_PCT  = 0.05
FUNDING_PCT_8H = 0.01
SL_STAGES      = [100, 200, 300]
TP_STAGES      = [200, 300, 400]
STAGE_TRIGGERS = [95, 195]
GAINER_MIN_PCT = 50
LOSER_MIN_PCT  = 50

BASE = "https://fapi.binance.com"
IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime.now(timezone.utc).replace(second=0, microsecond=0)
START = NOW - timedelta(days=365)
MODES = sys.argv[1:] or ["btc", "gainer", "loser"]
pd.set_option("display.width", 250)


# ----------------------------- DATA -----------------------------
def get(path, params):
    for _ in range(8):
        try:
            r = requests.get(BASE + path, params=params, timeout=30)
        except Exception:
            time.sleep(5)
            continue
        if r.status_code == 200:
            time.sleep(0.15)
            return r.json()
        if r.status_code in (418, 429):
            print("  Binance rate limit - waiting 60s ...")
            time.sleep(60)
            continue
        if r.status_code == 400:
            return []
        time.sleep(5)
    raise SystemExit("Binance not responding, try again later")


def get_symbols():
    info = get("/fapi/v1/exchangeInfo", {})
    return [s["symbol"] for s in info["symbols"]
            if s["contractType"] == "PERPETUAL" and s["quoteAsset"] == "USDT"
            and s["status"] == "TRADING"]


_cache = {}
def fetch(symbol, interval, start, end):
    key = (symbol, interval, start, end)
    if key in _cache:
        return _cache[key]
    s, e = int(start.timestamp() * 1000), int(end.timestamp() * 1000)
    rows, cur = [], s
    while cur < e:
        data = get("/fapi/v1/klines", {"symbol": symbol, "interval": interval,
                                       "startTime": cur, "endTime": e, "limit": 1000})
        if not data:
            break
        rows += data
        cur = data[-1][0] + 1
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


# --------------------------- INDICATORS ---------------------------
def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rsi(s, n=14):
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn)


def atr(df, n):
    pc = df["c"].shift(1)
    tr = pd.concat([df["h"] - df["l"], (df["h"] - pc).abs(), (df["l"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def adx(df, n=14):
    up = df["h"].diff()
    dn = -df["l"].diff()
    plus = np.where((up > dn) & (up > 0), up, 0.0)
    minus = np.where((dn > up) & (dn > 0), dn, 0.0)
    a = atr(df, n)
    pdi = 100 * pd.Series(plus, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / a
    mdi = 100 * pd.Series(minus, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / a
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi)
    return dx.ewm(alpha=1 / n, adjust=False).mean()


def add_trend(low_df, high_df):
    h = high_df[["close_time"]].copy()
    up = ema(high_df["c"], 50) > ema(high_df["c"], 200)
    enough = np.arange(len(high_df)) >= 200
    h["trend"] = np.where(~enough, 0, np.where(up, 1, -1))
    return pd.merge_asof(low_df.sort_values("close_time"), h.sort_values("close_time"),
                         on="close_time", direction="backward")


def cross_up(a, b):
    return (a > b) & (a.shift(1) <= b.shift(1))


def cross_dn(a, b):
    return (a < b) & (a.shift(1) >= b.shift(1))


def const(df, v):
    return pd.Series(v, index=df.index)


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
    return to_signals(d, (d["trend"] == 1) & cross_up(r, const(d, 35)),
                      (d["trend"] == -1) & cross_dn(r, const(d, 65)))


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


def s7_4h_supertrend(h4, h1, m15):
    d = h4.copy()
    a = atr(d, 10).values
    hl2 = ((d["h"] + d["l"]) / 2).values
    c = d["c"].values
    up_band, dn_band = hl2 - 3 * a, hl2 + 3 * a
    trend = np.ones(len(d))
    for i in range(1, len(d)):
        if c[i - 1] > up_band[i - 1]:
            up_band[i] = max(up_band[i], up_band[i - 1])
        if c[i - 1] < dn_band[i - 1]:
            dn_band[i] = min(dn_band[i], dn_band[i - 1])
        if trend[i - 1] == 1:
            trend[i] = -1 if c[i] < up_band[i] else 1
        else:
            trend[i] = 1 if c[i] > dn_band[i] else -1
    t = pd.Series(trend, index=d.index)
    flip_up = (t == 1) & (t.shift(1) == -1)
    flip_dn = (t == -1) & (t.shift(1) == 1)
    ok = pd.Series(np.arange(len(d)) >= 20, index=d.index)
    return to_signals(d, ok & flip_up, ok & flip_dn)


def s8_1h_ema_adx(h4, h1, m15):
    d = h1.copy()
    e9, e21 = ema(d["c"], 9), ema(d["c"], 21)
    strong = adx(d) > 25
    return to_signals(d, strong & cross_up(e9, e21), strong & cross_dn(e9, e21))


STRATEGIES = [
    ("4H EMA trend",           s1_4h_ema_trend),
    ("4H Donchian breakout",   s2_4h_donchian),
    ("1H RSI pullback",        s3_1h_rsi_pullback),
    ("1H MACD + 4H trend",     s4_1h_macd),
    ("15m breakout + volume",  s5_15m_breakout),
    ("15m Bollinger reversal", s6_15m_bollinger),
    ("4H SuperTrend",          s7_4h_supertrend),
    ("1H EMA 9/21 + ADX",      s8_1h_ema_adx),
]


# --------------------------- SIMULATION ---------------------------
def run_trade(m15, t, side, entry, ladder):
    notional = MARGIN * LEVERAGE
    fee = notional * FEE_PCT / 100 * 2
    times = m15["open_time"].values
    H, L, C = m15["h"].values, m15["l"].values, m15["c"].values
    k = np.searchsorted(times, np.datetime64(t.tz_convert(None)))
    if k >= len(m15):
        return None
    max_stage = 2 if ladder else 0
    stage, result, exit_k, pnl_pct = 0, None, None, 0.0
    for j in range(k, len(m15)):
        if side == "LONG":
            worst = (L[j] - entry) / entry * LEVERAGE * 100
            best = (H[j] - entry) / entry * LEVERAGE * 100
        else:
            worst = (entry - H[j]) / entry * LEVERAGE * 100
            best = (entry - L[j]) / entry * LEVERAGE * 100
        while stage < max_stage and worst <= -STAGE_TRIGGERS[stage]:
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
        end_time = pd.Timestamp(times[-1]).tz_localize("UTC")
        # data ends before today = coin data window ended -> close at last price
        result = "RUNNING" if end_time > NOW - timedelta(hours=1) else "TIMEOUT"
    hours = (exit_k - k + 1) * 0.25
    funding = notional * FUNDING_PCT_8H / 100 * (hours / 8)
    exit_time = pd.Timestamp(times[exit_k]).tz_localize("UTC") + timedelta(minutes=15)
    return stage, result, exit_time, MARGIN * pnl_pct / 100 - fee - funding


def backtest(signals, m15_of, ladder):
    """signals: sorted (time, side, price, symbol). One trade at a time."""
    need = MARGIN * (3 if ladder else 1)
    trades, busy_until, wallet = [], None, WALLET
    for (t, side, entry, sym) in signals:
        if busy_until is not None and t < busy_until:
            continue
        if wallet < need:
            break
        res = run_trade(m15_of(sym), t, side, entry, ladder)
        if res is None:
            continue
        stage, result, exit_time, pnl = res
        trades.append({"exit": exit_time, "result": result, "stage": stage, "pnl": pnl})
        if result == "RUNNING":
            break
        busy_until = exit_time
        wallet += pnl
    return trades


def month_keys():
    keys, m = [], pd.Timestamp(START.astimezone(IST)).tz_localize(None).to_period("M")
    end = pd.Timestamp(NOW.astimezone(IST)).tz_localize(None).to_period("M")
    while m <= end:
        keys.append(m)
        m += 1
    return keys


def stats(trades):
    closed = [x for x in trades if x["result"] != "RUNNING"]
    wins = sum(x["result"] == "WIN" for x in closed)
    losses = sum(x["result"] == "LOSS" for x in closed)
    eq, peak, dd, dd_pct = WALLET, WALLET, 0.0, 0.0
    for x in closed:
        eq += x["pnl"]
        peak = max(peak, eq)
        if peak - eq > dd:
            dd, dd_pct = peak - eq, (peak - eq) / peak * 100
    monthly = {}
    for x in closed:
        m = x["exit"].tz_convert(IST).tz_localize(None).to_period("M")
        monthly[m] = monthly.get(m, 0.0) + x["pnl"]
    total = sum(x["pnl"] for x in closed)
    return {"trades": len(closed), "win%": round(wins / (wins + losses) * 100, 1) if wins + losses else 0,
            "total": total, "dd": dd, "dd_pct": dd_pct, "end": WALLET + total,
            "monthly": monthly, "running": len(trades) - len(closed),
            "bust": WALLET + total < MARGIN * 3}


def print_report(title, results):
    months = month_keys()
    print("\n" + "=" * 90)
    print(f"  {title}   ({START.astimezone(IST):%d-%m-%Y} -> {NOW.astimezone(IST):%d-%m-%Y})")
    print("=" * 90)
    rows = []
    for name in [s[0] for s in STRATEGIES]:
        for rule in ("Ladder", "Normal"):
            s = results[(name, rule)]
            plus = sum(1 for m in months if s["monthly"].get(m, 0) > 0)
            minus = sum(1 for m in months if s["monthly"].get(m, 0) < 0)
            rows.append({"Strategy": name, "Rule": rule, "Trades": s["trades"], "Win %": s["win%"],
                         "Total $": round(s["total"], 0), "Wallet $": round(s["end"], 0),
                         "Max DD $": round(s["dd"], 0), "Max DD %": round(s["dd_pct"], 0),
                         "+Months": plus, "-Months": minus,
                         "Note": "STOPPED (no money)" if s["bust"] else ""})
    print("\nSUMMARY")
    print(pd.DataFrame(rows).to_string(index=False))
    for rule in ("Ladder", "Normal"):
        print(f"\nMONTHLY PROFIT / LOSS $  ({rule})")
        tab = []
        for name in [s[0] for s in STRATEGIES]:
            s = results[(name, rule)]
            r = {"Strategy": name}
            for m in months:
                r[m.strftime("%b%y")] = round(s["monthly"].get(m, 0))
            r["TOTAL"] = round(s["total"])
            tab.append(r)
        print(pd.DataFrame(tab).to_string(index=False))


# ------------------------------ BTC ------------------------------
def report_btc():
    print("\nDownloading 1 year of BTC data ...")
    h4 = fetch("BTCUSDT", "4h", START - timedelta(days=45), NOW)
    h1 = fetch("BTCUSDT", "1h", START - timedelta(days=15), NOW)
    m15 = fetch("BTCUSDT", "15m", START - timedelta(days=3), NOW)
    results = {}
    for name, fn in STRATEGIES:
        sig = sorted((t, s, p, "BTCUSDT") for t, s, p in fn(h4, h1, m15) if t >= START)
        for rule in ("Ladder", "Normal"):
            results[(name, rule)] = stats(backtest(sig, lambda _: m15, rule == "Ladder"))
    print_report("BTC REPORT", results)


# --------------------------- TOP MOVERS ---------------------------
_scan = None
def hourly_scan():
    global _scan
    if _scan is not None:
        return _scan
    symbols = get_symbols()
    print(f"\nScanning {len(symbols)} coins, every hour for 1 year (this is the slow part) ...")
    closes = {}
    for n, s in enumerate(symbols, 1):
        df = fetch(s, "1h", START - timedelta(days=2), NOW)
        if df is not None and len(df) > 25:
            closes[s] = df.set_index("close_time")["c"]
        if n % 25 == 0:
            print(f"  {n}/{len(symbols)} coins done")
    allc = pd.DataFrame(closes)
    ch = (allc / allc.shift(24) - 1) * 100
    gainers, losers = [], []
    for hour, row in ch[ch.index >= START].iterrows():
        row = row.dropna()
        if row.empty:
            continue
        g, l = row.idxmax(), row.idxmin()
        if row[g] >= GAINER_MIN_PCT:
            gainers.append((hour, g))
        if row[l] <= -LOSER_MIN_PCT:
            losers.append((hour, l))
    _scan = (gainers, losers)
    return _scan


def report_movers(title, picks):
    if not picks:
        print(f"\n{title}: no coin crossed the limit in 1 year.")
        return
    coins = sorted({s for _, s in picks})
    print(f"\n{title}: {len(picks)} hours, {len(coins)} different coins. Downloading their candles ...")
    data = {}
    for n, sym in enumerate(coins, 1):
        hours = [h for h, s in picks if s == sym]
        first, last = min(hours), max(hours)
        end = min(last + timedelta(days=31), NOW)
        h4 = fetch(sym, "4h", first - timedelta(days=45), end)
        h1 = fetch(sym, "1h", first - timedelta(days=15), end)
        m15 = fetch(sym, "15m", first - timedelta(days=3), end)
        if h4 is not None and h1 is not None and m15 is not None and len(m15) > 50:
            data[sym] = (h4, h1, m15)
        if n % 10 == 0:
            print(f"  {n}/{len(coins)} coins done")
    pick_set = {}
    for h, s in picks:
        pick_set.setdefault(s, set()).add(h)
    results = {}
    for name, fn in STRATEGIES:
        signals = []
        for sym, (h4, h1, m15) in data.items():
            hours = pick_set[sym]
            for (t, side, price) in fn(h4, h1, m15):
                if t.floor("h") in hours:              # only while it was the top coin
                    signals.append((t, side, price, sym))
        signals.sort()
        for rule in ("Ladder", "Normal"):
            results[(name, rule)] = stats(backtest(signals, lambda s: data[s][2], rule == "Ladder"))
    print_report(title, results)


# ------------------------------ RUN ------------------------------
print(f"$100 x {LEVERAGE}x | wallet ${WALLET} | one trade at a time | fees + funding included")
if "btc" in MODES:
    report_btc()
if "gainer" in MODES:
    report_movers(f"TOP GAINER REPORT (24h >= +{GAINER_MIN_PCT}%)", hourly_scan()[0])
if "loser" in MODES:
    report_movers(f"TOP LOSER REPORT (24h <= -{LOSER_MIN_PCT}%)", hourly_scan()[1])
print("\nWin % = wins / (wins + losses).  Max DD = biggest fall of the wallet from its top.")
print("+Months / -Months = months that ended in profit / loss.")
print("Note: only coins listed on Binance today are scanned (delisted coins are missing).")
