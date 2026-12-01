"""Which indicator ideas beat the market afterwards? (NIFTY-500-like universe, 2020-2026)

For each signal (a True/False per stock-day, using data up to that close), measure the
return from the NEXT open over 5/10/20/40 sessions, minus the universe average over the
same window (excess). Tested separately on 2020-23 and 2024-26. t-stats use daily means
and are divided by sqrt(horizon) to allow for overlapping windows (conservative).
"""
import sys
import numpy as np, pandas as pd
from features import *  # noqa

up_trend = (C > SMA200) & (EMA50 > SMA200)
bull_bar = C > O
S = {
 # --- breakouts / consolidation / volume
 "20d breakout": C > HH[20],
 "20d breakout + RVOL>=2": (C > HH[20]) & (RVOL >= 2),
 "consolidation (20d range<=12%) breakout + RVOL>=2": (C > HH[20]) & (BASE20 <= .12) & (RVOL >= 2),
 "55d breakout + RVOL>=1.5": (C > HH[55]) & (RVOL >= 1.5),
 "52w high breakout (daily)": C > HH[250],
 "volume build-up (5d vol >= 2x 50d), no breakout": (VOL5_50 >= 2) & (C <= HH[20]),
 "delivery% >= 1.5x own 20d avg": DLV >= 1.5 * DLV20,
 # --- MACD / EMA / SMA / RSI daily
 "MACD bullish cross (daily)": (MACD > MSIG) & (sh(MACD) <= sh(MSIG)),
 "MACD bullish cross below zero": (MACD > MSIG) & (sh(MACD) <= sh(MSIG)) & (MACD < 0),
 "MACD hist > 0 and rising": (MHIST > 0) & (MHIST > sh(MHIST)),
 "EMA20 crosses above EMA50": (EMA20 > EMA50) & (sh(EMA20) <= sh(EMA50)),
 "Golden cross SMA50>SMA200": (SMA50 > SMA200) & (sh(SMA50) <= sh(SMA200)),
 "Price above EMA20>EMA50>EMA200 (stacked)": (C > EMA20) & (EMA20 > EMA50) & (EMA50 > EMA200),
 "RSI > 70": RSI > 70,
 "RSI 50-70": (RSI >= 50) & (RSI <= 70),
 "RSI < 30": RSI < 30,
 "RSI < 30 in uptrend": (RSI < 30) & (C > SMA200),
 # --- support zones / Fibonacci
 "pullback to EMA50 in uptrend, bullish close": up_trend & (L <= EMA50) & (C > EMA50) & bull_bar,
 "pullback to EMA20 in uptrend, bullish close": up_trend & (L <= EMA20) & (C > EMA20) & bull_bar,
 "Fib 50-61.8% retrace of 60d swing in uptrend, bullish close":
     up_trend & (C <= HH60 - .5 * (HH60 - LL60)) & (C >= HH60 - .618 * (HH60 - LL60)) & bull_bar,
 "near 20d low (support) in uptrend, bullish close": up_trend & (L <= LL[20] * 1.01) & bull_bar,
 # --- weekly
 "weekly MACD bullish cross": W_MACD_X,
 "weekly MACD above signal (state)": W_MACD_POS,
 "weekly uptrend (above rising 30w SMA)": W_UP,
 "weekly RSI > 60": W_RSI > 60,
 "weekly base (8w range<=15%) breakout, wk vol>=1.5x": W_BASE_BO,
 "weekly 52w-high breakout, wk vol>=1.5x": W_52_BO,
 # --- top gainers / momentum
 "top-20 daily gainer (NIFTY-500 proxy)": R1_RANK <= 20,
 "top-20 daily gainer + RVOL>=3 + close in top 20% of range": (R1_RANK <= 20) & (RVOL >= 3) & (CLOSE_LOC >= .8),
 "top-20 daily gainer + 52w high": (R1_RANK <= 20) & (C > HH[250]),
 "top-20 weekly (5d) gainer": R5_RANK <= 20,
 "12-1 month momentum top 10%": MOM_RANK >= .9,
 "6-1 month momentum top 10%": MOM6_RANK >= .9,
 "within 5% of 52w high": NEAR52 >= .95,
 "12-1 momentum bottom 10%": MOM_RANK <= .1,
}
rows = []
for name, m in S.items():
    m = np.nan_to_num(m).astype(bool) & U500
    for h in (5, 10, 20, 40):
        raw, ex = FWD[h]
        for per, sel in (("2020-23", dates < "2024-01-01"), ("2024-26", dates >= "2024-01-01")):
            mm = m & sel[:, None] & ~np.isnan(ex)
            if mm.sum() < 30:
                continue
            e = np.where(mm, ex, np.nan)
            daily = np.nanmean(e[mm.any(1)], 1)
            t = daily.mean() / (daily.std() / np.sqrt(len(daily))) / np.sqrt(h)
            rows.append({"signal": name, "h": h, "period": per, "events": int(mm.sum()),
                         "per_day": round(mm.sum() / sel.sum(), 1),
                         "excess%": round(100 * np.nanmean(e), 2), "t": round(t, 1),
                         "beat_mkt%": round(100 * np.nanmean(e[mm] > 0)),
                         "raw%": round(100 * np.nanmean(np.where(mm, raw, np.nan)), 2)})
R = pd.DataFrame(rows)
R.to_csv(sys.argv[1] + "/study.csv", index=False)
P = R.pivot_table(index="signal", columns=["h", "period"], values="excess%").reindex(list(S))
Tt = R.pivot_table(index="signal", columns=["h", "period"], values="t").reindex(list(S))
pd.set_option("display.width", 260); pd.set_option("display.max_columns", 30); pd.set_option("display.max_colwidth", 60)
print("EXCESS RETURN vs universe average (%), from next open")
print(P.to_string())
print("\nt-stat (overlap-adjusted)")
print(Tt.to_string())
print("\nevents per day:", R[R.h == 20].groupby("signal").per_day.mean().reindex(list(S)).to_string())
