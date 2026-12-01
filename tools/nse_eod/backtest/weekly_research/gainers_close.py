"""Top gainers bought near the close (3 PM proxy) vs at the next open.

The close is used as the entry proxy for a ~3 PM decision (EOD data has no intraday prices).
For each signal day t: next-day gap = O[t+1]/C[t]-1; returns from C[t] to C[t+h];
excess = minus the universe average return over the same close-to-close window.
"""
import sys
import numpy as np, pandas as pd
from features import *  # noqa

def from_close(h):
    r = sh(C, -h) / C - 1
    brk = df(BRK.astype(float)).rolling(h, min_periods=1).max().shift(-h).values == 1
    r = np.where(brk | ~U500, np.nan, r)
    return r, r - np.nanmean(r, 1, keepdims=True)
FC = {h: from_close(h) for h in (1, 2, 5, 10, 20, 40)}
gap = sh(O, -1) / C - 1
gap = np.where(U500, gap, np.nan)
gap_ex = gap - np.nanmean(gap, 1, keepdims=True)

up = (C > SMA200)
S = {
 "top-10 gainer": R1_RANK <= 10,
 "top-20 gainer": R1_RANK <= 20,
 "top-20 gainer, day move 5-10%": (R1_RANK <= 20) & (R1 >= .05) & (R1 <= .10),
 "top-20 gainer, day move > 10%": (R1_RANK <= 20) & (R1 > .10),
 "top-20 gainer + RVOL>=3 + close in top 20% of range": (R1_RANK <= 20) & (RVOL >= 3) & (CLOSE_LOC >= .8),
 "top-20 gainer + new 52w high": (R1_RANK <= 20) & (C > HH[250]),
 "top-20 gainer + above SMA200 + market up": (R1_RANK <= 20) & up & MKT_UP,
 "top-20 gainer that is also a leader (score top 10%)": (R1_RANK <= 20) & (np.load(sys.argv[1] + "/score_r.npy") >= .9),
 "top-20 gainer, weak close (bottom half of range)": (R1_RANK <= 20) & (CLOSE_LOC < .5),
 "top-20 LOSER (for comparison)": df(np.where(U500, R1, np.nan)).rank(axis=1).values <= 20,
}
rows = []
for name, m in S.items():
    m = np.nan_to_num(m).astype(bool) & U500
    for per, sel in (("2020-23", dates < "2024-01-01"), ("2024-26", dates >= "2024-01-01")):
        mm = m & sel[:, None]
        g = np.where(mm, gap, np.nan); ge = np.where(mm, gap_ex, np.nan)
        row = {"signal": name, "period": per, "events": int(mm.sum()),
               "next-day gap avg%": round(100 * np.nanmean(g), 2),
               "gap>0 %": round(100 * np.nanmean(g[mm & ~np.isnan(g)] > 0)),
               "gap>2% share": round(100 * np.nanmean(g[mm & ~np.isnan(g)] > .02))}
        for h in (1, 5, 20, 40):
            r, e = FC[h]
            row[f"close->{h}d raw%"] = round(100 * np.nanmean(np.where(mm, r, np.nan)), 2)
            row[f"close->{h}d excess%"] = round(100 * np.nanmean(np.where(mm, e, np.nan)), 2)
        for h in (5, 20):
            raw, ex = FWD[h]
            row[f"nextopen->{h}d excess%"] = round(100 * np.nanmean(np.where(mm, ex, np.nan)), 2)
        rows.append(row)
R = pd.DataFrame(rows)
pd.set_option("display.width", 300); pd.set_option("display.max_columns", 40); pd.set_option("display.max_colwidth", 55)
print(R.to_string(index=False))
R.to_csv(sys.argv[1] + "/gainers_close.csv", index=False)
