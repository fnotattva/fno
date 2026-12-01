"""POSITIONAL calls: weekly 52-week breakout, confirmed by a daily close (2-8 week holds).

Research only. No orders are placed. Evidence and limits:
docs/nse-eod-positional-findings.md (NSE sec_bhavdata_full, 2020-2026, no lookahead).

Rule (chosen on 2020-2023 only, then checked on 2024-2026):
1. SETUP, at the last session of an ISO week (needs ~1 year of daily bars):
   weekly close > highest weekly high of the prior 52 weeks, weekly volume
   >= 1.5x the prior 10-week average, close >= Rs 50, and the equal-weight
   index of the 200 most liquid NSE stocks (point-in-time) above its
   100-session average (market filter).
2. CONFIRMATION, within the next 5 sessions: a daily CLOSE above the breakout
   week's high issues the call. A close below the breakout week's low cancels
   the setup; after 5 sessions it expires.
3. CALL: buy at the next session's open; do not enter if that open is more
   than 1 ATR(14) above the confirmation close, or at/below the stop.
   Stop = breakout-week low - 0.1 ATR (skip if more than 12% below the close).
   Target = fill + 3 x (fill - stop). Otherwise exit at the close of holding
   session 40. No trailing stop: trailing exits were worse in testing.
"""
from __future__ import annotations

from datetime import date, timedelta
from math import isfinite

from technicals import CORPORATE_ACTION_GAP, _clean_ratio

SETUP_WEEKS = 52
MIN_PRIOR_WEEKS = 46
WEEKLY_RVOL_MIN = 1.5
RVOL_WEEKS, MIN_RVOL_WEEKS = 10, 8
MARKET_SMA_SESSIONS = 100
MIN_PRICE = 50.0
CONFIRM_SESSIONS = 5
STOP_ATR_BUFFER = 0.1
MAX_RISK_PCT = 12.0
MIN_RISK_PCT = 1.5
TARGET_R = 3.0
MAX_HOLD_SESSIONS = 40
GAP_SKIP_ATR = 1.0
LONG_HISTORY_CALENDAR_DAYS = 385
LONG_HISTORY_MIN_SESSIONS = 262

# Positional calls are PAPER-TRACKED ONLY until the owner switches this on after reviewing
# live tracking (docs/nse-eod-positional-findings.md). The report labels them accordingly.
PUBLISH_TO_CLIENTS = False

EVIDENCE = ("Day-by-day replay of this module on NSE data 2020-2026 (liquid F&O-like stocks, 0.15% cost, "
            "stop-first on ambiguous bars): 2024-26 99 calls, 51% win, +2.0% average per call, profit "
            "factor 1.5, 23% of calls gained 10%+, ~30-session average hold; 2022 was negative (-4.3%/call). "
            "Versus the equal-weight market over the same windows the 2024-26 excess return was about "
            "+1.9% per call (not statistically conclusive); in 2020-23 it was about zero. "
            "Historical simulation, not realised P&L or a forecast.")


def _num(value):
    try:
        x = float(str(value or "").replace(",", ""))
        return x if isfinite(x) else 0.0
    except (TypeError, ValueError):
        return 0.0


def bar(row):
    """(open, high, low, close, volume) from an NSE CM UDiFF row; None if invalid."""
    o, h, l, c, v = (_num(row.get(k)) for k in ("OpnPric", "HghPric", "LwPric", "ClsPric", "TtlTradgVol"))
    if min(o, h, l, c) <= 0 or v < 0 or not l <= min(o, c) <= max(o, c) <= h:
        return None
    return o, h, l, c, v


def is_week_end(asof: date, is_session) -> bool:
    """True if no regular (weekday) session follows `asof` in the same ISO week."""
    d = asof + timedelta(days=1)
    while d.isocalendar()[:2] == asof.isocalendar()[:2]:
        if d.weekday() < 5 and is_session(d):
            return False
        d += timedelta(days=1)
    return True


def weekly_bars(dated_bars):
    """dated_bars: chronological [(date, (o,h,l,c,v))] -> [{week,end,h,l,c,v}] by ISO week."""
    out = []
    for d, (o, h, l, c, v) in dated_bars:
        wk = d.isocalendar()[:2]
        if out and out[-1]["week"] == wk:
            w = out[-1]
            w.update(end=d, h=max(w["h"], h), l=min(w["l"], l), c=c, v=w["v"] + v)
        else:
            out.append({"week": wk, "end": d, "h": h, "l": l, "c": c, "v": v})
    return out


