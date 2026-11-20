"""Strict OHLCV validation: never fill missing financial observations."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from .common import root, write_json, digest

COLUMNS = ["open", "high", "low", "close", "volume"]


def validate_data(frame, completed_before=None):
    data = frame.copy()
    if not {"date", *COLUMNS}.issubset(data.columns) or data.empty:
        raise ValueError("Nonempty date/open/high/low/close/volume data required")
    data = data[["date", *COLUMNS]]
    dates = pd.to_datetime(data["date"], utc=True, errors="raise")
    if dates.isna().any() or not dates.eq(dates.dt.normalize()).all():
        raise ValueError("Dates must be non-null UTC daily boundaries")
    data["date"] = dates.dt.tz_localize(None)
    if data["date"].duplicated().any():
        raise ValueError("Duplicate dates")
    data = data.sort_values("date").reset_index(drop=True)
    if not data["date"].diff().dropna().eq(pd.Timedelta(days=1)).all():
        raise ValueError("Missing daily dates: refetch; no interpolation is allowed")
    for column in COLUMNS:
        data[column] = pd.to_numeric(data[column], errors="raise")
    values = data[COLUMNS].to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise ValueError("Missing or nonfinite OHLCV values")
    if (data[COLUMNS[:4]] <= 0).any().any() or (data.volume < 0).any():
        raise ValueError("Prices must be positive and volume nonnegative")
    if (data.high < data[["open", "close", "low"]].max(axis=1)).any():
        raise ValueError("Invalid high price")
    if (data.low > data[["open", "close", "high"]].min(axis=1)).any():
        raise ValueError("Invalid low price")
    if completed_before is not None:
        cutoff = pd.Timestamp(completed_before).normalize().tz_localize(None)
        if (data.date >= cutoff).any():
            raise ValueError("Incomplete daily candle")
    return data


def preprocess(raw_path):
    raw_path = Path(raw_path)
    data = validate_data(pd.read_csv(raw_path), pd.Timestamp.now(tz="UTC"))
    output = root() / "data" / "processed" / raw_path.parent.name
    output.mkdir(parents=True, exist_ok=False)
    path = output / "btc_usd_daily.csv"
    data.to_csv(path, index=False, date_format="%Y-%m-%d")
    write_json(output / "metadata.json", {"source_path": str(raw_path.resolve()),
               "source_sha256": digest(raw_path), "rows": len(data)})
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", required=True)
    args = parser.parse_args()
    print(preprocess(args.raw))


if __name__ == "__main__":
    main()
