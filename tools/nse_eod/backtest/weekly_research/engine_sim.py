"""Engine v4 candidate: 'momentum leaders in a rising market', simulated as weekly calls.

At each week's last session: if the market filter is on, rank the universe by the leader
score (12-1 momentum, closeness to 52w high, weekly RSI; equal-weight percentile ranks),
skip stocks that were a top-20 daily gainer that day or are already held, and issue the
top K as calls. Entry next open. Exit variants below. Cost 0.15% round trip (+0.35% check).
Per-call stats and a daily mark-to-market portfolio (equal slots, no leverage).
"""
import sys
import numpy as np, pandas as pd
from features import *  # noqa

COST = .0015
SCORE_R = np.load(sys.argv[1] + "/score_r.npy")
SCORE_F = df(np.where(U200, (xrank(MOM_12_1, U200) + xrank(NEAR52, U200) + xrank(W_RSI, U200)) / 3, np.nan)).rank(axis=1, pct=True).values
week_end = np.where(low)[0]

def run(K=5, hold=40, exit_rule="time", univ="500", mkt_filter=True, skip_gainers=True, min_score=.9, score=None):
    sc, U = (SCORE_R, U500) if univ == "500" else (SCORE_F, U200)
    if score is not None:
        sc = score
    held_until = np.full(N, -1)
    calls = []
    for t in week_end:
        if t + 1 >= T or (mkt_filter and not MKT_UP[t, 0]):
            continue
        cand = np.where(U[t] & (sc[t] >= min_score) & (held_until < t) & ~np.isnan(O[min(t + 1, T - 1)]))[0]
        if skip_gainers:
            cand = cand[~(R1_RANK[t, cand] <= 20)]
        cand = cand[np.argsort(-sc[t, cand])][:K]
        for j in cand:
            e = t + 1; eo = O[e, j]; atr = ATR[t, j]
            stop = eo - 3 * atr if exit_rule in ("stop3atr", "stop3atr_ema50", "stop2.5_t3r") else -np.inf
            if exit_rule == "stop2.5_t3r":
                stop = eo - 2.5 * atr
            if exit_rule.startswith("pct"):
                stop = eo * (1 - float(exit_rule[3:]) / 100)
            tgt = eo + 3 * (eo - stop) if exit_rule == "stop2.5_t3r" else np.inf
            xd, px, flag = None, None, False
            last = min(T - 1, e + hold - 1)
            for k in range(e, last + 1):
                o, h, l, c = O[k, j], H[k, j], L[k, j], C[k, j]
                if np.isnan(c):
                    continue
                if BRK[k, j]:
                    xd, px = k, C[k - 1, j]; break
                if flag:
                    xd, px = k, o; break
                if k > e and o <= stop:
                    xd, px = k, o; break
                if l <= stop:
                    xd, px = k, stop; break
                if h >= tgt:
                    xd, px = k, (o if k > e and o >= tgt else tgt); break
                if exit_rule in ("ema50", "stop3atr_ema50") and c < EMA50[k, j]:
                    flag = True
                if exit_rule == "rotate" and low[k] and k > e and not (sc[k, j] >= .7):
                    flag = True
            if xd is None:
                if last >= T - 1 and last - e + 1 < hold:
                    continue                                     # still open at data end
                xd = last
                while np.isnan(C[xd, j]) and xd > e:
                    xd -= 1
                px = C[xd, j]
            mret = mkt[xd] / mkt[t] - 1
            calls.append((dates[t], syms[j], e, xd, eo, px, px / eo - 1 - COST, mret))
            held_until[j] = xd
    c = pd.DataFrame(calls, columns=["date", "sym", "e", "x", "entry", "exit", "ret", "mkt"])
    c["excess"] = c.ret - c.mkt
    c["hold"] = c.x - c.e + 1
    return c

