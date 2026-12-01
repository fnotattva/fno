import sys
import numpy as np, pandas as pd
import bt
from bt import *  # noqa
from cand import sig, line, portfolio, LOW, mkt_ma, WRV
pd.set_option("display.width", 250)

def confirm(base_sig, win=5, how="close"):
    conf = np.zeros_like(base_sig); G = np.full(C.shape, np.nan)
    for t, j in zip(*np.where(base_sig)):
        wh, wl = W_H[t, j], W_L[t, j]
        for k in range(t + 1, min(T - 1, t + 1 + win)):
            if C[k, j] < wl: break
            if (C[k, j] if how == "close" else H[k, j]) > wh:
                # production also skips when the stop is >12% below the confirmation close
                if (C[k, j] - (wl - .1 * ATR[k, j])) / C[k, j] <= .12:
                    conf[k, j] = True; G[k, j] = wl
                break
    return conf, G

def go(s, tgt=3.0, hold=40, cap=.12, win=5):
    conf, G = confirm(s, win)
    bt.GIVEN = G
    tr = bt.simulate(conf, 1, True, "given", (tgt, None, hold)); tr = tr[~tr.open]
    return tr[tr.risk <= cap]

base = go(sig())
base["yr"] = base.date.dt.year
print(pd.DataFrame({y: summ(g) for y, g in base.groupby("yr")}).T.to_string())
W20 = np.nan_to_num(ok & LOW & (W_C > d(WHH[20])) & (WRV >= 1.5) & (W_C > d(WSMA30)) & mkt_ma(100)).astype(bool)
rows = []
for name, tr in [("confirm 5d (chosen)", base), ("window 3d", go(sig(), win=3)), ("window 10d", go(sig(), win=10)),
                 ("target 2R", go(sig(), tgt=2.0)), ("target 4R", go(sig(), tgt=4.0)), ("hold 60d", go(sig(), hold=60)),
                 ("risk cap 10%", go(sig(), cap=.10)), ("no mkt filter", go(sig(mk=0))), ("vol 1.3x", go(sig(rv=1.3))),
                 ("20-week breakout instead of 52w", go(W20))]:
    rows.append({"variant": name, **line(tr)})
print(pd.DataFrame(rows).to_string(index=False))
for K in (6, 8, 12):
    yr, dd, c = portfolio(base, K=K)
    print(f"Portfolio 1% risk/call, max {K} open:", (100 * yr).round(1).to_dict(), f"maxDD {100*dd:.1f}% final x{c.iloc[-1]:.2f}")
base.to_pickle(sys.argv[1] + "/confirm_trades.pkl")
print("risk% median", round(100 * base.risk.median(), 1), "per month", round(len(base) / ((base.date.max() - base.date.min()).days / 30.4), 1))
hc = base.assign(ret=base.ret - .002)
print("Cost sensitivity (0.35% round trip instead of 0.15%):", {k: summ(g) for k, g in
      (("2020-23", hc[hc.date < "2024-01-01"]), ("2024-26", hc[hc.date >= "2024-01-01"]))})
