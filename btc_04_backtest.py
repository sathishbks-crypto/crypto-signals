# =============================================================
#  BTC MOVE BACKTEST  -  ஒரு நேரத்தில் ஒரு ட்ரேட் மட்டும்
#  Rule: விலை X% ஏறினால் LONG, X% இறங்கினால் SHORT
#        ட்ரேட் TP அல்லது SL-ல் மூடிய பிறகுதான் அடுத்த ட்ரேட்
#  Trade: $100 margin x 10 leverage = $1,000 position
#
#  ஓட்டும் முறை:
#    python3 btc_04_backtest.py                      (கீழே உள்ள SETTINGS படி)
#    python3 btc_04_backtest.py 2026-11-28 17:30 05:30   (தேதி, தொடக்கம், முடிவு)
# =============================================================
import sys
import time
import requests
import pandas as pd
from datetime import datetime, timezone, timedelta

# ---------------- SETTINGS ----------------
SYMBOL    = "BTCUSDT"
DATE      = "2026-11-28"     # இந்திய தேதி
START_IST = "05:30"
END_IST   = "17:30"          # START-ஐ விட சிறியதாக இருந்தால் அடுத்த நாள் என்று எடுக்கும்
TRIGGERS  = [0.2, 0.4]       # இரண்டையும் ஒரே நேரத்தில் டெஸ்ட் செய்யும்
MARGIN    = 100              # $100 (கட்டாயம்)
LEVERAGE  = 10               # 10x (கட்டாயம்)
WALLET    = 1000
FEE_PCT   = 0.05             # Binance taker fee, ஒரு பக்கம் %
FOLLOW_HOURS = 24            # நேரம் முடிந்த பிறகு கடைசி ட்ரேடை எவ்வளவு நேரம் பின்தொடர வேண்டும்

# SL எப்போதும் 5% (விலை 0.5%). TP = 5% x RR
STRATEGIES = [
    ("1:1", 5, 5),     # விலை 0.5% / 0.5%
    ("1:2", 10, 5),    # விலை 1.0% / 0.5%
    ("1:3", 15, 5),    # விலை 1.5% / 0.5%
    ("1:4", 20, 5),    # விலை 2.0% / 0.5%
    ("1:5", 25, 5),    # விலை 2.5% / 0.5%
]
# ------------------------------------------

if len(sys.argv) == 4:
    DATE, START_IST, END_IST = sys.argv[1], sys.argv[2], sys.argv[3]

IST = timezone(timedelta(hours=5, minutes=30))
start = datetime.strptime(f"{DATE} {START_IST}", "%Y-%m-%d %H:%M").replace(tzinfo=IST)
end = datetime.strptime(f"{DATE} {END_IST}", "%Y-%m-%d %H:%M").replace(tzinfo=IST)
if end <= start:
    end += timedelta(days=1)
follow_end = min(end + timedelta(hours=FOLLOW_HOURS), datetime.now(IST))


def get_candles():
    s, e = int(start.timestamp() * 1000), int(follow_end.timestamp() * 1000)
    sources = [
        ("Binance Futures",       "https://fapi.binance.com/fapi/v1/klines"),
        ("Binance Spot (backup)", "https://data-api.binance.vision/api/v3/klines"),
    ]
    for name, url in sources:
        rows, cur, ok = [], s, True
        while cur < e:
            try:
                r = requests.get(url, params={"symbol": SYMBOL, "interval": "1m",
                                              "startTime": cur, "endTime": e, "limit": 1000},
                                 timeout=20)
            except Exception as ex:
                print(f"{name}: error {ex}"); ok = False; break
            if r.status_code != 200:
                print(f"{name}: failed (code {r.status_code})"); ok = False; break
            data = r.json()
            if not data:
                break
            rows += data
            cur = data[-1][0] + 60_000
            time.sleep(0.2)
        if ok and rows:
            df = pd.DataFrame(rows).iloc[:, :5]
            df.columns = ["t", "o", "h", "l", "c"]
            df[["o", "h", "l", "c"]] = df[["o", "h", "l", "c"]].astype(float)
            df["time"] = pd.to_datetime(df["t"], unit="ms", utc=True).dt.tz_convert(IST)
            df = df.drop_duplicates("t").reset_index(drop=True)
            print(f"Data: {name}, {len(df)} candles")
            return df
    raise SystemExit("டேட்டா டவுன்லோட் ஆகவில்லை.")


