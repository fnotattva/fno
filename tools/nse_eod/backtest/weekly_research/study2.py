"""Composite 'leader' score and timing triggers inside leaders.

Score (no fitting, equal weights of percentile ranks within the NIFTY-500 proxy):
  12-1 month momentum, closeness to 52w high, weekly RSI.
Then: decile monotonicity, and which entry triggers add excess return within the top decile.
"""
import sys
import numpy as np, pandas as pd
from features import *  # noqa

SCORE = (xrank(MOM_12_1) + xrank(NEAR52) + xrank(W_RSI)) / 3
SCORE_R = df(np.where(U500, SCORE, np.nan)).rank(axis=1, pct=True).values
np.save(sys.argv[1] + "/score_r.npy", SCORE_R)

def ev(mask, h):
    raw, ex = FWD[h]
    out = {}
    for per, sel in (("2020-23", dates < "2024-01-01"), ("2024-26", dates >= "2024-01-01")):
        mm = np.nan_to_num(mask).astype(bool) & U500 & sel[:, None] & ~np.isnan(ex)
        if mm.sum() < 30:
            out[per] = (None, None, int(mm.sum())); continue
        e = np.where(mm, ex, np.nan)
        daily = np.nanmean(e[mm.any(1)], 1)
        t = daily.mean() / (daily.std() / np.sqrt(len(daily))) / np.sqrt(h)
        out[per] = (round(100 * np.nanmean(e), 2), round(t, 1), int(mm.sum()), round(100 * np.nanmean(np.where(mm, raw, np.nan)), 2))
    return out

print("== Score deciles: excess % over 20 / 40 sessions ==")
for lo in np.arange(0, 1, .1):
    m = (SCORE_R > lo) & (SCORE_R <= lo + .1)
    a, b = ev(m, 20), ev(m, 40)
    print(f"decile {int(lo*10)+1:2d}: 20d {a['2020-23'][0]:+.2f} / {a['2024-26'][0]:+.2f}   40d {b['2020-23'][0]:+.2f} / {b['2024-26'][0]:+.2f}  (t {b['2020-23'][1]}, {b['2024-26'][1]})")

LEAD = SCORE_R >= .9
stacked = (C > EMA20) & (EMA20 > EMA50) & (EMA50 > EMA200)
trig = {
  "leader, any day": LEAD,
  "leader + stacked EMAs": LEAD & stacked,
  "leader at week-end (weekly rebalance)": LEAD & low[:, None],
  "leader + NOT a top-20 daily gainer": LEAD & (R1_RANK > 20),
  "leader + top-20 daily gainer": LEAD & (R1_RANK <= 20),
  "leader + 20d breakout RVOL>=2": LEAD & (C > HH[20]) & (RVOL >= 2),
  "leader + consolidation breakout": LEAD & (C > HH[20]) & (BASE20 <= .12) & (RVOL >= 1.5),
  "leader + weekly 52w breakout": LEAD & W_52_BO,
  "leader + weekly base breakout": LEAD & W_BASE_BO,
  "leader + pullback to EMA20, bullish close": LEAD & (L <= EMA20) & (C > EMA20) & (C > O),
  "leader + pullback to EMA50, bullish close": LEAD & (L <= EMA50) & (C > EMA50) & (C > O),
  "leader + Fib 38-62% retrace of 60d swing": LEAD & (C <= HH60 - .382 * (HH60 - LL60)) & (C >= HH60 - .618 * (HH60 - LL60)),
  "leader + RSI<40 dip": LEAD & (RSI < 40),
  "leader + daily MACD bullish cross": LEAD & (MACD > MSIG) & (sh(MACD) <= sh(MSIG)),
  "leader + weekly MACD bullish cross": LEAD & W_MACD_X,
  "leader + delivery >=1.5x 20d avg": LEAD & (DLV >= 1.5 * DLV20),
  "leader + market uptrend": LEAD & MKT_UP,
  "leader + market downtrend": LEAD & ~MKT_UP,
  "LAGGARD (score bottom 10%)": SCORE_R <= .1,
  "LAGGARD + below falling 30w + market downtrend": (SCORE_R <= .1) & ~W_UP & ~MKT_UP,
}
rows = []
for name, m in trig.items():
    for h in (10, 20, 40):
        r = ev(m, h)
        rows.append({"trigger": name, "h": h,
                     "n 20-23": r["2020-23"][2], "excess 20-23": r["2020-23"][0], "t 20-23": r["2020-23"][1],
                     "n 24-26": r["2024-26"][2], "excess 24-26": r["2024-26"][0], "t 24-26": r["2024-26"][1],
                     "raw 24-26": r["2024-26"][3] if len(r["2024-26"]) > 3 else None})
pd.set_option("display.width", 250); pd.set_option("display.max_rows", 200)
print(pd.DataFrame(rows).to_string(index=False))
