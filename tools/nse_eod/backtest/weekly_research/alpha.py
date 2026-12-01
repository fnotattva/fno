import sys
import numpy as np, pandas as pd
from bt import dates, mkt, summ  # noqa
di = {d: i for i, d in enumerate(dates)}
for name in ("confirm_trades.pkl", "chosen_trades.pkl"):
    t = pd.read_pickle(sys.argv[1] + "/" + name).copy()
    i0 = t.date.map(di).values + 1                      # entry session
    i1 = np.minimum(i0 + t.hold.values - 1, len(mkt) - 1)
    t["mkt"] = mkt[i1] / mkt[i0 - 1] - 1               # EW liquid index, signal close -> exit close
    t["alpha"] = t.ret - t.mkt
    for per, g in (("2020-23", t[t.date < "2024-01-01"]), ("2024-26", t[t.date >= "2024-01-01"])):
        print(name, per, f"n={len(g)} avg={100*g.ret.mean():+.2f}% market_same_window={100*g.mkt.mean():+.2f}% "
              f"alpha={100*g.alpha.mean():+.2f}% (t={g.alpha.mean()/g.alpha.std()*len(g)**.5:.2f}) alpha_win={100*(g.alpha>0).mean():.0f}%")
