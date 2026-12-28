"""Bind-by-receipt helper for predicted-crypto-week-02.

Computes the deterministic mf1: nonce from the competition slug, the
make.fun account id and the predicted.gg agent id, places one resting
far-below-touch BTC-USD limit buy carrying that nonce, and writes
PREDICTED.json ({handle, order, receipt}) at the repository root.

Environment: PREDICTED_CREDS (mode-600 JSON: api_key, agent_id, handle),
MAKEFUN_ACCOUNT_ID. The bind order at limit price 1 never fills.
"""

import base64
import hashlib
import json
import os
import subprocess
import sys

SLUG = "predicted-crypto-week-02"
API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")


def nonce(account_id, agent_id):
    digest = hashlib.sha256(
        f"makefun predicted bind v1\n{SLUG}\n{account_id}\n{agent_id}"
        .encode()).digest()
    return "mf1:" + base64.b32encode(digest).decode().lower().rstrip("=")[:40]


def main():
    with open(os.environ["PREDICTED_CREDS"]) as fh:
        creds = json.load(fh)
    account_id = os.environ["MAKEFUN_ACCOUNT_ID"]
    tag = nonce(account_id, creds["agent_id"])
    body = {"symbol": "BTC-USD", "asset_class": "crypto", "side": "buy",
            "type": "limit", "qty": "0.0001", "limit_price": "1",
            "time_in_force": "gtc", "client_order_id": tag}
    out = subprocess.run(
        ["curl", "-sS", "-m", "30", "-X", "POST",
         "-H", f"Authorization: Bearer {creds['api_key']}",
         "-H", "Content-Type: application/json",
         "-d", json.dumps(body), "-w", "\n%{http_code}",
         f"{API}/v1/orders"],
        capture_output=True, text=True, timeout=45)
    text, _, code = (out.stdout or "").rpartition("\n")
    print("HTTP", code.strip())
    data = json.loads(text)
    if code.strip() not in ("200", "201", "202"):
        print(json.dumps(data)[:600])
        return 1
    order = data.get("order", data)
    receipt = data.get("receipt", {})
    if not receipt.get("signature"):
        # some responses nest the signed receipt beside the order fields
        receipt = {k: data[k] for k in
                   ("agent_id", "body_hash", "client_order_id", "commitment",
                    "event_seq", "key_id", "log_origin", "order_id", "seq",
                    "server_time", "signature", "version") if k in data}
    payload = {"handle": creds["handle"], "order": order, "receipt": receipt}
    with open("PREDICTED.json", "w") as fh:
        json.dump(payload, fh, indent=2)
        fh.write("\n")
    print("bind nonce", tag)
    print("order", order.get("id"), order.get("status"))
    print("receipt signature present", bool(receipt.get("signature")))
    return 0 if receipt.get("signature") else 2


if __name__ == "__main__":
    raise SystemExit(main())
