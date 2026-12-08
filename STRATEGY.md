# BTC Ledger v5.1 — strategy summary

## What the score rewards

The contest runs 288 fifteen-minute steps with a 0.3% fee on every fill
and a 20% minimum trade size. The score is the final BTC balance
multiplied by one minus the worst drawdown along the way, and at least
one trade must fill. That formula shapes everything: a drawdown is not
just a temporary dip, it is a percentage tax on whatever balance the
bot ends with. So the first job is not losing, and the bot spends most
of its life holding BTC cash.

## The two reasons it trades

**The mandatory round trip.** The rules require a filled trade, so the
bot takes exactly one small one: 20% into whichever asset is both
dipping on the latest candle and the quietest over the last 48 steps,
held for a single step with a 2% crash guard. It starts looking at
step 100 and is forced by step 220. Timing the trade on a dip in a
quiet asset keeps both the adverse drift and the variance of this
unavoidable exposure as small as possible.

**Confirmed broad ETH trends.** The only other entries are trend
trades, and only in ETH. Across hundreds of walk-forward windows, SOL
and RAY strength tended to revert while ETH episodes carried the
profit, so their sizing multiplier is set to zero. An ETH entry needs
all of the following at once: a 12-hour gain above 4.75%, every asset
up more than 2% over the same 12 hours, trend-strength and
efficiency-ratio confirmation, the strongest 48-step momentum
z-score of the three assets, volatility inside a cap, and an entry
trigger that is either a pullback dip or a decisive 8-step thrust —
the mediocre entries in between are skipped. Nothing new opens after
step 250, because a late entry cannot earn back the round-trip fee.

## Sizing, pyramiding and banking

Position size comes from a fixed risk budget divided by the stop
distance, so wider stops mean smaller positions. A drawdown governor
steps the size down as losses deepen. In calm, clean-path trends —
low 48-step volatility with a high efficiency ratio — the size is
multiplied by 2.2, because testing measured the smallest adverse
excursion exactly in those conditions: the same drawdown budget buys
more exposure where trends run smoothest. Winning positions are
pyramided with up to three full-size adds at new highs after a 0.4%
gain. Once a position is 1.5% in profit, part of it is sold: the
banked slice can never be given back, which shrinks the peak-to-exit
drawdown the score taxes while the remainder keeps riding the trend.

## Exits

Exits exist to protect the drawdown factor. Stops scale with
volatility behind a 1.8% floor and trail the peak. A shock exit ends
a position on one violent candle, but only while it is losing —
profitable positions ride through single-candle noise. Trend-flip
and momentum-fade exits close positions whose premise has gone, a
120-step time exit closes ones that never paid, and rotation moves
into a clearly stronger trend elsewhere. Everything flattens at step
287, the last step whose sell can still fill. Above all of this sit
the brakes: at 1.5% drawdown the bot liquidates and pauses, and at
3.5% it stops trading altogether.

## What was tested and rejected

High-frequency rotation loses money net of the 0.6% round-trip fee in
every walk-forward fold; the practice window's leaderboard optimum is
a hindsight rotation path that cannot transfer to a fresh window.
Staged probe entries at a calmer gate and short mean reversion were
also tested and rejected — both fail once the drawdown tax is charged
honestly. The shipped configuration was selected on tune folds and
checked on held-out and fresh boundary windows before shipping; on
the practice window it scores 1,013,067,153,792 pBTC with a 1.2467%
worst drawdown over 5 trades.

## Implementation notes

The bot replays the grader's ledger exactly: decisions fill at the
next step's open, fees are floored integer arithmetic, and equity is
valued at the latest closes, so decisions use the grader's own
numbers. Features are causal — log returns over 1 to 96 steps, 48-step
volatility and efficiency ratio, EMA-based trend strength, z-scores,
and distance from the 48-step high — computed only from candles
already seen. Standard library only, no clock, no randomness: two
runs on the same input produce byte-identical output.
