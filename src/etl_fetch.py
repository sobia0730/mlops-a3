"""Fetch completed BTC-USD daily candles with bounded retry and no cache fallback."""
import argparse
import os
import time

import pandas as pd

from .common import root, run_id, write_json, digest
from .preprocess import validate_data


def fetch_data(start=None, attempts=3, downloader=None, now=None):
    symbol = os.environ.get("BTC_SYMBOL", "BTC-USD")
    if symbol != "BTC-USD":
        raise ValueError("This pipeline supports BTC-USD only")
    if attempts < 1:
        raise ValueError("attempts must be positive")
    if downloader is None:
        import yfinance as yf
        downloader = yf.download
    cutoff = pd.Timestamp(now if now is not None else pd.Timestamp.now(tz="UTC"))
    cutoff = cutoff.tz_localize("UTC") if cutoff.tzinfo is None else cutoff.tz_convert("UTC")
    cutoff = cutoff.normalize()
    start = start or os.environ.get("BTC_START_DATE", "2015-01-01")
    for attempt in range(attempts):
        try:
            try:
                frame = downloader(symbol, start=start, end=cutoff.strftime("%Y-%m-%d"),
                                   interval="1d", auto_adjust=False, progress=False,
                                   threads=False, timeout=30)
            except Exception as exc:
                # Providers use different transport exception classes.
                raise RuntimeError(f"Provider request failed: {exc}") from exc
            if frame.empty:
                raise ValueError("Provider returned no data")
            if isinstance(frame.columns, pd.MultiIndex):
                frame = frame.xs(symbol, axis=1, level=-1)
            frame = frame.rename_axis("date").reset_index()
            frame.columns = [str(c).lower().replace(" ", "_") for c in frame.columns]
            # Exclude any partial candle even if a provider ignores the end bound.
            frame = frame.loc[pd.to_datetime(frame.date, utc=True) < cutoff]
            cleaned = validate_data(frame, cutoff)
            age = (cutoff.tz_localize(None) - cleaned.date.iloc[-1]).days
            if age > int(os.environ.get("MAX_DATA_AGE_DAYS", "2")):
                raise ValueError(f"Provider data is stale: latest candle age {age} days")
            output = root() / "data" / "raw" / run_id()
            output.mkdir(parents=True, exist_ok=False)
            path = output / "btc_usd_daily.csv"
            frame.to_csv(path, index=False)
            write_json(output / "metadata.json", {
                "provider": "yfinance", "symbol": symbol, "start": start,
                "exclusive_end": cutoff.isoformat(), "retrieved_at": pd.Timestamp.now(tz="UTC").isoformat(),
                "sha256": digest(path), "rows": len(cleaned), "currency": "USD"})
            return path
        except (ValueError, RuntimeError, OSError, KeyError) as exc:
            if attempt == attempts - 1:
                raise RuntimeError(f"BTC download failed after {attempts} attempts: {exc}") from exc
            time.sleep(2 ** attempt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default=None)
    args = parser.parse_args()
    print(fetch_data(args.start))


if __name__ == "__main__":
    main()
