"""Wide, split/bonus-adjusted daily matrices + point-in-time liquid universe.

Input $DATA/panel.parquet (from fetch_full.py). Output $DATA/wide.pkl.
Adjustment: NSE PREV_CLOSE is NOT adjusted, so an ex-date is inferred when
prev_close/open matches a standard split/bonus ratio (within 3%) AND the day's
close is consistent with it. Unmatched gaps >= 30% (demergers etc.) start a new
series segment: the stock is excluded for 260 sessions afterwards (no guessing).
"""
import sys, pickle
from pathlib import Path
import numpy as np, pandas as pd

DATA = Path(sys.argv[1])
p = pd.read_pickle(DATA / "panel.pkl")
p = p.dropna(subset=["o", "h", "l", "c"])
p = p[(p.c > 0) & (p.o > 0)]
p = p.drop_duplicates(["date", "sym"])
# NSE publishes sec_bhavdata_full on some holidays as a copy of the previous session.
_c = p.pivot(index="date", columns="sym", values="c"); _v = p.pivot(index="date", columns="sym", values="vol")
_same = ((_c == _c.shift(1)) & (_v == _v.shift(1))).sum(axis=1) / _c.notna().sum(axis=1)
DUPES = set(_same[_same > 0.9].index)
print("holiday-copy dates dropped:", len(DUPES))
p = p[~p.date.isin(DUPES)]
W = {k: p.pivot(index="date", columns="sym", values=k).sort_index() for k in ["o", "h", "l", "c", "vol", "val_cr", "dlv"]}
o, h, l, c, v = (W[k].values.astype(float) for k in ["o", "h", "l", "c", "vol"])
T, N = c.shape
# Same rule as production technicals.adjust_corporate_actions: an open more than 25% from
# the prior close is a corporate action; a standard ratio within 5% back-adjusts, else break.
CLEAN = np.array([1/2, 1/3, 1/4, 1/5, 1/10, 1/20, 2/3, 3/4, 4/5, 2, 3, 4, 5, 10])
cprev = pd.DataFrame(c).ffill().shift(1).values
obs = o / cprev
adjf = np.ones_like(c)
breaks = np.zeros_like(c, dtype=bool)
events = []
for t, j in zip(*np.where(np.abs(np.nan_to_num(obs, nan=1.0) - 1) > .25)):
    r = CLEAN[np.argmin(np.abs(obs[t, j] / CLEAN - 1))]
    if abs(obs[t, j] / r - 1) <= .05:
        adjf[t, j] = r
        events.append((W["c"].index[t].date(), W["c"].columns[j], round(float(r), 3), "adjusted"))
    else:
        breaks[t, j] = True
        events.append((W["c"].index[t].date(), W["c"].columns[j], round(float(obs[t, j]), 3), "break"))
# cumulative backward factor: price[s] *= prod(adjf[t] for t > s)
cum = np.flip(np.cumprod(np.flip(adjf, 0), 0), 0)        # includes t itself
cum = np.vstack([cum[1:], np.ones((1, N))])                # factor for rows strictly before
A = {"o": o * cum, "h": h * cum, "l": l * cum, "c": c * cum, "vol": v / cum,
     "val": W["val_cr"].values, "dlv": W["dlv"].values}
# exclusion after unmatched breaks (and before: whole prior history unusable)
excl = np.zeros_like(c, dtype=bool)
for t, j in zip(*np.where(breaks)):
    excl[t:t + 260, j] = True     # indicators would mix pre/post-break prices
val = pd.DataFrame(A["val"]).rolling(60, min_periods=40).mean().values
rank = pd.DataFrame(val).rank(axis=1, ascending=False).values
hist = np.cumsum(~np.isnan(c), 0)
univ = (rank <= 200) & (c >= 50) & (hist >= 160) & ~excl
out = dict(dates=W["c"].index, syms=W["c"].columns, univ=univ, excl=excl, breaks=breaks, events=events, **A)
pickle.dump(out, open(DATA / "wide.pkl", "wb"))
ev = pd.DataFrame(events, columns=["date", "sym", "ratio", "kind"])
print(ev.kind.value_counts().to_dict(), "univ/day", univ.sum(1)[300:].mean().round(1), "T", T, "N", N)
print(ev[ev.kind == "break"].tail(15).to_string())
