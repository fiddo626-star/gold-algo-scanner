import os
import sys
from datetime import datetime, timezone
import numpy as np
import pandas as pd
import requests
import yfinance as yf

WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")

FOREX_PAIRS = {
    "EURUSD=X": {"name": "EUR/USD", "decimals": 5, "pip": 0.0001},
    "GBPUSD=X": {"name": "GBP/USD", "decimals": 5, "pip": 0.0001},
    "USDJPY=X": {"name": "USD/JPY", "decimals": 3, "pip": 0.01},
    "USDCHF=X": {"name": "USD/CHF", "decimals": 5, "pip": 0.0001},
    "AUDUSD=X": {"name": "AUD/USD", "decimals": 5, "pip": 0.0001},
    "USDCAD=X": {"name": "USD/CAD", "decimals": 5, "pip": 0.0001},
    "NZDUSD=X": {"name": "NZD/USD", "decimals": 5, "pip": 0.0001},
    "EURJPY=X": {"name": "EUR/JPY", "decimals": 3, "pip": 0.01},
    "GBPJPY=X": {"name": "GBP/JPY", "decimals": 3, "pip": 0.01},
    "EURGBP=X": {"name": "EUR/GBP", "decimals": 5, "pip": 0.0001},
}

OIL_SYMBOL = "CL=F"
FOREX_SL_PIPS = 200
OIL_SL_DOLLARS = 2.0


def send_discord_alert(title, description, color, footer):
    if not WEBHOOK_URL:
        print("Error: DISCORD_WEBHOOK_URL is not set.")
        sys.exit(1)
    payload = {
        "embeds": [
            {
                "title": title,
                "description": description,
                "color": color,
                "footer": {"text": footer},
            }
        ]
    }
    res = requests.post(WEBHOOK_URL, json=payload, timeout=15)
    res.raise_for_status()


def fetch_daily(symbol):
    df = yf.download(symbol, period="6mo", interval="1d", auto_adjust=True, progress=False)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df.dropna(inplace=True)
    return df


def get_closed_slice(df):
    """Return df ending at the most recently completed daily bar."""
    today_utc = datetime.now(timezone.utc).date()
    last_bar_date = pd.Timestamp(df.index[-1]).date()
    if last_bar_date >= today_utc and len(df) >= 2:
        return df.iloc[:-1]
    return df


def check_forex_outside_bar(symbol, info):
    df = get_closed_slice(fetch_daily(symbol))
    if len(df) < 2:
        return None

    c = df.iloc[-1]
    p = df.iloc[-2]
    bar_date = str(pd.Timestamp(df.index[-1]).date())
    entry = float(c["Close"])
    sl_dist = FOREX_SL_PIPS * info["pip"]

    is_outside = (c["High"] > p["High"]) and (c["Low"] < p["Low"])
    if not is_outside:
        return None

    # BUY: Red outside bar closing below previous low
    if (c["Close"] < c["Open"]) and (c["Close"] < p["Low"]):
        return {
            "side": "BUY",
            "date": bar_date,
            "entry": entry,
            "sl": entry - sl_dist,
        }

    # SELL: Green outside bar closing above previous high
    if (c["Close"] > c["Open"]) and (c["Close"] > p["High"]):
        return {
            "side": "SELL",
            "date": bar_date,
            "entry": entry,
            "sl": entry + sl_dist,
        }

    return None


def check_oil_breakout():
    df = get_closed_slice(fetch_daily(OIL_SYMBOL))
    if len(df) < 71:
        return None, None, None

    c = df.iloc[-1]
    bar_date = str(pd.Timestamp(df.index[-1]).date())
    prev_70_high = float(df["High"].iloc[-71:-1].max())

    closes_20 = df["Close"].iloc[-20:].to_numpy(dtype=float)
    r = np.corrcoef(np.arange(20), closes_20)[0, 1]
    r_squared = float(r ** 2) if not np.isnan(r) else 1.0

    entry = float(c["Close"])
    if float(c["High"]) >= prev_70_high and r_squared < 0.7:
        return {
            "date": bar_date,
            "entry": entry,
            "sl": entry - OIL_SL_DOLLARS,
            "prev_70_high": prev_70_high,
            "r2": r_squared,
        }, entry, r_squared

    return None, entry, r_squared


def main():
    signals_found = 0

    # 1. Scan 10 Forex Pairs (Daily Outside-Bar Reversal)
    for symbol, info in FOREX_PAIRS.items():
        try:
            sig = check_forex_outside_bar(symbol, info)
            if sig:
                signals_found += 1
                d = info["decimals"]
                color = 3066993 if sig["side"] == "BUY" else 15158332
                desc = (
                    f"**Closed Daily Bar:** {sig['date']}\n"
                    f"**Approx. Entry (Next Open):** {sig['entry']:.{d}f}\n"
                    f"**Stop Loss ({FOREX_SL_PIPS} pips):** {sig['sl']:.{d}f}\n\n"
                    f"*Exit rule: Close at the next daily session open/close once in profit.*"
                )
                send_discord_alert(
                    f"{info['name']} — {sig['side']} SIGNAL",
                    desc,
                    color,
                    "Daily Forex Scanner • Larry Williams Outside Bar",
                )
                print(f"Forex signal sent: {info['name']} {sig['side']}")
            else:
                print(f"No Forex signal: {info['name']}")
        except Exception as e:
            print(f"Error scanning {symbol}: {e}")

    # 2. Scan WTI Crude Oil (70-Day Choppy Breakout)
    oil_price, oil_r2 = None, None
    try:
        oil_sig, oil_price, oil_r2 = check_oil_breakout()
        if oil_sig:
            signals_found += 1
            desc = (
                f"**Closed Daily Bar:** {oil_sig['date']}\n"
                f"**Approx. Entry (Next Open):** {oil_sig['entry']:.2f}\n"
                f"**Stop Loss (-$2.00/bbl):** {oil_sig['sl']:.2f}\n"
                f"**70-Day High:** {oil_sig['prev_70_high']:.2f} | **20-Bar R²:** {oil_sig['r2']:.2f} (< 0.70)\n\n"
                f"*Exit rule: Sell at next open as soon as a daily bar closes above the previous bar's high.*"
            )
            send_discord_alert(
                "OIL WTI (CL=F) — BUY SIGNAL",
                desc,
                3066993,
                "Daily Oil Scanner • 70-Day Choppy Breakout",
            )
            print("Oil signal sent.")
        else:
            print(f"No Oil signal (Close: {oil_price:.2f}, R2: {oil_r2:.2f})")
    except Exception as e:
        print(f"Error scanning {OIL_SYMBOL}: {e}")

    if signals_found == 0 and os.getenv("TEST_ALERT", "").strip().lower() == "true":
        oil_info = f"WTI Oil: **{oil_price:.2f}** (R²: `{oil_r2:.2f}`)" if oil_price else "WTI Oil: N/A"
        send_discord_alert(
            "Daily Forex + Oil Scanner Test OK",
            f"Scanned **10 Forex pairs** + **WTI Crude Oil**.\n{oil_info}\nNo signals on the last closed daily bar.",
            3447003,
            "Daily Multi-Market Scanner",
        )


if __name__ == "__main__":
    main()
