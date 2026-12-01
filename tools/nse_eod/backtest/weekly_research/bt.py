"""Daily vs weekly positional setups on NSE liquid (F&O-like) stocks, 2020-2026.

No lookahead: every signal uses data up to the signal session's close; entry is
the NEXT session's open; stops/targets are checked on later bars with the
stop-first rule; trailing levels computed at a close apply from the next session;
close-based exits execute at the next open. Cost 0.15% round trip.
"""
import sys, pickle
from pathlib import Path
import numpy as np, pandas as pd

COST = 0.0015
D = pickle.load(open(Path(sys.argv[1]) / "wide.pkl", "rb"))
dates, syms = D["dates"], D["syms"]
O, H, L, C, V = (D[k] for k in ["o", "h", "l", "c", "vol"])
U, BRK = D["univ"], D["breaks"]
T, N = C.shape
df = lambda a: pd.DataFrame(a)

# ---------------- daily indicators ----------------
Cp = df(C).ffill().shift(1).values
TR = np.fmax(H - L, np.fmax(np.abs(H - Cp), np.abs(L - Cp)))
ATR = df(TR).ewm(alpha=1 / 14, min_periods=14, ignore_na=True).mean().values
EMA20 = df(C).ewm(span=20, min_periods=20, ignore_na=True).mean().values
EMA50 = df(C).ewm(span=50, min_periods=50, ignore_na=True).mean().values
SMA150 = df(C).rolling(150, min_periods=140).mean().values
SMA150_20 = df(SMA150).shift(20).values
HH = {n: df(H).rolling(n, min_periods=int(n * .9)).max().shift(1).values for n in (20, 55, 250)}
LL = {n: df(L).rolling(n, min_periods=int(n * .9)).min().shift(1).values for n in (20, 55)}
RVOL = V / df(V).rolling(20, min_periods=15).mean().shift(1).values
RET126 = C / df(C).shift(126).values - 1
RS = df(np.where(U, RET126, np.nan)).rank(axis=1, pct=True).values      # cross-sectional pct
MAT = (EMA20 - EMA50) / ATR                                              # engine trend maturity
# equal-weight market (universe) index and regime
r1 = np.where(np.vstack([np.zeros((1, N), bool), U[:-1]]), C / Cp - 1, np.nan)
mkt = np.nancumprod(1 + np.nan_to_num(np.nanmean(np.clip(r1, -.5, .5), 1)))
MKT_UP = mkt > pd.Series(mkt).rolling(100).mean().values
MKT_DN = mkt < pd.Series(mkt).rolling(100).mean().values

# ---------------- weekly bars (signal on week's last session) ----------------
wk = pd.Series(dates).dt.strftime("%G-%V").values
last_of_week = np.r_[wk[1:] != wk[:-1], True]
wid = np.cumsum(np.r_[True, wk[1:] != wk[:-1]]) - 1
nW = wid[-1] + 1
def wagg(a, how):
    g = df(a).groupby(wid)
    return getattr(g, how)().values
WH, WL, WC, WV = wagg(H, "max"), wagg(L, "min"), wagg(C, "last"), wagg(V, "sum")
WV = np.where(WV == 0, np.nan, WV)
WSMA30 = df(WC).rolling(30, min_periods=28).mean().values
WSMA30_4 = df(WSMA30).shift(4).values
WHH = {n: df(WH).rolling(n, min_periods=int(n * .9)).max().shift(1).values for n in (20, 52)}
WLL20 = df(WL).rolling(20, min_periods=18).min().shift(1).values
WRVOL = WV / df(WV).rolling(10, min_periods=8).mean().shift(1).values
WBASE = (df(WH).rolling(8).max().shift(1).values - df(WL).rolling(8).min().shift(1).values) / WC
def to_daily(wa):
    out = np.full((T, N), np.nan); idx = np.where(last_of_week)[0]
    out[idx] = wa[wid[idx]]; return out
d = lambda wa: to_daily(wa)
W_C, W_H, W_L = d(WC), d(WH), d(WL)

ok = U & ~np.isnan(ATR) & (ATR > 0)
up_trend150 = (C > SMA150) & (SMA150 > SMA150_20)

