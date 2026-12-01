"""3 PM breakout-gainer list: rule and exit tests.

Signal on day t (close = 3 PM proxy): within the 500 most liquid stocks (ex-ETF), a top-20
1-day gainer whose close is above the prior 250-session high. Entry at C[t]. Exits checked
from day t+1 on daily bars: stop-first, gap through stop exits at the open, target filled at
the level (or open if gapped over), otherwise exit at the close of holding session `hold`.
Cost 0.35% round trip. Choose on 2020-23; check 2024-26.
"""
import sys
import numpy as np, pandas as pd
from features import *  # noqa

COST = .0035
r5 = np.where(sh(U500.astype(float)) == 1, np.clip(R1, -.5, .5), np.nan)
IDX = np.nancumprod(1 + np.nan_to_num(np.nanmean(r5, 1)))
base = (R1_RANK <= 20) & (C > HH[250]) & U500
at_high = np.isclose(C, H, rtol=0, atol=1e-9)          # closed exactly at the day high (possible circuit)

def signals(variant):
    m = base.copy()
    if "nocirc" in variant: m &= ~at_high
    if "le10" in variant: m &= R1 <= .10
    if "mkt" in variant: m &= MKT_UP
    return np.nan_to_num(m).astype(bool)

def sim(sig, hold=20, stop=None, target_r=None):
    rows = []
    for j in range(N):
        nxt = 0
        for t in np.where(sig[:, j])[0]:
            if t < nxt or t + 1 >= T:
                continue
            e = C[t, j]
            if stop is None:
                sl = -np.inf
            elif stop == "daylow":
                sl = L[t, j] - .1 * ATR[t, j]
            else:
                sl = e * (1 - stop)
            risk = e - sl
            tg = e + target_r * risk if (target_r and np.isfinite(risk)) else np.inf
            x, px = None, None
            last = min(T - 1, t + hold)
            for k in range(t + 1, last + 1):
                o, h, l, c = O[k, j], H[k, j], L[k, j], C[k, j]
                if np.isnan(c):
                    continue
                if BRK[k, j]:
                    x, px = k, C[k - 1, j]; break
                if o <= sl:
                    x, px = k, o; break
                if l <= sl:
                    x, px = k, sl; break
                if h >= tg:
                    x, px = k, max(o, tg); break
            if x is None:
                if t + hold > T - 1:
                    continue                                  # still open at data end
                x = last
                while np.isnan(C[x, j]):
                    x -= 1
                px = C[x, j]
            ret = px / e - 1 - COST
            rows.append((dates[t], syms[j], t, x, ret, IDX[x] / IDX[t] - 1, R1[t, j]))
            nxt = x + 1
    c = pd.DataFrame(rows, columns=["date", "sym", "t", "x", "ret", "mkt", "move"])
    c["excess"] = c.ret - c.mkt
    c["hold"] = c.x - c.t
    return c

def summ(g):
    if not len(g):
        return {}
    gp, gl = g.ret[g.ret > 0].sum(), -g.ret[g.ret <= 0].sum()
    return {"n": len(g), "win%": round(100 * (g.ret > 0).mean()), "avg%": round(100 * g.ret.mean(), 2),
            "med%": round(100 * g.ret.median(), 2), "PF": round(gp / gl, 2) if gl else None,
            ">=10%": round(100 * (g.ret >= .1).mean()), "<=-10%": round(100 * (g.ret <= -.1).mean()),
            "excess%": round(100 * g.excess.mean(), 2), "hold": round(g.hold.mean(), 1)}

if __name__ == "__main__":
    pd.set_option("display.width", 300); pd.set_option("display.max_rows", 200)
    grid = []
    for var in ("all", "nocirc", "nocirc+le10", "nocirc+mkt", "nocirc+le10+mkt"):
        s = signals(var)
        for hold in (5, 10, 20, 40):
            for stop, tr in ((None, None), (.08, None), (.12, None), ("daylow", None), ("daylow", 2), ("daylow", 3), (.08, 3)):
                c = sim(s, hold, stop, tr)
                a, b = summ(c[c.date < "2024-01-01"]), summ(c[c.date >= "2024-01-01"])
                grid.append({"variant": var, "hold": hold, "stop": stop, "target_R": tr,
                             **{f"IS {k}": v for k, v in a.items() if k in ("n", "win%", "avg%", "PF", "excess%")},
                             **{f"OOS {k}": v for k, v in b.items() if k in ("n", "win%", "avg%", "med%", "PF", ">=10%", "<=-10%", "excess%", "hold")}})
        print(var, flush=True)
    G = pd.DataFrame(grid)
    G.to_csv(sys.argv[1] + "/gainers3pm_grid.csv", index=False)
    print(G.sort_values("IS excess%", ascending=False).head(25).to_string(index=False))
    print("\nIn-sample rank vs out-of-sample (Spearman):", round(G["IS excess%"].corr(G["OOS excess%"], method="spearman"), 2))
