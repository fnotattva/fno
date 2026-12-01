import sys
import numpy as np, pandas as pd
from gainers3pm import *  # noqa
sj = {s: i for i, s in enumerate(syms)}
LEAD = np.load(sys.argv[1] + "/score_r.npy")
def port(c, slots, shadow=False):
    pnl = np.zeros(T); open_until = []
    for r in c.sort_values(["t"]).itertuples():
        open_until = [x for x in open_until if x > r.t]
        if len(open_until) >= slots:
            continue
        if r.x <= r.t:
            continue
        open_until.append(r.x)
        if shadow:
            seg = IDX[r.t:r.x + 1]; d = np.diff(seg) / seg[0]
        else:
            path = pd.Series(C[r.t + 1:r.x + 1, sj[r.sym]]).ffill().fillna(C[r.t, sj[r.sym]]).values
            e = C[r.t, sj[r.sym]]; prev = np.r_[e, path[:-1]]
            d = (path - prev) / e; d[-1] += ((r.ret + COST + 1) * e - path[-1]) / e
        pnl[r.t + 1:r.x + 1] += np.nan_to_num(d) / slots
        pnl[r.t] -= COST / 2 / slots; pnl[r.x] -= COST / 2 / slots
    return pd.Series(np.cumprod(1 + pnl), index=dates)
def yearly(eq):
    y = eq.groupby(eq.index.year).last(); y = y / y.shift(1).fillna(1) - 1
    return {int(k): round(100 * v, 1) for k, v in y.items() if k >= 2021}
bh = pd.Series(IDX, index=dates)
print("EW top-500 buy&hold:", yearly(bh), f"maxDD {100*(bh/bh.cummax()-1).min():.1f}%")
s = signals("nocirc+le10+mkt")
for stop in (None, .20):
    c = sim(s, 40, stop)
    print('calls with missing exit price dropped:', int(c.ret.isna().sum()))
    c = c.dropna(subset=['ret'])
    c["yr"] = c.date.dt.year
    print(f"\n== nocirc+le10+mkt, hold 40, stop {stop} ==")
    print(pd.DataFrame({y: summ(g) for y, g in c.groupby("yr")}).T.to_string())
    for slots in (40, 60):
        eq = port(c, slots); sw = port(c, slots, shadow=True)
        m = eq.resample("ME").last().pct_change().dropna()["2021-02":]
        exb = m - bh.resample("ME").last().pct_change().reindex(m.index)
        exs = m - sw.resample("ME").last().pct_change().reindex(m.index)
        tt = lambda e: round(e.mean() / e.std() * len(e) ** .5, 1)
        print(f" slots {slots}: yearly {yearly(eq)} maxDD {100*(eq/eq.cummax()-1).min():.1f}%")
        for p, a, b in (("2021-23", exb[:"2023-12"], exs[:"2023-12"]), ("2024-26", exb["2024":], exs["2024":])):
            print(f"   {p}: vs B&H {100*a.mean():+.2f}%/mo (t {tt(a)}) | vs same-window {100*b.mean():+.2f}%/mo (t {tt(b)})")
    ov = np.mean([LEAD[r.t, sj[r.sym]] >= .9 for r in c.itertuples() if not np.isnan(LEAD[r.t, sj[r.sym]])])
    print(f" share of calls that were also Leaders (score top 10%) that day: {100*ov:.0f}%")
    c.to_pickle(sys.argv[1] + f"/g3pm_calls_stop{stop}.pkl")