def portfolio(c, slots):
    """Daily mark-to-market, each call gets 1/slots of capital at entry (no compounding inside)."""
    pnl = np.zeros(T)
    for r in c.itertuples():
        j = list(syms).index(r.sym) if False else None
    sj = {s: i for i, s in enumerate(syms)}
    for r in c.itertuples():
        j = sj[r.sym]
        path = C[r.e:r.x + 1, j]
        prev = np.r_[r.entry, path[:-1]]
        d = (np.where(np.isnan(path), prev, path) - prev) / r.entry
        d[-1] += (r.exit - (path[-1] if not np.isnan(path[-1]) else prev[-1])) / r.entry
        pnl[r.e:r.x + 1] += np.nan_to_num(d) / slots
        pnl[r.e] -= COST / 2 / slots; pnl[r.x] -= COST / 2 / slots
    eq = pd.Series(np.cumprod(1 + pnl), index=dates)
    return eq

def stats(c):
    s = {}
    for per, g in (("2020-23", c[c.date < "2024-01-01"]), ("2024-26", c[c.date >= "2024-01-01"])):
        s[per] = {"calls": len(g), "per_month": round(len(g) / (12 * (3.4 if per == "2020-23" else 2.9)), 1),
                  "win%": round(100 * (g.ret > 0).mean()), "avg%": round(100 * g.ret.mean(), 2),
                  "median%": round(100 * g.ret.median(), 2), ">=5%": round(100 * (g.ret >= .05).mean()),
                  ">=10%": round(100 * (g.ret >= .10).mean()), "<=-10%": round(100 * (g.ret <= -.10).mean()),
                  "excess%": round(100 * g.excess.mean(), 2),
                  "t_excess": round(g.excess.mean() / g.excess.std() * np.sqrt(len(g) / max(1, g.hold.mean() / 5)), 1),
                  "hold": round(g.hold.mean(), 1)}
    return s

if __name__ == "__main__":
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 200)
    rows = []
    configs = [dict(K=5, hold=20), dict(K=5, hold=40), dict(K=10, hold=40), dict(K=5, hold=60),
               dict(K=5, hold=40, exit_rule="stop3atr"), dict(K=5, hold=40, exit_rule="ema50"),
               dict(K=5, hold=40, exit_rule="stop3atr_ema50"), dict(K=5, hold=40, exit_rule="stop2.5_t3r"),
               dict(K=5, hold=60, exit_rule="rotate"),
               dict(K=5, hold=40, mkt_filter=False), dict(K=5, hold=40, skip_gainers=False),
               dict(K=5, hold=40, univ="FNO"), dict(K=5, hold=40, univ="FNO", exit_rule="stop3atr")]
    keep = {}
    for cfg in configs:
        c = run(**cfg)
        name = ", ".join(f"{k}={v}" for k, v in cfg.items())
        keep[name] = c
        s = stats(c)
        rows.append({"config": name, **{f"{p} {k}": v for p in s for k, v in s[p].items()
                                         if k in ("calls", "win%", "avg%", "median%", ">=10%", "<=-10%", "excess%", "t_excess", "hold")}})
    R = pd.DataFrame(rows)
    print(R.to_string(index=False))
    pd.to_pickle(keep, sys.argv[1] + "/engine_calls.pkl")
    # portfolio for the main configs vs equal-weight market
    mk = pd.Series(mkt, index=dates)
    print("\nYearly returns (portfolio, equal slots, no leverage, 0.15% cost) vs equal-weight top-200 market:")
    for name, slots in (("K=5, hold=40", 40), ("K=5, hold=40, exit_rule=stop3atr", 40), ("K=5, hold=40, univ=FNO", 40),
                        ("K=5, hold=60, exit_rule=rotate", 60), ("K=10, hold=40", 80)):
        eq = portfolio(keep[name], slots)
        yr = eq.groupby(eq.index.year).last().pct_change()
        yr.iloc[0] = eq.groupby(eq.index.year).last().iloc[0] - 1
        dd = (eq / eq.cummax() - 1).min()
        print(f"{name:36s}", {int(k): round(100 * v, 1) for k, v in yr.items()}, f"maxDD {100*dd:.1f}%  CAGR {100*(eq.iloc[-1]**(252/len(eq))-1):.1f}%")
    my = mk.groupby(mk.index.year).last().pct_change()
    mdd = (mk / mk.cummax() - 1).min()
    print(f"{'market (EW top-200)':36s}", {int(k): round(100 * v, 1) for k, v in my.dropna().items()}, f"maxDD {100*mdd:.1f}%  CAGR {100*(mk.iloc[-1]**(252/len(mk))-1):.1f}%")
