"""Nusantara Crypto Desk II - live paper bot for predicted-crypto-week-02.

Conservative perpetual trend desk on predicted.gg (paper only, no deposit).
Scoring is MPPM(gamma=10) over UTC daily splits, so the design goal is a
steady small edge with tiny variance, never a lottery swing:

- Universe: liquid Hyperliquid perpetuals listed by predicted.gg
  (BTC, ETH, SOL, HYPE, XRP, DOGE, AAVE, NEAR, ZEC), asset_class crypto.
- Signal: EMA(10) vs EMA(40) on 60-second mid prices from Hyperliquid's
  public allMids feed (Kraken spot ticker as fallback for the majors).
  Enter only with the trend and only when price is not stretched far
  past the slow EMA (no chasing).
- Size: $6k-$11k notional per position, at most 3 positions, gross cap
  $30k against ~$100k equity (0.3x). Liquidation is not a realistic
  outcome at this size; funding on such small notionals is negligible.
- Exits: take-profit +0.35%, stop-loss -0.22%, trend-flip exit after a
  25-minute minimum hold.
- Daily risk lock (UTC day): flatten and stand down at +0.30% (lock the
  day) or -0.25% (stop the day).
- Fill pacing: at least 10 window fills are a hard gate, so the bot
  paces toward 18 fills by the deadline; when behind pace it takes a
  small trend-aligned position instead of waiting for a perfect setup.
- Every race order is tagged mf1.<commit8>.<n> with a persistent counter.
- Positions are adopted on restart; state survives in BOT_STATE.

Transport is curl (stdlib subprocess) because urllib through this
machine's proxy drops long responses. No third-party packages.
Credentials come from PREDICTED_CREDS (mode-600 JSON with api_key) or
CT_API_KEY. The commit tag comes from RACE_COMMIT8.
"""

import json
import math
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
COMMIT8 = os.environ.get("RACE_COMMIT8", "00000000")
STATE_PATH = os.environ.get("BOT_STATE", "crypto-week02-state.json")
DEADLINE = datetime(2027, 1, 4, 21, 54, tzinfo=timezone.utc)
RACE_START = datetime(2026, 12, 28, 21, 54, tzinfo=timezone.utc)
CYCLE_SEC = 60
BASES = ["BTC", "ETH", "SOL", "HYPE", "XRP", "DOGE", "AAVE", "NEAR", "ZEC"]
KRAKEN_PAIRS = {"BTC": "XBTUSD", "ETH": "ETHUSD", "SOL": "SOLUSD",
                "XRP": "XRPUSD", "DOGE": "DOGEUSD"}
MAX_POSITIONS = 3
GROSS_CAP = 30000.0
TP_PCT = 0.0035
SL_PCT = 0.0022
DAY_LOCK = 0.0030
DAY_STOP = -0.0025
TARGET_FILLS = 18


def log(msg):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"{stamp} {msg}", flush=True)


def load_key():
    path = os.environ.get("PREDICTED_CREDS")
    if path and os.path.exists(path):
        with open(path) as fh:
            return json.load(fh)["api_key"]
    key = os.environ.get("CT_API_KEY")
    if not key:
        raise SystemExit("set PREDICTED_CREDS or CT_API_KEY")
    return key


API_KEY = load_key()


def http(method, url, body=None, auth=True, timeout=25):
    cmd = ["curl", "-sS", "-m", str(timeout), "-X", method,
           "-w", "\n%{http_code}"]
    if auth:
        cmd += ["-H", f"Authorization: Bearer {API_KEY}"]
    if body is not None:
        cmd += ["-H", "Content-Type: application/json",
                "-d", json.dumps(body)]
    cmd.append(url)
    try:
        out = subprocess.run(cmd, capture_output=True, text=True,
                             timeout=timeout + 10)
    except Exception as exc:  # transport failure: caller retries next cycle
        return 0, {"error": str(exc)}
    text = out.stdout or ""
    code = 0
    if "\n" in text:
        text, _, tail = text.rpartition("\n")
        if tail.strip().isdigit():
            code = int(tail.strip())
    try:
        return code, json.loads(text) if text.strip() else {}
    except json.JSONDecodeError:
        return code, {"raw": text[:400]}


