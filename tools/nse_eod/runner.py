#!/usr/bin/env python3
"""One-shot NSE EOD futures/options positional research. NEVER places broker orders."""
from __future__ import annotations
import argparse
import json
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from data import Unavailable, cash_history, most_recent, url_for, market_closure
from logic import chain_metrics, expiry, num, research_candidate, tech_metrics, classify_futures, pct
from expert import expert_watch_candidate
from trade_plans import expert_trade_plan, track_expert_plans
from management import review_research_plans
from evidence import (build_cash_paths, price_path_evidence, fetch_fo_evidence,
                      derivatives_evidence)
from shortlist import choose_daily_shortlist
from technicals import adjust_corporate_actions
from quality import (quality_gate, demote_to_watch, market_breadth, market_context, trend_maturity_atr,
                     futures_premium_ranks, premium_context, delivery_context,
                     call_grade, PRIME_MIN_RVOL)
from data import delivery_history, extend_cash_history, history_session
import positional as positional_mod
import leaders as leaders_mod

IST = ZoneInfo("Asia/Kolkata")
OUTPUT = Path("out")
EOD_SOURCE = "NSE public F&O/CM UDiFF Bhavcopy Final"

def equity_rows(rows, universe=None):
    result = {}
    for row in rows:
        sym = row.get("TckrSymb", "")
        series = row.get("SctySrs", "")
        if not sym or (universe is not None and sym not in universe):
            continue
        if series and series != "EQ":
            continue
        price, vol = num(row.get("ClsPric")), num(row.get("TtlTradgVol"))
        if price <= 0 or vol <= 0: continue
        if sym not in result or vol > num(result[sym].get("TtlTradgVol")):
            result[sym] = row
    return result

ROLL_WINDOW_DAYS = 3

def analysis_contract(rows, asof):
    """Contract to analyse for one stock, rollover-aware.

    Normally the nearest expiry. Inside the final ROLL_WINDOW_DAYS before that
    expiry the next contract is used instead (previously the stock was simply
    excluded, so the whole universe went dark on roll days). In that window,
    single-contract OI is dominated by rollover (front OI collapses, next OI
    swells), so the analysed row carries SAME-DAY all-expiry OI and OI change.
    This sums concurrent contracts on one date; it never splices OI histories
    across expiries.
    """
    ordered = sorted(rows, key=expiry)
    front = ordered[0]
    if expiry(front) > asof + timedelta(days=ROLL_WINDOW_DAYS):
        return front, False
    later = [r for r in ordered if expiry(r) > asof + timedelta(days=ROLL_WINDOW_DAYS)]
    if not later:
        return front, False
    row = dict(later[0])
    row["OpnIntrst"] = str(sum(num(r.get("OpnIntrst")) for r in rows))
    row["ChngInOpnIntrst"] = str(sum(num(r.get("ChngInOpnIntrst")) for r in rows))
    row["_roll_window_all_expiry_oi"] = True
    return row, True

def build_market_summary(asof, fo, cm, hist):
    futures = defaultdict(list)
    option_chains = defaultdict(list)
    for row in fo:
        sym = row.get("TckrSymb", "")
        exp = expiry(row)
        if exp < asof or not sym: continue
        if row.get("FinInstrmTp") == "STF":
            futures[sym].append(row)
        elif row.get("FinInstrmTp") == "STO":
            option_chains[(sym, exp)].append(row)
    stocks = equity_rows(cm, set(futures))
    history_by_symbol = defaultdict(list)
    for old_date, old_rows in hist.items():
        for sym, row in equity_rows(old_rows, set(futures)).items():
            history_by_symbol[sym].append((old_date, row))
    # Same-day, all-expiry futures OI per symbol. Summing CONCURRENT contracts
    # on one date (not splicing histories across rolls) neutralises expiry-week
    # rollover, when front-month OI falls only because positions move forward.
    all_expiry = defaultdict(lambda: [0.0, 0.0])
    for sym, rows in futures.items():
        for row in rows:
            all_expiry[sym][0] += num(row.get("OpnIntrst"))
            all_expiry[sym][1] += num(row.get("ChngInOpnIntrst"))
    adjusted_cache = {}
    def technical_history(sym):
        if sym not in adjusted_cache:
            series = sorted(history_by_symbol.get(sym, []), key=lambda pair: pair[0])
            series.append((asof, stocks[sym]))
            bars, events = adjust_corporate_actions([entry for _, entry in series])
            adjusted_cache[sym] = (tech_metrics(bars), events)
        return adjusted_cache[sym]
    picks = []
    snapshots = {}
    regimes = Counter()
    covered = Counter()
    regime_observations = []
    for sym, rows in futures.items():
        front, rolled = analysis_contract(rows, asof)
        if rolled:
            covered["roll_window_next_contract_used"] += 1
        ex = expiry(front)
        oi, d_oi = num(front.get("OpnIntrst")), num(front.get("ChngInOpnIntrst"))
        fp, prev_fp = num(front.get("SttlmPric")) or num(front.get("ClsPric")), num(front.get("PrvsClsgPric"))
        regime = classify_futures(pct(fp, prev_fp), pct(oi, oi - d_oi)) if oi > d_oi and prev_fp > 0 else "NEUTRAL"
        regimes[regime] += 1
        if sym not in stocks: covered["missing_cash"] += 1; continue
        options = option_chains.get((sym, ex))
        if not options: covered["missing_same_expiry_options"] += 1; continue
        cm_chain = chain_metrics(options, num(stocks[sym].get("ClsPric")))
        if not cm_chain: covered["incomplete_chain"] += 1; continue
        covered["valid_chain"] += 1
        tech, ca_events = technical_history(sym)
        if ca_events:
            covered["corporate_action_history_adjusted"] += 1
        if not tech: covered["insufficient_cash_history"] += 1; continue
        covered["valid_history_and_chain"] += 1
        snapshots[sym]={"future":front,"chain":cm_chain,"tech":tech}
        # A-tier behaviour is unchanged: no strict scan inside the roll window.
        if rolled or ex <= asof + timedelta(days=ROLL_WINDOW_DAYS):
            covered["near_expiry_excluded"] += 1; continue
        item = research_candidate(sym, front, cm_chain, tech, asof)
        if item:
            item["options_expiry"] = ex.isoformat()
            item["cash_data_sessions"] = tech["sessions"]
            picks.append(item)
            covered["qualified"] += 1
        elif regime != "NEUTRAL" and num(front.get("TtlTradgVol")) >= 100:
            regime_observations.append({
                "symbol": sym, "regime": regime, "futures_change_pct": round(pct(fp, prev_fp),2),
                "futures_oi_change_pct": round(pct(oi, oi-d_oi),2),
                "cash_close": round(tech["close"],2), "put_wall": cm_chain["put_wall"],
                "call_wall": cm_chain["call_wall"], "max_pain": cm_chain["max_pain"],
                "reason": "Did not pass all entry, wall, trend, liquidity, score and risk gates.",
            })
    picks.sort(key=lambda c: (c["score"], abs(c["futures_oi_change_pct"]),
                              c["cash_rvol20"]), reverse=True)
    regime_observations.sort(key=lambda c: abs(c["futures_oi_change_pct"]), reverse=True)
    # Separate qualitative-pattern discovery, not a softened A-tier score.
    # Draw from the whole verified NSE F&O universe, even when an options
    # chain is incomplete, but retain minimal data/liquidity guardrails.
    primary_symbols = {item["symbol"] for item in picks}
    alternatives = []
    plans = []
    c_plans = []
    buildup_plans = []
    buildup_evaluated = 0
    for symbol, contracts in futures.items():
        if symbol in primary_symbols or symbol not in stocks:
            continue
        front, _ = analysis_contract(contracts, asof)
        if expiry(front) <= asof + timedelta(days=ROLL_WINDOW_DAYS):
            continue
        technical, _ = technical_history(symbol)
        if technical is None:
            continue
        options = option_chains.get((symbol, expiry(front))) or []
        options_context = chain_metrics(options, technical["close"]) if options else None
        if options_context:
            buildup_evaluated += 1
            buildup_idea = buildup_watch_candidate(symbol, front, options_context, technical, asof)
            if buildup_idea:
                buildup_plan = expert_trade_plan(buildup_idea, technical, options_context, front, tier="C")
                if buildup_plan:
                    buildup_plan["research_pathway"] = "FUTURES BUILDUP"
                    buildup_plans.append(buildup_plan)
        idea = expert_watch_candidate(symbol, front, options_context, technical, asof)
        if idea is not None:
            proposed = expert_trade_plan(idea, technical, options_context, front)
            if proposed is not None:
                plans.append(proposed)
            else:
                conditional_c = expert_trade_plan(idea, technical, options_context, front, tier="C")
                if conditional_c is not None:
                    c_plans.append(conditional_c)
                else:
                    alternatives.append(idea)
    # No duplicates across original and independent buildup discovery.
    existing_symbols = {item["symbol"] for item in plans+c_plans}
    buildup_plans = [item for item in buildup_plans if item["symbol"] not in existing_symbols]
    c_plans.extend(buildup_plans)
    # Evidence-calibrated quality gate (quality.py): B/C plans that fail are
    # disclosed as WATCH ONLY with the reason, never silently dropped.
    breadth = market_breadth(snapshots)
    demoted = []
    def gate(group):
        kept = []
        for plan in group:
            tech = (snapshots.get(plan["symbol"]) or {}).get("tech") or adjusted_cache.get(plan["symbol"], (None,))[0]
            rolled = bool(((snapshots.get(plan["symbol"]) or {}).get("future") or {}).get("_roll_window_all_expiry_oi"))
            ok, reasons = quality_gate(plan, tech, roll_window=rolled)
            if ok:
                kept.append(plan)
            else:
                demoted.append(demote_to_watch(plan, reasons))
        return kept
    plans, c_plans = gate(plans), gate(c_plans)
    premiums = futures_premium_ranks(snapshots)
    for plan in picks + plans + c_plans:
        sym = plan["symbol"]
        plan.update(premium_context(plan["direction"], *premiums.get(sym, (None, None))))
        plan.update(call_grade(plan))
        tech = (snapshots.get(sym) or {}).get("tech") or adjusted_cache.get(sym, (None,))[0]
        maturity = trend_maturity_atr(tech, plan["direction"])
        plan["trend_maturity_atr"] = round(maturity, 2) if maturity is not None else None
        plan.update(market_context(plan["direction"], breadth))
        total_oi, total_delta = all_expiry.get(sym, (0.0, 0.0))
        all_pct = pct(total_oi, total_oi-total_delta) if total_oi-total_delta > 0 else None
        plan["all_expiry_futures_oi_change_pct"] = round(all_pct, 2) if all_pct is not None else None
        front_pct = plan.get("futures_oi_change_pct")
        plan["roll_window_next_contract_all_expiry_oi"] = bool(
            ((snapshots.get(sym) or {}).get("future") or {}).get("_roll_window_all_expiry_oi"))
        plan["rollover_distortion_possible"] = bool(
            all_pct is not None and front_pct is not None
            and abs(front_pct) >= .5 and (front_pct > 0) != (all_pct > 0))
    covered["quality_gate_demoted_to_watch"] = len(demoted)
    covered["fno_breadth_above_ema20"] = round(breadth, 3) if breadth is not None else None
    covered["futures_buildup_universe_evaluated"] = buildup_evaluated
    covered["futures_buildup_plans_pre_shortlist"] = len(buildup_plans)
    # With T1 capped, RVOL (the most consistent replay discriminator) ranks
    # ahead of the modelled R of the structural level.
    plans.sort(key=lambda item: (
        item["cash_rvol20"] >= PRIME_MIN_RVOL, item["pattern_priority"], item["cash_rvol20"],
        item.get("structural_net_rr", item["modelled_net_rr_t1"]), abs(item["futures_oi_change_pct"])
    ), reverse=True)
    c_plans.sort(key=lambda item: (
        item["cash_rvol20"] >= PRIME_MIN_RVOL, item["pattern_priority"], item["cash_rvol20"],
        item.get("structural_net_rr", item["modelled_net_rr_t1"]), abs(item["futures_oi_change_pct"])
    ), reverse=True)
    alternatives.sort(key=lambda item: (
        item["pattern_priority"], item["relative_volume"],
        abs(item["futures_oi_change_pct"]), item["cash_turnover_inr"]
    ), reverse=True)
    covered["expert_trade_plan_candidates"] = len(plans)
    covered["expert_c_trade_plan_candidates"] = len(c_plans)
    covered["expert_watch_candidates"] = len(alternatives)
    # Quality-demoted plans are shown first among WATCH ideas: they were full
    # plans that failed only the calibrated filter, so the reader sees why.
    alternatives = demoted + alternatives
    return (picks, plans, c_plans, alternatives[:3 + len(demoted)],
            regime_observations[:5], dict(covered), dict(regimes), len(futures),snapshots)

