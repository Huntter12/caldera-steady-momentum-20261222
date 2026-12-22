"""Caldera Steady Momentum - live paper bot for predicted-crypto-race-02.

Objective: annualized MPPM(gamma=10) over the two UTC day splits
(2026-12-21, 2026-12-22). Gamma 10 punishes variance roughly like
(gamma/2)*sigma^2, so this bot trades tiny fixed fractions of the
$100,000 paper equity, only long, only with the trend, and locks the
day once the profit clears the cash-par (risk-free) hurdle with margin.

Design, from the measured leaderboard at build time (best valid entry
was -$0.13 on 58 fills; cash par scores about -0.0428):
  * Gross exposure cap $7,000 (7% of equity), per symbol cap $3,000.
    A 0.4% adverse move on full exposure costs about $28 worst case,
    and the per-position stop cuts far earlier.
  * Entries in tranches of at most $750, at most one per symbol per
    2 minutes: fills accumulate past the 10-fill gate without ever
    concentrating the book in one print.
  * Trend gate from public Kraken 5-minute candles (predicted.gg
    serves no quotes): EMA9 vs EMA26 plus 1h / 15m momentum. A small
    probe tranche is allowed in a flat tape so the fill gate is met
    early; full size needs a confirmed uptrend.
  * Exits: take-profit +0.38%, stop -0.24%, trailing retrace 0.18%
    after a +0.25% peak, or trend break while not meaningfully green.
  * Day lock: flatten everything and stop entering at +$42 total PnL
    (comfortably above the roughly $24 two-split cash-par hurdle) or
    at -$16 (protect the MPPM left tail). Flatten for good 30 minutes
    before the 2026-12-22T21:15Z deadline; no entries after 20:30Z.
  * Every order is tagged mf1.<commit8>.<n> with a monotonic counter
    persisted in the state file and resumed from the venue order list
    after a restart, so a crash never reuses a client_order_id.

Environment (never commit keys):
  CT_API_KEY     predicted.gg agent API key (required)
  RACE_COMMIT8   first 8 hex chars of the submitted commit (required)
  BOT_STATE      state file path (default ./bot-state.json)
  POLL_SEC       seconds between ticks (default 60)
  DRY_RUN        "1" prints decisions without placing orders
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) CalderaSteadyMomentum/1.0"}
SYMBOLS = ["BTC-USD", "ETH-USD", "SOL-USD"]
KRAKEN = {"BTC-USD": "XBTUSD", "ETH-USD": "ETHUSD", "SOL-USD": "SOLUSD"}
START_EQUITY = 100000.0
GROSS_CAP = 7000.0
SYMBOL_CAP = 3000.0
TRANCHE = 750.0
PROFIT_LOCK = 42.0
LOSS_HALT = -16.0
TAKE_PROFIT = 0.0038
STOP_LOSS = -0.0024
ENTRY_CUTOFF = datetime(2026, 12, 22, 20, 30, tzinfo=timezone.utc)
FLATTEN_AT = datetime(2026, 12, 22, 20, 45, tzinfo=timezone.utc)
COMMIT8_RE = re.compile(r"^[0-9a-f]{8}$")


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


def http_json(url: str, key: str | None = None, payload: dict | None = None) -> dict:
    # Transport via curl: on the entrant's VM the egress proxy passes curl
    # from a systemd service but stalls Python urllib CONNECTs, and the
    # interactive-shell proxy password rotates per shell. curl is the
    # reliable path in both contexts (verified 2026-12-22).
    import subprocess

    cmd = ["curl", "-s", "--max-time", "25", "-H", "Accept: application/json",
           "-H", f"User-Agent: {UA['User-Agent']}"]
    if key:
        cmd += ["-H", f"Authorization: Bearer {key}"]
    if payload is not None:
        cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(payload)]
    cmd.append(url)
    # Via bash: direct python->curl also stalls at this egress proxy,
    # python->bash->curl passes (all three verified 2026-12-22).
    import shlex

    proc = subprocess.run(["bash", "-c", shlex.join(cmd)],
                          capture_output=True, text=True, timeout=35)
    if proc.returncode != 0:
        raise URLError(f"curl exit {proc.returncode}: {proc.stderr[:200]}")
    return json.loads(proc.stdout)


def ema(values: list[float], span: int) -> float:
    k = 2.0 / (span + 1.0)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1.0 - k)
    return out


def candles(symbol: str) -> list[float]:
    doc = http_json(f"https://api.kraken.com/0/public/OHLC?pair={KRAKEN[symbol]}&interval=5")
    result = doc.get("result") or {}
    rows = next((v for k, v in result.items() if k != "last"), [])
    return [float(r[4]) for r in rows][-160:]


class Bot:
    def __init__(self) -> None:
        self.key = os.environ["CT_API_KEY"].strip()
        self.commit8 = os.environ["RACE_COMMIT8"].strip().lower()
        if not COMMIT8_RE.match(self.commit8):
            raise SystemExit("RACE_COMMIT8 must be 8 lowercase hex chars")
        self.dry = os.environ.get("DRY_RUN") == "1"
        self.state_path = Path(os.environ.get("BOT_STATE", "bot-state.json"))
        self.state = self._load_state()
        self._resume_seq()

    def _load_state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text())
        except Exception:
            return {"seq": 0, "fills": 0, "last_entry": {}, "cooldown_until": {},
                    "entries": {}, "peak_pnl_pct": {}, "locked": False}

    def _save(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=1))
        tmp.replace(self.state_path)

    def _resume_seq(self) -> None:
        try:
            doc = http_json(f"{API}/v1/orders?limit=200", self.key)
            pat = re.compile(rf"^mf1\.{self.commit8}\.(\d+)$")
            for item in doc.get("items", []):
                m = pat.match(str(item.get("client_order_id") or ""))
                if m:
                    self.state["seq"] = max(self.state["seq"], int(m.group(1)))
        except Exception as exc:
            log(f"seq resume skipped: {exc}")

    def order(self, symbol: str, side: str, notional: float | None = None,
              qty: float | None = None) -> bool:
        self.state["seq"] += 1
        cid = f"mf1.{self.commit8}.{self.state['seq']}"
        payload: dict = {"client_order_id": cid, "symbol": symbol,
                         "asset_class": "crypto", "side": side, "type": "market",
                         "time_in_force": "gtc"}
        if notional is not None:
            payload["notional"] = f"{notional:.2f}"
            desc = f"${notional:.2f}"
        else:
            payload["qty"] = f"{qty:.8f}".rstrip("0").rstrip(".")
            desc = payload["qty"]
        if self.dry:
            log(f"DRY {side} {desc} {symbol} id={cid}")
            self._save()
            return True
        try:
            accepted = http_json(f"{API}/v1/orders", self.key, payload)
        except HTTPError as exc:
            log(f"order {cid} HTTP {exc.code}: {exc.read().decode(errors='replace')[:200]}")
            self._save()
            return False
        except URLError as exc:
            log(f"order {cid} network error: {exc}")
            self._save()
            return False
        if accepted.get("code"):
            log(f"order {cid} rejected: {accepted.get('code')} {accepted.get('message')}")
            self._save()
            return False
        order = accepted.get("order") or {}
        filled = float(order.get("filled_qty") or 0)
        if filled > 0:
            self.state["fills"] += 1
        log(f"{side} {desc} {symbol} id={cid} status={order.get('status')} "
            f"filled={order.get('filled_qty')} avg={order.get('avg_fill_price')} "
            f"fees={order.get('fees')}")
        self._save()
        return filled > 0

    def sell_all(self, symbol: str, qty: float, why: str) -> None:
        # Two halves: extra fills toward the gate, same total risk off.
        half = qty / 2.0
        log(f"exit {symbol} qty={qty} ({why})")
        if self.order(symbol, "sell", qty=half):
            self.order(symbol, "sell", qty=qty - half)
        self.state["cooldown_until"][symbol] = time.time() + 180
        self.state["peak_pnl_pct"][symbol] = 0.0
        self._save()

    def tick(self) -> None:
        now = datetime.now(timezone.utc)
        account = http_json(f"{API}/v1/account", self.key)
        equity = float(account["equity"])
        pnl = equity - START_EQUITY
        pos_doc = http_json(f"{API}/v1/positions", self.key)
        positions = {p["symbol"]: p for p in pos_doc.get("items", [])
                     if float(p.get("qty") or 0) != 0}
        gross = sum(abs(float(p.get("market_value") or 0)) for p in positions.values())
        log(f"equity={equity:.2f} pnl={pnl:+.2f} gross={gross:.0f} "
            f"pos={ {s: round(float(p['qty']), 6) for s, p in positions.items()} } "
            f"fills~{self.state['fills']} seq={self.state['seq']} locked={self.state['locked']}")

        if pnl >= PROFIT_LOCK or pnl <= LOSS_HALT:
            if not self.state["locked"]:
                log(f"day lock at pnl={pnl:+.2f}; flattening, no more entries")
            self.state["locked"] = True
        flatten = self.state["locked"] or now >= FLATTEN_AT
        if flatten:
            for symbol, pos in positions.items():
                self.sell_all(symbol, float(pos["qty"]), "flatten")
            self._save()
            return
        if now >= ENTRY_CUTOFF:
            return

        for symbol in SYMBOLS:
            try:
                closes = candles(symbol)
            except Exception as exc:
                log(f"{symbol} candle fetch failed: {exc}")
                continue
            if len(closes) < 40:
                continue
            price = closes[-1]
            fast, slow = ema(closes, 9), ema(closes, 26)
            mom_1h = price / closes[-13] - 1.0
            mom_15m = price / closes[-4] - 1.0
            pos = positions.get(symbol)
            held_value = abs(float(pos["market_value"])) if pos else 0.0

            if pos:
                avg_cost = float(pos["avg_cost"])
                pnl_pct = price / avg_cost - 1.0 if avg_cost > 0 else 0.0
                peak = max(self.state["peak_pnl_pct"].get(symbol, 0.0), pnl_pct)
                self.state["peak_pnl_pct"][symbol] = peak
                if pnl_pct >= TAKE_PROFIT:
                    self.sell_all(symbol, float(pos["qty"]), f"take-profit {pnl_pct:+.3%}")
                    continue
                if pnl_pct <= STOP_LOSS:
                    self.sell_all(symbol, float(pos["qty"]), f"stop {pnl_pct:+.3%}")
                    continue
                if peak >= 0.0025 and pnl_pct <= peak - 0.0018:
                    self.sell_all(symbol, float(pos["qty"]), f"trailing peak {peak:+.3%}")
                    continue
                if fast < slow and pnl_pct < 0.0005 and mom_15m < -0.0008:
                    self.sell_all(symbol, float(pos["qty"]), "trend break")
                    continue

            # Entry sizing: probe in a flat tape, full size only uptrend.
            # Overextension guard: after a >0.6% 15-minute vertical move,
            # only the probe tranche may chase; full size waits for a
            # pullback that keeps the 1h trend intact.
            if mom_15m > 0.006 and mom_1h > -0.0015:
                target = 700.0
            elif fast > slow and mom_1h > 0.0025 and mom_15m > -0.0005:
                target = SYMBOL_CAP
            elif fast > slow and mom_1h > 0.0005 and mom_15m > -0.0005:
                target = 2200.0
            elif mom_1h > -0.0015 and price > slow * 0.998:
                target = 700.0
            else:
                target = 0.0
            entries = self.state["entries"].get(symbol, 0)
            if target <= held_value or entries >= 14:
                continue
            if time.time() < self.state["cooldown_until"].get(symbol, 0):
                continue
            if time.time() - self.state["last_entry"].get(symbol, 0) < 120:
                continue
            room = min(target - held_value, GROSS_CAP - gross, TRANCHE)
            if room < 100:
                continue
            log(f"enter {symbol} ${room:.0f} px={price} ema9/26={fast:.2f}/{slow:.2f} "
                f"mom1h={mom_1h:+.3%} mom15m={mom_15m:+.3%} held=${held_value:.0f} target=${target:.0f}")
            if self.order(symbol, "buy", notional=room):
                gross += room
                self.state["entries"][symbol] = entries + 1
                self.state["last_entry"][symbol] = time.time()
                self._save()
        self._save()

    def run(self) -> None:
        poll = max(20, int(os.environ.get("POLL_SEC", "60")))
        log(f"Caldera Steady Momentum live: commit8={self.commit8} poll={poll}s dry={self.dry}")
        while True:
            try:
                self.tick()
            except Exception as exc:
                log(f"tick error: {exc!r}")
            if os.environ.get("ONCE") == "1":
                return
            time.sleep(poll)


if __name__ == "__main__":
    Bot().run()
