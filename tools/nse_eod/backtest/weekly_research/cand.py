"""Robustness of the chosen weekly rule: per-year, parameter sensitivity, portfolio sim."""
import sys
import numpy as np, pandas as pd
import bt
from bt import *   # noqa

pd.set_option("display.width", 250); pd.set_option("display.max_rows", 300)
LOW = last_of_week[:, None]
mkt_ma = lambda n: (mkt > pd.Series(mkt).rolling(n).mean().values)[:, None]
WHH52, WRV, WSMA = d(WHH[52]), d(WRVOL), d(WSMA30)
WDLV = d(pd.DataFrame(wagg(D["dlv"], "mean")).values)
WDLV20 = d(df(wagg(D["dlv"], "mean")).rolling(20, min_periods=15).mean().shift(1).values)

def sig(rv=1.5, mk=100, extra=None):
    s = ok & LOW & (W_C > WHH52) & (WRV >= rv)
    if mk:
        s &= mkt_ma(mk)
    if extra is not None:
        s &= extra
    return np.nan_to_num(s).astype(bool)

def run(s, tgt=3.0, hold=40, cap=.12):
    old = bt.simulate.__defaults__
    tr = simulate(s, 1, True, "barlow", (tgt, None, hold))
    tr = tr[~tr.open]
    return tr[tr.risk <= cap]

def line(tr):
    a, b = tr[tr.date < "2024-01-01"], tr[tr.date >= "2024-01-01"]
    sa, sb = summ(a), summ(b)
    return {"IS_n": sa.get("n"), "IS_avg%": sa.get("avg%"), "IS_PF": sa.get("PF"),
            "OOS_n": sb.get("n"), "OOS_avg%": sb.get("avg%"), "OOS_PF": sb.get("PF"), "OOS_win%": sb.get("win%"),
            "OOS_>=10%": sb.get(">=10%"), "OOS_hold": sb.get("hold")}

base = run(sig())
print("== chosen rule, by year ==")
base["yr"] = base.date.dt.year
print(pd.DataFrame({y: summ(g) for y, g in base.groupby("yr")}).T.to_string())

rows = []
for name, tr in [
    ("base: 52w, vol1.5, mkt100, 3R, 40d", base),
    ("target 2R", run(sig(), tgt=2.0)), ("target 2.5R", run(sig(), tgt=2.5)), ("target 4R", run(sig(), tgt=4.0)),
    ("hold 30d", run(sig(), hold=30)), ("hold 60d", run(sig(), hold=60)),
    ("vol 1.3x", run(sig(rv=1.3))), ("vol 2.0x", run(sig(rv=2.0))),
    ("mkt 50d", run(sig(mk=50))), ("mkt 200d", run(sig(mk=200))), ("no mkt filter", run(sig(mk=0))),
    ("risk cap 8%", run(sig(), cap=.08)), ("risk cap 10%", run(sig(), cap=.10)),
    ("+ above rising 30w", run(sig(extra=(W_C > WSMA) & (WSMA > d(WSMA30_4))))),
    ("+ RS top 30%", run(sig(extra=RS >= .7))),
    ("+ delivery% > own 20w avg", run(sig(extra=WDLV > WDLV20))),
]:
    rows.append({"variant": name, **line(tr)})
print(pd.DataFrame(rows).to_string(index=False))

# ---- portfolio: 1% of equity risked per call, max K open, notional cap 20% each ----
def portfolio(tr, risk_pct=.01, K=10, cap=.20):
    ev = tr.sort_values("date").reset_index(drop=True)
    exits = []   # (exit_date, pnl_frac_of_equity_at_entry, size)
    eq, curve, openp = 1.0, [], []
    di = {dt: i for i, dt in enumerate(dates)}
    for r in ev.itertuples():
        t = di[r.date]
        # close positions whose exit index < this entry
        still = []
        for x in openp:
            if x[0] <= t:
                eq += x[1]; curve.append((dates[x[0]], eq))
            else:
                still.append(x)
        openp = still
        if len(openp) >= K:
            continue
        size = min(risk_pct / r.risk, cap)
        gross = sum(x[2] for x in openp)
        size = min(size, max(0.0, 1.0 - gross))          # no leverage: gross exposure <= 100%
        if size <= 0:
            continue
        openp.append((t + r.hold, eq * size * r.ret, size))
    for x in sorted(openp):
        eq += x[1]; curve.append((dates[min(x[0], T - 1)], eq))
    c = pd.Series([v for _, v in curve], index=[d_ for d_, _ in curve]).sort_index()
    yr = c.groupby(c.index.year).last()
    yr = yr / pd.concat([pd.Series([1.0]), yr.iloc[:-1]]).values - 1
    dd = (c / c.cummax() - 1).min()
    return yr, dd, c

for K in (8, 12):
    yr, dd, c = portfolio(base, K=K)
    print(f"\nPortfolio (1% risk/call, max {K} open): yearly returns", (100 * yr).round(1).to_dict(),
          f"| max drawdown (closed-trade basis) {100*dd:.1f}% | final x{c.iloc[-1]:.2f}")
# benchmark: equal-weight liquid-universe index
mi = pd.Series(mkt, index=dates)
print("EW liquid-universe index yearly:", (100 * mi.groupby(mi.index.year).last().pct_change()).round(1).to_dict())
base.to_pickle(Path(sys.argv[1]) / "chosen_trades.pkl")