def buildup_watch_candidate(symbol, future, chain, tech, asof):
    """Independent full-universe futures OI screen; no automatic call."""
    if not chain or not tech:
        return None
    fp = num(future.get("SttlmPric")) or num(future.get("ClsPric"))
    prev = num(future.get("PrvsClsgPric"))
    oi = num(future.get("OpnIntrst"))
    delta = num(future.get("ChngInOpnIntrst"))
    if min(fp, prev, oi, oi-delta) <= 0:
        return None
    price_change = pct(fp, prev)
    oi_change = pct(oi, oi-delta)
    regime = classify_futures(price_change, oi_change)
    direction = {"LONG BUILDUP":"LONG", "SHORT BUILDUP":"SHORT"}.get(regime)
    if not direction or oi_change < 3 or abs(price_change) < .65:
        return None
    side = 1 if direction == "LONG" else -1
    close, opening = num(tech.get("close")), num(tech.get("open"))
    high, low, atr = (num(tech.get(k)) for k in ("high","low","atr14"))
    ema, hist = num(tech.get("ema20")), num(tech.get("macd_hist"))
    rsi, rvol = num(tech.get("rsi14")), num(tech.get("rvol20"))
    volume = num(tech.get("cash_volume"))
    if min(close,opening,high,low,atr,ema,volume) <= 0 or high <= low:
        return None
    if rvol < 1.5 or close*volume < 150_000_000 or num(future.get("TtlTradgVol")) < 100:
        return None
    if side*(close-opening) <= 0 or side*(close-ema) <= 0 or side*hist <= 0:
        return None
    if not (45 <= rsi <= 76 if side > 0 else 24 <= rsi <= 55):
        return None
    position = (close-low)/(high-low)
    if (side > 0 and position < .65) or (side < 0 and position > .35):
        return None
    prior5 = num(tech.get("prev5_high" if side > 0 else "prev5_low"))
    if prior5 <= 0 or side*(close-prior5) < -.35*atr:
        return None
    entry = high+max(.05*atr,close*.0004) if side>0 else low-max(.05*atr,close*.0004)
    stop = low-.10*atr if side>0 else high+.10*atr
    if abs(entry-stop)/entry > .045:
        return None
    return {
        "id":f"{asof:%Y%m%d}-{symbol}-{direction}-EXPERT",
        "symbol":symbol, "directional_bias":direction,
        "pattern":"Independent futures buildup with five-session cash structure",
        "pattern_priority":4, "market_date":asof.isoformat(),
        "cash_close":round(close,2), "relative_volume":round(rvol,2),
        "futures_regime":regime, "futures_change_pct":round(price_change,2),
        "futures_oi_change_pct":round(oi_change,2),
        "ema20":round(ema,2), "ema50":round(num(tech.get("ema50")),2),
        "rsi14":round(rsi,1), "macd_hist":round(hist,4),
        "put_wall":chain.get("near_put_wall"),
        "call_wall":chain.get("near_call_wall"),
        "max_pain":chain.get("max_pain"),
        "price_decision_level":round(entry,2),
        "indicative_invalidation":round(stop,2),
        "data_quality":"Verified NSE EOD cash, same-contract futures and same-expiry options",
        "caveats":["One-day OI buildup is not a validated trend",
                   "No five-minute entry confirmation or verified fill",
                   "Opposing option walls may move; reassess before entry"],
    }