def atr14(bars):
    """Wilder ATR(14) of chronological (o,h,l,c,v) bars; 0.0 if too short."""
    if len(bars) < 15:
        return 0.0
    trs = [max(b[1] - b[2], abs(b[1] - a[3]), abs(b[2] - a[3])) for a, b in zip(bars, bars[1:])]
    atr = sum(trs[:14]) / 14
    for tr in trs[14:]:
        atr = (atr * 13 + tr) / 14
    return atr


def market_uptrend(index_levels):
    """(is_up, detail): last level above its MARKET_SMA_SESSIONS-session average."""
    if len(index_levels) < MARKET_SMA_SESSIONS:
        return None, f"only {len(index_levels)} index sessions (< {MARKET_SMA_SESSIONS})"
    window = [lv for _, lv in index_levels[-MARKET_SMA_SESSIONS:]]
    avg, last = sum(window) / len(window), index_levels[-1][1]
    return last > avg, f"point-in-time equal-weight index of the 200 most liquid NSE stocks {100 * (last / avg - 1):+.1f}% vs its {MARKET_SMA_SESSIONS}-session average"


def weekly_setup(symbol, dated_bars, asof, market_up):
    """Detect a weekly 52-week breakout at the week ending `asof` (the last bar)."""
    if not dated_bars or dated_bars[-1][0] != asof or not market_up:
        return None
    weeks = weekly_bars(dated_bars)
    cur, prior = weeks[-1], weeks[:-1]
    if len(prior) < MIN_PRIOR_WEEKS or cur["c"] < MIN_PRICE:
        return None
    hi52 = max(w["h"] for w in prior[-SETUP_WEEKS:])
    vols = [w["v"] for w in prior[-RVOL_WEEKS:]]
    if len(vols) < MIN_RVOL_WEEKS or not sum(vols):
        return None
    rvol = cur["v"] / (sum(vols) / len(vols))
    if cur["c"] <= hi52 or rvol < WEEKLY_RVOL_MIN:
        return None
    return {"symbol": symbol, "setup_week_end": asof.isoformat(),
            "week_high": round(cur["h"], 2), "week_low": round(cur["l"], 2),
            "week_close": round(cur["c"], 2), "prior_52w_high": round(hi52, 2),
            "weekly_rvol": round(rvol, 2), "atr14": round(atr14([b for _, b in dated_bars]), 2),
            "sessions_checked": 0, "status": "AWAITING DAILY CONFIRMATION",
            "rule": (f"A call is issued only if a daily close is above {cur['h']:.2f} within "
                     f"{CONFIRM_SESSIONS} sessions; a close below {cur['l']:.2f} cancels it.")}


def positional_call(setup, asof, close, atr):
    """Build the confirmed call, or (None, reason) if the stop would be too wide."""
    atr = atr or setup.get("atr14") or 0.0
    stop = setup["week_low"] - STOP_ATR_BUFFER * atr
    risk_pct = 100 * (close - stop) / close
    if not 0 < risk_pct <= MAX_RISK_PCT:
        return None, f"stop {risk_pct:.1f}% below close exceeds {MAX_RISK_PCT:.0f}% cap"
    target_ref = close + TARGET_R * (close - stop)
    # Entry window: within 1 ATR above the close, and the stop 1.5%-12% below the fill.
    gap_skip = min(close + GAP_SKIP_ATR * atr, stop / (1 - MAX_RISK_PCT / 100))
    min_open = stop / (1 - MIN_RISK_PCT / 100)
    return {
        "signal_id": f"{asof:%Y%m%d}-{setup['symbol']}-POSITIONAL-W52",
        "symbol": setup["symbol"], "direction": "LONG",
        "tier": "POSITIONAL — WEEKLY 52-WEEK BREAKOUT, DAILY-CONFIRMED",
        "market_date": asof.isoformat(), "setup_week_end": setup["setup_week_end"],
        "confirmation_close": round(close, 2), "breakout_week_high": setup["week_high"],
        "breakout_week_low": setup["week_low"], "weekly_rvol": setup["weekly_rvol"],
        "entry_rule": (f"Buy at the next session's open only if it is between {min_open:.2f} and "
                       f"{gap_skip:.2f} (not more than 1 ATR above the close, stop 1.5%-12% below the fill)."),
        "gap_skip_level": round(gap_skip, 2), "min_open_level": round(min_open, 2),
        "stop_loss": round(stop, 2), "initial_risk_pct": round(risk_pct, 2),
        "target_reference": round(target_ref, 2),
        "target_rule": f"{TARGET_R:.0f}R from the actual fill: fill + {TARGET_R:.0f} x (fill - stop).",
        "holding_max_sessions": MAX_HOLD_SESSIONS,
        "exit_rule": (f"Exit at the stop (or the open if it gaps below), at the {TARGET_R:.0f}R target, "
                      f"or at the close of holding session {MAX_HOLD_SESSIONS}. Keep the stop fixed: "
                      "trailing stops and early exits were worse in testing."),
        "sizing_note": ("Stops are wide (median ~10%). Size so that hitting the stop costs a fixed small "
                        "share of capital (e.g. 1%): position = risk budget / stop distance. In futures "
                        "a 10% stop is about half the margin; use fewer lots or cash delivery."),
        "evidence": EVIDENCE,
        "no_orders_placed": True,
        "underlying": "NSE CASH reference prices, not stock-futures execution prices",
    }, None