def simulate(df, entry_last, trigger, tp_roi, sl_roi):
    """ஒரு நேரத்தில் ஒரு ட்ரேட். மூடிய பிறகு, மூடிய விலையிலிருந்து அடுத்த trigger-க்கு காத்திருக்கும்."""
    tp_move = tp_roi / LEVERAGE / 100
    sl_move = sl_roi / LEVERAGE / 100
    notional = MARGIN * LEVERAGE
    fee = notional * FEE_PCT / 100 * 2
    O, H, L, C = df["o"].values, df["h"].values, df["l"].values, df["c"].values
    trades, ref, i = [], O[0], 0

    while i <= entry_last:
        change = (C[i] - ref) / ref * 100
        if abs(change) < trigger:
            i += 1
            continue
        side = "LONG" if change > 0 else "SHORT"
        entry = C[i]
        if side == "LONG":
            tp_p, sl_p = entry * (1 + tp_move), entry * (1 - sl_move)
        else:
            tp_p, sl_p = entry * (1 - tp_move), entry * (1 + sl_move)

        result, exit_j, exit_p = "RUNNING", None, C[-1]
        for j in range(i + 1, len(df)):
            hit_tp = H[j] >= tp_p if side == "LONG" else L[j] <= tp_p
            hit_sl = L[j] <= sl_p if side == "LONG" else H[j] >= sl_p
            if hit_sl:                       # ஒரே candle-ல் இரண்டும் என்றால் LOSS (பாதுகாப்பாக)
                result, exit_j, exit_p = "LOSS", j, sl_p
                break
            if hit_tp:
                result, exit_j, exit_p = "WIN", j, tp_p
                break

        move = (exit_p - entry) / entry if side == "LONG" else (entry - exit_p) / entry
        trades.append({
            "entry_time": df["time"].iloc[i].strftime("%d %H:%M"),
            "side": side, "entry": round(entry, 1), "move%": round(change, 2),
            "result": result,
            "exit_time": df["time"].iloc[exit_j].strftime("%d %H:%M") if exit_j is not None else "-",
            "pnl": round(notional * move - fee, 2),
        })
        if exit_j is None:                   # இப்போது வரை முடியவில்லை
            break
        ref, i = exit_p, exit_j + 1          # மூடிய விலையிலிருந்து மீண்டும் தொடக்கம்
    return trades


# ---------------------------- RUN ----------------------------
df = get_candles()
entry_last = int((df["time"] < end).sum()) - 1
win = df.iloc[: entry_last + 1]
print(f"\nBTC  {start:%d-%m %H:%M}  ->  {end:%d-%m %H:%M} IST")
print(f"Price: open {win['o'].iloc[0]:.1f}  high {win['h'].max():.1f}  "
      f"low {win['l'].min():.1f}  close {win['c'].iloc[-1]:.1f}")
print(f"One trade at a time | ${MARGIN} x {LEVERAGE}x | wallet ${WALLET} | fees included")
print("Trades open only inside the time window; the last trade is followed until TP/SL.\n")

rows, lists = [], {}
for trig in TRIGGERS:
    for name, tp, sl in STRATEGIES:
        t = simulate(df, entry_last, trig, tp, sl)
        lists[(trig, name)] = t
        w = sum(x["result"] == "WIN" for x in t)
        l = sum(x["result"] == "LOSS" for x in t)
        run = sum(x["result"] == "RUNNING" for x in t)
        net = sum(x["pnl"] for x in t)
        rows.append({"Trigger": f"{trig}%", "RR": name, "Trades": len(t), "Win": w,
                     "Loss": l, "Running": run,
                     "Win %": round(w / (w + l) * 100, 1) if w + l else 0,
                     "Net $": round(net, 2), "Wallet $": round(WALLET + net, 2)})

print("=================== SUMMARY ===================")
print(pd.DataFrame(rows).to_string(index=False))

for trig in TRIGGERS:
    print(f"\n----- Trade list: {trig}% , 1:2 -----")
    tl = pd.DataFrame(lists[(trig, "1:2")])
    print(tl.to_string(index=False) if len(tl) else "No trades")