def track_prior(prior, current_date, cash):
    updates, kept = [], []
    for previous in prior or []:
        try:
            last = date.fromisoformat(previous["asof_date"])
            sig = previous["signal"]
            symbol, direction = sig["symbol"], sig["direction"]
            sl, entry, t1, t2 = [float(sig[k]) for k in ("stop_loss","entry_trigger","target_1","target_2")]
            delta_days = (current_date-last).days
            if delta_days > 8 or delta_days < 0: continue
            if delta_days == 0:
                # Repeated EOD scheduled checks must not reinterpret today's
                # entry and stop as a prior-session paper position.
                kept.append(previous)
                continue
            row = cash.get(symbol)
            if not row:
                kept.append(previous)
                updates.append({"id":sig["signal_id"],"status":"UNVERIFIED","reason":"Missing current cash quote"})
                continue
            high, low, close = [num(row.get(k)) for k in ("HghPric","LwPric","ClsPric")]
            sign = 1 if direction == "LONG" else -1
            touched_entry = high >= entry if sign == 1 else low <= entry
            touched_t1 = high >= t1 if sign == 1 else low <= t1
            touched_t2 = high >= t2 if sign == 1 else low <= t2
            touched_sl = low <= sl if sign == 1 else high >= sl
            close_invalid = close <= sl if sign == 1 else close >= sl
            if touched_sl and touched_entry:
                status="STOP LEVEL TOUCHED; ORDER OF INTRADAY EVENTS UNKNOWN"
            elif close_invalid: status="EXIT / INVALIDATION BY EOD CLOSE"
            elif touched_t2: status="T2 PRICE TOUCHED (ENTRY/SEQUENCE UNCONFIRMED)"
            elif touched_t1: status="T1 PRICE TOUCHED (ENTRY/SEQUENCE UNCONFIRMED)"
            elif touched_entry: status="ENTRY LEVEL TOUCHED (5-MIN CLOSE NOT VERIFIED)"
            else: status="UNTRIGGERED WATCH"
            updates.append({"id":sig["signal_id"],"status":status,"asof":current_date.isoformat(),
                            "cash_close":round(close,2)})
            if not close_invalid and (current_date-last).days < 8: kept.append(previous)
        except (ValueError, KeyError, TypeError):
            continue
    return updates, kept

def apply_coverage_status(result):
    """Keep incomplete technical coverage distinct from a verified zero-pick day."""
    coverage = result.get("coverage", {})
    missing = coverage.get("insufficient_cash_history", 0)
    valid = coverage.get("valid_history_and_chain", 0)
    if missing:
        result["status"] = ("PARTIAL EOD RESEARCH" if valid
                            else "INCOMPLETE EOD RESEARCH")
        result["errors"].append(
            f"Technical history insufficient for {missing} stocks; "
            f"{valid} stocks have valid history and chains. "
            "Empty A/B/C lists do not establish a market-wide no-trade result."
        )

