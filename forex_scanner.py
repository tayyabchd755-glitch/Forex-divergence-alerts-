
import os
import json
import urllib.request
import urllib.parse
from datetime import datetime, timezone

# =====================================
# FOREX DIVERGENCE ALERT SCANNER
# =====================================

WEBHOOK = os.environ.get("DISCORD_WEBHOOK_URL", "")

PAIRS = [
    "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD",
    "USDCAD", "USDCHF", "USDJPY",
    "EURGBP", "EURAUD", "EURNZD", "EURCAD",
    "EURCHF", "EURJPY",
    "GBPAUD", "GBPNZD", "GBPCAD", "GBPCHF", "GBPJPY",
    "AUDNZD", "AUDCAD", "AUDCHF", "AUDJPY",
    "NZDCAD", "NZDCHF", "NZDJPY",
    "CADCHF", "CADJPY", "CHFJPY"
]

RSI_PERIOD = 14
LEFT = 3
RIGHT = 3
STATE_FILE = "alert_state.json"


def get_data(pair):
    symbol = pair + "=X"
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        + urllib.parse.quote(symbol)
        + "?range=60d&interval=1h"
    )

    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0"}
    )

    with urllib.request.urlopen(req, timeout=20) as response:
        result = json.loads(response.read())

    chart = result["chart"]
    if chart.get("error") or not chart.get("result"):
        raise ValueError("No Yahoo data")

    item = chart["result"][0]
    timestamps = item.get("timestamp", [])
    quote = item["indicators"]["quote"][0]

    candles = []

    for i, ts in enumerate(timestamps):
        high = quote["high"][i]
        low = quote["low"][i]
        close = quote["close"][i]

        if high is None or low is None or close is None:
            continue

        candles.append({
            "time": ts,
            "high": float(high),
            "low": float(low),
            "close": float(close)
        })

    return candles


def make_h4(candles):
    buckets = {}

    for c in candles:
        # UTC four-hour candle alignment
        bucket = (c["time"] // 14400) * 14400

        if bucket not in buckets:
            buckets[bucket] = {
                "time": bucket,
                "high": c["high"],
                "low": c["low"],
                "close": c["close"]
            }
        else:
            b = buckets[bucket]
            b["high"] = max(b["high"], c["high"])
            b["low"] = min(b["low"], c["low"])
            b["close"] = c["close"]

    return [buckets[k] for k in sorted(buckets)]


def calculate_rsi(candles):
    closes = [c["close"] for c in candles]
    rsi = [None] * len(closes)

    if len(closes) <= RSI_PERIOD:
        return rsi

    gains = []
    losses = []

    for i in range(1, len(closes)):
        change = closes[i] - closes[i - 1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    avg_gain = sum(gains[:RSI_PERIOD]) / RSI_PERIOD
    avg_loss = sum(losses[:RSI_PERIOD]) / RSI_PERIOD

    def value(gain, loss):
        if loss == 0:
            return 100.0 if gain > 0 else 50.0
        rs = gain / loss
        return 100 - (100 / (1 + rs))

    rsi[RSI_PERIOD] = value(avg_gain, avg_loss)

    for i in range(RSI_PERIOD + 1, len(closes)):
        avg_gain = (
            avg_gain * (RSI_PERIOD - 1) + gains[i - 1]
        ) / RSI_PERIOD

        avg_loss = (
            avg_loss * (RSI_PERIOD - 1) + losses[i - 1]
        ) / RSI_PERIOD

        rsi[i] = value(avg_gain, avg_loss)

    return rsi


def find_pivots(candles, rsi, field):
    pivots = []

    for i in range(LEFT, len(candles) - RIGHT):
        if rsi[i] is None:
            continue

        current = candles[i][field]

        left_values = [
            candles[j][field]
            for j in range(i - LEFT, i)
        ]

        right_values = [
            candles[j][field]
            for j in range(i + 1, i + RIGHT + 1)
        ]

        if field == "high":
            valid = (
                current > max(left_values)
                and current >= max(right_values)
            )
        else:
            valid = (
                current < min(left_values)
                and current <= min(right_values)
            )

        if valid:
            pivots.append({
                "index": i,
                "price": current,
                "rsi": rsi[i],
                "time": candles[i]["time"]
            })

    return pivots


def detect(candles):
    if len(candles) < 50:
        return []

    rsi = calculate_rsi(candles)
    signals = []

    highs = find_pivots(candles, rsi, "high")
    lows = find_pivots(candles, rsi, "low")

    # Bearish regular divergence
    if len(highs) >= 2:
        a, b = highs[-2:]

        if (
            a["price"] < b["price"]
            and a["rsi"] > 70
            and b["rsi"] < 70
            and a["rsi"] > b["rsi"]
        ):
            signals.append({
                "direction": "BEARISH",
                "time": b["time"],
                "rsi": b["rsi"]
            })

    # Bullish regular divergence
    if len(lows) >= 2:
        a, b = lows[-2:]

        if (
            a["price"] > b["price"]
            and a["rsi"] < 30
            and b["rsi"] > 30
            and b["rsi"] > a["rsi"]
        ):
            signals.append({
                "direction": "BULLISH",
                "time": b["time"],
                "rsi": b["rsi"]
            })

    return signals


def load_state():
    try:
        with open(STATE_FILE, "r") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def send_alert(pair, timeframe, signal):
    if not WEBHOOK:
        raise ValueError("Discord webhook secret missing")

    candle_time = datetime.fromtimestamp(
        signal["time"], timezone.utc
    ).strftime("%Y-%m-%d %H:%M UTC")

    emoji = "🔴" if signal["direction"] == "BEARISH" else "🟢"

    message = (
        f"{emoji} **{signal['direction']} REGULAR DIVERGENCE**\n"
        f"Pair: {pair}\n"
        f"Timeframe: {timeframe}\n"
        f"RSI: {signal['rsi']:.2f}\n"
        f"Pivot candle: {candle_time}\n"
        f"Status: Confirmed swing (3 left / 3 right)\n"
        f"Trade execution: MANUAL"
    )

    payload = json.dumps({
        "content": message
    }).encode("utf-8")

    req = urllib.request.Request(
        WEBHOOK,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    with urllib.request.urlopen(req, timeout=20) as response:
        if response.status not in (200, 204):
            raise ValueError("Discord delivery failed")


def main():
    if not WEBHOOK:
        raise SystemExit("ERROR: DISCORD_WEBHOOK_URL not configured")

    state = load_state()
    checked = 0
    errors = 0
    alerts = 0

    print("FOREX DIVERGENCE SCANNER STARTED")
    print("Pairs:", len(PAIRS))

    for pair in PAIRS:
        try:
            candles = get_data(pair)

            for timeframe, data in [
                ("H1", candles),
                ("H4", make_h4(candles))
            ]:
                signals = detect(data)

                for signal in signals:
                    key = (
                        f"{pair}_{timeframe}_"
                        f"{signal['direction']}_{signal['time']}"
                    )

                    if state.get(key):
                        continue

                    send_alert(pair, timeframe, signal)
                    state[key] = True
                    alerts += 1

                    print("ALERT:", key)

                checked += 1

        except Exception as e:
            errors += 1
            print("ERROR:", pair, str(e))

    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)

    print("SCAN COMPLETE")
    print("Timeframes scanned:", checked)
    print("Errors:", errors)
    print("New alerts:", alerts)


if __name__ == "__main__":
    main()
