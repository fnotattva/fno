import sys, json
import numpy as np, pandas as pd
from bt import *  # noqa
rows=[json.loads(l) for l in open(sys.argv[2])]
r=pd.DataFrame([x for x in rows if x.get("filled") and not x.get("ca_fwd") and x.get("fwd_n",0)>=3])
di={dt.date():i for i,dt in enumerate(dates)}; sj={s:j for j,s in enumerate(syms)}
WS=d(WSMA30); WS4=d(WSMA30_4); WH52=d(WHH[52])
# carry last completed week's values forward to every day (use only completed weeks: shift to next day)
ff=lambda a: pd.DataFrame(a).ffill().values
WS,WS4,WH52=ff(WS),ff(WS4),ff(WH52)
def ctx(x):
    t=di.get(pd.Timestamp(x.date).date()); j=sj.get(x.symbol)
    if t is None or j is None: return pd.Series({"wk_trend":None,"near52":None})
    side=1 if x.direction=="LONG" else -1
    up=C[t,j]>WS[t,j] and WS[t,j]>WS4[t,j]; dn=C[t,j]<WS[t,j] and WS[t,j]<WS4[t,j]
    al="with weekly trend" if (up if side>0 else dn) else ("against weekly trend" if (dn if side>0 else up) else "weekly trend flat/mixed")
    return pd.Series({"wk_trend":al,"near52":bool(C[t,j]>=.9*WH52[t,j]) if side>0 else None, "mkt":bool(MKT_UP[t]) if side>0 else bool(MKT_DN[t])})
r=pd.concat([r,r.apply(ctx,axis=1)],axis=1); r["yr"]=r.date.str[:4]
f=lambda g: pd.Series({"n":len(g),"avgR":round(g.R_t1.mean(),3),"win%":round(100*(g.R_t1>0).mean()),"pct/trade":round((g.R_t1*g.risk_pct).mean(),2)})
print("ALL", f(r).to_dict())
print(r.groupby(["wk_trend"]).apply(f).to_string())
print(r.groupby(["wk_trend","yr"]).apply(f).to_string())
print(r.groupby(["direction","mkt"]).apply(f).to_string())
print(r[r.direction=="LONG"].groupby("near52").apply(f).to_string())