def render(data):
    lines = [f"# FnO Tattva — NSE EOD OI Research | {data['market_date'] or data['requested_date']}",
             "", f"**Status:** {data['status']}", f"**Generated:** {data['generated_ist']}",
             f"**Source:** {EOD_SOURCE}", ""]
    if data.get("market_date"):
        day = date.fromisoformat(data["market_date"])
        lines += [f"- FO archive: {url_for('FO', day)}", f"- CM archive: {url_for('CM', day)}", ""]
    if data["status"] == "MARKET HOLIDAY":
        lines += [
            f"**MARKET HOLIDAY — NO EOD SCAN REQUIRED.** {data.get('holiday_reason', 'Official NSE closure')}.",
            "There was no regular NSE cash/F&O trading session on the requested date. "
            "No current-session candidates, expert opportunities, or trading levels exist.",
            "Official NSE 2026 trading holiday circulars: "
            "https://nsearchives.nseindia.com/content/circulars/CMTR71775.pdf "
            "and https://nsearchives.nseindia.com/content/circulars/FAOP71777.pdf",
            ""
        ]
    if data.get("errors"):
        lines += ["**Data notes:** " + " | ".join(data["errors"][:4]), ""]
    if data["status"] == "INCOMPLETE EOD RESEARCH":
        lines += ["**NO NEW VERIFIED EOD PICKS.** Do not use stale or incomplete data as today's trade signal or as updated stop advice.", ""]
    if not data.get("tracking_state_restored", True) and data.get("market_date"):
        lines += ["**TRACKING CAVEAT:** Prior GitHub Actions cache was not restored; older plans may not appear. Actual broker positions cannot be inferred.", ""]
    if data["status"] == "PARTIAL EOD RESEARCH":
        lines += ["**PARTIAL COVERAGE.** Listed ideas, if any, come only from stocks with complete validated inputs. An empty list is not a market-wide no-trade conclusion.", ""]
    if data.get("coverage", {}).get("futures_buildup_universe_evaluated") is not None:
        coverage = data["coverage"]
        lines += ["## Independent futures buildup evaluation",
                  f"- Full-universe complete futures/options/technical records evaluated: {coverage['futures_buildup_universe_evaluated']}.",
                  f"- Structurally qualified additional C plans before shortlist: {coverage['futures_buildup_plans_pre_shortlist']}.",
                  "- Price and OI alone are NOT calls: a coherent stop, independently grounded T1, adequate net R and fresh entry confirmation remain mandatory.",
                  ""]
    if data.get("coverage", {}).get("quality_gate_demoted_to_watch") is not None:
        coverage = data["coverage"]
        lines += ["## Evidence-calibrated quality gate (B/C plans)",
                  f"- B/C plans demoted to WATCH ONLY today: {coverage['quality_gate_demoted_to_watch']} (need cash RVOL20 >= 2.0x, EMA20-EMA50 gap < 1.2 ATR in trade direction; C-tier issues pullback/retest entries only; T1 capped at 1.2R).",
                  f"- F&O breadth (share of covered stocks above EMA20): {coverage.get('fno_breadth_above_ema20')}. Corporate-action-adjusted histories today: {coverage.get('corporate_action_history_adjusted', 0)}.",
                  "- Basis: no-lookahead replay of this engine on official NSE archives, Mar 2025-Nov 2026 (docs/nse-eod-backtest-findings.md). Historical, EOD-simulated, modest samples: NOT a win-rate guarantee.",
                  ""]
    if data.get("shortlist_policy"):
        policy=data["shortlist_policy"]
        lines += [
            "## Daily new-idea discipline — 2 normal, no arbitrary hard cap on exceptional ideas",
            f"- **Fresh actionable conditional trade ideas: {policy['fresh_conditional_ideas']} across A+B+C.** Normal goal {policy['normal_fresh_goal']}; exceptional additional ideas {policy['exceptional_ideas_beyond_normal']}. No setup is forced, and evidence-gated ideas beyond three are permitted.",
            "- Strong setups may be correlated by industry/market; including them in research does NOT mean every idea should be executed.",
            f"- {policy['qualified_pre_shortlist']} candidate setups before final selection; {policy['not_selected']} did not meet the extra-idea gate. Earlier daily-review items remain separate and are NOT fresh calls.",
            f"- Existing research ideas under EOD review: {policy['prior_research_ideas_under_review']}; actual broker holdings: **NOT VERIFIED**. {policy['note']}",
            ""
        ]
    if data["status"] == "PARTIAL EOD RESEARCH" and not data.get("candidates"):
        covered = data.get("coverage",{}).get("valid_history_and_chain","unknown number of")
        lines += [f"**NO A-TIER TRADE AMONG {covered} FULLY COVERED STOCKS.** Incomplete names are excluded; this is NOT a complete-universe no-trade determination.", ""]
    if data["status"] == "VERIFIED EOD RESEARCH" and not data.get("candidates"):
        if data.get("expert_trade_plans"):
            lines += ["**NO A-TIER TRADE.** No stock passed all strict futures/OI/technicals/2R gates; separate lower-conviction conditional expert plans appear below.", ""]
        else:
            lines += ["**NO TRADE.** No stock passed the full futures OI, options-chain, technical-momentum and 2R risk gates. No A-tier candidate is being recommended.", ""]
    for n, c in enumerate(data.get("candidates", []), 1):
        lines += [f"## {n}. {c['symbol']} — {c['direction']} WATCH ({c['score']}/100 evidence score)",
                  f"- Futures {c['futures_expiry']}: {c['regime']}; settlement ₹{c['futures_settlement']:.2f} ({c['futures_change_pct']:+.2f}%), OI {c['futures_oi']:,.0f} ({c['futures_oi_change_pct']:+.2f}%; change {c['futures_oi_change']:+,.0f}).",
                  f"- Cash close ₹{c['cash_close']:.2f}, RVOL20 {c['cash_rvol20']:.2f}x, ATR14 ₹{c['atr14']:.2f}.",
                  f"- **Trend:** EMA20 ₹{c['ema20']:.2f}, EMA50 ₹{c['ema50']:.2f}; SMA20 ₹{c['sma20']:.2f}, SMA50 ₹{c['sma50']:.2f}. EMA cross: {c['ema_crossover'] or 'none recent'}; SMA cross: {c['sma_crossover'] or 'none recent'}.",
                  f"- **Momentum:** RSI14 {c['rsi14']:.1f}; MACD {c['macd']:+.3f}, signal {c['macd_signal']:+.3f}, histogram {c['macd_hist']:+.3f}; recent MACD cross: {c['macd_crossover'] or 'none'}.",
                  f"- **Fibonacci 60-session historical swing:** ₹{c['fib_swing_low60']:.2f}–₹{c['fib_swing_high60']:.2f}; nearby fib support ₹{c['fib_support'] if c['fib_support'] is not None else 'N/A'} / resistance ₹{c['fib_resistance'] if c['fib_resistance'] is not None else 'N/A'}. These are contextual levels, not assured reversal points.",
                  f"- **Evidence:** Futures {c['futures_score']}/40 + Options {c['options_score']}/35 + Technical {c['technical_score']}/25; confirmations: {', '.join(c['technical_reasons'])}.",
                  f"- **CALL GRADE: {c.get('call_grade')}** — {c.get('call_grade_note')}",
                  f"- **Positioning context (not triggers):** futures premium {c.get('futures_premium_pct')}% (rank {c.get('futures_premium_rank')}); delivery {c.get('delivery_pct')}% ({c.get('delivery_rel20')}x 20-session avg).{(' CAUTION: ' + c['futures_premium_caution'] + '.') if c.get('futures_premium_caution') else ''}",
                  f"- **Quality context (A-tier logic unchanged):** RVOL {c['cash_rvol20']:.2f}x (B/C calibrated minimum 2.0x); trend maturity {c.get('trend_maturity_atr')} ATR; F&O breadth {c.get('fno_breadth_above_ema20')}; all-expiry futures OI {c.get('all_expiry_futures_oi_change_pct')}%{' — FRONT-MONTH OI MAY BE ROLLOVER-DISTORTED' if c.get('rollover_distortion_possible') else ''}.{(' CAUTION: ' + c['market_chase_caution'] + '.') if c.get('market_chase_caution') else ''} In the 2025-26 replay A-tier produced too few plans (~1/month) to show a measurable edge.",
                  f"- Options expiry {c['options_expiry']}: max PE OI wall ₹{c['put_wall']:g} (previous ₹{c['previous_put_wall'] or 0:g}), max CE OI wall ₹{c['call_wall']:g} (previous ₹{c['previous_call_wall'] or 0:g}); nearest relevant walls PE ₹{c['near_put_wall'] or 0:g} / CE ₹{c['near_call_wall'] or 0:g}.",
                  f"- Full-chain max pain ₹{c['max_pain']:g} (previous ₹{c['previous_max_pain'] or 0:g}), PCR {c['pcr']:.3f} (previous {c['previous_pcr'] or 0:.3f}); PE/CE OI change {c['pe_oi_change']:+,}/{c['ce_oi_change']:+,}.",
                  f"- Option premium/OI proxies at highest walls: PE {c['put_wall_premium_proxy']['label']} (OI Δ {c['put_wall_premium_proxy']['oi_change']:+,}); CE {c['call_wall_premium_proxy']['label']} (OI Δ {c['call_wall_premium_proxy']['oi_change']:+,}). These do not establish actual writing or covering.",
                  f"- **Next-session CASH reference trigger:** ₹{c['entry_trigger']:.2f}; hard SL ₹{c['stop_loss']:.2f}; T1 ₹{c['target_1']:.2f}; T2 ₹{c['target_2']:.2f}; T3 ₹{c.get('target_3',c['target_2']):.2f} (stretch projection); modelled net T1 R:R {c['modelled_net_rr_t1']:.2f}:1 (assumed 0.15% round-trip costs).",
                  f"- Wait for confirmed 5-minute breakout/breakdown next session; do not chase an opening gap beyond ₹{c['gap_skip_level']:.2f}. For a potentially triggered level, review every NSE EOD until stop/T3/evidence-based early exit or the PROVISIONAL ten-trading-session time limit. Day 5 progress review, day 7 early-exit check. No trades are executed.",
                  ""]
    if data["status"] in ("VERIFIED EOD RESEARCH", "PARTIAL EOD RESEARCH"):
        if data.get("positional"):
            lines += render_leaders(data["positional"].get("leaders", {}), data["positional"].get("weekly_scan"))
            lines += render_positional(data["positional"])
        plans = data.get("expert_trade_plans", [])
        lines += ["## B. Expert Conditional Trade Plans — structure-based T1, no forced 2R gate", "",
                  "B-tier is independent of A-tier. A plan is VALID FOR THE NEXT TWO TRADING SESSIONS ONLY, requires an unverified next-session five-minute breakout/breakdown and volume confirmation, and is NOT an automatically executable call. Strict A-tier conditions remain unchanged.", ""]
        if not plans:
            lines += ["**NO QUALIFYING B-TIER PLAN TODAY.** Expert-watch ideas below may lack safe stops, independent near-term target levels or sufficient directional confirmation.", ""]
        for n, p in enumerate(plans, 1):
            lines += [
                f"### {n}. {p['symbol']} — {p['direction']} CONDITIONAL CASH RESEARCH PLAN (B-tier)",
                f"- **Evidence:** {p['pattern']}; cash close ₹{p['cash_close']:.2f}; relative volume {p['cash_rvol20']:.2f}×. Futures {p['futures_regime']} (price {p['futures_change_pct']:+.2f}%, OI {p['futures_oi_change_pct']:+.2f}%).",
                f"- **Technicals/options:** EMA20 ₹{p['ema20']:.2f}, EMA50 ₹{p['ema50']:.2f}, RSI14 {p['rsi14']:.1f}, MACD histogram {p['macd_hist']:+.3f}; near put/call walls {p['put_wall'] or 'unavailable'} / {p['call_wall'] or 'unavailable'}, max pain {p['max_pain'] or 'unavailable'}.",
                f"- **ENTRY CASH trigger:** ₹{p['entry_trigger']:.2f} conditional on a confirmed 5-minute close beyond it + supportive volume. **STOP LOSS:** ₹{p['stop_loss']:.2f} (initial gross price risk {p['initial_risk_pct']:.2f}% before gaps/costs).",
                f"- **T1:** ₹{p['target_1']:.2f} — {p['target_sources'][0]} (modelled net {p['modelled_net_rr_t1']:.2f}R).",
                f"- **T2:** ₹{p['target_2']:.2f} — {p['target_sources'][1]} (modelled net {p['modelled_net_rr_t2']:.2f}R).",
                f"- **T3:** ₹{p['target_3']:.2f} — {p['target_sources'][2]} (modelled net {p['modelled_net_rr_t3']:.2f}R, extension only).",
                f"- **CALL GRADE: {p.get('call_grade')}** — {p.get('call_grade_note')}",
                f"- **Positioning context (not triggers):** futures premium {p.get('futures_premium_pct')}% (rank {p.get('futures_premium_rank')}); delivery {p.get('delivery_pct')}% ({p.get('delivery_rel20')}x own 20-session avg).{(' CAUTION: ' + p['futures_premium_caution'] + '.') if p.get('futures_premium_caution') else ''} OI regimes are shown as context only; single-day OI changes did not predict returns in the 2025-26 replay.",
                f"- **Quality context:** {p.get('weekly_trend_alignment') or 'weekly trend not yet computed'} (swing plans against the weekly trend averaged about +0.04R vs +0.23R with it in the 2025-26 replay); trend maturity {p.get('trend_maturity_atr')} ATR; F&O breadth {p.get('fno_breadth_above_ema20')}; all-expiry futures OI {p.get('all_expiry_futures_oi_change_pct')}%{' — FRONT-MONTH OI MAY BE ROLLOVER-DISTORTED' if p.get('rollover_distortion_possible') else ''}.{(' CAUTION: ' + p['market_chase_caution'] + '.') if p.get('market_chase_caution') else ''}{' T1 capped at 1.2R; structural level moved to T2 (structural net ' + str(p.get('structural_net_rr')) + 'R).' if p.get('t1_capped') else ''}",
                f"- **Trigger and gap discipline:** {p['entry_condition']} Do NOT chase beyond CASH ₹{p['gap_skip_level']:.2f}. Levels are not stock-futures contract prices.",
                f"- **Exit/expiry:** {p['exit_rule']}",
                f"- **What still fails strict A-tier or needs review:** {'; '.join(p['unresolved_evidence'])}. A low T1 R:R can still be unappealing after costs and hit-rate uncertainty; this is NOT an A-tier or guaranteed recommendation.",
                ""
            ]
    # These are NOT trade recommendations, and never silently replace NO TRADE.
    # They expose explicitly reasoned exceptions outside strict indicator gates.
    if data["status"] in ("VERIFIED EOD RESEARCH", "PARTIAL EOD RESEARCH"):
        c_plans=data.get("expert_c_trade_plans",[])
        lines += ["## C. Expert Opportunities — conditional plans + remaining watch-only ideas", "",
                  "C-tier is lower-conviction than A/B. An early-stage plan is issued only with an independent technical invalidation and price-structure T1; 0.6R at T1 is a net minimum, NOT a fixed mandatory target. Do not force a plan from an untradable watch.", ""]
        for n, p in enumerate(c_plans,1):
            lines += [
                f"### C{n}. {p['symbol']} — {p['direction']} CONDITIONAL CASH RESEARCH PLAN",
                f"- **Setup:** {p['pattern']}; {p['entry_pattern']}; cash close ₹{p['cash_close']:.2f}, RVOL {p['cash_rvol20']:.2f}×; futures {p['futures_regime']} (price {p['futures_change_pct']:+.2f}% / OI {p['futures_oi_change_pct']:+.2f}%).",
                f"- **Entry ₹{p['entry_trigger']:.2f} | SL ₹{p['stop_loss']:.2f} | risk {p['initial_risk_pct']:.2f}%**. A next-session 5-minute cash confirmation with volume is required and unverified; retest strategies require a real pullback. Never chase opening gaps.",
                f"- **T1 ₹{p['target_1']:.2f} | net {p['modelled_net_rr_t1']:.2f}R** — {p['target_sources'][0]}.",
                f"- **T2 ₹{p['target_2']:.2f} | net {p['modelled_net_rr_t2']:.2f}R** — {p['target_sources'][1]}.",
                f"- **T3 ₹{p['target_3']:.2f} | net {p['modelled_net_rr_t3']:.2f}R** — {p['target_sources'][2]}.",
                f"- **CALL GRADE: {p.get('call_grade')}** — {p.get('call_grade_note')}",
                f"- **Positioning context (not triggers):** futures premium {p.get('futures_premium_pct')}% (rank {p.get('futures_premium_rank')}); delivery {p.get('delivery_pct')}% ({p.get('delivery_rel20')}x own 20-session avg).{(' CAUTION: ' + p['futures_premium_caution'] + '.') if p.get('futures_premium_caution') else ''} OI regimes are shown as context only; single-day OI changes did not predict returns in the 2025-26 replay.",
                f"- **Quality context:** {p.get('weekly_trend_alignment') or 'weekly trend not yet computed'} (swing plans against the weekly trend averaged about +0.04R vs +0.23R with it in the 2025-26 replay); trend maturity {p.get('trend_maturity_atr')} ATR; F&O breadth {p.get('fno_breadth_above_ema20')}; all-expiry futures OI {p.get('all_expiry_futures_oi_change_pct')}%{' — FRONT-MONTH OI MAY BE ROLLOVER-DISTORTED' if p.get('rollover_distortion_possible') else ''}.{(' CAUTION: ' + p['market_chase_caution'] + '.') if p.get('market_chase_caution') else ''}{' T1 capped at 1.2R; structural level moved to T2 (structural net ' + str(p.get('structural_net_rr')) + 'R).' if p.get('t1_capped') else ''}",
                f"- **Illustrative R benchmarks, NOT imposed targets:** 0.6R ₹{p['rr_reference_points']['0.6R']:.2f}; 1.5R ₹{p['rr_reference_points']['1.5R']:.2f}; 3R ₹{p['rr_reference_points']['3.0R']:.2f}.",
                f"- **Evidence and caveats:** EMA20 ₹{p['ema20']:.2f}, EMA50 ₹{p['ema50']:.2f}, RSI14 {p['rsi14']:.1f}, MACD histogram {p['macd_hist']:+.4f}; PE wall {p['put_wall'] or 'unavailable'} / CE wall {p['call_wall'] or 'unavailable'}, max pain {p['max_pain'] or 'unavailable'}. {'; '.join(p['unresolved_evidence'])}.",
                f"- **Lifecycle:** Pending idea expires after {p['valid_for_next_sessions']} trading sessions; if separately confirmed filled, reassess every NSE EOD; provisional hard maximum 10 trading sessions (review at 5, consider early exit at 7 if stalled), sooner on evidence-based EXIT, stop/trailing stop or T3. {p['exit_rule']}",
                ""
            ]
        ideas=data.get("expert_opportunities",[])
        lines += ["### Other C ideas — WATCH ONLY (NOT trade calls), no defensible trade plan yet", ""]
        if not ideas:
            lines += ["**No additional credible ideas today.** Nothing else met the minimum independent pattern and liquidity checks.", ""]
        for number, idea in enumerate(ideas,1):
            lines += [
                f"### {number}. {idea['symbol']} — {idea['directional_bias']} BIAS / WATCH ONLY",
                f"- **Why worth observing:** {idea['pattern']}. NSE cash close ₹{idea['cash_close']:.2f}, relative volume {idea['relative_volume']:.2f}×; futures {idea['futures_regime']} (price {idea['futures_change_pct']:+.2f}%, OI {idea['futures_oi_change_pct']:+.2f}%).",
                f"- **Technical context:** EMA20 ₹{idea['ema20']:.2f}, EMA50 ₹{idea['ema50']:.2f}, RSI14 {idea['rsi14']:.1f}, MACD histogram {idea['macd_hist']:+.3f}; put/call walls {idea['put_wall'] if idea['put_wall'] else 'unavailable'} / {idea['call_wall'] if idea['call_wall'] else 'unavailable'}.",
                f"- **What would confirm interest:** A next-session price/volume decision around cash ₹{idea['price_decision_level']:.2f}; this level is NOT an instruction to buy or sell.",
                f"- **What would invalidate it:** {'Cash reference ₹%.2f' % idea['indicative_invalidation'] if idea['indicative_invalidation'] is not None else 'No acceptable stop distance yet; do not construct a trade plan.'}",
                f"- **Why it did not become an A-tier pick / unresolved evidence:** {'; '.join(idea['caveats'])}.",
                "- **Status: WATCH ONLY, not a recommendation.** Confirm with next-session price action, options positioning and execution costs before any separate trade plan.",
                ""
            ]
    if data.get("historical_fo_coverage"):
        foh=data["historical_fo_coverage"]
        if foh.get("historical_fo_requested"):
            lines += [
                f"**Additional NSE F&O evidence retrieval:** attempted {foh['historical_fo_requested']} prior validated FO archive dates, retrieved {foh['historical_fo_downloaded']}; missing {len(foh.get('missing',{}))}. These FO series are SAME-CONTRACT and never silently joined across expiry rolls.",
                ""
            ]
    if data.get("active_plan_reviews"):
        lines += ["## D. Daily A/B/C research lifecycle review — HOLD / TIGHTEN / EXIT / TIME EXIT", "",
                  "**These are strictly IF-FILLED scenarios, not verified portfolio positions.** Price touches do not establish orders or intraday event sequencing. Revised stops are for NEXT session if adopted via broker; they were not active during the observed day. Older AND newly issued A/B/C proposals are reviewed every subsequent verified EOD until invalidation/stop/trail, evidence-driven exit, T3 touch, or the provisional maximum 10-trading-session holding scenario. Day 5 is a progress checkpoint, day 7 a stalled-momentum early-exit review. Legacy 5-session limits are superseded; no new-idea quota is imposed by old research reviews.", ""]
        for u in data["active_plan_reviews"]:
            lines += [f"### {u['symbol']} — {u['id']}",
                      f"- **Observed status:** {u['status']}",
                      f"- **Recommendation IF independently confirmed filled:** {u['action_if_filled']}"]
            if "latest_cash_close" in u:
                lines += [
                    f"- **Current price:** close ₹{u['latest_cash_close']:.2f} (H ₹{u['cash_high']:.2f}, L ₹{u['cash_low']:.2f}); move vs cash entry {u['price_move_from_entry_pct']:+.2f}%, not actual P&L.",
                    f"- **Risk/stop:** original ₹{u['original_stop']:.2f}; previous model stop ₹{u['prior_suggested_stop']:.2f}; proposed NEXT-session stop ₹{u['suggested_stop_next_session_if_filled']:.2f}. Never loosen if already protected tighter.",
                    f"- **Targets:** original T1/T2/T3 ₹{' / ₹'.join(f'{t:.2f}' for t in u['original_targets'])}; new conditional T1 ₹{u['updated_t1_if_filled']:.2f}. {u['target_note']}.",
                    f"- **Updated fundamentals of setup:** futures {u['futures_regime_today']} (price {u['futures_price_change_pct']:+.2f}% / OI {u['futures_oi_change_pct']:+.2f}%); EMA20 ₹{u['ema20']:.2f}, RSI14 {u['rsi14']:.1f}, MACD histogram {u['macd_hist']:+.4f}, opposing options wall {u['opposing_oi_wall'] or 'unavailable'}.",
                    f"- **Evidence cautions (reported, NOT automatic exits):** {'; '.join(u.get('evidence_cautions') or []) or 'none'}.",
                    f"- **Elapsed sessions:** {u['observed_sessions_since_signal']} since issue; {u['hypothetical_holding_sessions']} hypothetical holding observations; provisional exit horizon {u.get('provisional_max_holding_sessions',10)} NSE sessions, remaining {u.get('hypothetical_sessions_remaining','unknown')}. Actual trade status: {u['fill_status']}.",
                ]
            cash_hist=u.get("dated_cash_evidence",{})
            if cash_hist:
                touched=cash_hist.get("level_first_touch_dates",{})
                lines += [
                    f"- **Dated NSE CM price evidence:** {cash_hist.get('observed_sessions',0)} observed post-signal sessions. First entry-level touch {cash_hist.get('first_observed_entry_touch') or 'NONE'}; first T1/T2/T3 touches {touched.get('T1') or 'none'} / {touched.get('T2') or 'none'} / {touched.get('T3') or 'none'}; first original stop {touched.get('stop') or 'none'}.",
                    f"- **Observed CASH excursions (NOT realized returns):** best {cash_hist.get('max_favourable_excursion_R_observed')}R; worst {cash_hist.get('max_adverse_excursion_R_observed')}R from hypothetical trigger. Entry-and-stop/stop-and-target same-session ambiguity dates: {', '.join(cash_hist.get('entry_and_stop_same_day_ambiguity',[])) or 'none observed'}.",
                ]
                horizons=cash_hist.get("horizon_cash_close_observations_5_7_10_15",{})
                if horizons:
                    def horizon_text(n):
                        item=horizons.get(str(n),{})
                        return (f"{n}: {item['gross_cash_move_pct']:+.2f}% gross CASH mark ({item['date']})"
                                if item.get('status')=="OBSERVED CASH CLOSE — NOT REALIZED P&L"
                                else f"{n}: insufficient observations ({item.get('observed_so_far',0)}/{n})")
                    lines += [
                        "- **Holding-horizon evidence, not realized strategy returns:** "
                        + "; ".join(horizon_text(n) for n in (5,7,10,15))
                        + ". These are reference-entry to EOD-close marks; stop/target-first execution, gap risk, costs and verified fills are NOT modelled.",
                    ]
                if cash_hist.get("corporate_action_or_gap_checks"):
                    lines += [
                        "**Unadjusted-price warning:** a raw cash close-to-close jump exceeded 20%; "
                        "validate corporate actions/price adjustments before interpreting older returns.",
                    ]
            fo_hist=u.get("historical_fo_evidence",{})
            if fo_hist:
                lines += [
                    f"- **Same-contract historical NSE FO evidence:** {fo_hist.get('days',0)} validated snapshots from {fo_hist.get('first_date','unavailable')} to {fo_hist.get('last_date','unavailable')}; settlement move {fo_hist.get('settlement_change_over_observed_pct')}%; OI change {fo_hist.get('oi_change_over_observed_pct')}%; regime mix {fo_hist.get('regimes',{})}.",
                    f"- **OI trend check:** verified two consecutive opposite futures-buildup sessions: {u.get('two_verified_consecutive_adverse_futures_oi_days',False)}. Historical FO archive references: {', '.join(obs.get('fo_archive','') for obs in fo_hist.get('history',[])[-3:] if obs.get('fo_archive')) or 'none available'}.",
                ]
            lines.append("")
    if data.get("expert_prior_updates") and not data.get("active_plan_reviews"):
        lines += ["## Prior conditional plan observations — not verified fills"]
        for u in data["expert_prior_updates"]:
            lines.append(f"- {u['id']}: {u['status']}")
        lines.append("")
    if data.get("prior_updates"):
        lines += ["## Previous A-tier research watch updates"]
        for u in data["prior_updates"]:
            lines.append(f"- {u['id']}: {u['status']}")
        lines.append("")
    lines += ["## Limitations",
              "- These are conditional research WATCH levels, **not executed orders**. Cash-equity levels are not futures execution prices.",
              "- OI buildup/covering is inferred from price and net OI, not direct identification of buyers/writers.",
              "- Put/call walls, Fibonacci levels, EMA/SMA, RSI and MACD are related proxies, not independent guarantees or targets; test historical performance before relying on any combination. Exchange prices may be corrected.",
              "- Positions are **not monitored intraday**. Daily OHLC does not establish order/stop sequence or a five-minute breakout close. The provisional day-10 exit is an IF-FILLED scenario, measured from the first possible EOD trigger touch, not the actual broker fill date. For any actual trade, arrange broker-side protection; overnight gaps may exceed SL.",
              "- B/C T1 is structure-based, not chosen solely to fit an R ratio. C's 0.6R minimum net T1 is NOT evidence of a profitable strategy; a single 0.6R full exit needs over 62.5% winners before costs.",
              "- The 0.15% round-trip impact assumption is illustrative, not account-specific brokerage/taxes. Evidence scores are heuristics, not success probabilities.",
              "- Futures and options prices include expiry/basis risks; evaluate appropriate instrument separately before execution.",
              ""]
    return "\n".join(lines)

