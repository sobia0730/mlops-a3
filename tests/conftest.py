"""Use fresh workspace temporary folders on Windows restricted environments."""
from pathlib import Path
from uuid import uuid4


def pytest_configure(config):
    if config.option.basetemp is None:
        directory = Path(__file__).resolve().parents[1] / ".test-runs"
        directory.mkdir(exist_ok=True)
        config.option.basetemp = str(directory / uuid4().hex)