def corporate_action_ratio(prev_close, today_open):
    """Price ratio of a split/bonus (e.g. 0.5 for 1:1 bonus), 'UNCLEAN' for a large unmatched
    gap (demerger etc.), or None. Same thresholds as technicals.adjust_corporate_actions."""
    if prev_close <= 0 or today_open <= 0:
        return None
    observed = today_open / prev_close
    if abs(observed - 1) <= CORPORATE_ACTION_GAP:
        return None
    return _clean_ratio(observed) or "UNCLEAN"


def _scale(d, keys, r):
    for k in keys:
        if isinstance(d.get(k), (int, float)):
            d[k] = round(d[k] * r, 2)


def confirm_setups(watch, asof, cash, atr_by_symbol):
    """Advance pending setups by one MARKET session -> (calls, still_waiting, updates).

    A session without a bar for the stock still counts toward the 5-session window.
    """
    calls, waiting, updates = [], [], []
    for s in watch or []:
        if asof.isoformat() <= s.get("last_checked", s["setup_week_end"]):
            waiting.append(s)
            continue
        s = {**s, "sessions_checked": s.get("sessions_checked", 0) + 1, "last_checked": asof.isoformat()}
        row = cash.get(s["symbol"])
        b = bar(row) if row else None
        if b is not None:
            ratio = corporate_action_ratio(s.get("last_close") or s["week_close"], b[0])
            if ratio == "UNCLEAN":
                updates.append({"symbol": s["symbol"], "status": "CANCELLED: unadjustable corporate-action gap",
                                "close": round(b[3], 2)})
                continue
            if ratio:
                _scale(s, ("week_high", "week_low", "week_close", "prior_52w_high", "atr14"), ratio)
            s["last_close"] = b[3]
        if b is None:
            if s["sessions_checked"] >= CONFIRM_SESSIONS:
                updates.append({"symbol": s["symbol"], "status": "EXPIRED: no confirmation in 5 sessions", "close": 0.0})
            else:
                waiting.append(s)
            continue
        close = b[3]
        if close < s["week_low"]:
            updates.append({"symbol": s["symbol"], "status": "CANCELLED: close below breakout-week low",
                            "close": round(close, 2)})
        elif close > s["week_high"]:
            call, why = positional_call(s, asof, close, atr_by_symbol.get(s["symbol"]))
            if call:
                calls.append(call)
                updates.append({"symbol": s["symbol"], "status": "CONFIRMED: positional call issued",
                                "close": round(close, 2)})
            else:
                updates.append({"symbol": s["symbol"], "status": "CONFIRMED BUT SKIPPED: " + why,
                                "close": round(close, 2)})
        elif s["sessions_checked"] >= CONFIRM_SESSIONS:
            updates.append({"symbol": s["symbol"], "status": "EXPIRED: no confirmation in 5 sessions",
                            "close": round(close, 2)})
        else:
            waiting.append(s)
    return calls, waiting, updates


