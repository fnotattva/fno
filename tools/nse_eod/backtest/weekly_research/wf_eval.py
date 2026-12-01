"""Walk-forward engines as weekly calls vs Leaders, 2022-2026 (all out-of-sample for WF).

Same simulator (engine_sim.run), cash-limited portfolio, 0.35% cost, benchmarks:
EW top-500 buy & hold, and the same capital in that index over the same windows.
"""
import sys
import numpy as np, pandas as pd
from engine_sim import *  # noqa

COSTX = .0035
D = sys.argv[1]
SC = {"Leaders (3-factor)": np.load(D + "/score_r.npy"),
      "WF-gbm h40": np.load(D + "/wf_gbm_h40.npy"), "WF-ridge h40": np.load(D + "/wf_ridge_h40.npy"),
      "WF-gbm h10": np.load(D + "/wf_gbm_h10.npy"), "WF-ridge h10": np.load(D + "/wf_ridge_h10.npy")}
r5 = np.where(sh(U500.astype(float)) == 1, np.clip(R1, -.5, .5), np.nan)
IDX = np.nancumprod(1 + np.nan_to_num(np.nanmean(r5, 1)))
sj = {s: i for i, s in enumerate(syms)}

def port(c, slots, shadow=False):
    pnl = np.zeros(T); open_until = []; n = 0
    for r in c.sort_values(["date", "e"]).itertuples():
        open_until = [x for x in open_until if x >= r.e]
        if len(open_until) >= slots:
            continue
        open_until.append(r.x); n += 1
        if shadow:
            seg = IDX[r.e - 1:r.x + 1]; d = np.diff(seg) / seg[0]
        else:
            path = pd.Series(C[r.e:r.x + 1, sj[r.sym]]).ffill().fillna(r.entry).values
            prev = np.r_[r.entry, path[:-1]]
            d = (path - prev) / r.entry; d[-1] += (r.exit - path[-1]) / r.entry
        pnl[r.e:r.x + 1] += d / slots
        pnl[r.e] -= COSTX / 2 / slots; pnl[r.x] -= COSTX / 2 / slots
    return pd.Series(np.cumprod(1 + pnl), index=dates), n

def yearly(eq, y0=2022):
    y = eq.groupby(eq.index.year).last(); y = y / y.shift(1).fillna(1) - 1
    return {int(k): round(100 * v, 1) for k, v in y.items() if k >= y0}

bh = pd.Series(IDX, index=dates)
print("EW top-500 buy&hold:", yearly(bh), f"maxDD(2022+) {100*((bh['2022':]/bh['2022':].cummax())-1).min():.1f}%")
cfgs = [("Leaders (3-factor)", 10, 40, True), ("WF-gbm h40", 10, 40, True), ("WF-gbm h40", 10, 40, False),
        ("WF-ridge h40", 10, 40, True), ("WF-gbm h10", 10, 10, True), ("WF-gbm h10", 10, 10, False),
        ("WF-gbm h10", 20, 10, False), ("WF-ridge h10", 10, 10, False), ("Leaders (3-factor)", 10, 10, False)]
rows = []
for name, K, hold, mf in cfgs:
    c = run(K=K, hold=hold, score=SC[name], mkt_filter=mf, min_score=0.0)
    c = c[c.date >= "2022-01-01"].copy()
    c["ret"] = c.ret + COST - COSTX
    slots = K * hold // 5
    eq, n = port(c, slots); sw, _ = port(c, slots, shadow=True)
    eq = eq["2021-12-31":] / eq["2021-12-31":].iloc[0]; sw = sw["2021-12-31":] / sw["2021-12-31":].iloc[0]
    m = eq.resample("ME").last().pct_change().dropna()
    exb = m - bh.resample("ME").last().pct_change().reindex(m.index)
    exs = m - sw.resample("ME").last().pct_change().reindex(m.index)
    t_ = lambda e: e.mean() / e.std() * len(e) ** .5
    g = c[c.date >= "2024-01-01"]
    rows.append({"engine": name, "K": K, "hold": hold, "mkt filter": mf,
                 "calls/wk": round(len(c) / len(set(c.date)), 1),
                 "win% 24-26": round(100 * (g.ret > 0).mean()), "avg% 24-26": round(100 * g.ret.mean(), 2),
                 "avg% 22-23": round(100 * c[c.date < "2024-01-01"].ret.mean(), 2),
                 "vs B&H %/mo": round(100 * exb.mean(), 2), "t": round(t_(exb), 1),
                 "vs same-window %/mo": round(100 * exs.mean(), 2), "t ": round(t_(exs), 1),
                 "maxDD%": round(100 * (eq / eq.cummax() - 1).min(), 1), "yearly": yearly(eq)})
pd.set_option("display.width", 320); pd.set_option("display.max_colwidth", 80)
print(pd.DataFrame(rows).to_string(index=False))
