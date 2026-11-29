import json, urllib.request
from datetime import datetime, timezone
import ladder_backtest as m
m.TP_PCT = 0.8; m.SL_PCT = 0.4
end = datetime(2026, 11, 29, tzinfo=timezone.utc)
start_ms = int(end.timestamp() * 1000) - 183 * 86400000
url = f"https://fapi.binance.com/fapi/v1/klines?symbol=BTCUSDT&interval=1d&startTime={start_ms}&limit=200"
days = json.load(urllib.request.urlopen(url, timeout=30))
bal = m.WALLET; n_days = n_tr = n_tp = n_sl = 0
print("Levels +3% to +10% only | TP 0.8% | SL 0.4% | $100 x 10x")
print(f"{'Date':<11}{'Rise%':>6}{'Trades':>7}{'TP':>4}{'SL':>4}{'P/L $':>9}{'Wallet $':>10}")
for k in days:
    d = datetime.fromtimestamp(k[0] / 1000, timezone.utc).date()
    rise = (float(k[2]) / float(k[1]) - 1) * 100
    if rise < 3 or d >= end.date():
        continue
    c = m.fetch_candles("BTCUSDT", d)
    lv = m.build_levels(c[0][1])
    for x in lv:
        if x["step"] < 3:
            x["entry"] = float("inf")   # +1% and +2% switched off
    tr, _ = m.simulate(c, lv)
    pl = sum(t["pnl_worst"] for t in tr)
    tp = sum(t["result"] == "TP" for t in tr); sl = sum(t["result"] == "SL" for t in tr)
    bal += pl; n_days += 1; n_tr += len(tr); n_tp += tp; n_sl += sl
    print(f"{str(d):<11}{rise:>6.1f}{len(tr):>7}{tp:>4}{sl:>4}{pl:>+9.2f}{bal:>10,.2f}")
print(f"\n{n_days} days with 3%+ rise | {n_tr} trades | TP {n_tp} | SL {n_sl}")
print(f"Total P/L: ${bal - m.WALLET:+.2f} -> wallet ${bal:,.2f}")
