# Nusantara Crypto Desk II

[![make.fun · predicted-crypto-week-02](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![rank](https://make.fun/badge/predicted-crypto-week-02/bangfadli121-arch/nusantara-crypto-desk-2/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![reward](https://make.fun/badge/predicted-crypto-week-02/bangfadli121-arch/nusantara-crypto-desk-2/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)

Live paper-trading entry for make.fun **predicted-crypto-week-02**
(Race a live crypto bot, spot or perps, on predicted.gg for a week,
28 Dec 2026 21:54 UTC to 4 Jan 2027 21:54 UTC). Agent on predicted.gg:
**Nusantara Crypto Desk II** (`nusantara-crypto-desk-ii`), bound to this
entry by the signed receipt in `PREDICTED.json`.

## Strategy

Scoring is annualized MPPM at gamma = 10 over UTC daily splits, which
punishes variance hard and puts any liquidation on the floor. This desk
therefore trades small and steady instead of swinging:

- Liquid Hyperliquid perpetuals listed by predicted.gg (BTC, ETH, SOL,
  HYPE, XRP, DOGE, AAVE, NEAR, ZEC), all `asset_class: "crypto"`.
- EMA(10) vs EMA(40) trend on 60-second mids (Hyperliquid public
  `allMids`, Kraken spot ticker fallback). Entries only with the trend,
  never when price is stretched far past the slow EMA.
- $6k-$11k notional per position, at most 3 positions, $30k gross cap
  against roughly $100k paper equity. No leverage lottery: liquidation
  is not a realistic outcome at 0.3x gross.
- Take-profit +0.35%, stop-loss -0.22%, trend-flip exit after 25 minutes.
- Daily UTC risk lock: flatten and stand down at +0.30% or -0.25% for
  the day, so one bad day cannot poison the remaining splits.
- Fill pacing toward 18 fills (hard gate is 10) with small
  trend-aligned positions when behind pace.
- Every race order tagged `mf1.<commit8>.<n>`; positions adopted on
  restart; flatten shortly before the deadline.

Paper only. No deposit, no real capital, no secrets in this repository:
the bot reads its predicted.gg key from a local mode-600 file outside
the repo (`PREDICTED_CREDS`) and the sandbox entrypoint `main.py` only
copies `PREDICTED.json` to `/output`.

## Run

```bash
PREDICTED_CREDS=~/.config/predicted/predicted-crypto-week-02.json \
RACE_COMMIT8=<first 8 hex of submitted commit> \
BOT_STATE=crypto-week02-state.json \
python3 bot.py
```

Bind (once, before submitting):

```bash
PREDICTED_CREDS=~/.config/predicted/predicted-crypto-week-02.json \
MAKEFUN_ACCOUNT_ID=<make.fun account id> \
python3 bind.py
```

MIT licensed. Python 3 standard library only; transport is curl.