def positional_atr(symbols, hist, market_date, stocks):
    """Wilder ATR(14) on the last 30 corporate-action-adjusted sessions, per symbol."""
    out = {}
    for sym in symbols:
        rows = [r for _, r in sorted((d, equity_rows(rs).get(sym)) for d, rs in hist.items()) if r]
        if sym in stocks:
            rows.append(stocks[sym])
        rows, _ = adjust_corporate_actions(rows[-31:])
        bars = [b for b in (positional_mod.bar(r) for r in rows) if b]
        out[sym] = positional_mod.atr14(bars[-30:]) or None
    return out

def run_positional(previous, market_date, cm, fo, hist, stocks, snapshots, weekly_ctx, errors):
    """Weekly 52-week-breakout POSITIONAL calls (positional.py). Never raises: a failure is
    reported and the prior positional state is carried forward unchanged."""
    prev_watch = previous.get("positional_watch", []) or []
    prev_active = previous.get("positional_active", []) or []
    prev_leaders = previous.get("leaders_active", []) or []
    out = {"new_calls": [], "reviews": [], "setup_updates": [], "new_setups": [],
           "watch": prev_watch, "active_state": prev_active, "weekly_context": weekly_ctx,
           "weekly_scan": None,
           "leaders": {"new_calls": [], "reviews": [], "table": [], "active_state": prev_leaders}}
    try:
        l_reviews, l_active = leaders_mod.track_leaders(prev_leaders, market_date, stocks)
        out["leaders"].update(reviews=l_reviews, active_state=l_active)
        reviews, active = positional_mod.track_calls(prev_active, market_date, stocks)
        atr = positional_atr({s["symbol"] for s in prev_watch}, hist, market_date, stocks)
        calls, watch, setup_updates = positional_mod.confirm_setups(prev_watch, market_date, stocks, atr)
        active = active + [{"asof_date": market_date.isoformat(), "signal": c} for c in calls]
        out.update(new_calls=calls, reviews=reviews, setup_updates=setup_updates,
                   watch=watch, active_state=active)
        if positional_mod.is_week_end(market_date, history_session):
            long_hist, missing = extend_cash_history(
                hist, market_date,
                max(positional_mod.LONG_HISTORY_CALENDAR_DAYS, leaders_mod.HISTORY_CALENDAR_DAYS),
                max(positional_mod.LONG_HISTORY_MIN_SESSIONS, leaders_mod.HISTORY_MIN_SESSIONS))
            fno = {r.get("TckrSymb") for r in fo if r.get("FinInstrmTp") == "STF"}
            by_symbol = positional_mod.prepare_long_history(market_date, long_hist, cm, equity_rows, fno)
            busy = {s["symbol"] for s in watch} | {a["signal"]["symbol"] for a in active}
            # Fund units (ETFs etc., ISIN 'INF...') are not stocks: keep them out of the
            # market index and the leader universe.
            funds = {r.get("TckrSymb") for _, rows in list(long_hist.items()) + [(market_date, cm)]
                     for r in rows if str(r.get("ISIN", "")).startswith("INF")}
            daily = [(d, {sym: (num(r.get("ClsPric")), num(r.get("TtlTrfVal")))
                          for sym, r in equity_rows(rows).items() if sym not in funds})
                     for d, rows in sorted(list(long_hist.items()) + [(market_date, cm)])]
            levels = positional_mod.market_index_pit(daily)
            setups, market, contexts = positional_mod.scan_setups(
                market_date, by_symbol, adjust_corporate_actions, levels, exclude=busy)
            out.update(new_setups=setups, watch=watch + setups, weekly_context=contexts,
                       weekly_scan={"sessions": len(long_hist) + 1, "missing_days": len(missing),
                                    "symbols": len(by_symbol), **market})
            # LEADER calls (leaders.py): top-500 liquid NSE stocks, same market filter.
            universe = leaders_mod.liquid_universe(daily, exclude=funds)
            raw = positional_mod.prepare_long_history(market_date, long_hist, cm, equity_rows, set(universe))
            bars = {}
            for sym, dated in raw.items():
                rows, _ = adjust_corporate_actions([r for _, r in dated])
                ds = [d for d, _ in dated][len(dated) - len(rows):]
                bars[sym] = [(d, b) for d, b in zip(ds, map(positional_mod.bar, rows)) if b]
            # A stock whose call ended today is not re-issued the same day (as in the research).
            busy_l = {a["signal"]["symbol"] for a in l_active} | {r["symbol"] for r in l_reviews if r["status"] != "OPEN"}
            l_calls, table = leaders_mod.scan_leaders(market_date, bars, universe, market["market_up"],
                                                      exclude=busy_l, fno=fno)
            out["leaders"].update(new_calls=l_calls, table=table[:25], universe=len(universe),
                                  active_state=l_active + [{"asof_date": market_date.isoformat(), "signal": c}
                                                           for c in l_calls])
    except (Unavailable, ValueError, KeyError, TypeError, OSError) as exc:
        errors.append(f"Positional scan skipped: {str(exc)[:200]}")
    return out

