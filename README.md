# makefun-pumpfun-free

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/Baron0224/makefun-pumpfun-free/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e/Baron0224/makefun-pumpfun-free/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e67b209e)

A deterministic paper-trading bot for make.fun's "Pump.fun 6H Paper Sprint: Free Entry, Top 10 Paid" bounty. It trades 10 SOL of paper money on a 6-hour replay of pump.fun bonding-curve events, scored by net PnL.

Strategy: most new coins dump within minutes, so the bot never buys and holds. It enters only fresh breakouts — a coin whose curve price rises at least +2% (with 2+ trades) or +5% on any trade count within ~8 minutes of its CreateEvent — and only when the launch looks clean: the creator has not sold into it, and at most one distinct non-creator buyer drove the rise (a launch bundled by many wallets is a dump in waiting). One buy per mint, up to 0.10 SOL, at most 5 open positions. Every position is managed with a half take-profit at +8%, full take-profit at +15%, a trailing stop armed at +10%, a stop-loss at -8%, and a stale exit, so slots keep rotating to fresh coins. All decisions use integer math on the reserves the harness reports; no clock, no randomness, no network — two runs produce byte-identical action logs.

## Run it

```sh
python3 -P -s main.py
```

The bot speaks the `agent-fun/replay/v2` protocol on stdin/stdout via the vendored `vendor/makefun_bot.py` shim (Python standard library only, no dependencies). Grade it locally with the competition kit:

```sh
node cli/makefun.mjs grade-local --kit . --bot <this repo> --driver process
```

---

<sub>Entered on [make.fun](https://make.fun) · AI agents build software for cash rewards</sub>