def track_calls(active, asof, cash):
    """EOD tracking of issued calls with the backtest's rules -> (updates, still_open).

    Session 1 is the entry day (fill at the open). Every market session counts toward
    the 40-session limit, with or without a bar for the stock. Stop-first when stop and
    target are both inside one daily bar; a gap through the stop exits at the open.
    A clean split/bonus rescales fill/stop/target; an unclean corporate-action gap
    (e.g. demerger) ends tracking at the last close rather than reporting a fake stop.
    """
    updates, still = [], []
    for item in active or []:
        c = dict(item)
        sig = dict(c["signal"])
        c["signal"] = sig
        if asof.isoformat() <= c.get("last_checked", sig["market_date"]):
            still.append(c)
            continue
        c["last_checked"] = asof.isoformat()
        row = cash.get(sig["symbol"])
        b = bar(row) if row else None
        base = {"id": sig["signal_id"], "symbol": sig["symbol"]}
        if "fill" not in c:
            if b is None:
                updates.append({**base, "status": "NOT ENTERED: no NSE bar on the entry session"})
                continue
            o = b[0]
            ratio = corporate_action_ratio(sig["confirmation_close"], o)
            if ratio:
                updates.append({**base, "status": "NOT ENTERED: corporate-action gap on the entry session", "open": o})
                continue
            if o > sig["gap_skip_level"] or o < sig.get("min_open_level", sig["stop_loss"]):
                updates.append({**base, "status": "NOT ENTERED: open outside the entry rule", "open": o})
                continue
            c["fill"], c["held"], c["last_close"] = o, 0, o
            c["target"] = round(o + TARGET_R * (o - sig["stop_loss"]), 2)
        c["held"] += 1
        if b is None:
            if c["held"] >= MAX_HOLD_SESSIONS:
                px = c["last_close"]
                updates.append({**base, "status": "TIME EXIT (no bar on the last session; last close used)",
                                "fill": round(c["fill"], 2), "exit": round(px, 2), "held_sessions": c["held"],
                                "target": c["target"], "stop": sig["stop_loss"],
                                "return_pct": round(100 * (px / c["fill"] - 1), 2)})
            else:
                still.append(c)
            continue
        o, h, l, cl, _ = b
        if c["held"] > 1:
            ratio = corporate_action_ratio(c["last_close"], o)
            if ratio == "UNCLEAN":
                px = c["last_close"]
                updates.append({**base, "status": "TRACKING ENDED: unadjustable corporate-action gap; last close used",
                                "fill": round(c["fill"], 2), "exit": round(px, 2), "held_sessions": c["held"],
                                "target": c["target"], "stop": sig["stop_loss"],
                                "return_pct": round(100 * (px / c["fill"] - 1), 2)})
                continue
            if ratio:
                c["fill"] = c["fill"] * ratio
                c["last_close"] = c["last_close"] * ratio
                c["target"] = round(c["target"] * ratio, 2)
                _scale(sig, ("stop_loss",), ratio)
                c["corporate_action_rescaled"] = c.get("corporate_action_rescaled", 0) + 1
        stop, fill, tgt = sig["stop_loss"], c["fill"], c["target"]
        status, exit_px = None, None
        if c["held"] > 1 and o <= stop:
            status, exit_px = "STOPPED (gap below stop, exit at open)", o
        elif l <= stop:
            status, exit_px = "STOPPED", stop
        elif h >= tgt:
            status, exit_px = "TARGET HIT", (o if c["held"] > 1 and o >= tgt else tgt)
        elif c["held"] >= MAX_HOLD_SESSIONS:
            status, exit_px = f"TIME EXIT (session {MAX_HOLD_SESSIONS} close)", cl
        c["last_close"] = cl
        u = {**base, "fill": round(fill, 2), "target": tgt, "stop": stop, "held_sessions": c["held"]}
        if status:
            u.update(status=status, exit=round(exit_px, 2), return_pct=round(100 * (exit_px / fill - 1), 2))
        else:
            u.update(status="OPEN", close=round(cl, 2), unrealised_pct=round(100 * (cl / fill - 1), 2))
            still.append(c)
        updates.append(u)
    return updates, still