def render_leaders(led, scan):
    mode = ("" if leaders_mod.PUBLISH_TO_CLIENTS else " — PAPER TRACKING ONLY, NOT FOR CLIENT DISTRIBUTION")
    lines = [f"## L. LEADER calls — momentum leaders in a rising market, 8-week hold{mode}", "",
             "Weekly, from the 500 most liquid NSE stocks. Score = average rank of 12-1 month return, closeness to the "
             "52-week high and weekly RSI; top 10 leaders are issued while the market filter is on, skipping that day's "
             "top-20 gainers (they tended to give back). Daily MACD/EMA/Fibonacci/support signals are shown as context "
             f"only: none added a reliable edge in the 2020-26 study. {leaders_mod.EVIDENCE}", ""]
    if scan:
        lines.append(f"- **Weekly scan:** {led.get('universe', 'n/a')} liquid stocks ranked; market filter "
                     f"{'ON' if scan.get('market_up') else 'OFF — no new leader calls this week'}.")
    calls = led.get("new_calls") or []
    if scan and not calls:
        lines.append("**No new leader calls this week.**")
    if calls:
        lines += ["", "| # | Stock | Score | 12-1M return | Below 52w high | Weekly RSI | Ref. close | Stop (≈20% below fill) | F&O |",
                  "|---|---|---:|---:|---:|---:|---:|---:|---|"]
        for n, c in enumerate(calls, 1):
            lines.append(f"| L{n} | {c['symbol']} | {c['score']:.2f} | {c['mom_12_1_pct']:+.1f}% | {c['pct_below_52w_high']:.1f}% | "
                         f"{c['weekly_rsi']:.0f} | ₹{c['reference_close']:.2f} | ₹{c['reference_close'] * 0.8:.2f} | {'yes' if c['in_fno'] else 'no'} |")
        lines += ["", f"- **Entry:** {calls[0]['entry_rule']} **Stop:** {leaders_mod.STOP_PCT:.0f}% below each call's actual fill (the table shows the level from the reference close). **Exit:** {calls[0]['exit_rule']}",
                  f"- **Sizing:** {calls[0]['sizing_note']}"]
    for r in led.get("reviews") or []:
        if r["status"] == "OPEN":
            continue
        lines.append(f"- Leader call {r['symbol']}: {r['status']}" + (f" ({r['return_pct']:+.2f}% vs fill)" if "return_pct" in r else "") + ".")
    open_calls = [r for r in led.get("reviews") or [] if r["status"] == "OPEN"]
    if open_calls:
        avg = sum(r["unrealised_pct"] for r in open_calls) / len(open_calls)
        lines.append(f"- Open leader calls: {len(open_calls)}, average {avg:+.2f}% vs fill.")
    lines += ["", "Results quoted are historical simulations, not realised P&L.", ""]
    return lines

