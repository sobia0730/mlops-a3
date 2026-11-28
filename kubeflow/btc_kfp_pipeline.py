"""Kubeflow Pipeline: BTC-USD ingestion -> feature generation -> training.

Each step is a container component that runs the project's existing
modules (src.etl_fetch, src.preprocess, src.features, src.train_forecast)
inside the same image that the Flask API uses.

Compile with:  python kubeflow/btc_kfp_pipeline.py
"""
from kfp import compiler, dsl

# Image that contains the project's src/ package.
IMAGE = "btc-api:k8s"


@dsl.container_component
def ingest_data(start_date: str, raw: dsl.Output[dsl.Dataset]):
    """Fetch daily BTC-USD candles and write the raw snapshot path."""
    return dsl.ContainerSpec(
        image=IMAGE,
        command=["sh", "-c"],
        args=[
            "mkdir -p $(dirname $1) && export ARTIFACT_ROOT=/app/models "
            "&& python -m src.etl_fetch --start $0 > $1",
            start_date,
            raw.path,
        ],
    )


@dsl.container_component
def generate_features(
    raw: dsl.Input[dsl.Dataset], processed: dsl.Output[dsl.Dataset]
):
    """Clean the raw data, then build lag/rolling/volatility features."""
    return dsl.ContainerSpec(
        image=IMAGE,
        command=["sh", "-c"],
        args=[
            "mkdir -p $(dirname $1) && export ARTIFACT_ROOT=/app/models "
            "&& python -m src.preprocess --raw $(cat $0) > $1 "
            "&& python -m src.features --data $(cat $1)",
            raw.path,
            processed.path,
        ],
    )


@dsl.container_component
def train_model(
    processed: dsl.Input[dsl.Dataset], model: dsl.Output[dsl.Model]
):
    """Train the 7-day forecasting model and write the model directory."""
    return dsl.ContainerSpec(
        image=IMAGE,
        command=["sh", "-c"],
        args=[
            "mkdir -p $(dirname $1) && export ARTIFACT_ROOT=/app/models "
            "&& python -m src.train_forecast --data $(cat $0) > $1",
            processed.path,
            model.path,
        ],
    )


@dsl.pipeline(
    name="btc-forecast-pipeline",
    description="Ingest BTC-USD data, generate features, train 7-day model.",
)
def btc_forecast_pipeline(start_date: str = "2015-01-01"):
    ingest = ingest_data(start_date=start_date)
    features = generate_features(raw=ingest.outputs["raw"])
    train_model(processed=features.outputs["processed"])


if __name__ == "__main__":
    compiler.Compiler().compile(
        pipeline_func=btc_forecast_pipeline,
        package_path="kubeflow/btc_kfp_pipeline.yaml",
    )
    print("Compiled to kubeflow/btc_kfp_pipeline.yaml")