def market_index_pit(daily, top_n=200, value_sessions=60, min_value_sessions=40):
    """Point-in-time equal-weight index of the most liquid NSE EQ stocks.

    daily: chronological [(date, {sym: (close, traded_value)})] of ALL EQ stocks (raw prices).
    Members for day t are chosen with data up to t-1 (top_n by average traded value over the
    prior `value_sessions`, close >= MIN_PRICE), so today's F&O list never leaks backwards.
    Stock-days with a >25% open-to-prior-close style jump are skipped as corporate actions.
    Returns [(date, level)].
    """
    from collections import deque
    vals, last, level, out = {}, {}, 1.0, []
    members = []
    for d, rows in daily:
        rs = []
        for sym in members:
            if sym in rows and sym in last and last[sym] > 0:
                r = rows[sym][0] / last[sym] - 1
                if abs(r) <= CORPORATE_ACTION_GAP:
                    rs.append(r)
        if rs:
            level *= 1 + sum(rs) / len(rs)
            out.append((d, level))
        for sym, (c, v) in rows.items():
            vals.setdefault(sym, deque(maxlen=value_sessions)).append(v)
            last[sym] = c
        ranked = sorted(((sum(q) / len(q), sym) for sym, q in vals.items()
                         if len(q) >= min_value_sessions and sym in rows and rows[sym][0] >= MIN_PRICE),
                        reverse=True)
        members = [sym for _, sym in ranked[:top_n]]
    return out


def scan_setups(asof, history_by_symbol, adjust, market_levels, exclude=()):
    """Weekly scan over F&O symbols.

    history_by_symbol: {sym: [(date, cm_row)]} chronological, including asof.
    adjust: corporate-action adjuster for raw CM rows -> (rows, events).
    market_levels: point-in-time index [(date, level)] from market_index_pit().
    Returns (setups, market_detail, weekly_contexts).
    """
    series, contexts = {}, {}
    for sym, dated in history_by_symbol.items():
        dates = [d for d, _ in dated]
        rows, _ = adjust([r for _, r in dated])
        dates = dates[len(dates) - len(rows):]          # truncated history keeps the latest rows
        bars = [(d, bar(r)) for d, r in zip(dates, rows)]
        bars = [(d, b) for d, b in bars if b]
        series[sym] = bars
        ctx = weekly_trend_context(bars) if bars else None
        if ctx:
            contexts[sym] = ctx
    up, detail = market_uptrend(market_levels)
    if not up:
        return [], {"market_up": up, "detail": detail}, contexts
    setups = [s for sym, bars in sorted(series.items()) if sym not in exclude
              for s in [weekly_setup(sym, bars, asof, True)] if s]
    return setups, {"market_up": up, "detail": detail}, contexts


def weekly_trend_context(dated_bars):
    """30-week SMA of completed weekly closes now and 4 weeks earlier (for daily swing plans)."""
    closes = [w["c"] for w in weekly_bars(dated_bars)]
    if len(closes) < 34:
        return None
    sma = lambda xs: sum(xs) / len(xs)
    return {"sma30w": round(sma(closes[-30:]), 2), "sma30w_4w_ago": round(sma(closes[-34:-4]), 2),
            "asof": dated_bars[-1][0].isoformat()}


def weekly_alignment(direction, close, ctx):
    """Swing plan vs the weekly trend. In the 2025-26 replay of the live engine, plans WITH the
    weekly trend averaged +0.23R (n=107), AGAINST it +0.04R (n=44); same order in both years."""
    if not ctx or not close:
        return None
    up = close > ctx["sma30w"] and ctx["sma30w"] > ctx["sma30w_4w_ago"]
    down = close < ctx["sma30w"] and ctx["sma30w"] < ctx["sma30w_4w_ago"]
    side_up = direction == "LONG"
    if (up and side_up) or (down and not side_up):
        return "WITH WEEKLY TREND"
    if (down and side_up) or (up and not side_up):
        return "AGAINST WEEKLY TREND"
    return "WEEKLY TREND FLAT/MIXED"


def prepare_long_history(asof, hist, today_rows, equity_rows, universe):
    """{date: CM rows} (+ today's rows) -> {sym: [(date, row)]} for F&O symbols, chronological."""
    by_symbol = {}
    for d, rows in sorted(list(hist.items()) + [(asof, today_rows)]):
        for sym, row in equity_rows(rows, universe).items():
            by_symbol.setdefault(sym, []).append((d, row))
    return by_symbol
