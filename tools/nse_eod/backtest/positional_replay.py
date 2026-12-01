"""Day-by-day replay of the PRODUCTION positional module (positional.py) on NSE history.

Usage (from tools/nse_eod/backtest):
    python fetch_full.py ~/.cache/nse_full 2020-01-01 2026-11-30   # sec_bhavdata_full, polite
    python positional_replay.py ~/.cache/nse_full [out.csv]

Universe proxy for years without F&O archives: top 200 EQ stocks by 60-session
average traded value (point-in-time), price >= 50, >= 160 sessions listed.
Each session: track open calls -> confirm pending setups -> at the ISO week's
last session, scan for new weekly setups. Same functions production calls.
"""
import sys
from collections import defaultdict, deque
from pathlib import Path
from statistics import mean

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import positional as P                         # noqa: E402
from technicals import adjust_corporate_actions  # noqa: E402

COST = 0.0015
DATA = Path(sys.argv[1]).expanduser()
OUT = sys.argv[2] if len(sys.argv) > 2 else "positional_replay.csv"

pan = pd.read_pickle(DATA / "panel.pkl").dropna(subset=["o", "h", "l", "c"])
pan = pan[(pan.c > 0) & (pan.o > 0)].sort_values(["date", "sym"])
# NSE publishes sec_bhavdata_full on some holidays as a copy of the previous session:
# drop dates where almost every stock repeats the prior close AND volume.
wide_c = pan.pivot(index="date", columns="sym", values="c")
wide_v = pan.pivot(index="date", columns="sym", values="vol")
same = ((wide_c == wide_c.shift(1)) & (wide_v == wide_v.shift(1))).sum(axis=1) / wide_c.notna().sum(axis=1)
dupes = set(same[same > 0.9].index)
print("holiday-copy dates dropped:", len(dupes))
pan = pan[~pan.date.isin(dupes)]
days = sorted(pan.date.dt.date.unique())
by_day = {d: g for d, g in pan.groupby(pan.date.dt.date)}

hist = defaultdict(lambda: deque(maxlen=P.LONG_HISTORY_MIN_SESSIONS + 5))
val = defaultdict(lambda: deque(maxlen=60))
listed = defaultdict(int)
watch, active, trades, mkt_daily = [], [], [], []
for i, d in enumerate(days):
    g = by_day[d]
    cash = {}
    for r in g.itertuples():
        row = {"OpnPric": r.o, "HghPric": r.h, "LwPric": r.l, "ClsPric": r.c, "TtlTradgVol": r.vol}
        cash[r.sym] = row
        hist[r.sym].append((d, row))
        val[r.sym].append(r.val_cr if r.val_cr == r.val_cr else 0.0)
        listed[r.sym] += 1
    updates, active = P.track_calls(active, d, cash)
    for u in updates:
        if "return_pct" in u:
            trades.append({"signal_date": u["id"][:8], "symbol": u["symbol"], "status": u["status"],
                           "ret": u["return_pct"] / 100 - COST, "held": u["held_sessions"], "exit_date": d})
    mkt_daily.append((d, {r.sym: (r.c, r.val_cr if r.val_cr == r.val_cr else 0.0) for r in g.itertuples()}))
    atr = {}
    for s in watch:
        rows, _ = adjust_corporate_actions([r for _, r in list(hist[s["symbol"]])[-31:]])
        atr[s["symbol"]] = P.atr14([b for b in map(P.bar, rows) if b][-30:]) or None
    calls, watch, _ = P.confirm_setups(watch, d, cash, atr)
    active += [{"signal": c} for c in calls]
    nxt = days[i + 1] if i + 1 < len(days) else None
    if nxt is None or nxt.isocalendar()[:2] != d.isocalendar()[:2]:
        liq = sorted(((mean(v), s) for s, v in val.items() if s in cash and len(v) >= 40), reverse=True)
        univ = [s for _, s in liq[:200] if listed[s] >= 160 and cash[s]["ClsPric"] >= 50]
        busy = {s["symbol"] for s in watch} | {a["signal"]["symbol"] for a in active}
        setups, _, _ = P.scan_setups(d, {s: list(hist[s]) for s in univ}, adjust_corporate_actions,
                                     P.market_index_pit(mkt_daily[-P.LONG_HISTORY_MIN_SESSIONS:]), exclude=busy)
        watch += setups
    if i % 250 == 0:
        print(d, "trades", len(trades), flush=True)

t = pd.DataFrame(trades)
t.to_csv(OUT, index=False)
t["yr"] = pd.to_datetime(t.signal_date).dt.year
for name, g in [("ALL", t), ("2020-23", t[t.yr <= 2023]), ("2024-26", t[t.yr >= 2024])] + list(t.groupby("yr")):
    gp, gl = g.ret[g.ret > 0].sum(), -g.ret[g.ret <= 0].sum()
    print(f"{name}: n={len(g)} win={100*(g.ret>0).mean():.0f}% avg={100*g.ret.mean():+.2f}% "
          f"PF={gp/gl if gl else float('nan'):.2f} >=10%={100*(g.ret>=.10).mean():.0f}% hold={g.held.mean():.1f}")
