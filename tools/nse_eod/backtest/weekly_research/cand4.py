import sys
import numpy as np, pandas as pd
import bt
from bt import *  # noqa
from cand import sig, line
from cand3 import confirm
pd.set_option("display.width", 250)
s = sig(); conf, G = confirm(s, 5)
rows = []
# O[k+1] unknown at signal; approximate ATR stops from the signal close (what the EOD call can state)
for name, Gs in [("breakout-week low (chosen)", G),
                 ("close - 2.0 ATR", np.where(conf, C - 2.0 * ATR + .1 * ATR, np.nan)),
                 ("close - 3.0 ATR", np.where(conf, C - 3.0 * ATR + .1 * ATR, np.nan)),
                 ("higher of week low, close-3ATR", np.where(conf, np.fmax(G, C - 3.0 * ATR + .1 * ATR), np.nan))]:
    bt.GIVEN = Gs
    tr = bt.simulate(conf, 1, True, "given", (3.0, None, 40)); tr = tr[~tr.open]; tr = tr[tr.risk <= .12]
    rows.append({"stop": name, "risk%": round(100 * tr.risk.median(), 1), **line(tr)})
print(pd.DataFrame(rows).to_string(index=False))
