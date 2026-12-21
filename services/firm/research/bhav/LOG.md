# Real-price option-buying research log

Data: NSE F&O bhavcopies 2022-01 to 2026-12-17 (public archive), `.orion/bhav/`.
Rules: develop on out-of-sample years 2024-2025 only; 2026 is a sealed holdout scored once per final candidate.
Every variant tried is listed here and counted toward the multiple-testing bar.

| # | When | What | Result (2024-25 OOS) |
|---|---|---|---|
| 1 | 12-20 | 8 option-buyer rules (buildup, cheap_breakout, trend, writers, pcr_fade, vol_spike, iv_below_rv, breakout20) x 4 holds x index/stock = 64 tests | none significant; best cheap_breakout 5d index +38% n48 t1.73; trend/buildup on stocks significantly negative (t -4 to -6). Blind: index -3 to -6%, stock -2 to -6% |
| 2 | 12-20 | LightGBM (31 features) walk-forward, threshold from training preds | almost no trades pass threshold (train preds overconfident); 1d stock +14% but t 0.27 from outliers |
| 3 | 12-20 | cleaned labels (no expiry-day entries, open within 0.5-2x prior close) + daily top-k picks (k=1/2/5) | top picks +1 to +6%/trade vs blind -3.5 to -9%; best 5d top1 stock +6.0% t 1.34; nothing significant (15 tests) |
| 4 | 12-20 | Pre-results IV run-up straddle (results days from real IV crush), entry 1/2/3/5 sessions before, exit A close ("pre") or A+1 ("through"); 8 tests | Edge REAL gross: L1 pre +2.2% (t 4.6, n 1107). Net: -0.1% at 1% half-spread, +0.9% at 0.5%, +1.3% at 0.3% (t 2.7). "through" loses 4-7% (IV crush) as theory says. |
| 5 | 12-20 | Pre-results conditioned on same stock's previous run-up (ex-ante), quartiles x 2 entries x 2 spreads | no monotone pattern; no help |
| 6 | 12-20 | CE/PE premium-chart breakouts (own 5-day high) +/- OI rising/falling, +/- underlying confirm; 1/3/5d; 24 tests | all lose, even GROSS; stock versions significantly negative (t -2 to -10): buying after a premium breakout buys it dear |
| 7 | 12-20 | Mirror: buy after premium 5-day LOW, +/- OI, +/- underlying against; 24 tests | all lose except dip_oi_dn 5d stock +2.5% t 0.43 (noise) |
| 8 | 12-20 | Pre-results candidate fixed (top100, L1, exit A close), 2026 HOLDOUT opened | holdout +6.8% net (t 2.7) BUT contaminated: IV-crush detection also catches unscheduled news shocks (e.g. ITC 2026-01-02 +365%), i.e. hindsight |
| 9 | 12-20 | Split by results-season window (Jan10-Feb15, Apr10-May20, Jul10-Aug15, Oct10-Nov15) +/- pre-entry IV run-up, 4 entry/exit timings | in-season: L1 pre net +0.25% dev / -0.65% 2026; +runup +2.9% (t1.6) / +1.5% (t0.6). Profit lived in out-of-season (shock) events = look-ahead. CANDIDATE REJECTED |
| 10 | 12-20 | Post-results drift: after IV crush, buy CE/PE in the reaction's direction at A+2 open (all ex-ante), |z|>=0/1/2/3, 3/5/10d; plus post-crush straddle; 18 tests | best drift z>=1 5d +6.8% net but median -4.9%, t 0.43, 2023 negative; straddles lose. Not significant |
| 11 | 12-20 | HOLDOUT 2026 for the two best dev candidates (fixed as-is) | cheap_breakout index REJECTED (2026: -27%/-9%/-8%). Post-results drift z>=1 5d SURVIVED: 2026 +17.5% net/trade (n137); all 5y n626 +9.1% net, median -5%, trade-t 3.45, quarter-cluster t 1.56, 13/20 quarters positive, 2023 negative |
| 12 | 12-20 | Drift robustness | drop top 1/2/5% trades: +6.2/+4.2/-0.7% (right-tail edge). Calls +14.3% (n431) vs puts -2.3% (n195) [post-hoc]. Neighbours z>=1.5 5d +12%; 3d/10d weaker after trimming. Point-in-time liquidity top100: +10.8% (quarter-t 1.59) |
| 13 | 12-20 | Rs 1 lakh account sim, Rs 45k per position, strongest reaction first | 1 slot: Rs 3.1L final, maxDD -79%. 2 slots: Rs 5.2L (CAGR ~41%), maxDD -52%. Random same-day picks (300 runs): median Rs 6.8L, 10th pct Rs 5.1L, none below Rs 1L |

