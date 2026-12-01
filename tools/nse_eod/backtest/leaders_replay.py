"""Day-by-day replay of the PRODUCTION leader module (leaders.py) on NSE history.

Usage (from tools/nse_eod/backtest):
    python fetch_full.py ~/.cache/nse_full 2020-01-01 2026-11-30
    python leaders_replay.py ~/.cache/nse_full [out.csv]
"""
import sys
from collections import defaultdict, deque
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import leaders as Lm                            # noqa: E402
import positional as P                          # noqa: E402
from technicals import adjust_corporate_actions  # noqa: E402

COST = 0.0015
DATA = Path(sys.argv[1]).expanduser()
OUT = sys.argv[2] if len(sys.argv) > 2 else "leaders_replay.csv"

pan = pd.read_pickle(DATA / "panel.pkl").dropna(subset=["o", "h", "l", "c"])
pan = pan[(pan.c > 0) & (pan.o > 0)].sort_values(["date", "sym"])
wc = pan.pivot(index="date", columns="sym", values="c"); wv = pan.pivot(index="date", columns="sym", values="vol")
same = ((wc == wc.shift(1)) & (wv == wv.shift(1))).sum(axis=1) / wc.notna().sum(axis=1)
pan = pan[~pan.date.isin(set(same[same > 0.9].index))]          # NSE holiday copies
days = sorted(pan.date.dt.date.unique())
by_day = {d: g for d, g in pan.groupby(pan.date.dt.date)}

ETF = set((DATA / "etf_symbols.txt").read_text().split()) if (DATA / "etf_symbols.txt").exists() else set()
KEEP = Lm.HISTORY_MIN_SESSIONS + 5
hist = defaultdict(lambda: deque(maxlen=KEEP))
mkt_daily = deque(maxlen=KEEP)
active, trades = [], []
for i, d in enumerate(days):
    g = by_day[d]
    cash = {}
    for r in g.itertuples():
        row = {"OpnPric": r.o, "HghPric": r.h, "LwPric": r.l, "ClsPric": r.c, "TtlTradgVol": r.vol}
        cash[r.sym] = row
        hist[r.sym].append((d, row))
    mkt_daily.append((d, {r.sym: (r.c, r.val_cr if r.val_cr == r.val_cr else 0.0) for r in g.itertuples()
                          if r.sym not in ETF}))
    upd, active = Lm.track_leaders(active, d, cash)
    ended = {u["symbol"] for u in upd if u["status"] != "OPEN"}
    for u in upd:
        if "return_pct" in u:
            trades.append({"signal_date": u["id"][:8], "symbol": u["symbol"], "status": u["status"],
                           "ret": u["return_pct"] / 100 - COST, "held": u["held_sessions"], "exit_date": d})
    nxt = days[i + 1] if i + 1 < len(days) else None
    if (nxt is None or nxt.isocalendar()[:2] != d.isocalendar()[:2]) and len(mkt_daily) >= Lm.MIN_SESSIONS:
        daily = list(mkt_daily)
        universe = Lm.liquid_universe(daily, exclude=ETF)
        up, _ = P.market_uptrend(P.market_index_pit(daily))
        bars = {}
        for s in universe:
            rows, _ = adjust_corporate_actions([r for _, r in hist[s]])
            ds = [x for x, _ in hist[s]][len(hist[s]) - len(rows):]
            bars[s] = [(x, b) for x, b in zip(ds, map(P.bar, rows)) if b]
        calls, _ = Lm.scan_leaders(d, bars, universe, bool(up), exclude={a["signal"]["symbol"] for a in active} | ended)
        active += [{"signal": c} for c in calls]
    if i % 250 == 0:
        print(d, "trades", len(trades), flush=True)

t = pd.DataFrame(trades)
t.to_csv(OUT, index=False)
t["yr"] = pd.to_datetime(t.signal_date).dt.year
for name, gg in [("ALL", t), ("2020-23", t[t.yr <= 2023]), ("2024-26", t[t.yr >= 2024])] + list(t.groupby("yr")):
    gp, gl = gg.ret[gg.ret > 0].sum(), -gg.ret[gg.ret <= 0].sum()
    print(f"{name}: n={len(gg)} win={100*(gg.ret>0).mean():.0f}% avg={100*gg.ret.mean():+.2f}% "
          f"median={100*gg.ret.median():+.2f}% PF={gp/gl if gl else float('nan'):.2f} "
          f">=10%={100*(gg.ret>=.10).mean():.0f}% <=-10%={100*(gg.ret<=-.10).mean():.0f}% hold={gg.held.mean():.1f}")