SIG = {
  # current engine-like daily breakout (swing)
  "D_engine_L": ok & (C > HH[20]) & (RVOL >= 2) & (C > EMA20) & (MAT < 1.2),
  "D_engine_S": ok & (C < LL[20]) & (RVOL >= 2) & (C < EMA20) & (MAT > -1.2),
  # daily breakout inside a weekly-scale uptrend (30-week ~ 150-day SMA rising)
  "D_trend_L": ok & (C > HH[20]) & (RVOL >= 2) & up_trend150 & (C >= .85 * HH[250]),
  "D_trend_RS_L": ok & (C > HH[20]) & (RVOL >= 2) & up_trend150 & (RS >= .7),
  "D_55_L": ok & (C > HH[55]) & (RVOL >= 1.5) & up_trend150,
  # weekly breakouts
  "W_20_L": ok & last_of_week[:, None] & (W_C > d(WHH[20])) & (d(WRVOL) >= 1.5) & (W_C > d(WSMA30)) & (d(WSMA30) > d(WSMA30_4)),
  "W_52_L": ok & last_of_week[:, None] & (W_C > d(WHH[52])) & (d(WRVOL) >= 1.5),
  "W_20_RS_L": ok & last_of_week[:, None] & (W_C > d(WHH[20])) & (d(WRVOL) >= 1.5) & (W_C > d(WSMA30)) & (RS >= .7),
  "W_base_L": ok & last_of_week[:, None] & (W_C > d(WHH[20])) & (d(WRVOL) >= 1.5) & (W_C > d(WSMA30)) & (d(WBASE) <= .18),
  "W_20_S": ok & last_of_week[:, None] & (W_C < d(WLL20)) & (d(WRVOL) >= 1.5) & (W_C < d(WSMA30)) & (d(WSMA30) < d(WSMA30_4)),
}
SIG = {k: np.nan_to_num(v).astype(bool) for k, v in SIG.items()}
for k in list(SIG):
    if k.endswith("_L"):
        SIG[k + "+mkt"] = SIG[k] & MKT_UP[:, None]
    else:
        SIG[k + "+mkt"] = SIG[k] & MKT_DN[:, None]

EXITS = {   # name: (target_R, trail, maxhold)
  "T1.2R_10d": (1.2, None, 10),
  "T2R_40d": (2.0, None, 40),
  "T3R_40d": (3.0, None, 40),
  "chand3ATR_40d": (None, "chand", 40),
  "ema20close_40d": (None, "ema20", 40),
  "don10_40d": (None, "don10", 40),
  "half2R+chand_40d": ("half2", "chand", 40),
  "chand3ATR_60d": (None, "chand", 60),
}
STOPS = ("atr2", "barlow")
GIVEN = None


