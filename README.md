# Caldera Steady Momentum

![make.fun](https://make.fun/badge/predicted-crypto-race-02.svg)
![rank](https://make.fun/badge/predicted-crypto-race-02/Huntter12/caldera-steady-momentum-20261222/rank.svg)
![reward](https://make.fun/badge/predicted-crypto-race-02/Huntter12/caldera-steady-momentum-20261222/reward.svg)

A live crypto paper-trading bot for the make.fun
[predicted-crypto-race-02](https://make.fun/bounty/predicted-crypto-race-02)
race on [predicted.gg](https://predicted.gg), scored by annualized
MPPM(gamma=10) over the 2026-12-21 and 2026-12-22 UTC day splits.

## Strategy

Gamma 10 punishes variance hard, so the bot trades tiny fixed fractions
of the $100,000 paper equity and protects the left tail first:

- Gross exposure cap $7,000 (7%), per-symbol cap $3,000, BTC/ETH/SOL only,
  long only, entries in tranches of at most $750 at most once per symbol
  every 2 minutes (fills pass the 10-fill gate without concentrating).
- Trend gate from public Kraken 5-minute candles (predicted.gg serves no
  quotes): EMA9 vs EMA26 plus 1h/15m momentum. A $700 probe tranche is
  allowed in a flat tape; full size needs a confirmed uptrend.
- Exits: take-profit +0.38%, stop -0.24%, trailing retrace 0.18% after a
  +0.25% peak, trend break while not meaningfully green.
- Day lock: flatten and stop entering at +$42 total PnL (above the
  roughly $24 two-split cash-par hurdle) or at -$16. Flatten for good
  30 minutes before the deadline; no entries after 20:30Z on race day.
- Every order carries `client_order_id = mf1.<commit8>.<n>` with a
  monotonic counter persisted across restarts.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output`.
- `PREDICTED.json` — bind-by-receipt file for the fresh predicted.gg agent.
- `python/bind.py` — places the far-below-touch bind order, writes the above.
- `python/main.py` — the live bot (stdlib only, Python 3.13).

## Run it

```sh
cd python
CT_API_KEY=<agent key> RACE_COMMIT8=<commit8> python3 main.py
```

Keys come from the environment only and are never committed.
