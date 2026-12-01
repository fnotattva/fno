# NSE EOD engine v4 — which indicators carry an edge, and the LEADER engine (1 Dec 2026)

**Research only. Historical, EOD-simulated results. Not a guarantee or forecast, and not
realised P&L.** LEADER calls ship as **paper tracking only** (`leaders.PUBLISH_TO_CLIENTS = False`).

## Question

Can the engine's call logic be rebuilt on the ideas traders rely on, to produce markedly better
calls (short term, or 2–8 weeks)? The ideas tested:

- breakouts from consolidation with volume build-up;
- MACD, EMA/SMA crossovers and RSI, daily and weekly;
- weekly and daily chart patterns;
- support zones and Fibonacci levels;
- tracking the top 10–20 gainers in the NIFTY 500.

## Data and method

- **Data:** NSE `sec_bhavdata_full`, 2020 – Nov 2026. NSE holiday copies are removed, and
  splits and bonuses are adjusted using production's rule (see `nse-eod-positional-findings.md`).
- **Universe:** a NIFTY-500 proxy. Each day it is the 500 most liquid EQ-series stocks by
  60-session traded value, point-in-time, with ≥ 160 sessions listed. ETFs and fund units
  (ISIN `INF…`) are excluded.
- **Measure:** return from the next open over 5/10/20/40 sessions, minus the average universe
  stock over the same window (excess). 2020-23 and 2024-26 are reported separately.
- **t-stats:** computed on daily means and divided by √horizon to allow for overlapping windows.
- **No lookahead:** an audit truncated all data after a date, and every feature, score, filter and
  universe flag before that date was identical.
- **Scripts:** in `backtest/weekly_research/`: `features.py`, `study.py`, `study2.py`,
  `engine_sim.py`, `engine_sim2.py` and `final_eval.py`. `backtest/leaders_replay.py` replays
  the production module.

## 1. Signal by signal (excess return vs the average stock, %)

| Signal | 20d 2020-23 | 20d 2024-26 | 40d 2020-23 | 40d 2024-26 | Verdict |
|---|---:|---:|---:|---:|---|
| 20-day breakout + RVOL ≥ 2 | −0.19 | −0.25 | +0.10 | −0.17 | no edge |
| Consolidation (20d range ≤ 12%) breakout + RVOL ≥ 2 | −0.54 | +0.09 | −0.94 | +0.06 | no edge |
| Volume build-up (5d vol ≥ 2× 50d), no breakout | −0.21 | −0.24 | −0.18 | −0.48 | negative |
| Daily MACD bullish cross | +0.02 | +0.08 | 0.00 | +0.10 | no edge |
| EMA20 crosses above EMA50 | −0.13 | −0.26 | −0.86 | −0.29 | negative |
| Golden cross SMA50 > SMA200 | +0.06 | −0.02 | +0.16 | −0.48 | no edge |
| RSI < 30 | −0.19 | +0.29 | −0.27 | +0.14 | flips |
| Pullback to EMA50 in uptrend | −0.19 | −0.17 | −0.41 | −0.01 | negative |
| Fibonacci 50–61.8% retracement in uptrend | −0.31 | −0.45 | −0.34 | −0.33 | negative |
| Bounce near 20-day low (support) | −0.37 | −0.21 | −0.59 | +0.02 | negative |
| Weekly MACD bullish cross | −0.03 | +0.35 | −0.15 | +0.38 | flips |
| Weekly base breakout (8w range ≤ 15%) | −0.47 | +0.62 | −0.96 | +0.33 | flips |
| **Top-20 daily gainer** | **−0.35** | **−0.62** | +0.01 | −0.72 | **negative (t −3.5 at 5d)** |
| Top-20 daily gainer + RVOL ≥ 3, strong close | −0.48 | −0.34 | −0.19 | −0.14 | negative |
| EMA20 > EMA50 > EMA200 (stacked trend) | +0.29 | +0.38 | +0.63 | +0.57 | positive, small |
| Weekly RSI > 60 | +0.38 | +0.40 | +0.77 | +0.65 | positive |
| Weekly uptrend (above rising 30w SMA) | +0.21 | +0.18 | +0.37 | +0.31 | positive, small |
| **12-1 month momentum, top 10%** | **+1.17** | **+0.62** | **+2.52** | **+1.11** | **strongest** |
| 12-1 month momentum, bottom 10% | −1.18 | −0.91 | −2.68 | −1.41 | strongly negative |

