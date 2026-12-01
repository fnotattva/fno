import sys
import numpy as np, pandas as pd
from engine_sim import *  # noqa
pd.set_option("display.width", 250)
MOM_ONLY = df(np.where(U500, xrank(MOM_12_1), np.nan)).rank(axis=1, pct=True).values
MOM_NEAR = df(np.where(U500, (xrank(MOM_12_1) + xrank(NEAR52)) / 2, np.nan)).rank(axis=1, pct=True).values
rows, keep = [], {}
for name, cfg in [("base K=10 hold40", dict(K=10, hold=40)),
                  ("disaster stop 15%", dict(K=10, hold=40, exit_rule="pct15")),
                  ("disaster stop 20%", dict(K=10, hold=40, exit_rule="pct20")),
                  ("disaster stop 12%", dict(K=10, hold=40, exit_rule="pct12")),
                  ("hold 20", dict(K=10, hold=20)), ("hold 60", dict(K=10, hold=60)),
                  ("K=20", dict(K=20, hold=40)), ("score top 5% only", dict(K=10, hold=40, min_score=.95)),
                  ("score = momentum only", dict(K=10, hold=40, score=MOM_ONLY)),
                  ("score = momentum + 52w", dict(K=10, hold=40, score=MOM_NEAR)),
                  ("F&O universe K=10", dict(K=10, hold=40, univ="FNO")),
                  ("F&O universe K=10 stop15%", dict(K=10, hold=40, univ="FNO", exit_rule="pct15"))]:
    c = run(**cfg); keep[name] = c; s = stats(c)
    rows.append({"variant": name, **{f"{p[:4]} {k}": v for p in s for k, v in s[p].items() if k in ("calls", "win%", "avg%", ">=10%", "<=-10%", "excess%")}})
print(pd.DataFrame(rows).to_string(index=False))
mk = pd.Series(mkt, index=dates)
for name, slots in (("base K=10 hold40", 80), ("disaster stop 15%", 80), ("F&O universe K=10", 80), ("F&O universe K=10 stop15%", 80)):
    eq = portfolio(keep[name], slots)
    m = eq.resample("ME").last().pct_change().dropna(); mm = mk.resample("ME").last().pct_change().reindex(m.index)
    ex = (m - mm)["2021-02":]
    for per, e in (("2021-23", ex[:"2023-12"]), ("2024-26", ex["2024-01":])):
        print(f"{name:28s} {per}: monthly excess {100*e.mean():+.2f}%/month, t={e.mean()/e.std()*len(e)**.5:.2f}, months beating market {100*(e>0).mean():.0f}%")
    yr = eq.groupby(eq.index.year).last().pct_change().dropna()
    print("   yearly", {int(k): round(100 * v, 1) for k, v in yr.items()}, f"maxDD {100*(eq/eq.cummax()-1).min():.1f}%")
pd.to_pickle(keep, sys.argv[1] + "/engine_calls2.pkl")
