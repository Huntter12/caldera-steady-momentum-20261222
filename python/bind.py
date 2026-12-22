"""Bind-by-receipt helper for predicted-crypto-race-02 (stdlib only).

Computes the deterministic mf1:<base32> nonce from the competition slug,
make.fun account id and predicted.gg agent id, places one far-below-touch
resting limit buy (BTC-USD, qty 0.0001, limit $1, gtc - it never fills),
and writes PREDICTED.json {handle, order, receipt} at the repo root.

Env: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID,
     PREDICTED_AGENT_HANDLE. Optional COMPETITION_SLUG, PREDICTED_OUT.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")


def nonce(slug: str, account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}".encode()
    encoded = base64.b32encode(hashlib.sha256(preimage).digest()).decode().rstrip("=").lower()
    return f"mf1:{encoded[:40]}"


def main() -> int:
    key = os.environ["CT_API_KEY"].strip()
    account_id = os.environ["MAKEFUN_ACCOUNT_ID"].strip()
    agent_id = os.environ["PREDICTED_AGENT_ID"].strip()
    handle = os.environ["PREDICTED_AGENT_HANDLE"].strip()
    slug = os.environ.get("COMPETITION_SLUG", "predicted-crypto-race-02").strip()
    out = Path(os.environ.get("PREDICTED_OUT", "../PREDICTED.json")).resolve()
    bind_id = nonce(slug, account_id, agent_id)
    payload = {"client_order_id": bind_id, "symbol": "BTC-USD", "asset_class": "crypto",
               "side": "buy", "type": "limit", "qty": "0.0001", "limit_price": "1",
               "time_in_force": "gtc"}
    req = Request(f"{API}/v1/orders", data=json.dumps(payload).encode(), method="POST",
                  headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                           "User-Agent": "Mozilla/5.0 CalderaSteadyMomentum/1.0"})
    try:
        with urlopen(req, timeout=30) as resp:
            accepted = json.loads(resp.read().decode())
    except HTTPError as exc:
        print(f"bind HTTP {exc.code}: {exc.read().decode(errors='replace')[:300]}", file=sys.stderr)
        return 1
    order, receipt = accepted.get("order"), accepted.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        print(f"unexpected bind response keys: {list(accepted)}", file=sys.stderr)
        return 1
    out.write_text(json.dumps({"handle": handle, "order": order, "receipt": receipt}, indent=2) + "\n")
    print(f"bound @{handle} nonce={bind_id} order={receipt.get('order_id')} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
