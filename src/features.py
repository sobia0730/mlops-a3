"""Trailing features and seven direct targets, indexed by forecast origin."""
import argparse

import numpy as np
import pandas as pd

from .preprocess import validate_data

HORIZON = 7


def make_features(data):
    data = validate_data(data).set_index("date")
    close = data.close
    features = pd.DataFrame(index=data.index)
    features["close"] = close
    for lag in (1, 2, 3, 7, 14, 30):
        features[f"close_lag_{lag}"] = close.shift(lag)
    features["daily_return"] = close.pct_change(fill_method=None)
    features["ma_7"] = close.rolling(7).mean()
    features["ma_30"] = close.rolling(30).mean()
    features["volatility_7"] = features.daily_return.rolling(7).std()
    features["volatility_30"] = features.daily_return.rolling(30).std()
    features["volume"] = data.volume
    features["daily_range"] = (data.high - data.low) / close
    return features.replace([np.inf, -np.inf], np.nan).dropna()


def make_supervised(data):
    features = make_features(data)
    close = validate_data(data).set_index("date").close
    targets = pd.concat([close.shift(-day).rename(f"day_{day}")
                         for day in range(1, HORIZON + 1)], axis=1)
    targets = targets.reindex(features.index).dropna()
    return features.loc[targets.index], targets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True)
    args = parser.parse_args()
    x, y = make_supervised(pd.read_csv(args.data))
    print(f"Eligible origins: {len(x)}; features: {len(x.columns)}; targets: {len(y.columns)}")
    print(x.tail().to_string())
    print(y.tail().to_string())


if __name__ == "__main__":
    main()
