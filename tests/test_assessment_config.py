"""Static isolation checks; never invoke the assessment."""
import ast
from pathlib import Path

import pytest
import yaml

from src.assessment_paths import resolve_assessment_output


def test_assessment_isolation():
    config = yaml.safe_load(Path("docker-compose.assessment.yml").read_text())
    service = config["services"]["assessment"]
    assert set(config["services"]) == {"assessment"}
    assert service["profiles"] == ["assessment"]
    assert service["network_mode"] == "none"
    assert service["mem_limit"] == service["memswap_limit"] == "768m"
    assert service["read_only"] and service["pull_policy"] == "never"
    assert not any(k in service for k in ["secrets", "ports", "depends_on", "build"])
    assert service["command"] == ["python", "-m", "src.assessment_runner"]
    mounts = {v["target"]: v for v in service["volumes"]}
    assert set(mounts) == {"/app/src", "/assessment-input/history.csv", "/app/pipeline"}
    assert mounts["/app/src"]["read_only"] and mounts["/assessment-input/history.csv"]["read_only"]
    assert mounts["/app/pipeline"]["type"] == "volume"
    assert mounts["/app/pipeline"]["source"] == "assessment-output"
    assert "ASSESSMENT_OUTPUT_DIR" not in service["environment"]
    assert "ASSESSMENT_ID" in service["environment"]
    assert "ASSESSMENT_ID" in config["volumes"]["assessment-output"]["name"]
    assert all(v.get("read_only", False) for v in mounts.values()
               if v["target"] != "/app/pipeline")
    assert service["environment"]["TRAINING_DEADLINE_SECONDS"] == "900"


def test_assessment_output_accepts_separate_absolute_storage(tmp_path):
    output = tmp_path / "output"
    output.mkdir()
    serving = tmp_path / "models"
    state = tmp_path / "model-state"
    assert resolve_assessment_output(output, serving_paths=(serving, state)) == output.resolve()


@pytest.mark.parametrize("path", ["relative-output", "relative/../output"])
def test_assessment_output_rejects_relative_and_traversal_paths(path):
    with pytest.raises(ValueError):
        resolve_assessment_output(path)


def test_assessment_output_rejects_absolute_traversal(tmp_path):
    with pytest.raises(ValueError, match="traversal-free"):
        resolve_assessment_output(tmp_path / ".." / "output")


@pytest.mark.parametrize("protected_name", ["models", "model-state"])
def test_assessment_output_rejects_serving_storage_overlap(tmp_path, protected_name):
    protected = tmp_path / protected_name
    relative_output = Path("registry") / "assessment-output" if protected_name == "models" \
        else Path("assessment-output")
    nested_output = protected / relative_output
    nested_output.mkdir(parents=True)
    with pytest.raises(ValueError, match="serving storage"):
        resolve_assessment_output(nested_output, serving_paths=(protected,))
    with pytest.raises(ValueError, match="serving storage"):
        resolve_assessment_output(tmp_path, serving_paths=(protected,))


def test_assessment_output_rejects_symlink_components(tmp_path, monkeypatch):
    link = tmp_path / "link"
    output = link / "output"
    output.mkdir(parents=True)
    original_is_symlink = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink",
                        lambda path: path == link or original_is_symlink(path))
    with pytest.raises(ValueError, match="symlink"):
        resolve_assessment_output(output, serving_paths=(tmp_path / "models",))


def test_assessment_has_no_registration_or_reload_calls():
    tree = ast.parse(Path("src/assessment_runner.py").read_text())
    calls = [getattr(n.func, "attr", getattr(n.func, "id", ""))
             for n in ast.walk(tree) if isinstance(n, ast.Call)]
    assert not set(calls) & {"register_candidate", "publish_candidate", "reload_candidate", "urlopen", "fetch_data"}
    assert "_run_training_separately" in calls


def test_human_approval_mount_is_scheduler_only_and_read_only():
    config = yaml.safe_load(Path("docker-compose.approval.yml").read_text())
    assert set(config["services"]) == {"airflow-scheduler"}
    service = config["services"]["airflow-scheduler"]
    assert set(service) == {"environment", "volumes"}
    assert service["environment"] == {"BTC_ACTIVATION_APPROVAL_DIR": "/run/btc-approvals"}
    assert service["volumes"] == [{"type": "bind", "source": "./approvals", "target": "/run/btc-approvals",
                                   "read_only": True, "bind": {"create_host_path": False}}]
