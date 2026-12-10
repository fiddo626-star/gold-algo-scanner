import os
import sys
from datetime import datetime, timezone
import pandas as pd
import requests

WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")
API_KEY = os.getenv("TWELVEDATA_API_KEY")
SYMBOL = "XAU/USD"
TIMEFRAME = "1h"
ATR_MULTIPLIER = 1.5
RR_RATIO = 2.0


def send_discord_alert(title, description, color):
    if not WEBHOOK_URL:
        print("Error: DISCORD_WEBHOOK_URL is not set.")
        sys.exit(1)
    payload = {
        "embeds": [
            {
                "title": title,
                "description": description,
                "color": color,
                "footer": {"text": "XAU/USD 1H Live Scanner • Pin Bar + EMA 50/200"},
            }
        ]
    }
    res = requests.post(WEBHOOK_URL, json=payload, timeout=15)
    res.raise_for_status()
    print("Discord alert sent successfully.")


def fetch_data():
    if not API_KEY:
        print("Error: TWELVEDATA_API_KEY is not set.")
        sys.exit(1)
    url = "https://api.twelvedata.com/time_series"
    params = {
        "symbol": SYMBOL,
        "interval": TIMEFRAME,
        "outputsize": 250,
        "timezone": "UTC",
        "apikey": API_KEY,
    }
    res = requests.get(url, params=params, timeout=15)
    res.raise_for_status()
    data = res.json()

    if "values" not in data:
        print(f"API Error: {data}")
        sys.exit(1)

    df = pd.DataFrame(data["values"])
    df["datetime"] = pd.to_datetime(df["datetime"], utc=True)
    for col in ["open", "high", "low", "close"]:
        df[col] = df[col].astype(float)
    df.rename(columns={"open": "Open", "high": "High", "low": "Low", "close": "Close"}, inplace=True)
    df = df.sort_values("datetime").reset_index(drop=True)
    return df


def compute_indicators(df):
    df["EMA50"] = df["Close"].ewm(span=50, adjust=False).mean()
    df["EMA200"] = df["Close"].ewm(span=200, adjust=False).mean()

    high_low = df["High"] - df["Low"]
    high_close = (df["High"] - df["Close"].shift()).abs()
    low_close = (df["Low"] - df["Close"].shift()).abs()
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df["ATR"] = tr.rolling(window=14).mean()
    return df


def get_last_closed_index(df):
    now_utc = datetime.now(timezone.utc)
    last_open = df.iloc[-1]["datetime"].to_pydatetime()
    # If the latest bar opened less than 60 mins ago, it is still forming
    idx = len(df) - 2 if (now_utc - last_open).total_seconds() < 3600 else len(df) - 1
    bar_open = df.iloc[idx]["datetime"].to_pydatetime()
    age_seconds = (now_utc - bar_open).total_seconds()
    return idx, age_seconds


def check_signal(df):
    idx, age_seconds = get_last_closed_index(df)
    # Ignore stale candles older than 2.5 hours from open (90 mins after close)
    if age_seconds > 9000:
        print(f"Skipping stale candle (age {age_seconds/60:.0f} mins).")
        return None, df.iloc[idx]

    c = df.iloc[idx]
    candle_range = c["High"] - c["Low"]
    if candle_range == 0 or pd.isna(c["ATR"]):
        return None, c

    body = abs(c["Close"] - c["Open"])
    upper_wick = c["High"] - max(c["Open"], c["Close"])
    lower_wick = min(c["Open"], c["Close"]) - c["Low"]

    small_body = body < (0.33 * candle_range)
    bullish_pin = small_body and (lower_wick >= 2 * body) and (upper_wick < body)
    bearish_pin = small_body and (upper_wick >= 2 * body) and (lower_wick < body)

    uptrend = (c["EMA50"] > c["EMA200"]) and (c["Close"] > c["EMA50"])
    downtrend = (c["EMA50"] < c["EMA200"]) and (c["Close"] < c["EMA50"])

    entry = float(c["Close"])
    atr = float(c["ATR"])
    bar_time = str(c["datetime"])

    if bullish_pin and uptrend:
        sl = float(c["Low"]) - (ATR_MULTIPLIER * atr)
        tp = entry + (RR_RATIO * (entry - sl))
        return {"side": "BUY", "time": bar_time, "entry": entry, "sl": sl, "tp": tp, "atr": atr, "ema50": float(c["EMA50"]), "ema200": float(c["EMA200"])}, c

    if bearish_pin and downtrend:
        sl = float(c["High"]) + (ATR_MULTIPLIER * atr)
        tp = entry - (RR_RATIO * (sl - entry))
        return {"side": "SELL", "time": bar_time, "entry": entry, "sl": sl, "tp": tp, "atr": atr, "ema50": float(c["EMA50"]), "ema200": float(c["EMA200"])}, c

    return None, c


def main():
    df = fetch_data()
    df = compute_indicators(df)
    signal, last_closed = check_signal(df)

    if signal:
        color = 3066993 if signal["side"] == "BUY" else 15158332
        title = f"{SYMBOL} — {signal['side']} SIGNAL"
        desc = (
            f"**Candle Open (UTC):** {signal['time']}\n"
            f"**Entry:** {signal['entry']:.2f}\n"
            f"**Stop Loss (1.5x ATR):** {signal['sl']:.2f}\n"
            f"**Take Profit (2:1 R:R):** {signal['tp']:.2f}\n"
            f"**ATR(14):** {signal['atr']:.2f} | **EMA50:** {signal['ema50']:.2f} | **EMA200:** {signal['ema200']:.2f}\n\n"
            f"*Rule reminder: Close after 50 candles (~2 days) if neither SL nor TP hits.*"
        )
        send_discord_alert(title, desc, color)
    elif os.getenv("TEST_ALERT", "").strip().lower() == "true":
        send_discord_alert(
            "XAU/USD Live Scanner Test OK",
            f"Last closed **XAU/USD** 1H close: **{float(last_closed['Close']):.2f}** (UTC: `{last_closed['datetime']}`).\nNo Pin Bar signal on this candle.",
            3447003,
        )
    else:
        print("No signal on the last closed 1H candle.")


if __name__ == "__main__":
    main()
