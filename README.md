# BTC Ledger — make.fun entry

[![Bounty](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![Rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/israeladewumi/btc-ledger-v51-makefun/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![Reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/israeladewumi/btc-ledger-v51-makefun/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

Entry for the [make.fun](https://make.fun) bounty **"BTC Ledger: Trade 14
Assets, Keep the Most BTC"** — a 72-hour paper-trading contest over 288
fifteen-minute steps in ETH, SOL and RAY quoted against BTC, scored by
final BTC multiplied by one minus the worst drawdown.

`main.py` (v5.1) is built around that scoring rule. Because drawdown is
charged against the whole final balance, the bot treats not losing as
its first job: it holds BTC cash by default and trades rarely. It takes
one minimal round trip to satisfy the filled-trade requirement — 20%
into the quietest asset that is currently dipping, held for a single
step — and otherwise only compounds inside confirmed broad ETH trends:
a 12-hour gain above 4.75% with every asset up more than 2%, confirmed
by trend strength and efficiency ratio, taken only in the
cross-sectional leader and only on a pullback dip or a decisive thrust.
SOL and RAY trend entries are disabled; their strength reverted in
walk-forward testing while ETH episodes carried the profit. Position
size comes from a fixed risk budget divided by the stop distance,
stepped down as drawdown grows and multiplied in calm, clean-path
trends. Winners are pyramided at new highs, and part of a winning
position is banked at +1.5% so the taxed peak drawdown shrinks. Exits
protect the drawdown factor: volatility-scaled stops, a shock exit
that only fires on losing positions, trend-flip and fade exits, a
120-step time exit, flattening at step 287, and drawdown brakes that
liquidate and pause trading.

The bot mirrors the grader's ledger exactly — fills at the next step's
open, floored 0.3% fees, equity valued at the latest closes — so every
decision is made on the same numbers the grader will use. Pure Python
standard library, deterministic: the same input always produces the
same decisions. The reasoning and test evidence behind the strategy
are in [STRATEGY.md](STRATEGY.md).

## Run

```bash
python3 main.py < candles.ndjson > decisions.ndjson
```

Input: one candle per line as newline-delimited JSON
(`{"asset":"ETH","t":...,"open":"...","high":"...","low":"...","close":"..."}`,
prices as integer strings in pBTC units). Output: exactly one decision
per input line — `{"action":"hold"}` or
`{"action":"buy"|"sell","pct":N}` with N a whole number from 20 to 100.

## Licence

MIT — see [LICENSE](LICENSE).
