import sys
import numpy as np, pandas as pd
from engine_sim import *  # noqa
keep = pd.read_pickle(sys.argv[1] + "/engine_calls2.pkl")
r5 = np.where(sh(U500.astype(float)) == 1, np.clip(R1, -.5, .5), np.nan)
m500 = pd.Series(np.nancumprod(1 + np.nan_to_num(np.nanmean(r5, 1))), index=dates)
up500 = (m500 > m500.rolling(100).mean()).values
# same timing as the engine: invested in EW top-500 only while the engine's market filter is on (rough)
timed = pd.Series(np.cumprod(1 + np.where(sh(MKT_UP[:, 0].astype(float))[:, 0] == 1 if False else np.r_[False, MKT_UP[:-1, 0]],
                                    np.nan_to_num(np.nanmean(r5, 1)), 0)), index=dates)
for nm, s in (("EW top-500 buy&hold", m500), ("EW top-500, only when market filter on", timed)):
    yr = s.groupby(s.index.year).last().pct_change().dropna()
    print(f"{nm:42s}", {int(k): round(100 * v, 1) for k, v in yr.items()}, f"maxDD {100*(s/s.cummax()-1).min():.1f}%")
for name in ("base K=10 hold40", "disaster stop 20%"):
    eq = portfolio(keep[name], 80)
    yr = eq.groupby(eq.index.year).last().pct_change().dropna()
    print(f"{'engine: ' + name:42s}", {int(k): round(100 * v, 1) for k, v in yr.items()}, f"maxDD {100*(eq/eq.cummax()-1).min():.1f}%")
    m = eq.resample("ME").last().pct_change(); b = timed.resample("ME").last().pct_change()
    ex = (m - b).dropna()["2021-02":]
    for per, e in (("2021-23", ex[:"2023-12"]), ("2024-26", ex["2024-01":])):
        print(f"   vs same-timing EW top-500 {per}: {100*e.mean():+.2f}%/month t={e.mean()/e.std()*len(e)**.5:.2f}")
    c = keep[name]; i0 = c.e.values - 1
    c = c.assign(ex500=c.ret - (m500.values[c.x.values] / m500.values[i0] - 1))
    for per, g in (("2021-23", c[c.date < "2024-01-01"]), ("2024-26", c[c.date >= "2024-01-01"])):
        print(f"   per call vs EW top-500 {per}: {100*g.ex500.mean():+.2f}%")