- **Trigger events have no reliable edge.** This covers crosses, pullbacks, Fibonacci, support
  bounces, breakouts and volume spikes. Top gainers give back over the next 1–4 weeks.
- **Persistent strength does have an edge.** This covers 12-month momentum, weekly RSI and
  stacked trends.
- **Timing doesn't fix it.** Inside the strongest stocks, none of the timing triggers (breakout,
  EMA or Fibonacci pullback, RSI dip, MACD, delivery spike) improved results consistently in both
  periods.
- **Laggards as shorts:** they lag in relative terms, but their absolute return was about 0%, so
  they don't make profitable shorts.

## 2. The LEADER engine (`leaders.py`)

- **When:** at each week's last session, only while the point-in-time equal-weight top-200
  index is above its 100-session average.
- **Ranking:** each stock gets the average percentile of its 12-1 month return, its close relative
  to the prior 250-session high, and its weekly RSI(14).
- **Exclusions:** stocks that were a top-20 daily gainer that day, or that are already held.
- **Calls:** the top 10. Buy at the next open, set a 20% protective stop, and exit at the close of
  session 40.

The score was fixed without fitting weights. A momentum + 52-week-high-only score did better in
2020-23 and worse in 2024-26, so the choice was partly informed by 2024-26.

### Per call (0.35% round-trip cost)

| | Calls | Win % | Avg | Median | ≥ +10% | ≤ −10% |
|---|---:|---:|---:|---:|---:|---:|
| 2021-23, 20% stop | 1,098 | 58% | +6.5% | +3.6% | 36% | 20% |
| **2024-26, 20% stop (deployed)** | **877** | **52%** | **+2.0%** | **+0.6%** | **27%** | **24%** |
| 2024-26, no stop | 873 | 54% | +3.0% | +1.2% | 28% | 19% |

### Portfolio (80 slots of 1.25%, cash-limited, no leverage, 20% stop, 0.35% cost)

| Year | Leader engine | EW top-500 stocks, buy & hold |
|---|---:|---:|
| 2021 | +56.0% | +48.1% |
| 2022 | −3.2% | +1.9% |
| 2023 | +39.6% | +48.5% |
| 2024 | +10.9% | +22.0% |
| 2025 | +4.6% | −1.4% |
| 2026 (to Nov) | +13.1% | +6.2% |
| Worst drawdown | −15.0% | −24.6% |

- **Stock selection:** against the same capital in the equal-weight top-500 index over the same
  windows, the picks added **+0.62%/month (t 2.2) in 2021-23 and +0.57%/month (t 1.9) in
  2024-26.** This is real selection value, consistent across periods.
- **Against simply holding the index throughout:** about −0.1%/month, i.e. zero. The market filter's
  time in cash gave back the selection gain in rallies, as in 2024, but it cut the drawdown.
- **Without the stop:** 2024-26 per-call average +3.0% and portfolio +21.6% in 2024. A 20% stop
  costs roughly 1% per call. Tighter stops (ATR, EMA exits, 15%) removed most of the edge.
- **F&O-only universe:** the edge is weaker. Most leaders are mid-caps outside F&O, so these are
  **cash-delivery** calls.
- **Multiple testing:** hundreds of variants were examined across this and the positional study.
  The selection effect is the most stable finding, but treat exact figures as optimistic.

## 3. What changed in the engine

| Change | Where |
|---|---|
| LEADER module: universe (ex-ETF by ISIN), score, weekly scan, calls, EOD tracking (20% stop, 40 sessions, split rescaling) | `leaders.py` |
| Week-end runs fetch ~275 sessions once and share them with the positional scan (~55 s total run) | `runner.run_positional` |
| Report section "L. LEADER calls", labelled **PAPER TRACKING ONLY** | `runner.render_leaders` |
| State key `leaders_active` | `runner.main` |
| Daily swing (A/B/C) and positional rules | unchanged |
| Tests | `tests/test_nse_eod_leaders.py` |

## 4. Honest bottom line

- No combination of the classic indicators produced the large, consistent per-call returns hoped
  for. Daily signals and top-gainer chasing were neutral to negative.
- The one durable edge is **owning the strongest stocks while the market trend is up**, held
  for weeks without tight stops. It earns roughly +0.6%/month over the same stocks' benchmark
  windows, with about half the calls winning and one in four gaining 10%+.
- Present it as a diversified weekly list, not as individual "sure-shot" calls.
- Paper-track it for ~3 months before publishing. It is suited to cash delivery with small
  position sizes.
