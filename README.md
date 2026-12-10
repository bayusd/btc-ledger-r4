[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/bayusd/btc-ledger-r4/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/bayusd/btc-ledger-r4/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

# BTC Ledger bot — core-plus-satellite volatility-normalized trend rotation

Entry for make.fun competition
`u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4`
(BTC Ledger: Trade 14 Assets, Keep the Most BTC), protocol
`agent-fun/btc-ledger/v1`.

The bot is a single Python program (`main.py`, standard library only,
deterministic). It reads one JSON candle line per 15-minute step and asset
on stdin — ETH, SOL and RAY quoted in BTC, prices as pBTC integer strings —
and answers each line with exactly one JSON decision on stdout
(`{"action":"hold"}` or `{"action":"buy"|"sell","pct":N}`, N a whole
percent of total holdings from 20 to 100), flushed before the next line is
read. Orders fill at the asset's next candle open with a 0.3% fee. The
grader runs it as `python3 -P -s /bot/main.py` with this directory mounted
at `/bot`.

## Strategy

The score is the final BTC balance times one minus the worst drawdown, so
the design budgets drawdown first and only spends risk when a trend is
statistically clear of the noise. Round 4 keeps the round-3 z-score
rotation as the satellite layer and adds an early core lane plus a breadth
gate, after a paired bench showed the previous entry entered the practice
window's day-3 rally late and concentrated in one asset while a second
asset's leg went uncaptured.

**Signals** (causal, from closes seen so far). For each asset,
`z_h = log return over h steps / (48-step return volatility * sqrt(h))`
for h = 72 and 24, computed on partial horizons from 12 bars so a young
trend is visible early — a t-statistic-like trend strength — plus the
12-step return, 12- and 24-step breakout flags, and cross-sectional
breadth (how many of the three assets have `z72 > 0`). Volatility is the
sample standard deviation of one-step log returns.

**Core lane.** When no core position is open, the cross-sectional leader
(the asset with the highest `z72`) is bought at 60% of holdings as soon as
`z72 > 1.0` with a 12-step breakout close and a positive 12-step return —
conditions a genuine young trend meets within its first hours, while the
slow lane's 24-step breakout gate still blocks entry. The core is held
with a wide exit: a trailing stop of `max(2%, 12 * 32-step volatility)`
below the peak close, or a trend break at `z72 < -0.8`, then a 12-step
cooldown. While `z72 > 1.1` it pyramids toward full exposure (60% when a
satellite position shares the book), in steps of at least 20%.

**Satellite lane.** The remaining capital runs the two-lane rotation:
slow lane at `z72 > 0.55`, fast lane at `z24 > 1.8`, both requiring a
positive 12-step return, a 24-step breakout close, and breadth of at
least 2 (waived for a strong `z72 > 0.95` signal, which is its own
confirmation). At most two assets are held in total, ranked by `z72`; a
held asset is replaced only when a challenger beats it by 0.5 in z.
Entries are blocked during per-asset cooldowns and when equity is already
deep in drawdown.

**Sizing.** Satellite initial size is volatility-targeted (target 0.4%
per step) scaled by lane (0.45 slow, 0.25 fast, 0.85 strong), with
volatility floored at 0.25% so quiet assets are not oversized, and capped
by signal strength at `15 + 25*z` percent so marginal signals start
small. Strong satellite positions pyramid toward exposure split across
held assets.

**Exits.** Satellite trailing stop `max(1.5%, 11 * 32-step volatility)`;
trend break at `z72 < -0.8` after a minimum hold of 6 steps; an equity
drawdown cap sells everything when equity is more than 4.5% below its
peak, then cools down for 16 steps: since the score multiplies by
`(1 - worst drawdown)`, capping the path drawdown is worth more than
squeezing the last part of a trend.

**Bookkeeping.** The bot mirrors the ledger exactly in integer pBTC:
fills applied at the next candle's open with the 0.3% fee, orders whose
asset has no candle at the fill step treated as rejected, and buys only
decided once every pending fill for the current step belongs to an asset
whose line has already arrived this step, so total holdings are known
exactly as the engine computes them. Sell-100 exits are always safe.

**Eligibility fallback.** If no trade has filled by step 200, the bot buys
20% of the strongest-`z72` asset, and unconditionally by step 280,
guaranteeing the minimum one filled trade without meaningfully risking
the drawdown budget.

## Local bench (practice window)

On the kit's practice dataset the bot makes 4 trades, finishes at
1.06202 BTC with a worst drawdown of 1.81%, for a score of
1042798996008 pBTC (1.04280 BTC) — against the previous live entry's
1038790698152 pBTC. Two runs produce byte-identical decision logs.
Paired held-out bench against that entry (same draws): return-block
bootstrap block-24 x100 median 1.01020 vs 0.99240 (56/100 paired wins),
block-12 x40 median 0.99420 vs 0.98565 (25/40), block-48 x40 paired
median difference +0.0047 (22/40). Cold 72-step folds are mixed (median
0.9867 vs 1.0000; the core lane costs in two flat folds and gains in the
two trending ones). Robustness: random candle drops of 2%/5%/10% stay
deterministic with no crash; a flat market fires the fallback for exactly
one trade (score 0.99761, eligible); a linear -20% crash scores 0.99568
as the core exit and drawdown cap keep the book near cash.