## Status
Only surviving option-buying candidate: **post-results drift** (buy the ATM monthly CE after a >=1 sigma up reaction on the results day / PE after a down reaction, at the second session's open, hold 5 sessions). Real prices, ex-ante, survived the 2026 holdout. Weaknesses: profit comes from the right tail (median trade loses ~5%), clustered by results season (quarter-level t ~1.5), deep drawdowns. Next: paper-trade it live (nightly bhavcopy -> next-morning signals) before any money.

## 14. Live desk replay (2026-12-20)
`replay_live.py` runs the production signal code (`orion/swing/signals.py`) day by day over the bhavcopies
(point-in-time top-100 by ATM volume, 250-session history) and prices trades at real opens/closes.
n=532 traded (84 failed the entry filter), net +9.5%/trade, median -5.4%, win 46%, t 3.28, quarter-t 1.38.
By year: 2022 +8.2%, 2023 -4.1%, 2024 +13.7%, 2025 +9.6%, 2026 +19.2%. CE +15.4% (n 374), PE -4.5% (n 158).
Trimmed top 1/2/5%: +6.1 / +4.3 / -0.5%. Matches the research (post.py) - the desk trades what was tested.

## 15. Sizing and market tailwind (2026-12-20) - candidate REJECTED
`lots.py` (real lot sizes, monthly from Aug 2024; earlier = Aug 2024) + `sizing.py`.
One-lot cost median ₹21k (p90 ₹35k). ₹1L account results swing wildly with stake/slots/order: ₹45k x2 ends ₹18k
(-95% DD); ₹30k x3 calls-only ends ₹5.2L; ₹20k x5 ends ₹1.7L (-80% DD). Path-dependent, no stable answer.
Tailwind: the same-side NIFTY ATM monthly option bought/sold on the same days returned +13.8% vs the stock option
+8.7% (excess -5.1%, quarter-t -0.61, corr 0.50). Stock CEs: +36% when NIFTY rose during the hold, -21.5% when it
fell. NIFTY CE pricing sane (-6.1% + 40x the % move). The "post-results drift" is a market-direction bet during
results seasons that happened to rally; picking the stock adds nothing. Not deployed.

## 16. Daily trend-pullback and reversal-pullback (2026-12-20) - nothing
`trend.py`: continuous back-adjusted futures; setups TP_ema_resume, TP_rsi_resume, TP_rsi_dip, TP_ema_dip,
REV_pullback (20d-high break after a downtrend, pullback holding the prior low, resumption), REV_break; top-100
stocks + NIFTY/BANKNIFTY; ATM monthly options at real prices, holds 3/5/10. 89 tests (dev 2022-25): none passes;
best TP_rsi_dip stocks CE 5d +3.6% net, t 0.32, vs same-day all-stock options +3.9% (t 0.97).
Underlying check: the dip-buy's +0.65%/5d move is market drift (vs all stocks +0.15%, t 0.80) and negative in 2026.
No stock-selection edge from daily pullback/reversal patterns, in options or the stock itself.

## 17. Risk:reward on the pullback setups (2026-12-20) - nothing
`rr.py`. Time exits got win ~38%, payoff ~1.5 vs ~1.6 needed to break even. Premium stops/targets (-30/-50% vs
+50..+200%): every combo -4.7% to -10.4% per trade (t -7 to -9). Chart levels (stop = 5-day pullback low, target =
20-day extreme, per-trade R:R median 1.44, p10 0.16, p90 9.2): -3.1% all; filtering R:R>=1/1.5/2/3 gives
-3.7/-3.7/-3.4/-4.4% - higher R:R just trades win rate for payoff (target hit 36% -> 10%, stop 51% -> 81%).
Stops/targets can't create an edge when the entry has no directional edge.

## 18. Defined-risk NIFTY selling at real prices (2026-12-20) - nothing
`sell_nifty.py`: iron condors (short at F -/+ k*EM, k 0.5/1/1.5; wings 0.5/1 EM) and iron flies (wings 1/1.5/2 EM),
entry at the close 1-4 sessions before weekly expiries and 5/10/20 before monthlies, held to settlement or 2x-credit
stop. NOTE: on expiry day the bhavcopy "settle" of an option is the INDEX settlement price - value legs at intrinsic
from it (first run showed fake 100% win rates). Earlier studies exit >= 4 days before expiry (replay: 0 exits on
expiry; h10 labels: 214 of 191k rows exit on/after expiry, immaterial).
117 tests (dev 2022-25): best t 1.86 (monthly k1.5 condor, n 36); weekly ~0 (best +₹196/lot/trade, t 0.8).
Gross P&L is only ~1-5% of the credit: on real prices NIFTY premium is roughly fair, the VIX>realised gap does not
reach the ATM-straddle seller after the occasional large move. 2026 holdout favours monthly flies (n 11) - the
opposite of dev, so noise. Expiry-day intraday entry can't be tested on daily files.

## 19. Real spreads + cheap-volatility buying (2026-12-20)
Real half-spreads from prod chain_snapshots (bid/ask, Dec 1-18): NIFTY ATM 0.11%, BANKNIFTY 0.15%, FINNIFTY 0.8%,
liquid stocks 0.3-0.7% (ITC 1.4%; ~14 snapshots each). Labels assumed 0.5% index / 1% stock -> costs were ~0.8-0.9
pp per round trip too high. `cheapvol.py` re-costs with real spreads.
Rules (IV vs RV20/RV60, IV rank, squeeze, vol breakout) x straddle / trend leg x 3/5/10d, 100 tests: none passes
3.3 absolute. Cheapness IS a real relative signal: cheap straddles beat the same-day average straddle (ivrank<10%
stocks strad t_vs 3.2-5.7), but most still lose net. Best absolute: stocks straddle when iv<0.8*RV60 & ivrank<30%,
10d: +3.3% net, median -11%, t 1.66, vs all +5.2% (t 3.4); years -10/+16/+3/+1, 2026 holdout +4%. Index trend leg
iv<0.8*RV20 10d +28% but n 136 on 87 days, t 1.4, 2026 +4%. Marginal; worth revisiting with intraday data/exits.
Dhan v2 POST /v2/charts/rollingoption: minute OHLC+IV+OI for expired index & stock options, ATM+-10 strikes, 5 years
(Data APIs plan ₹499/mo; per-call range/limits to confirm).

## 20. Intraday NIFTY option buying on REAL minute prices (2026-12-20) - nothing
Data: 5y of NIFTY weekly (expiryCode 1) ATM+-5 CE/PE 1-minute bars via the new OpenAlgo /expiredhistory endpoint
(.orion/expired/NIFTY_WEEK1, 16,280 requests, ~10M bars). Engine research/oa_expired/intraday.py: real fills at next
minute open, half-spread max(0.15%, ₹0.10), full fees; random-entry control (same day/window, random side, same exit).
987 dev days (2022-25), 49 tests: ORB15/30, 5m EMA pullback (prod-like), momentum burst, expiry-afternoon breakout,
15m-break scalps x exits (25/50, 30/100, 50%+time, trailing, chart stop). Best t 0.86 (ORB30 trail, expiry days,
+3.4%, n 208, 2025 negative). EMA pullback 5m normal days -0.5..+0.4% (n 1510), no better than random. Scalps lose
-1.6% (normal) / -3.9% (expiry) per trade, t -11..-22. Expiry-afternoon breakouts lose 10-17%.

## 21. 5m/15m intraday on real minute prices + expiry-day breakout (2026-12-20) - LEAD, unproven
`research/oa_expired/tf.py`: EMA pullback / momentum / N-bar breakout on 5m and 15m, 7 exits, random control; 72
tests, dev: none significant. Normal days ~0 everywhere. Lead: 15m 6-bar breakout on EXPIRY days, chart stop
(opposite side of the 90-min range, 60% premium floor), ATM expiring option, exit 15:25: +8.1% dev (each year
positive), 2026 holdout +13.6% (n 98); edge vs random +15-19 pts. Lottery payoff: median -62%, 28% win, drop top 2%
-> negative. `expiry_breakout.py` robustness: 72 variants (10/15/30m bars, lookbacks, entry cut-off, 4 exits): 93%
positive on average, but max t 2.4, only 11% positive in every year, trimmed-2% mostly negative. 1 lot (75), original
spec: 488 trades 2022-26, +₹1.32L total (₹271/trade, avg premium ₹3.2k), 2022 -₹13k, worst drawdown -₹65k,
21-loss streak. Next: confirm on another index (BANKNIFTY weeklies 2022-24, SENSEX) before paper trading.

## 22. Cross-market check of the expiry-day breakout (2026-12-20) - REJECTED (did not replicate)
Same rule, untuned (`research/oa_expired/exp_rule.py`), real minute data via OpenAlgo /expiredhistory, expiry days
and the day before:
- NIFTY (where found): expiry +7..+13%, day-before +2.5..+5.7%, other days -1..-2%.
- BANKNIFTY (weekly to Nov 2024, then monthly): expiry -7.3% (15m/6), 2024 -34%, 2025 -26%; day-before +3..+5%.
- SENSEX (188 expiries 2023-26, detected from data): expiry ~0 (-2.9..+5.5%, t<=0.7); day-before +4..+6% (t 2.2 best),
  mostly 2023, 2026 negative.
- 9 stocks (monthly, physical settlement): expiry -17..-31%, day-before -7..-12% (t -2.5..-3). TATAMOTORS skipped
  (symbol gone after the 2025 demerger).
- Pooled 3 indices: expiry +2..+8%, day-before +4%, both t<1 day-clustered, negative after trimming top 2%.
- MCX: Dhan's expired-options data has no MCX; Orion has only ~1-2 recorded MCX option expiries. Not testable.
Conclusion: NIFTY's expiry result is most likely chance (best of ~200 intraday tests). No option-buying edge found.

## 23. Production index-options desk replayed on real data, 2022-2026 (2026-12-20) - NO EDGE
`research/oa_expired/prod_replay.py`: Orion's own IntradayEngine/run_session with production's live config
(.orion/prod_config.json), NIFTY only, real 1m index OHLC (OpenAlgo /history) and real 1m option prices
(OpenAlgo /expiredhistory; next-week expiry on expiry days, as the desk's min-days rule picks). No LLM (deterministic
review). 1 lot of 65.
- Production costs (0.5% half-spread): 591 trades, net -₹64,481, avg -1.3% of premium, win 31%, t -0.84, max DD -₹97k.
  By year ₹: 2022 -37.8k, 2023 +0.1k, 2024 -32.5k, 2025 +4.8k, 2026 +1.0k.
- Real NIFTY spread (0.15%): net -₹29,743, avg -0.6%, t -0.25, max DD -₹66k; 2025 +16k, 2026 +9k.
- Exits: stops -₹4.5L, trails +₹3.3-3.5L, targets +₹54k (8 trades). Expiry days no different. PE side worse than CE.
Conclusion: the live desk is break-even to slightly negative before any LLM review; no evidence of edge.

## 24. Candlestick price action + volume on NIFTY options, real data (2026-12-20) - NONE PASS
`research/oa_expired/pa.py`: real NIFTY 1m OHLC -> 5m/15m candles; volume = all NIFTY weekly options traded (ATM±5)
vs the same time slot's 20-day median. 9 patterns (doji reversal/trend, pin bar, engulfing, big bar + volume,
big-bar fade, volume rejection, inside-bar break, volume spike) x 2 TFs x 4 exits (1R/2R/3R on spot, hold) = 72 tests,
dev 2022-25 (~20-1900 trades each). Control: same minute and stop distance, random side.
Best t 0.61 (15m volume spike, hold: +4.7%, but -3% in 2024/25/26, negative after trimming top 2%).
47 of 72 negative; 15 at t <= -2.5. Patterns are no better than the random-side control (pin bar 15m -11% vs -11%).