class Desk:
    def __init__(self):
        self.state = self._load_state()
        self.instruments = {}
        self.instruments_at = 0.0
        self.emas = {}          # base -> [fast, slow, samples]
        self.cooldown = {}      # symbol -> epoch when entries allowed again
        self.tif = "ioc"

    def _load_state(self):
        try:
            with open(STATE_PATH) as fh:
                return json.load(fh)
        except Exception:
            return {"counter": 0, "entries": {}, "day": None,
                    "day_start_equity": None, "day_locked": False,
                    "fills_seen": 0}

    def save(self):
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(self.state, fh)
        os.replace(tmp, STATE_PATH)

    # ---- market data -------------------------------------------------
    def refresh_instruments(self):
        if time.time() - self.instruments_at < 3600 and self.instruments:
            return
        code, data = http("GET", f"{API}/v1/instruments?asset_class=crypto")
        if code == 200:
            found = {}
            for item in data.get("items", []):
                if (item.get("instrument_type") == "perp"
                        and item.get("tradable")
                        and not item.get("close_only")):
                    base = item["symbol"].split("-")[0]
                    if base in BASES:
                        found[base] = item
            if found:
                self.instruments = found
                self.instruments_at = time.time()
                log(f"instruments {sorted(found)}")

    def prices(self):
        mids = {}
        code, data = http("POST", "https://api.hyperliquid.xyz/info",
                          {"type": "allMids"}, auth=False)
        if code == 200 and isinstance(data, dict):
            for base in BASES:
                if base in data:
                    try:
                        mids[base] = float(data[base])
                    except (TypeError, ValueError):
                        pass
        missing = [b for b in BASES if b not in mids and b in KRAKEN_PAIRS]
        if missing:
            pairs = ",".join(KRAKEN_PAIRS[b] for b in missing)
            code, data = http(
                "GET", f"https://api.kraken.com/0/public/Ticker?pair={pairs}",
                auth=False)
            if code == 200:
                result = data.get("result", {})
                for base in missing:
                    for key, val in result.items():
                        if KRAKEN_PAIRS[base] in key or key.endswith(base + "USD"):
                            try:
                                mids[base] = float(val["c"][0])
                            except Exception:
                                pass
        return mids

    # ---- account -----------------------------------------------------
    def account(self):
        code, data = http("GET", f"{API}/v1/account")
        if code != 200:
            return None
        try:
            return float(data["equity"])
        except Exception:
            return None

    def positions(self):
        code, data = http("GET", f"{API}/v1/positions")
        if code != 200:
            return None
        held = {}
        for item in data.get("items", []):
            symbol = item.get("symbol", "")
            qty = item.get("qty", item.get("quantity", item.get("size", 0)))
            try:
                qty = float(qty)
            except (TypeError, ValueError):
                continue
            side = str(item.get("side", "")).lower()
            if side in ("short", "sell") and qty > 0:
                qty = -qty
            if symbol and qty != 0:
                held[symbol] = qty
        return held

    def fills(self):
        code, data = http("GET", f"{API}/v1/fills")
        if code == 200:
            items = data.get("items", [])
            # bind order never fills, so every fill here is a race fill
            self.state["fills_seen"] = len(items)
            return len(items)
        return self.state.get("fills_seen", 0)

    # ---- orders ------------------------------------------------------
    def place(self, symbol, side, qty):
        self.state["counter"] = int(self.state.get("counter", 0)) + 1
        n = self.state["counter"]
        tag = f"mf1.{COMMIT8}.{n}"
        tif_options = [self.tif, "day", "gtc", None]
        seen = []
        for tif in tif_options:
            if tif in seen:
                continue
            seen.append(tif)
            body = {"symbol": symbol, "asset_class": "crypto",
                    "side": side, "type": "market",
                    "qty": format_qty(qty), "client_order_id": tag}
            if tif:
                body["time_in_force"] = tif
            code, data = http("POST", f"{API}/v1/orders", body)
            if code in (200, 201, 202):
                if tif:
                    self.tif = tif
                log(f"order {tag} {side} {symbol} qty={format_qty(qty)} "
                    f"tif={tif} -> {json.dumps(data)[:220]}")
                self.save()
                return True
            blob = json.dumps(data).lower()
            log(f"order {tag} {side} {symbol} tif={tif} HTTP {code} "
                f"{json.dumps(data)[:220]}")
            if "time_in_force" not in blob and "tif" not in blob:
                break
        self.save()
        self.cooldown[symbol] = time.time() + 900
        return False

    def qty_for(self, base, notional, price):
        inst = self.instruments.get(base)
        if not inst or price <= 0:
            return 0.0
        step = float(inst.get("qty_increment") or 0)
        minimum = float(inst.get("min_qty") or 0)
        qty = notional / price
        if step > 0:
            qty = math.floor(qty / step) * step
        if qty < minimum:
            qty = minimum
        return qty

    # ---- strategy ----------------------------------------------------
    def update_emas(self, mids):
        for base, price in mids.items():
            fast, slow, samples = self.emas.get(base, (price, price, 0))
            fast += (2 / 11) * (price - fast)
            slow += (2 / 41) * (price - slow)
            self.emas[base] = (fast, slow, samples + 1)

    def signal(self, base):
        fast, slow, samples = self.emas.get(base, (0, 0, 0))
        if samples < 12 or slow <= 0:
            return 0.0, samples
        return (fast - slow) / slow, samples

    def flatten(self, held, mids, why):
        for symbol, qty in list(held.items()):
            base = symbol.split("-")[0]
            side = "sell" if qty > 0 else "buy"
            if self.place(symbol, side, abs(qty)):
                log(f"flatten {symbol} ({why})")
                self.state["entries"].pop(symbol, None)
        self.save()

    def cycle(self):
        now = datetime.now(timezone.utc)
        self.refresh_instruments()
        mids = self.prices()
        if not mids:
            log("no prices this cycle")
            return
        self.update_emas(mids)
        equity = self.account()
        held = self.positions()
        if equity is None or held is None:
            log(f"account/positions unavailable equity={equity} held={held}")
            return
        fills = self.fills()

        # adopt unknown positions with a conservative entry mark
        for symbol, qty in held.items():
            if symbol not in self.state["entries"]:
                base = symbol.split("-")[0]
                self.state["entries"][symbol] = {
                    "qty": qty, "entry_price": mids.get(base, 0),
                    "opened_at": time.time(), "adopted": True}
        for symbol in list(self.state["entries"]):
            if symbol not in held:
                self.state["entries"].pop(symbol, None)

        day = now.strftime("%Y-%m-%d")
        if self.state.get("day") != day:
            self.state["day"] = day
            self.state["day_start_equity"] = equity
            self.state["day_locked"] = False
            log(f"new UTC day {day} start_equity={equity:.2f}")
        start_eq = self.state.get("day_start_equity") or equity
        day_pnl = (equity - start_eq) / start_eq if start_eq else 0.0

        gross = sum(abs(q) * mids.get(s.split("-")[0], 0)
                    for s, q in held.items())
        log(f"equity={equity:.2f} day_pnl={day_pnl*100:.3f}% "
            f"positions={ {s: round(q, 6) for s, q in held.items()} } "
            f"gross={gross:.0f} fills={fills} counter={self.state['counter']} "
            f"locked={self.state.get('day_locked')}")

        if now >= DEADLINE:
            if held:
                self.flatten(held, mids, "deadline")
            log("deadline passed; idle")
            self.save()
            return

        minutes_left = (DEADLINE - now).total_seconds() / 60
        if minutes_left <= 15 and held:
            self.flatten(held, mids, "final lock")
            return

        # total drawdown guard: below -3% from start, protect what is left
        # of the MPPM splits instead of trying to win it back
        if equity < 97000:
            if held:
                self.flatten(held, mids, "drawdown guard")
            log("drawdown guard active; standing down")
            self.save()
            return

        if not self.state.get("day_locked") and held and (
                day_pnl >= DAY_LOCK or day_pnl <= DAY_STOP):
            self.flatten(held, mids, f"daily lock pnl={day_pnl*100:.3f}%")
            self.state["day_locked"] = True
            self.save()
            return
        if self.state.get("day_locked"):
            if held:
                self.flatten(held, mids, "day locked")
            self.save()
            return

        # exits first
        for symbol, qty in list(held.items()):
            base = symbol.split("-")[0]
            price = mids.get(base)
            entry = self.state["entries"].get(symbol, {})
            entry_price = entry.get("entry_price") or 0
            if not price or not entry_price:
                continue
            move = (price - entry_price) / entry_price
            if qty < 0:
                move = -move
            strength, _ = self.signal(base)
            held_min = (time.time() - entry.get("opened_at", time.time())) / 60
            flip = held_min >= 25 and ((qty > 0 and strength < -0.0006)
                                       or (qty < 0 and strength > 0.0006))
            if move >= TP_PCT or move <= -SL_PCT or flip:
                side = "sell" if qty > 0 else "buy"
                if self.place(symbol, side, abs(qty)):
                    log(f"exit {symbol} move={move*100:.3f}% flip={flip}")
                    self.state["entries"].pop(symbol, None)
                    held.pop(symbol, None)
                    gross -= abs(qty) * price

        # entries
        if len(held) >= MAX_POSITIONS or gross >= GROSS_CAP:
            self.save()
            return
        total_min = (DEADLINE - RACE_START).total_seconds() / 60
        elapsed_min = max(1.0, (now - RACE_START).total_seconds() / 60)
        pace_needed = TARGET_FILLS * elapsed_min / total_min
        behind = fills < pace_needed - 1

        candidates = []
        for base in BASES:
            symbol = f"{base}-PERP.HYPERLIQUID"
            if base not in self.instruments or symbol in held:
                continue
            if time.time() < self.cooldown.get(symbol, 0):
                continue
            strength, samples = self.signal(base)
            price = mids.get(base)
            if not price:
                continue
            stretch = abs(price - self.emas[base][1]) / self.emas[base][1]
            candidates.append((abs(strength), base, strength, price, stretch))
        candidates.sort(reverse=True)

        for abs_strength, base, strength, price, stretch in candidates:
            if len(held) >= MAX_POSITIONS or gross >= GROSS_CAP:
                break
            strong = abs_strength >= 0.0008 and stretch <= 0.0035
            pacing = behind and abs_strength >= 0.0002 and stretch <= 0.005
            if not (strong or pacing):
                continue
            notional = 6000.0 if pacing and not strong else min(
                11000.0, 7000.0 + abs_strength * 2000000.0)
            notional = min(notional, GROSS_CAP - gross)
            if notional < 3000:
                continue
            qty = self.qty_for(base, notional, price)
            if qty <= 0:
                continue
            side = "buy" if strength > 0 else "sell"
            symbol = f"{base}-PERP.HYPERLIQUID"
            if self.place(symbol, side, qty):
                signed = qty if side == "buy" else -qty
                self.state["entries"][symbol] = {
                    "qty": signed, "entry_price": price,
                    "opened_at": time.time(), "adopted": False}
                held[symbol] = signed
                gross += qty * price
                log(f"enter {symbol} {side} notional~{qty*price:.0f} "
                    f"strength={strength*100:.3f}% pacing={pacing}")
            if not behind:
                break  # one fresh entry per cycle unless pacing fills
        self.save()


def format_qty(qty):
    text = f"{qty:.8f}".rstrip("0").rstrip(".")
    return text or "0"


def main():
    log(f"Nusantara Crypto Desk II start commit8={COMMIT8} api={API}")
    desk = Desk()
    while True:
        started = time.time()
        try:
            desk.cycle()
        except Exception as exc:
            log(f"cycle error {type(exc).__name__}: {exc}")
        time.sleep(max(5.0, CYCLE_SEC - (time.time() - started)))


if __name__ == "__main__":
    main()
