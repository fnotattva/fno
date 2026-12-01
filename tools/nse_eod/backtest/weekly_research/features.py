"""Indicator library on the adjusted wide panel (wide.pkl), NIFTY-500-like universe.

Everything at row t uses data up to and including session t's close only.
Weekly values are those of the last COMPLETED ISO week, carried forward.
"""
import sys, pickle
from pathlib import Path
import numpy as np, pandas as pd

D = pickle.load(open(Path(sys.argv[1]) / "wide.pkl", "rb"))
dates, syms = D["dates"], D["syms"]
O, H, L, C, V = (D[k] for k in ["o", "h", "l", "c", "vol"])
VAL, DLV, BRK, EXCL = D["val"], D["dlv"], D["breaks"], D["excl"]
T, N = C.shape
df = pd.DataFrame
sh = lambda a, n=1: df(a).shift(n).values

# ---- universe: top 500 by 60-session traded value, raw price >= 50, >= 160 sessions listed
val60 = df(VAL).rolling(60, min_periods=40).mean().values
rank = df(val60).rank(axis=1, ascending=False).values
listed = np.cumsum(~np.isnan(C), 0)
# ETFs / index & commodity funds are not stocks (ISIN 'INF...'; list built from UDiFF CM files)
_etf_file = Path(sys.argv[1]) / "etf_symbols.txt"
ETF = set(_etf_file.read_text().split()) if _etf_file.exists() else set()
IS_STOCK = ~np.isin(np.asarray(syms), list(ETF))[None, :]
val60 = np.where(IS_STOCK, val60, np.nan)
rank = df(val60).rank(axis=1, ascending=False).values
U500 = (rank <= 500) & (listed >= 160) & ~EXCL & ~np.isnan(C)
U200 = U500 & (rank <= 200)

# ---- daily indicators
Cp = df(C).ffill().shift(1).values
TR = np.fmax(H - L, np.fmax(np.abs(H - Cp), np.abs(L - Cp)))
ATR = df(TR).ewm(alpha=1 / 14, min_periods=14, ignore_na=True).mean().values
ema = lambda a, n: df(a).ewm(span=n, min_periods=n, ignore_na=True).mean().values
sma = lambda a, n: df(a).rolling(n, min_periods=int(n * .9)).mean().values
EMA20, EMA50, EMA200 = ema(C, 20), ema(C, 50), ema(C, 200)
SMA50, SMA200 = sma(C, 50), sma(C, 200)
def rsi(a, n=14):
    d = df(a).diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, min_periods=n, ignore_na=True).mean()
    dn = (-d).clip(lower=0).ewm(alpha=1 / n, min_periods=n, ignore_na=True).mean()
    return (100 - 100 / (1 + up / dn)).values
RSI = rsi(C)
MACD = ema(C, 12) - ema(C, 26)
MSIG = df(MACD).ewm(span=9, min_periods=9, ignore_na=True).mean().values
MHIST = MACD - MSIG
HH = {n: df(H).rolling(n, min_periods=int(n * .9)).max().shift(1).values for n in (20, 55, 250)}
LL = {n: df(L).rolling(n, min_periods=int(n * .9)).min().shift(1).values for n in (20, 60)}
HH60 = df(H).rolling(60, min_periods=54).max().values
LL60 = LL[60]
VAVG20 = df(V).rolling(20, min_periods=15).mean().shift(1).values
VAVG50 = df(V).rolling(50, min_periods=40).mean().shift(1).values
RVOL = V / VAVG20
VOL5_50 = df(V).rolling(5).mean().values / VAVG50
DLV20 = df(DLV).rolling(20, min_periods=15).mean().shift(1).values
R1 = C / Cp - 1
R5 = C / sh(C, 5) - 1
R21 = C / sh(C, 21) - 1
MOM_12_1 = sh(C, 21) / sh(C, 252) - 1
MOM_6_1 = sh(C, 21) / sh(C, 126) - 1
CLOSE_LOC = (C - L) / (H - L)
BASE20 = (HH[20] - LL[20]) / C                             # prior 20-session range as % of close

