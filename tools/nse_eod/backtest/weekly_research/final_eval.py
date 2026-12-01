"""Final, audited evaluation of the leader engine (ETFs excluded, cash-limited portfolio, fair benchmarks)."""
import sys
import numpy as np, pandas as pd
from engine_sim import *  # noqa
pd.set_option("display.width", 250)
SC3 = df(np.where(U500, (xrank(MOM_12_1) + xrank(NEAR52) + xrank(W_RSI)) / 3, np.nan)).rank(axis=1, pct=True).values
SC2 = df(np.where(U500, (xrank(MOM_12_1) + xrank(NEAR52)) / 2, np.nan)).rank(axis=1, pct=True).values
r5 = np.where(sh(U500.astype(float)) == 1, np.clip(R1, -.5, .5), np.nan)
IDX = np.nancumprod(1 + np.nan_to_num(np.nanmean(r5, 1)))           # EW top-500 stocks (ex-ETF)
sj = {s: i for i, s in enumerate(syms)}

def port(c, slots, cost, shadow=False):
    """Cash-limited daily MTM: a call is taken only if an empty slot exists at entry.
    shadow=True replaces each taken call by the EW top-500 index over the same window."""
    pnl = np.zeros(T); open_until = []; taken = []
    for r in c.sort_values(["date", "e"]).itertuples():
        open_until = [x for x in open_until if x >= r.e]
        if len(open_until) >= slots:
            continue
        open_until.append(r.x); taken.append(r)
        if shadow:
            seg = IDX[r.e - 1:r.x + 1]
            d = np.diff(seg) / seg[0]
            pnl[r.e:r.x + 1] += d / slots
        else:
            path = C[r.e:r.x + 1, sj[r.sym]]
            prev = np.r_[r.entry, path[:-1]]
            pathf = pd.Series(path).ffill().fillna(r.entry).values
            prevf = np.r_[r.entry, pathf[:-1]]
            d = (pathf - prevf) / r.entry
            d[-1] += (r.exit - pathf[-1]) / r.entry
            pnl[r.e:r.x + 1] += d / slots
        pnl[r.e] -= cost / 2 / slots; pnl[r.x] -= cost / 2 / slots
    return pd.Series(np.cumprod(1 + pnl), index=dates), len(taken)

def yearly(eq):
    y = eq.groupby(eq.index.year).last(); y = y / y.shift(1).fillna(1) - 1
    return {int(k): round(100 * v, 1) for k, v in y.items() if k >= 2021}

bh = pd.Series(IDX, index=dates)
print("EW top-500 stocks buy&hold:", yearly(bh), f"maxDD {100*(bh/bh.cummax()-1).min():.1f}%")
for sname, sc in (("3-factor score (chosen)", SC3), ("momentum + 52w only", SC2)):
    for stop in ("time", "pct20"):
        c = run(K=10, hold=40, exit_rule=stop, score=sc)
        for cost in (.0015, .0035):
            cc = c.assign(ret=c.ret + COST - cost)
            per = {p: g for p, g in (("2021-23", cc[cc.date < "2024-01-01"]), ("2024-26", cc[cc.date >= "2024-01-01"]))}
            eq, n = port(c, 80, cost); sh_eq, _ = port(c, 80, cost, shadow=True)
            m = eq.resample("ME").last().pct_change()
            out = []
            for bname, b in (("vs buy&hold", bh), ("vs same-window index", sh_eq)):
                ex = (m - b.resample("ME").last().pct_change()).dropna()["2021-02":]
                for p, e in (("21-23", ex[:"2023-12"]), ("24-26", ex["2024-01":])):
                    out.append(f"{bname} {p}: {100*e.mean():+.2f}%/mo (t {e.mean()/e.std()*len(e)**.5:.1f})")
            print(f"\n== {sname} | {'no stop' if stop=='time' else '20% stop'} | cost {100*cost:.2f}% ==")
            for p, g in per.items():
                print(f"  per call {p}: n={len(g)} win={100*(g.ret>0).mean():.0f}% avg={100*g.ret.mean():+.2f}% median={100*g.ret.median():+.2f}% "
                      f">=10%={100*(g.ret>=.1).mean():.0f}% <=-10%={100*(g.ret<=-.1).mean():.0f}%")
            print("  portfolio (80 slots, cash-limited):", yearly(eq), f"maxDD {100*(eq/eq.cummax()-1).min():.1f}%  calls taken {n}/{len(c)}")
            print("  " + " | ".join(out))
