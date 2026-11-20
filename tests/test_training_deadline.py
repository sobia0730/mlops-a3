"""Mocked process lifecycle checks; no child processes or fitting."""
from queue import Empty
from unittest.mock import Mock

import pytest

from src import worker_service as service


@pytest.fixture
def process(monkeypatch):
    child = Mock()
    child.exitcode = 0
    child.is_alive.return_value = False
    queue = Mock()
    queue.get.return_value = (True, {"candidate": "synthetic"})
    context = Mock()
    context.Process.return_value = child
    context.Queue.return_value = queue
    monkeypatch.setattr(service.multiprocessing, "get_context", lambda method: context)
    monkeypatch.setenv("TRAINING_DEADLINE_SECONDS", "900")
    return child, queue


def test_success_closes_resources(process):
    child, queue = process
    assert service._run_training_separately("tmp", {}) == {"candidate": "synthetic"}
    child.join.assert_called_once_with(timeout=900)
    child.terminate.assert_not_called()
    child.close.assert_called_once()
    queue.cancel_join_thread.assert_called_once()
    queue.close.assert_called_once()


@pytest.mark.parametrize("kill", [False, True])
def test_timeout_terminates_and_escalates(process, kill):
    child, queue = process
    child.is_alive.side_effect = [True, True, True, False] if kill else [True, True, False, False]
    with pytest.raises(service.WorkerError, match="deadline"):
        service._run_training_separately("tmp", {})
    child.terminate.assert_called_once()
    assert child.kill.call_count == int(kill)
    child.close.assert_called_once()
    queue.close.assert_called_once()
    assert all(call.kwargs["timeout"] <= 900 for call in child.join.call_args_list)


@pytest.mark.parametrize("error", [KeyboardInterrupt(), RuntimeError("synthetic failure")])
def test_interruption_cleans_up(process, error):
    child, queue = process
    child.join.side_effect = [error, None]
    child.is_alive.side_effect = [True, False, False]
    with pytest.raises(type(error)):
        service._run_training_separately("tmp", {})
    child.terminate.assert_called_once()
    child.close.assert_called_once()
    queue.close.assert_called_once()


@pytest.mark.parametrize("kind", ["exit", "empty", "remote", "start"])
def test_worker_errors_close_resources(process, kind):
    child, queue = process
    if kind == "exit":
        child.exitcode = 1
    elif kind == "empty":
        queue.get.side_effect = Empty
    elif kind == "start":
        child.start.side_effect = RuntimeError("start failed")
    else:
        queue.get.return_value = (False, "ValueError")
    with pytest.raises((service.WorkerError, RuntimeError)):
        service._run_training_separately("tmp", {})
    child.close.assert_called_once()
    queue.close.assert_called_once()


@pytest.mark.parametrize("deadline", ["0", "1001", "invalid"])
def test_invalid_deadline_rejected_before_start(process, monkeypatch, deadline):
    child, _ = process
    monkeypatch.setenv("TRAINING_DEADLINE_SECONDS", deadline)
    with pytest.raises(ValueError):
        service._run_training_separately("tmp", {})
    child.start.assert_not_called()