# ---- weekly (completed weeks only, forward filled)
wk = pd.Series(dates).dt.strftime("%G-%V").values
low = np.r_[wk[1:] != wk[:-1], True]
wid = np.cumsum(np.r_[True, wk[1:] != wk[:-1]]) - 1
g = lambda a, how: getattr(df(a).groupby(wid), how)().values
WC, WH, WL, WV = g(C, "last"), g(H, "max"), g(L, "min"), g(V, "sum")
WMACD = df(WC).ewm(span=12, min_periods=12).mean().values - df(WC).ewm(span=26, min_periods=26).mean().values
WMSIG = df(WMACD).ewm(span=9, min_periods=9).mean().values
WRSI = rsi(WC)
WSMA30 = df(WC).rolling(30, min_periods=28).mean().values
WEMA10 = df(WC).ewm(span=10, min_periods=10).mean().values
WHH8 = df(WH).rolling(8).max().shift(1).values
WLL8 = df(WL).rolling(8).min().shift(1).values
WHH52 = df(WH).rolling(52, min_periods=46).max().shift(1).values
WRV = WV / df(WV).rolling(10, min_periods=8).mean().shift(1).values
def wk2d(a):
    out = np.full((T, N), np.nan); idx = np.where(low)[0]
    out[idx] = a[wid[idx]]
    return df(out).ffill().values
def wkev(a):                                              # weekly EVENT only on the week's last session
    out = np.zeros((T, N), bool); idx = np.where(low)[0]
    out[idx] = np.nan_to_num(a[wid[idx]]).astype(bool)
    return out
W_MACD_POS = wk2d((WMACD > WMSIG).astype(float)) == 1
W_MACD_X = wkev((WMACD > WMSIG) & (df(WMACD).shift(1).values <= df(WMSIG).shift(1).values))
W_RSI = wk2d(WRSI)
W_UP = wk2d(((WC > WSMA30) & (WSMA30 > df(WSMA30).shift(4).values)).astype(float)) == 1
W_BASE_BO = wkev((WC > WHH8) & ((WHH8 - WLL8) / WC <= .15) & (WRV >= 1.5))
W_52_BO = wkev((WC > WHH52) & (WRV >= 1.5))
W_ABOVE_EMA10 = wk2d((WC > WEMA10).astype(float)) == 1

# ---- market (equal-weight top-200) and regime
r1 = np.where(sh(U200.astype(float)) == 1, np.clip(R1, -.5, .5), np.nan)
mkt = np.nancumprod(1 + np.nan_to_num(np.nanmean(r1, 1)))
MKT_UP = (mkt > pd.Series(mkt).rolling(100).mean().values)[:, None]

# ---- cross-sectional ranks within universe
def xrank(a, u=U500):
    return df(np.where(u, a, np.nan)).rank(axis=1, pct=True).values
R1_RANK = df(np.where(U500, R1, np.nan)).rank(axis=1, ascending=False).values   # 1 = top gainer
R5_RANK = df(np.where(U500, R5, np.nan)).rank(axis=1, ascending=False).values
MOM_RANK = xrank(MOM_12_1)
MOM6_RANK = xrank(MOM_6_1)
NEAR52 = C / HH[250]

# ---- forward returns from the next open, excess vs universe average
def fwd(h):
    ent = sh(O, -1)
    ex = sh(C, -h)
    r = ex / ent - 1
    brk = df(BRK.astype(float)).rolling(h, min_periods=1).max().shift(-h).values == 1
    r = np.where(brk, np.nan, r)
    r = np.where(U500, r, np.nan)
    m = np.nanmean(r, 1, keepdims=True)
    return r, r - m
FWD = {h: fwd(h) for h in (5, 10, 20, 40)}
