"""LEADER calls: momentum leaders in a rising market, 8-week hold (engine v4 core).

Research only. No orders are placed. Evidence: docs/nse-eod-engine-v4-findings.md.

What the 2020-2026 NSE study found (NIFTY-500-like universe, excess vs the average stock):
- Daily trigger events (MACD/EMA/golden crosses, Fibonacci pullbacks, support bounces,
  consolidation breakouts, volume build-up) had no reliable edge; top-20 daily gainers
  UNDERPERFORMED over the next 1-4 weeks.
- Persistent strength did: 12-1 month momentum, closeness to the 52-week high and weekly RSI,
  strongest when the broad market is in an uptrend. Tight stops removed most of the edge.

Rule, at the last session of each ISO week:
1. Universe: the 500 most liquid NSE EQ-series STOCKS (60-session average traded value);
   ETFs and other fund units (ISIN starting 'INF') are excluded.
2. Market filter: point-in-time equal-weight index of the 200 most liquid stocks above its
   100-session average (positional.market_index_pit). Off -> no new calls.
3. Score = average percentile rank of (a) 12-1 month return, (b) close / prior 250-session
   high, (c) weekly RSI(14); re-ranked. Leaders = score >= 0.90.
4. Skip stocks that were a top-20 daily gainer in the universe that day, and stocks already
   under an open leader call. Issue the top TOP_K by score.
5. Call: buy at the next open; protective stop 20% below the fill; otherwise exit at the close
   of holding session 40.
"""
from __future__ import annotations

from collections import deque

import positional as P

TOP_K = 10
LEADER_MIN_SCORE = 0.90
UNIVERSE_SIZE = 500
MOM_LOOKBACK, MOM_SKIP = 252, 21
HIGH_LOOKBACK = 250
STOP_PCT = 20.0
HOLD_SESSIONS = 40
TOP_GAINER_SKIP = 20
MIN_SESSIONS = MOM_LOOKBACK + 1
HISTORY_CALENDAR_DAYS = 400
HISTORY_MIN_SESSIONS = 275

PUBLISH_TO_CLIENTS = False

EVIDENCE = ("NSE 2021-2026 replay (top-500 liquid stocks ex-ETF, 20% stop, 40-session hold, 0.35% cost): "
            "2024-26 per call 52% win, +2.0% average, 27% of calls +10% or more, 24% -10% or worse. Versus the same "
            "capital in an equal-weight top-500 index over the same windows: about +0.6%/month in both 2021-23 and "
            "2024-26; versus simply holding that index throughout: about zero, with a smaller drawdown "
            "(docs/nse-eod-engine-v4-findings.md). Historical simulation, not realised P&L or a forecast.")


def _ewm_adjusted(values, alpha):
    """pandas ewm(alpha, adjust=True) mean of a sequence (matches the research code)."""
    num = den = 0.0
    out = []
    for x in values:
        num = x + (1 - alpha) * num
        den = 1 + (1 - alpha) * den
        out.append(num / den)
    return out


def weekly_rsi(dated_bars, n=14):
    """RSI(14) of completed weekly closes, research definition (ewm alpha=1/14, adjust=True)."""
    closes = [w["c"] for w in P.weekly_bars(dated_bars)]
    if len(closes) < n + 1:
        return None
    d = [b - a for a, b in zip(closes, closes[1:])]
    up = _ewm_adjusted([max(x, 0.0) for x in d], 1 / n)[-1]
    dn = _ewm_adjusted([max(-x, 0.0) for x in d], 1 / n)[-1]
    if dn == 0:
        return 100.0
    return 100 - 100 / (1 + up / dn)


