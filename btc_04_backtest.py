# =============================================================
#  BTC 0.4% MOVE BACKTEST  (Google Colab-ல் ஓட்டலாம்)
#  Rule: BTC price 0.4% ஏறினால் / இறங்கினால் -> ஒரு ட்ரேட்
#  Trade: $100 margin x 10 leverage = $1,000 position
#  5 risk-reward strategies ஒரே நேரத்தில் டெஸ்ட் ஆகும்
# =============================================================
import requests
import pandas as pd
from datetime import datetime, timezone, timedelta

# ---------------- SETTINGS (இங்கே மட்டும் மாற்றலாம்) ----------------
SYMBOL      = "BTCUSDT"
DATE        = "2026-11-28"     # இந்திய தேதி (நேற்று)
START_IST   = "05:30"          # காலை 5:30
END_IST     = "17:30"          # மாலை 5:30
TRIGGER_PCT = 0.4              # 0.4% move வந்தால் ட்ரேட்
MARGIN      = 100              # ஒரு ட்ரேடுக்கு $100 (கட்டாயம்)
LEVERAGE    = 10               # 10x (கட்டாயம்)
WALLET      = 1000             # வாலட் $1,000
FEE_PCT     = 0.05             # Binance taker fee (ஒரு பக்கம் %)
DIRECTION   = "momentum"       # "momentum": ஏறினால் LONG, இறங்கினால் SHORT
                               # "reverse" : ஏறினால் SHORT, இறங்கினால் LONG

# 5 strategies: (பெயர், Take Profit %, Stop Loss %)  -- $100 மேல் லாபம்/நஷ்டம் %
# SL எப்போதும் 5% (விலை 0.5%). TP = 5% x RR
STRATEGIES = [
    ("1:1  TP5%  / SL5%", 5, 5),     # விலை 0.5% / 0.5%
    ("1:2  TP10% / SL5%", 10, 5),    # விலை 1.0% / 0.5%
    ("1:3  TP15% / SL5%", 15, 5),    # விலை 1.5% / 0.5%
    ("1:4  TP20% / SL5%", 20, 5),    # விலை 2.0% / 0.5%
    ("1:5  TP25% / SL5%", 25, 5),    # விலை 2.5% / 0.5%
]
# ---------------------------------------------------------------------

IST = timezone(timedelta(hours=5, minutes=30))


def get_candles():
    start = datetime.strptime(f"{DATE} {START_IST}", "%Y-%m-%d %H:%M").replace(tzinfo=IST)
    end   = datetime.strptime(f"{DATE} {END_IST}",   "%Y-%m-%d %H:%M").replace(tzinfo=IST)
    s, e = int(start.timestamp() * 1000), int(end.timestamp() * 1000) - 1
    sources = [
        ("Binance Futures",       "https://fapi.binance.com/fapi/v1/klines"),
        ("Binance Spot (backup)", "https://data-api.binance.vision/api/v3/klines"),
    ]
    for name, url in sources:
        try:
            r = requests.get(url, params={"symbol": SYMBOL, "interval": "1m",
                                          "startTime": s, "endTime": e, "limit": 1000},
                             timeout=20)
            if r.status_code == 200 and r.json():
                df = pd.DataFrame(r.json()).iloc[:, :5]
                df.columns = ["t", "o", "h", "l", "c"]
                df[["o", "h", "l", "c"]] = df[["o", "h", "l", "c"]].astype(float)
                df["time"] = pd.to_datetime(df["t"], unit="ms", utc=True).dt.tz_convert(IST)
                print(f"Data source: {name}  |  {len(df)} one-minute candles")
                return df.reset_index(drop=True)
            print(f"{name}: failed (code {r.status_code})")
        except Exception as ex:
            print(f"{name}: error {ex}")
    raise SystemExit("டேட்டா டவுன்லோட் ஆகவில்லை. கீழே உள்ள குறிப்பைப் பாருங்கள்.")


def find_signals(df):
    """Price, கடைசி reference-லிருந்து 0.4% நகர்ந்தால் signal. பிறகு reference = அந்த விலை."""
    signals, ref = [], df["o"].iloc[0]
    for i, row in df.iterrows():
        change = (row["c"] - ref) / ref * 100
        if abs(change) >= TRIGGER_PCT:
            up = change > 0
            if DIRECTION == "momentum":
                side = "LONG" if up else "SHORT"
            else:
                side = "SHORT" if up else "LONG"
            signals.append((i, side, row["c"], round(change, 2)))
            ref = row["c"]
    return signals