## 25. Stop placement: fixed premium points and stop width (2026-12-20) - NOTHING
On the #24 signals (12,586 NIFTY ATM trades 2022-26) plus 3 random entries a day:
- Fixed premium points SL10/TP30 (user's rule): SL hit 74%, TP 22%, net -3.1%/trade (-₹138/lot), t -6.3; random entries
  SL10/TP30 -3.5%. Breakeven needs ~27% TP hits after costs. Expiry days -7% (10 pts = ~25% of a ~40 premium).
  Variants SL10/TP20, 15/45, 20/40, 20/60: -3.1..-4.1%, signals = random. No pattern positive by t.
- Stop width on the spot chart: pattern stop 1x (hit 68%) -2.0%, 2x -3.0%, 3x -3.2%, no stop -4.7%. 30% of stopped trades
  later reached +2R the same day (noise, as for random). Wider/no stops do not help.

## 26. Chart trend + option-chain confirmation on real minute data (2026-12-20) - helps a little, still no edge
`research/oa_expired/greeks.py`: #24 chart signals (12,373 NIFTY ATM trades 2022-26) split by chain features from
the 1m ATM±5 data: OI flow (put minus call OI added, 30 min and since 09:30), PCR change, ATM IV change, IV/RV20,
straddle expansion. Also chain-only direction at 10:30/11:30/13:00.
- All three OI/PCR checks agree with the chart: hold-to-close 0.0%/trade (n 3,363, t -0.1) vs -3.0% when they don't;
  the difference +2.8 pts, t 1.26 (20 quarters): not significant. Years +6/+4/0/-10/-1; median -13%.
  + straddle rising -2.0%; normal days -0.7%; expiry +1.5% (2025 -23%).
- IV rising / cheap IV / straddle rising: no help (-1.4..-4.0%).
- Chain-only direction: -2.6..+1.5%, all |t| < 1.6, about a coin flip.
Conclusion: OI confirmation lifts chart signals from losing to roughly breakeven, not to profit.

## 27. Swing on ₹1 lakh: cash vs 1.5x MTF vs 30-75 day options, calls and puts (2026-12-20)
`research/bhav/swing.py` on the F&O bhavcopy 2022-26 (underlying = `und`, or the front future before mid-2024;
the files hold only the next two monthlies, so options are 30-75 days, rolled at <15). Signals: NIFTY/BANKNIFTY
EMA10/50 trend (+ put mirror), monthly top-5 6-month momentum with NIFTY > 100d avg (+ weakest-5 puts), 52-week-high
breakout on 1.5x futures volume (+ 52-week-low puts). Entries/exits at the next close, real fees, 0.3% / 1.5%
half-spread (index / stock far month).
Per trade (t by quarter): index trend cash +1.6% (t 1.55), ATM calls +36.9% (t 1.21), ITM calls +21% (t 1.08; years
+46/+50/-23/+6/+35); momentum cash +1.8% (t 0.66), ITM calls +17.8% (t 1.14); breakout cash +0.6% (t -0.59), options
-3..-7%; every put version loses (t -1.5 .. -5.8).
₹1L portfolio (NIFTY buy & hold ₹1.43L, -16% DD): index-trend calls 50%/trade ₹3.8-5.3L but -70..-88% DD (2023 +264..662%,
2024 -63..-81%); 25%/trade ₹1.9-2.0L, DD -32..-59%; smaller sizes can't buy one index lot. Breakout cash ₹1.60L (-21% DD),
momentum cash ₹1.27L (-44% DD); MTF never better risk-adjusted; stock far-month options often trade 0-13 contracts/day.
Conclusion: nothing significant; the only consistent-ish one is index trend via ITM calls (direction proven over 16y on
futures), but ₹1L forces 25-50% per trade -> very large drawdowns.

## 28. Production stock-options desk, all 6 setups, 6 stocks, real 1m option prices 2024-26 (2026-12-20)
`research/oa_expired/replay_setups.py --desk stock-options` on RELIANCE, HDFCBANK, ICICIBANK, SBIN, INFY, TCS.
All six setups together: 1,309 trades, -₹3.33L, 34% winners, -2.4%/trade, t -3.78; every stock and every year negative.
EMA pullback 1,088 trades -₹3.01L (t -3.76, 0/6 stocks positive); liquidity sweep 238 -₹52k (t -2.43); ORB 25 -₹21k;
SD zone 12 -₹12k; FVG 17 -₹9k; VWAP reversion 1 trade. Rejected: the intraday stock-options desk loses on real prices.
