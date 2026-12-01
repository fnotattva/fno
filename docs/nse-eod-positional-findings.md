# NSE EOD engine — positional (weekly) calls and daily vs weekly timeframe (1 Dec 2026)

**Research only. Historical, EOD-simulated results. Not a guarantee, not a calibrated win
probability, not realised P&L.** Positional calls ship as **paper tracking only**
(`positional.PUBLISH_TO_CLIENTS = False`).

## The question

Can the engine give calls that aim for **5–10%+ stock moves over 2–8 weeks** instead of the
current ~2.5% swing targets? And should technicals be read on the **daily or the weekly**
timeframe?

Why the current calls are small: the median swing stop is ~2.6% and T1 is capped at 1.2R, so
a typical target is a ~2.6% move hit in about 2 sessions. That design is deliberate. The 2025-26
replay showed far targets were reached too rarely (see `nse-eod-backtest-findings.md`).

## Data and method

- **Data:** official NSE `sec_bhavdata_full` daily files, Jan 2020 – Nov 2026 (1,714 real sessions).
- **Holiday copies removed:** NSE publishes this file on 82 holidays as a copy of the previous
  session. Those dates are dropped (`prep.py`, `positional_replay.py`). An independent audit
  found them; left in, they overstated 2024-26 results by ~0.9% per call.
- **Corporate actions:** splits and bonuses are back-adjusted with the same rule as production
  (`technicals.adjust_corporate_actions`: >25% open gap, standard ratio within 5%). Unclean
  gaps such as demergers break the series. A trade spanning one exits at the last close.
- **Universe:** point-in-time top 200 stocks by 60-session traded value, price ≥ ₹50 (raw),
  ≥ 160 sessions listed. This is a proxy for the F&O list, which has no archive before July 2024.
- **No lookahead:** signals use data up to the signal close. Entry is the next open. The stop is
  checked first when stop and target share a bar, and a gap through the stop exits at the open.
  Trailing levels apply from the next session. Cost is 0.15% round trip, with a 0.35% sensitivity.
- **Validation:** rules were chosen on **2020-23 (in-sample)** and checked on **2024-26**.
  Caveat: the daily-close confirmation step was added after other variants' 2024-26 results had
  been seen, so 2024-26 is not a perfectly clean hold-out for that one choice. It also improved
  2020-23, from +3.4% to +5.3% per call.

Scripts: `backtest/fetch_full.py` → `backtest/weekly_research/prep.py` → `bt.py` (grid) →
`cand.py`, `cand3.py`, `cand4.py` (chosen rule, robustness, stops) → `alpha.py` (vs market) →
`swing_ctx.py` (live engine vs weekly trend). `backtest/positional_replay.py` replays the
**production module** day by day.

## Daily vs weekly (long setups unless marked; average % per trade)

| Setup | Exit | 2020-23 n | 2020-23 avg | 2024-26 n | 2024-26 avg | 2024-26 PF | 2024-26 ≥10% |
|---|---|---:|---:|---:|---:|---:|---:|
| Daily 20-day breakout, RVOL ≥ 2 (engine-like) | 1.2R / 10 days | 1,759 | +0.12% | 1,376 | −0.61% | 0.80 | 5% |
| Same | 3R / 40 days | 1,531 | +1.70% | 1,184 | −0.57% | 0.88 | 19% |
| Daily breakout in 30-week uptrend | 3R / 40 days | 1,435 | +2.02% | 1,052 | −0.41% | 0.91 | 19% |
| Daily 55-day breakout | 3R / 40 days | 1,619 | +2.10% | 1,127 | −0.44% | 0.90 | 19% |
| Daily breakdown **short** | 3R / 40 days | 595 | −1.37% | 673 | −0.80% | 0.81 | 16% |
| Weekly 20-week breakout + market filter | 3R / 40 days | 551 | +3.54% | 323 | +1.08% | 1.26 | 22% |
| **Weekly 52-week breakout + market filter** | 3R / 40 days | 432 | +3.41% | 279 | +1.13% | 1.28 | 23% |
| Same, trailing 3-ATR chandelier stop | 40 days | 421 | +2.92% | 277 | +0.53% | 1.15 | 13% |
| Weekly breakdown **short** | 3R / 40 days | 90 | −3.11% | 96 | −2.81% | 0.45 | 10% |

**Answer to "daily or weekly?"**
- For **positional (2–8 week)** calls, read the **weekly** chart. Every daily breakout family
  that looked good in 2020-23 lost money in 2024-26 at those holding periods; weekly breakouts
  stayed positive.
- **Shorts** lost in every timeframe and exit tested. No positional shorts.
- Fixed 2–3R targets beat trailing stops again, as in the swing replay.
- For the existing **daily swing** calls, keep the daily chart for entries, but use the weekly
  trend as context (below).

## The chosen positional rule (`positional.py`)

1. **Setup**, at the last session of a week: weekly close > prior 52-week high, weekly volume
   ≥ 1.5× the prior 10-week average, and the point-in-time liquid-stock index above its
   100-session average.
2. **Confirmation**, within 5 sessions: a **daily close above the breakout week's high**. A close
   below the week's low cancels.