def simulate(df, signals, tp_roi, sl_roi):
    tp_move = tp_roi / LEVERAGE / 100       # 10% ROI / 10x = 1% price move
    sl_move = sl_roi / LEVERAGE / 100       # 5% ROI / 10x  = 0.5% price move
    notional = MARGIN * LEVERAGE
    fee = notional * FEE_PCT / 100 * 2      # open + close
    last = len(df) - 1
    trades, skipped = [], 0

    for (i, side, entry, chg) in signals:
        # வாலட்டில் margin இருக்கிறதா? (திறந்திருக்கும் ட்ரேட்கள் + முடிந்த லாப நஷ்டம்)
        realized = sum(t["pnl"] for t in trades if t["exit_i"] < i)
        open_now = sum(1 for t in trades if t["exit_i"] >= i)
        if (open_now + 1) * MARGIN > WALLET + realized:
            skipped += 1
            continue

        if side == "LONG":
            tp_p, sl_p = entry * (1 + tp_move), entry * (1 - sl_move)
        else:
            tp_p, sl_p = entry * (1 - tp_move), entry * (1 + sl_move)

        result, exit_i, exit_p = "OPEN", 10**9, df["c"].iloc[last]
        for j in range(i + 1, len(df)):
            h, l = df["h"].iloc[j], df["l"].iloc[j]
            hit_tp = h >= tp_p if side == "LONG" else l <= tp_p
            hit_sl = l <= sl_p if side == "LONG" else h >= sl_p
            if hit_sl:                      # ஒரே candle-ல் இரண்டும் வந்தால் LOSS என எடுக்கிறோம் (பாதுகாப்பாக)
                result, exit_i, exit_p = "LOSS", j, sl_p
                break
            if hit_tp:
                result, exit_i, exit_p = "WIN", j, tp_p
                break

        move = (exit_p - entry) / entry if side == "LONG" else (entry - exit_p) / entry
        pnl = notional * move - fee
        trades.append({
            "entry_time": df["time"].iloc[i].strftime("%H:%M"),
            "side": side, "entry": round(entry, 1), "move%": chg,
            "result": result,
            "exit_time": df["time"].iloc[exit_i].strftime("%H:%M") if exit_i < 10**9 else "-",
            "pnl": round(pnl, 2), "exit_i": exit_i,
        })
    return trades, skipped


# ---------------------------- RUN ----------------------------
df = get_candles()
signals = find_signals(df)
print(f"\nBTC {DATE}  {START_IST} - {END_IST} IST")
print(f"Price: open {df['o'].iloc[0]:.1f}  high {df['h'].max():.1f}  "
      f"low {df['l'].min():.1f}  close {df['c'].iloc[-1]:.1f}")
print(f"0.4% move signals: {len(signals)}   (direction: {DIRECTION})")
print(f"Wallet ${WALLET}, per trade ${MARGIN} x {LEVERAGE}x, fees included\n")

summary = []
all_trades = {}
for name, tp, sl in STRATEGIES:
    trades, skipped = simulate(df, signals, tp, sl)
    all_trades[name] = trades
    wins   = sum(t["result"] == "WIN" for t in trades)
    losses = sum(t["result"] == "LOSS" for t in trades)
    opens  = sum(t["result"] == "OPEN" for t in trades)
    closed = wins + losses
    net = sum(t["pnl"] for t in trades)
    summary.append({
        "Strategy": name, "Trades": len(trades), "Win": wins, "Loss": losses,
        "Still open": opens, "Skipped(no margin)": skipped,
        "Win %": round(wins / closed * 100, 1) if closed else 0,
        "Net P/L $": round(net, 2), "End wallet $": round(WALLET + net, 2),
    })

print("=================== SUMMARY ===================")
print(pd.DataFrame(summary).to_string(index=False))

print("\n----- Trade list: strategy 1:1 -----")
tl = pd.DataFrame(all_trades[STRATEGIES[0][0]]).drop(columns="exit_i")
print(tl.to_string(index=False) if len(tl) else "No trades")
