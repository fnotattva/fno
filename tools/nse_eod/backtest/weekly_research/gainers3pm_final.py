"""Final candidate 3 PM rule, per year and portfolio (close = 3 PM proxy).

Rule: up 5-10% on the day, close above the prior 250-session high, not closing exactly at
the day high (circuit proxy), point-in-time market filter on; universe = 500 most liquid
stocks ex-ETF. Buy at the close; hold 40 sessions; variants without stop and with 20% stop.
"""
import sys
import numpy as np, pandas as pd
from gainers3pm import *  # noqa
from gainers3pm_eval import port, yearly, bh  # noqa

RULE = np.nan_to_num((R1 >= .05) & (R1 <= .10) & (C > HH[250]) & U500 & ~at_high & MKT_UP).astype(bool)
for stop in (None, .20):
    c = sim(RULE, 40, stop).dropna(subset=["ret"])
    c["yr"] = c.date.dt.year
    print(f"\n== FINAL 3 PM rule, hold 40, stop {stop} ==")
    print(pd.DataFrame({y: summ(g) for y, g in c.groupby("yr")}).T.to_string())
    print("2020-23:", summ(c[c.date < "2024-01-01"]))
    print("2024-26:", summ(c[c.date >= "2024-01-01"]))
    eq = port(c, 60); sw = port(c, 60, shadow=True)
    m = eq.resample("ME").last().pct_change().dropna()["2021-02":]
    exb = m - bh.resample("ME").last().pct_change().reindex(m.index)
    exs = m - sw.resample("ME").last().pct_change().reindex(m.index)
    tt = lambda e: round(e.mean() / e.std() * len(e) ** .5, 1)
    print(f"portfolio (60 slots): {yearly(eq)} maxDD {100*(eq/eq.cummax()-1).min():.1f}%")
    for p, a, b in (("2021-23", exb[:"2023-12"], exs[:"2023-12"]), ("2024-26", exb["2024":], exs["2024":])):
        print(f"  {p}: vs B&H {100*a.mean():+.2f}%/mo (t {tt(a)}) | vs same-window {100*b.mean():+.2f}%/mo (t {tt(b)})")
    c.to_pickle(sys.argv[1] + f"/g3pm_final_stop{stop}.pkl")