def render_positional(pos):
    mode = ("" if positional_mod.PUBLISH_TO_CLIENTS else
            " — PAPER TRACKING ONLY, NOT FOR CLIENT DISTRIBUTION")
    lines = [f"## P. POSITIONAL calls — weekly 52-week breakout, daily-confirmed (2–8 weeks){mode}", "",
             "Separate from the daily swing plans. Setup: a weekly close at a new 52-week high on >=1.5x weekly "
             "volume while a point-in-time equal-weight index of the 200 most liquid NSE stocks is above its 100-session average. A call is issued only "
             "after a later daily close above the breakout week's high (within 5 sessions). "
             f"Evidence: {positional_mod.EVIDENCE}", ""]
    scan = pos.get("weekly_scan")
    if scan:
        lines += [f"- **Weekly scan this session:** {scan.get('symbols')} F&O stocks, {scan.get('sessions')} sessions of history "
                  f"({scan.get('missing_days')} archive days missing); market filter {'ON (uptrend)' if scan.get('market_up') else 'OFF — no new setups'}: {scan.get('detail')}.", ""]
    calls = pos.get("new_calls") or []
    if not calls:
        lines += ["**No new positional call today.**", ""]
    for n, c in enumerate(calls, 1):
        lines += [f"### P{n}. {c['symbol']} — LONG, POSITIONAL (hold up to {c['holding_max_sessions']} sessions)",
                  f"- **Setup:** week ending {c['setup_week_end']} closed at a new 52-week high on {c['weekly_rvol']}x weekly volume; "
                  f"confirmed today by a close of ₹{c['confirmation_close']:.2f} above the breakout-week high ₹{c['breakout_week_high']:.2f}.",
                  f"- **Entry:** {c['entry_rule']}",
                  f"- **Stop:** ₹{c['stop_loss']:.2f} (breakout-week low ₹{c['breakout_week_low']:.2f} less 0.1 ATR; {c['initial_risk_pct']:.1f}% below the close).",
                  f"- **Target:** about ₹{c['target_reference']:.2f} — {c['target_rule']}",
                  f"- **Exit:** {c['exit_rule']}",
                  f"- **Sizing:** {c['sizing_note']}",
                  ""]
    pending = [s for s in pos.get("watch") or []]
    if pending:
        lines += ["**Weekly setups awaiting daily confirmation (NOT calls yet):** " + "; ".join(
            f"{s['symbol']} (close above ₹{s['week_high']:.2f} confirms, below ₹{s['week_low']:.2f} cancels; "
            f"{s.get('sessions_checked', 0)}/{positional_mod.CONFIRM_SESSIONS} sessions)" for s in pending), ""]
    for u in pos.get("setup_updates") or []:
        lines.append(f"- Setup {u['symbol']}: {u['status']} (close ₹{u['close']:.2f}).")
    for r in pos.get("reviews") or []:
        detail = (f"exit ₹{r['exit']:.2f}, {r['return_pct']:+.2f}% vs fill" if "exit" in r else
                  f"close ₹{r['close']:.2f}, {r['unrealised_pct']:+.2f}% vs fill" if "close" in r else "")
        lines.append(f"- Positional call {r['symbol']}: {r['status']}"
                     + (f" — fill ₹{r['fill']:.2f}, stop ₹{r['stop']:.2f}, target ₹{r['target']:.2f}, session {r['held_sessions']}/{positional_mod.MAX_HOLD_SESSIONS}; {detail}" if "fill" in r else "") + ".")
    lines += ["", "Positional levels are NSE cash references from EOD files. Results quoted are historical simulations, not realised P&L.", ""]
    return lines

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--asof", default=None, help="Override IST market date YYYY-MM-DD for offline/backfill tests")
    parser.add_argument("--history-days",type=int,default=115)
    parser.add_argument("--state",default="nse_eod_state.json")
    args = parser.parse_args()
    today = date.fromisoformat(args.asof) if args.asof else datetime.now(IST).date()
    OUTPUT.mkdir(parents=True,exist_ok=True)
    result = {"generated_ist":datetime.now(IST).isoformat(timespec="seconds"),
              "requested_date":today.isoformat(),"market_date":None,
              "status":"NO VERIFIED TRADE", "data_source":EOD_SOURCE,
              "candidates":[],"expert_trade_plans":[],"expert_c_trade_plans":[],
              "expert_opportunities":[],"active_plan_reviews":[],
               "prior_updates":[],"expert_prior_updates":[],"errors":[]}
    closure = market_closure(today)
    if closure:
        # A market holiday is not a failed NSE download and must never
        # trigger a stale-data recovery scan or fabricated no-trade signal.
        result["status"] = "MARKET HOLIDAY"
        result["holiday_reason"] = closure
        OUTPUT.joinpath("report.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        OUTPUT.joinpath("report.md").write_text(render(result), encoding="utf-8")
        print(f"RESULT status=MARKET HOLIDAY requested_date={today} reason={closure}")
        return 0
    state_path = Path(args.state)
    previous = {}
    result["tracking_state_restored"] = False
    if state_path.exists():
        try:
            previous = json.loads(state_path.read_text(encoding="utf-8"))
            result["tracking_state_restored"] = True
        except (ValueError,OSError): result["errors"].append("Prior watch state could not be read")
    try:
        market_date,fo,cm,errors=most_recent(today)
        result["market_date"]=market_date.isoformat()
        result["fetch_notes"]=errors
        if market_date != today:
            result["errors"].append(f"Today's official EOD archive not available; latest validated: {market_date}")
        else:
            hist,missing=cash_history(market_date,days=args.history_days)
            result["history_sessions"]=len(hist)
            result["cash_history_missing_days"]=len(missing)
            result["cash_history_errors"]=missing
            stocks=equity_rows(cm)
            prior,keep=track_prior(previous.get("active",[]),market_date,stocks)
            result["prior_updates"]=prior
            picks,plans,c_plans,expert_ideas,watch,coverage,regimes,nf,snapshots=build_market_summary(market_date,fo,cm,hist)
            prior_expert = previous.get("expert_active",[])
            # Weekly-trend context (from the last week-end scan) for daily swing plans.
            # Against-trend plans rank last; they are still shown, never silently dropped.
            weekly_ctx = previous.get("weekly_context", {}) or {}
            for plan in picks + plans + c_plans:
                plan["weekly_trend_alignment"] = positional_mod.weekly_alignment(
                    plan["direction"], num(plan.get("cash_close")), weekly_ctx.get(plan["symbol"]))
            against = lambda p: p.get("weekly_trend_alignment") == "AGAINST WEEKLY TREND"
            plans = sorted(plans, key=against)
            c_plans = sorted(c_plans, key=against)
            # Dated CM OHLC history has already been downloaded for technicals.
            # Reuse it per prior signal, then fetch only five extra verified
            # same-contract FO archives (bounded, 2 workers) for OI/PCR trends.
            cash_paths = build_cash_paths(hist, market_date, cm, prior_expert)
            fo_trails, fo_provenance = fetch_fo_evidence(
                prior_expert, hist, market_date, fo, snapshots, cash_paths)
            result["historical_fo_coverage"] = fo_provenance
            expert_prior, expert_keep = review_research_plans(
                prior_expert, market_date, stocks, snapshots,
                derivatives_trails=fo_trails)
            previous_by_id = {p.get("signal",{}).get("signal_id"):p.get("signal")
                              for p in prior_expert}
            for review in expert_prior:
                signal = previous_by_id.get(review.get("id")) or {}
                symbol = review.get("symbol")
                review["dated_cash_evidence"] = price_path_evidence(
                    signal, cash_paths.get(symbol, []))
                review["historical_fo_evidence"] = derivatives_evidence(
                    fo_trails.get(symbol, []))
            result["expert_prior_updates"] = expert_prior
            result["active_plan_reviews"] = expert_prior
            # Do not reissue a fresh idea for a name already under review.
            active_symbols = {item["signal"]["symbol"] for item in expert_keep}
            plans = [p for p in plans if p["symbol"] not in active_symbols]
            c_plans = [p for p in c_plans if p["symbol"] not in active_symbols]
            expert_ideas = [w for w in expert_ideas if w["symbol"] not in active_symbols]
            picks,plans,c_plans,selection_policy=choose_daily_shortlist(
                picks,plans,c_plans,active_research=expert_keep)
            result["shortlist_policy"]=selection_policy
            # Delivery % context (official sec_bhavdata_full), best-effort only.
            deliv_days=sorted(hist)[-20:]+[market_date]
            deliv,deliv_err=delivery_history(deliv_days)
            result["delivery_context_coverage"]={"requested":len(deliv_days),
                "downloaded":len(deliv),"missing":deliv_err}
            deliv_hist=[deliv[d] for d in sorted(deliv) if d!=market_date]
            for plan in picks+plans+c_plans:
                plan.update(delivery_context(plan["symbol"],deliv.get(market_date),deliv_hist))
            result["positional"] = run_positional(previous, market_date, cm, fo, hist, stocks,
                                                  snapshots, weekly_ctx, result["errors"])
            result.update({"candidates":picks, "expert_trade_plans":plans,
                           "expert_c_trade_plans":c_plans,
                           "expert_opportunities":expert_ideas, "other_observations":watch,
                           "coverage":coverage,"futures_regimes":regimes,
                           "stock_futures_symbols":nf})
            result["status"]="VERIFIED EOD RESEARCH"
            apply_coverage_status(result)
            current = [{"asof_date":market_date.isoformat(),"signal":pick} for pick in picks]
            deduped = {item["signal"]["signal_id"]: item for item in (keep + current)}
            new_expert = [{"asof_date":market_date.isoformat(), "last_checked":market_date.isoformat(),
                           "observed_sessions":0, "signal":plan} for plan in (picks+plans+c_plans)
                           if plan["symbol"] not in active_symbols]
            expert_deduped = {item["signal"]["signal_id"]:item for item in (expert_keep+new_expert)}
            state_path.write_text(json.dumps({"last_date":market_date.isoformat(),
                                              "active":list(deduped.values()),
                                              "expert_active":list(expert_deduped.values()),
                                              "positional_watch":result["positional"]["watch"],
                                              "positional_active":result["positional"]["active_state"],
                                              "weekly_context":result["positional"]["weekly_context"],
                                              "leaders_active":result["positional"]["leaders"]["active_state"]},indent=2),encoding="utf-8")
    except (Unavailable, ValueError, OSError) as exc:
        result["errors"].append(str(exc)[:900])
    OUTPUT.joinpath("report.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    OUTPUT.joinpath("report.md").write_text(render(result),encoding="utf-8")
    print(f"RESULT status={result['status']} market_date={result['market_date']} strict_candidates={len(result['candidates'])} expert_plans={len(result['expert_trade_plans'])} expert_c_plans={len(result['expert_c_trade_plans'])} expert_watch={len(result['expert_opportunities'])} active_reviews={len(result['active_plan_reviews'])} errors={len(result['errors'])}")
    print(f"COVERAGE={result.get('coverage',{})}")
    print(f"FRESH_SHORTLIST={result.get('shortlist_policy',{})}")
    print(f"FUTURES_REGIMES={result.get('futures_regimes',{})}")
    if result["errors"]: print("NOTES:", " | ".join(result["errors"][:2]))
    return 0

if __name__=="__main__":
    raise SystemExit(main())