def stock_metrics(dated_bars):
    """Score inputs from adjusted chronological [(date, (o,h,l,c,v))] ending at the scan date."""
    if len(dated_bars) < MIN_SESSIONS:
        return None
    closes = [b[3] for _, b in dated_bars]
    highs = [b[1] for _, b in dated_bars]
    c = closes[-1]
    prior_high = max(highs[-HIGH_LOOKBACK - 1:-1])
    base = closes[-1 - MOM_LOOKBACK]
    if min(c, prior_high, base) <= 0:
        return None
    wrsi = weekly_rsi(dated_bars)
    if wrsi is None:
        return None
    return {"mom_12_1": closes[-1 - MOM_SKIP] / base - 1, "near_52w_high": c / prior_high,
            "weekly_rsi": wrsi, "close": c, "ret_1d": c / closes[-2] - 1}


def _pct_rank(values):
    """Percentile rank (average for ties), like pandas rank(pct=True)."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        r = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = r / len(values)
        i = j + 1
    return ranks


def liquid_universe(daily, size=UNIVERSE_SIZE, sessions=60, min_sessions=40, exclude=frozenset()):
    """Top `size` symbols by average traded value over the last `sessions`.

    daily: chronological [(date, {sym: (close, traded_value)})]; last element is the scan date.
    exclude: symbols that are not stocks (ETFs / fund units).
    """
    vals = {}
    for _, rows in daily[-sessions:]:
        for sym, (_, v) in rows.items():
            vals.setdefault(sym, deque(maxlen=sessions)).append(v)
    today = daily[-1][1]
    ranked = sorted(((sum(q) / len(q), s) for s, q in vals.items()
                     if len(q) >= min_sessions and s in today and s not in exclude), reverse=True)
    return [s for _, s in ranked[:size]]


def rank_leaders(metrics):
    """metrics: {sym: stock_metrics} -> {sym: score in (0, 1]} (percentile of the averaged ranks)."""
    syms = sorted(metrics)
    if len(syms) < 20:
        return {}
    cols = [_pct_rank([metrics[s][k] for s in syms]) for k in ("mom_12_1", "near_52w_high", "weekly_rsi")]
    avg = [sum(c[i] for c in cols) / 3 for i in range(len(syms))]
    return dict(zip(syms, _pct_rank(avg)))


def scan_leaders(asof, bars_by_symbol, universe, market_up, exclude=(), fno=frozenset()):
    """Weekly leader scan -> (calls, ranked_table). bars_by_symbol holds adjusted dated bars."""
    metrics = {s: m for s in universe if s in bars_by_symbol
               for m in [stock_metrics(bars_by_symbol[s])] if m}
    scores = rank_leaders(metrics)
    # Top-gainer rank over the whole universe (not only scored stocks), as in the research.
    ret1 = {s: b[-1][1][3] / b[-2][1][3] - 1 for s in universe
            for b in [bars_by_symbol.get(s) or []] if len(b) >= 2 and b[-1][0] == asof and b[-2][1][3] > 0}
    gain_rank = {s: i + 1 for i, s in enumerate(sorted(ret1, key=lambda s: -ret1[s]))}
    table = sorted(({"symbol": s, "score": round(sc, 3), **{k: round(v, 4) for k, v in metrics[s].items()}}
                    for s, sc in scores.items() if sc >= LEADER_MIN_SCORE), key=lambda r: -r["score"])
    if not market_up:
        return [], table
    calls = []
    for row in table:
        s = row["symbol"]
        if s in exclude or gain_rank.get(s, 10 ** 6) <= TOP_GAINER_SKIP:
            continue
        calls.append(leader_call(asof, row, s in fno))
        if len(calls) >= TOP_K:
            break
    return calls, table


def leader_call(asof, row, in_fno):
    c = row["close"]
    return {
        "signal_id": f"{asof:%Y%m%d}-{row['symbol']}-LEADER",
        "symbol": row["symbol"], "direction": "LONG", "market_date": asof.isoformat(),
        "tier": "LEADER — MOMENTUM LEADER IN A RISING MARKET (8-WEEK HOLD)",
        "score": row["score"], "mom_12_1_pct": round(100 * row["mom_12_1"], 1),
        "pct_below_52w_high": round(100 * (1 - row["near_52w_high"]), 1) if row["near_52w_high"] < 1 else 0.0,
        "weekly_rsi": round(row["weekly_rsi"], 1), "reference_close": round(c, 2),
        "in_fno": in_fno,
        "entry_rule": "Buy at the next session's open (cash delivery).",
        "stop_rule": f"Protective stop {STOP_PCT:.0f}% below the actual fill (≈₹{c * (1 - STOP_PCT / 100):.2f} from this close).",
        "exit_rule": (f"Hold to the close of session {HOLD_SESSIONS} after entry. No target and no tighter "
                      "trailing stop: in testing, tighter stops and early exits cut the winners that "
                      "carry this edge."),
        "sizing_note": ("Spread capital across the open leader calls (e.g. 10 new calls a week x 8 weeks = up to "
                        "80 positions of ~1.25% each). Single calls are volatile: about 1 in 5 lost 10%+ in testing."),
        "evidence": EVIDENCE, "no_orders_placed": True,
        "underlying": "NSE CASH reference prices",
    }


def track_leaders(active, asof, cash):
    """EOD tracking: fill at the open of session 1, stop 20% below the fill (gap -> open),
    exit at the close of session 40. Every market session counts. Splits rescale; unclean
    corporate-action gaps end tracking at the last close."""
    updates, still = [], []
    for item in active or []:
        c = dict(item)
        sig = c["signal"]
        if asof.isoformat() <= c.get("last_checked", sig["market_date"]):
            still.append(c)
            continue
        c["last_checked"] = asof.isoformat()
        row = cash.get(sig["symbol"])
        b = P.bar(row) if row else None
        base = {"id": sig["signal_id"], "symbol": sig["symbol"]}
        if "fill" not in c:
            if b is None:
                updates.append({**base, "status": "NOT ENTERED: no NSE bar on the entry session"})
                continue
            if P.corporate_action_ratio(sig["reference_close"], b[0]):
                updates.append({**base, "status": "NOT ENTERED: corporate-action gap on the entry session"})
                continue
            c["fill"], c["held"], c["last_close"] = b[0], 0, b[0]
            c["stop"] = round(b[0] * (1 - STOP_PCT / 100), 2)
        c["held"] += 1
        def done(status, px):
            updates.append({**base, "status": status, "fill": round(c["fill"], 2), "stop": c["stop"],
                            "exit": round(px, 2), "held_sessions": c["held"],
                            "return_pct": round(100 * (px / c["fill"] - 1), 2)})
        if b is None:
            if c["held"] >= HOLD_SESSIONS:
                done("TIME EXIT (no bar on the last session; last close used)", c["last_close"])
            else:
                still.append(c)
            continue
        o, h, l, cl, _ = b
        if c["held"] > 1:
            ratio = P.corporate_action_ratio(c["last_close"], o)
            if ratio == "UNCLEAN":
                done("TRACKING ENDED: unadjustable corporate-action gap; last close used", c["last_close"])
                continue
            if ratio:
                c["fill"] *= ratio; c["last_close"] *= ratio; c["stop"] = round(c["stop"] * ratio, 2)
        if c["held"] > 1 and o <= c["stop"]:
            done("STOPPED (gap below stop, exit at open)", o); continue
        if l <= c["stop"]:
            done("STOPPED", c["stop"]); continue
        if c["held"] >= HOLD_SESSIONS:
            done(f"TIME EXIT (session {HOLD_SESSIONS} close)", cl); continue
        c["last_close"] = cl
        updates.append({**base, "status": "OPEN", "fill": round(c["fill"], 2), "stop": c["stop"],
                        "close": round(cl, 2), "held_sessions": c["held"],
                        "unrealised_pct": round(100 * (cl / c["fill"] - 1), 2)})
        still.append(c)
    return updates, still