def simulate(sig, side, weekly, stop_rule, exit_def):
    tgtR, trail, maxhold = exit_def
    rows = []
    for j in range(N):
        ts = np.where(sig[:, j])[0]
        nxt = 0
        for t in ts:
            if t < nxt or t + 1 >= T:
                continue
            e = t + 1
            eo = O[e, j]
            if np.isnan(eo):
                continue
            atr = ATR[t, j]
            if side * (eo - C[t, j]) > 1.0 * atr:        # don't chase gaps > 1 ATR
                continue
            if stop_rule == "atr2":
                stop = eo - side * 2 * atr
            elif stop_rule == "given":
                stop = GIVEN[t, j] - side * .1 * atr
            else:  # below breakout bar (week for weekly) extreme
                ext = (W_L[t, j] if side > 0 else W_H[t, j]) if weekly else (L[t, j] if side > 0 else H[t, j])
                stop = ext - side * .1 * atr
            risk = side * (eo - stop)
            if not (.015 * eo <= risk <= .12 * eo):
                continue
            tgt = eo + side * tgtR * risk if isinstance(tgtR, float) else None
            half = eo + side * 2 * risk if tgtR == "half2" else None
            pos, pnl, k, xd, hc = 1.0, 0.0, e, None, eo
            exit_next_open = False
            hc_last = eo
            still_open = False
            mfe = 0.0
            for k in range(e, min(T, e + maxhold)):
                o, hi, lo, cl = O[k, j], H[k, j], L[k, j], C[k, j]
                if np.isnan(cl):
                    continue
                if BRK[k, j]:                              # unmatched corporate gap: exit at last close
                    pnl += pos * side * (hc_last / eo - 1); pos = 0; xd = k; break
                if exit_next_open:
                    pnl += pos * side * (o / eo - 1); pos = 0; xd = k; break
                fav = hi if side > 0 else lo
                adv = lo if side > 0 else hi
                if k > e and side * (o - stop) <= 0:
                    pnl += pos * side * (o / eo - 1); pos = 0; xd = k; break
                if side * (adv - stop) <= 0:
                    pnl += pos * side * (stop / eo - 1); pos = 0; xd = k; break
                mfe = max(mfe, side * (fav / eo - 1))
                if half is not None and pos == 1.0 and side * (fav - half) >= 0:
                    px = o if (k > e and side * (o - half) >= 0) else half
                    pnl += .5 * side * (px / eo - 1); pos = .5
                    stop = eo + side * COST * eo if side * (stop - eo) < 0 else stop
                if tgt is not None and side * (fav - tgt) >= 0:
                    px = o if (k > e and side * (o - tgt) >= 0) else tgt
                    pnl += pos * side * (px / eo - 1); pos = 0; xd = k; break
                hc_last = cl
                hc = max(hc, cl) if side > 0 else min(hc, cl)
                # EOD updates (apply from next session)
                if trail == "chand" and (tgtR is None or pos < 1.0):
                    stop = max(stop, hc - 3 * ATR[k, j]) if side > 0 else min(stop, hc + 3 * ATR[k, j])
                elif trail == "don10":
                    lv = np.nanmin(L[max(e, k - 9):k + 1, j]) if side > 0 else np.nanmax(H[max(e, k - 9):k + 1, j])
                    stop = max(stop, lv) if side > 0 else min(stop, lv)
                elif trail == "ema20" and side * (cl - EMA20[k, j]) < 0:
                    exit_next_open = True
            else:
                pass
            if pos > 0:
                if xd is None:
                    last = k
                    still_open = (k == T - 1) and (k - e + 1 < maxhold)
                    pnl += pos * side * (C[last, j] / eo - 1) if not np.isnan(C[last, j]) else pos * side * (hc_last / eo - 1)
                    xd = last
                else:
                    pnl += pos * side * (C[xd, j] / eo - 1)
            ret = pnl - COST
            rows.append((dates[t], syms[j], side, ret, ret / (risk / eo), xd - e + 1, mfe, risk / eo, RVOL[t, j], RS[t, j], still_open))
            nxt = xd + 1
    return pd.DataFrame(rows, columns=["date", "sym", "side", "ret", "R", "hold", "mfe", "risk", "rvol", "rs", "open"])


def summ(t):
    if len(t) == 0:
        return {}
    yrs = (t.date.max() - t.date.min()).days / 365.25 or 1
    g, b = t.ret[t.ret > 0].sum(), -t.ret[t.ret <= 0].sum()
    return {"n": len(t), "per_mo": round(len(t) / yrs / 12, 1), "win%": round(100 * (t.ret > 0).mean()),
            "avg%": round(100 * t.ret.mean(), 2), "med%": round(100 * t.ret.median(), 2),
            "avgR": round(t.R.mean(), 2), "hold": round(t.hold.mean(), 1),
            ">=5%": round(100 * (t.ret >= .05).mean()), ">=10%": round(100 * (t.ret >= .10).mean()),
            "PF": round(g / b, 2) if b else None, "risk%": round(100 * t.risk.median(), 1),
            "%/20d": round(100 * t.ret.sum() / t.hold.sum() * 20, 2)}


if __name__ == "__main__":
    out = Path(sys.argv[1]) / "trades"; out.mkdir(exist_ok=True)
    res = []
    for name, sig in SIG.items():
        side = -1 if "_S" in name else 1
        weekly = name.startswith("W")
        for st in STOPS:
            for en, ed in EXITS.items():
                tr = simulate(sig, side, weekly, st, ed)
                tr = tr[~tr.open]
                tr.to_pickle(out / f"{name}__{st}__{en}.pkl")
                for per, m in (("IS 2020-23", tr.date < "2024-01-01"), ("OOS 2024-26", tr.date >= "2024-01-01")):
                    res.append({"setup": name, "stop": st, "exit": en, "period": per, **summ(tr[m])})
        print(name, flush=True)
    R = pd.DataFrame(res)
    R.to_csv(Path(sys.argv[1]) / "grid.csv", index=False)
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 500)
    print(R.to_string())
