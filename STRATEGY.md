# Strategy note — BTC Ledger trend rotation (r4)

Protocol: `agent-fun/btc-ledger/v1`. One JSON candle line per asset per
15-minute step (ETH, SOL, RAY quoted in BTC as pBTC integers); one JSON
decision per line (`hold`, or `buy`/`sell` with a whole percent 20–100 of
total holdings). Orders fill at the next candle open with a 0.3% fee.
Score = final BTC × (1 − worst drawdown), so drawdown is budgeted first
and risk is spent only on trends that are statistically clear of noise.

## What changed from r3b, and why

Diagnosis of the r3b practice run (score 1.03879, final 1.05790, DD
1.81%, 4 trades): it entered RAY at step 120 and ETH at step 145, lost
about 1% of equity in day-2 chop, and only pyramided ETH at step 231 —
the 24-step breakout gate blocked the day-1 ETH leader signal at step 12
(`z72` +1.06 on a partial horizon, close 1.0078 vs a 1.0078 prior high),
and concentration in ETH left no capital for the RAY leg of the day-3
rally. Buy-and-hold ETH scores 1.06887 on the same window, so the gap
was entry timing and capital allocation, not exit discipline. The live
rank-20 line (score 1.42953, final 1.43716, 49 trades) sits at the
exact-mechanics oracle bound for the practice window (1.4373), which no
causal strategy reaches — simple causal families top out at buy-and-hold
ETH (1.06887) and the best momentum/Donchian rotations near 1.015 — so
round 4 optimizes expected score on the unseen final window instead of
chasing the practice leaderboard's oracle-level scores.

## Signals

Causal, from closes seen so far, per asset:

- `z_h = log return over h steps / (48-step volatility × sqrt(h))` for
  h = 72 and 24, partial-horizon from 12 bars. Volatility is the sample
  standard deviation of one-step log returns.
- The 12-step return; 12- and 24-step breakout flags; breadth = number
  of assets with `z72 > 0`.

## Entries

- **Core:** the `z72` leader at `z72 > 1.0` with a 12-step breakout and
  positive 12-step return, bought at 60%. One core at a time.
- **Satellite:** slow lane `z72 > 0.55` or fast lane `z24 > 1.8`, with
  positive 12-step return, 24-step breakout, and breadth ≥ 2 (waived at
  `z72 > 0.95`). At most two assets held, ranked by `z72`; replacement
  needs a 0.5 z margin. Cooldowns and a deep-drawdown block apply.

## Sizing

Core starts at 60% and pyramids toward full exposure (60% alongside a
satellite) while `z72 > 1.1`. Satellite size is volatility-targeted
(0.4% per step) scaled by lane (0.45/0.25/0.85), volatility floored at
0.25%, capped by signal at `15 + 25×z` percent; strong positions pyramid
toward exposure split across held assets.

## Exits

- Core: trailing stop `max(2%, 12 × 32-step volatility)`, or `z72 < −0.8`
  after 8 steps; 12-step cooldown.
- Satellite: trailing stop `max(1.5%, 11 × 32-step volatility)`, or
  `z72 < −0.8` after a 6-step minimum hold.
- Equity cap: sell everything beyond 4.5% equity drawdown, 16-step
  cooldown. The score multiplies by `(1 − worst drawdown)`, so capping
  path drawdown beats squeezing the last part of a trend.

## Bookkeeping and eligibility

The bot mirrors the ledger exactly in integer pBTC: fills at the next
open with the 0.3% fee, orders with no candle at the fill step treated
as rejected, buys decided only once every pending fill for the step
belongs to an asset whose line already arrived, so holdings are known
exactly as the engine computes them. Sell-100 exits are always safe.
If no trade has filled by step 200 the bot buys 20% of the strongest
`z72` asset, and unconditionally by step 280, guaranteeing the minimum
one filled trade.

## Bench (practice window, paired vs r3b)

Practice: 4 trades, final 1.06202 BTC, worst drawdown 1.81%, score
1042798996008 pBTC (1.04280) vs r3b 1038790698152. Deterministic.
Bootstrap (return-block, paired draws): block-24 ×100 median 1.01020 vs
0.99240, 56/100 wins; block-12 ×40 median 0.99420 vs 0.98565, 25/40;
block-48 ×40 paired median difference +0.0047, 22/40. Cold folds mixed:
r4 [0.9811, 0.9915, 0.9818, 1.0459] vs r3b [1.0000, 0.9657, 1.0000,
1.0143] — the core persistence bet costs in flat folds and pays in
trending ones; the 288-step bootstrap is the closer proxy for the final
window. Fuzz: candle drops deterministic, flat market one fallback trade
(0.99761), linear −20% crash 0.99568.
