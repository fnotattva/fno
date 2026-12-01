"""Walk-forward multi-factor stock-ranking engine ("WF engine").

Every factor is computed with data up to the scan close and turned into a cross-sectional
percentile within the NIFTY-500 proxy. A model learns how factors map to the next H sessions'
excess return using ONLY earlier years (labels end >= H sessions before the test year starts:
purged), then scores every week-end of the test year. Test years 2022..2026 are all
out-of-sample. Models: ridge (linear) and gradient-boosted trees (interactions).
"""
import sys
import numpy as np, pandas as pd
from sklearn.linear_model import Ridge
from sklearn.ensemble import HistGradientBoostingRegressor
from features import *  # noqa

H = int(sys.argv[2]) if len(sys.argv) > 2 else 40
r = df(R1)
VOL60 = r.rolling(60, min_periods=50).std().values
MAX21 = r.rolling(21, min_periods=18).apply(lambda x: np.sort(x)[-5:].mean(), raw=True).values
POS252 = (r > 0).astype(float).where(r.notna()).rolling(252, min_periods=200).mean().values
NEG252 = (r < 0).astype(float).where(r.notna()).rolling(252, min_periods=200).mean().values
ID = np.sign(MOM_12_1) * (NEG252 - POS252)                     # information discreteness (lower = smoother)
MOM_3_1 = sh(C, 21) / sh(C, 63) - 1
DIST200 = C / SMA200 - 1
STACK = ((C > EMA20) & (EMA20 > EMA50) & (EMA50 > EMA200)).astype(float)
LOGVAL = np.log(np.where(val60 > 0, val60, np.nan))
DLVREL = DLV / DLV20
BO_GAIN = ((R1_RANK <= 20) & (C > HH[250])).astype(float)
FEATS = {"mom_12_1": MOM_12_1, "mom_6_1": MOM_6_1, "mom_3_1": MOM_3_1, "ret_1m": R21, "ret_1w": R5,
         "ret_1d": R1, "near_52w": NEAR52, "weekly_rsi": W_RSI, "daily_rsi": RSI, "vol60": VOL60,
         "max21": MAX21, "smooth_id": ID, "dist_sma200": DIST200, "ema_stack": STACK, "rvol20": RVOL,
         "vol5_50": VOL5_50, "delivery_rel": DLVREL, "size_logvalue": LOGVAL, "close_loc": CLOSE_LOC,
         "base20": BASE20, "breakout_gainer": BO_GAIN, "weekly_macd_pos": W_MACD_POS.astype(float),
         "macd_hist_atr": MHIST / ATR}
names = list(FEATS)
X = np.stack([xrank(FEATS[k]) - .5 for k in names], -1)           # T x N x F, NaN outside U500
raw_y, ex_y = FWD[H]
Y = df(np.where(U500, ex_y, np.nan)).rank(axis=1, pct=True).values - .5
we = np.where(low)[0]
years = pd.DatetimeIndex(dates).year.values

def samples(ts):
    xs, ys = [], []
    for t in ts:
        ok = U500[t] & ~np.isnan(X[t]).any(-1) & ~np.isnan(Y[t])
        xs.append(X[t, ok]); ys.append(Y[t, ok])
    return np.concatenate(xs), np.concatenate(ys)

PRED = {"ridge": np.full((T, N), np.nan), "gbm": np.full((T, N), np.nan)}
coefs = {}
for yr in range(2022, 2027):
    start = np.argmax(years == yr)
    train_t = [t for t in we if t + H < start and dates[t] >= pd.Timestamp("2021-01-01")]
    xtr, ytr = samples(train_t)
    ridge = Ridge(alpha=10.0).fit(xtr, ytr)
    gbm = HistGradientBoostingRegressor(max_depth=3, learning_rate=.05, max_iter=200, min_samples_leaf=200,
                                        l2_regularization=1.0, random_state=0).fit(xtr, ytr)
    coefs[yr] = dict(zip(names, np.round(ridge.coef_, 3)))
    for t in we[years[we] == yr]:
        ok = U500[t] & ~np.isnan(X[t]).any(-1)
        if ok.any():
            PRED["ridge"][t, ok] = ridge.predict(X[t, ok])
            PRED["gbm"][t, ok] = gbm.predict(X[t, ok])
    print(yr, "train samples", len(ytr), flush=True)

C_ = pd.DataFrame(coefs).T
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 30)
print("\nRidge weights by test year (positive = higher rank -> better future excess):")
print(C_.to_string())
for m in PRED:
    PRED[m] = df(PRED[m]).rank(axis=1, pct=True).values
    np.save(sys.argv[1] + f"/wf_{m}_h{H}.npy", PRED[m])

# information coefficient (rank correlation of score with future excess) per week, by year
for m in PRED:
    ics = []
    for t in we:
        ok = ~np.isnan(PRED[m][t]) & ~np.isnan(Y[t])
        if ok.sum() > 50:
            ics.append((years[t], pd.Series(PRED[m][t, ok]).corr(pd.Series(Y[t, ok]), method="spearman")))
    ic = pd.DataFrame(ics, columns=["yr", "ic"]).groupby("yr").ic.mean().round(3).to_dict()
    print(f"{m} weekly rank-IC by year (H={H}):", ic)
L3 = np.load(sys.argv[1] + "/score_r.npy")
ics = []
for t in we:
    ok = ~np.isnan(L3[t]) & ~np.isnan(Y[t]) & (years[t] >= 2022)
    if ok.sum() > 50:
        ics.append((years[t], pd.Series(L3[t, ok]).corr(pd.Series(Y[t, ok]), method="spearman")))
print(f"Leaders 3-factor score rank-IC by year (H={H}):", pd.DataFrame(ics, columns=["yr", "ic"]).groupby("yr").ic.mean().round(3).to_dict())
