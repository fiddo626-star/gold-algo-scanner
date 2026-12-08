import os
import sys
import requests
import pandas as pd
import yfinance as yf

WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")
SYMBOL = "GC=F"  # COMEX Gold Futures (free 1H data)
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
                "footer": {"text": "Gold 1H Algo Scanner • Pin Bar + EMA 50/200"},
            }
        ]
    }
    res = requests.post(WEBHOOK_URL, json=payload, timeout=15)
    res.raise_for_status()
    print("Discord alert sent successfully.")


def fetch_data():
    df = yf.download(SYMBOL, period="60d", interval=TIMEFRAME, progress=False)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df.dropna(inplace=True)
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


def check_signal(df):
    # Index -2 = last fully closed 1H candle (avoids repainting)
    c = df.iloc[-2]
    candle_time = df.index[-2]

    candle_range = c["High"] - c["Low"]
    if candle_range == 0 or pd.isna(c["ATR"]):
        return None

    body = abs(c["Close"] - c["Open"])
    upper_wick = c["High"] - max(c["Open"], c["Close"])
    lower_wick = min(c["Open"], c["Close"]) - c["Low"]

    # Pin Bar rules from strategy
    small_body = body < (0.33 * candle_range)
    bullish_pin = small_body and (lower_wick >= 2 * body) and (upper_wick < body)
    bearish_pin = small_body and (upper_wick >= 2 * body) and (lower_wick < body)

    # Trend filter rules
    uptrend = (c["EMA50"] > c["EMA200"]) and (c["Close"] > c["EMA50"])
    downtrend = (c["EMA50"] < c["EMA200"]) and (c["Close"] < c["EMA50"])

    entry = float(c["Close"])
    atr = float(c["ATR"])

    if bullish_pin and uptrend:
        sl = float(c["Low"]) - (ATR_MULTIPLIER * atr)
        risk = entry - sl
        tp = entry + (RR_RATIO * risk)
        return {
            "side": "BUY",
            "time": str(candle_time),
            "entry": entry,
            "sl": sl,
            "tp": tp,
            "atr": atr,
            "ema50": float(c["EMA50"]),
            "ema200": float(c["EMA200"]),
        }

    if bearish_pin and downtrend:
        sl = float(c["High"]) + (ATR_MULTIPLIER * atr)
        risk = sl - entry
        tp = entry - (RR_RATIO * risk)
        return {
            "side": "SELL",
            "time": str(candle_time),
            "entry": entry,
            "sl": sl,
            "tp": tp,
            "atr": atr,
            "ema50": float(c["EMA50"]),
            "ema200": float(c["EMA200"]),
        }

    return None


def main():
    df = fetch_data()
    df = compute_indicators(df)
    signal = check_signal(df)

    if signal:
        color = 3066993 if signal["side"] == "BUY" else 15158332  # Green or Red
        title = f"GOLD ({SYMBOL}) — {signal['side']} SIGNAL"
        desc = (
            f"**Closed Candle (UTC):** {signal['time']}\n"
            f"**Entry:** {signal['entry']:.2f}\n"
            f"**Stop Loss (1.5x ATR):** {signal['sl']:.2f}\n"
            f"**Take Profit (2:1 R:R):** {signal['tp']:.2f}\n"
            f"**ATR(14):** {signal['atr']:.2f} | **EMA50:** {signal['ema50']:.2f} | **EMA200:** {signal['ema200']:.2f}\n\n"
            f"*Rule reminder: Close trade manually after 50 candles (~2 days) if neither SL nor TP hits.*"
        )
        send_discord_alert(title, desc, color)
    elif os.getenv("TEST_ALERT") == "true":
        last_close = float(df.iloc[-2]["Close"])
        send_discord_alert(
            "Gold Scanner Test OK",
            f"Scanner is active. Last closed {SYMBOL} 1H price: **{last_close:.2f}**. No Pin Bar signal on this candle.",
            3447003,
        )
    else:
        print("No signal on the last closed 1H candle.")


if __name__ == "__main__":
    main()