3. **Call:** buy the next open. Skip if it opens more than 1 ATR above the close, or if the stop
   would be outside 1.5–12% of the fill. Stop = breakout-week low − 0.1 ATR. Target = 3R from the
   fill. Otherwise exit at the close of session 40. No trailing stop.

| Replay of the production module | Calls | Win % | Avg per call | PF | Calls ≥ +10% | Avg hold |
|---|---:|---:|---:|---:|---:|---:|
| 2020-23 | 130 | 60% | +5.21% | 2.65 | 34% | 31 sessions |
| **2024-26** | **99** | **51%** | **+1.97%** | **1.52** | **23%** | 30 sessions |
| 2022 (bear/choppy) | 15 | 33% | −4.31% | 0.27 | 7% | |
| 2024 / 2025 / 2026 | 45 / 40 / 14 | 42 / 57 / 57% | +1.6 / +2.9 / +0.6% | | | |

- **Frequency and stop width:** about 3 calls a month, and the median stop is ~9.7% wide.
  Position size must follow the stop: with a 1% capital-risk budget, a 10% stop means a ~10%
  position. In futures, a 10% stop is about half the margin.
- **Costs:** at 0.35% round-trip cost, 2024-26 is +1.9% per call (PF 1.48).
- **Robustness (2024-26 avg per call):** every nearby variant stayed positive.
  - Confirmation window 3 / 10 days: +1.6% / +1.9%.
  - Target 2R / 4R: +1.7% / +1.9%.
  - Hold 60 days: +2.0%.
  - No market filter: +1.7%.
  - Volume ≥ 1.3×: +1.8%.
  - 20-week instead of 52-week breakout: +1.0%.
  - A tighter 2–3 ATR stop weakened results.

## Is it alpha? Honest comparison with the market

Returns were compared with the equal-weight liquid-stock index over each call's exact window:

| | Avg per call | Market, same windows | Excess | t-stat |
|---|---:|---:|---:|---:|
| 2020-23 | +5.32% | +5.08% | **+0.23%** | 0.2 |
| 2024-26 | +2.11% | +0.23% | **+1.88%** | 1.6 |

- In the 2020-23 bull market the calls mostly earned the market's move.
- In 2024-26 they beat it by ~1.9% per call, which is encouraging but **not statistically
  conclusive**.
- As a portfolio (1% risk per call, max 8 open, no leverage), yearly returns were 2024 +16.5%,
  2025 +3.2% and 2026 +4.0%. The equal-weight index made +18.9%, +3.9% and +6.3%.
- About 1 call in 4 reaches +10%, but **consistent 5–10% per call is not what this data supports**.

## Weekly trend context for the existing swing calls

The replay of the live engine (Mar 2025 – Nov 2026, 223 filled plans) was split by the
last completed week's 30-week SMA (above and rising = uptrend):

| Swing plan vs weekly trend | n | Avg R | Win % | 2025 avg R | 2026 avg R |
|---|---:|---:|---:|---:|---:|
| With weekly trend | 107 | +0.23 | 61% | +0.17 | +0.26 |
| Flat / mixed | 72 | +0.15 | 57% | +0.11 | +0.18 |
| Against weekly trend | 44 | +0.04 | 57% | +0.08 | +0.03 |

- The ordering held in both years, though samples are modest.
- **Change:** every B/C plan now shows `weekly_trend_alignment`, and against-trend plans rank
  last before the shortlist. They are not dropped.
- The weekly context is computed at each week-end scan and stored in state.

## Engine changes

| Change | Where |
|---|---|
| New positional module: weekly setup scan, daily confirmation, call levels, EOD tracking with split/bonus rescaling, market-session counting, point-in-time market filter | `positional.py` |
| Week-end runs fetch ~1 year of CM archives (only the missing days, ~45 s total run) | `data.extend_cash_history`, `runner.run_positional` |
| Report section "P. POSITIONAL calls", labelled **PAPER TRACKING ONLY** while `PUBLISH_TO_CLIENTS = False` | `runner.render_positional` |
| Swing plans carry `weekly_trend_alignment`; against-trend plans rank last | `runner.main`, `positional.weekly_alignment` |
| State keys `positional_watch`, `positional_active`, `weekly_context` | `runner.main` |
| A positional failure is reported and never breaks the daily report | `runner.run_positional` |
| Tests | `tests/test_nse_eod_positional.py` |

Swing (A/B/C) gates, levels and exits are **unchanged**.

## Recommendation

1. Keep the swing engine. It is small but consistent: +0.17R per call, about +0.4% per call.
2. Paper-track positional calls for ~3 months. Publish to clients only if paper calls behave like
   the replay: roughly half winners, an average above +1%, and no repeat of the 2022 pattern.
3. Present positional calls with their real profile: ~10% stops, ~50% hit rate, 1 in 4 reaching
   +10%, 4–6 week holds, and results that depend on market direction.

## Re-running

```bash
cd tools/nse_eod/backtest
python fetch_full.py ~/.cache/nse_full 2020-01-01 2026-11-30   # ~1,800 files, polite
python positional_replay.py ~/.cache/nse_full                   # production module, day by day
cd weekly_research && python prep.py ~/.cache/nse_full && python bt.py ~/.cache/nse_full
python cand3.py ~/.cache/nse_full && python alpha.py ~/.cache/nse_full
```
