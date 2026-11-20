"""Authenticated, allow-listed HTTP boundary for the internal BTC pipeline worker."""
import hmac
import multiprocessing
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from queue import Empty

from flask import Flask, jsonify, request

from dags.btc_pipeline_contract import STAGES, validate_run_context
from .pipeline_steps import PipelineRun, RunBusy, RunConflict, existing_training_adapter

_PROCESS_LOCK = threading.Lock()
WORKER_STAGES = (*STAGES, "register_candidate")


class WorkerError(RuntimeError):
    """A pipeline stage failed inside the isolated training process."""


@contextmanager
def _single_job(store):
    if not _PROCESS_LOCK.acquire(blocking=False):
        raise RunBusy("Worker already has an active job")
    handle = None
    try:
        lock_path = Path(store) / ".worker.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_path.open("a+b")
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RunBusy("Worker already has an active job") from exc
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RunBusy("Worker already has an active job") from exc
        yield
    finally:
        if handle is not None:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()
        _PROCESS_LOCK.release()


def _run_stage(store, context, stage):
    run = PipelineRun(store, context)
    if stage == "fetch":
        return run.fetch()
    if stage == "validate_preprocess":
        return run.validate_preprocess()
    if stage == "engineer_features":
        return run.engineer_features()
    if stage == "train_candidate":
        return run.train_candidate(trainer=existing_training_adapter)
    if stage == "inspect_evaluation":
        return run.inspect_evaluation()
    raise ValueError("Unsupported pipeline stage")


def _training_process(store, context, result_queue):
    try:
        with _single_job(store):
            result_queue.put((True, _run_stage(store, context, "train_candidate")))
    except Exception as exc:
        result_queue.put((False, type(exc).__name__))


def _run_training_separately(store, context):
    deadline = int(os.environ.get("TRAINING_DEADLINE_SECONDS", "900"))
    if not 1 <= deadline <= 1000:
        raise ValueError("Training deadline must be between 1 and 1000 seconds")
    process_context = multiprocessing.get_context("spawn")
    result_queue = process_context.Queue()
    process = process_context.Process(
        target=_training_process, args=(str(store), context, result_queue))
    started = False
    try:
        process.start()
        started = True
        process.join(timeout=deadline)
        if process.is_alive():
            raise WorkerError("Training deadline exceeded")
        if process.exitcode != 0:
            raise WorkerError("Training process failed")
        try:
            succeeded, result = result_queue.get(timeout=1)
        except Empty as exc:
            raise WorkerError("Training process exited without a result") from exc
        if not succeeded:
            if result == "RunBusy":
                raise RunBusy("Worker already has an active job")
            if result == "RunConflict":
                raise RunConflict("Training stage conflicts with durable run state")
            raise WorkerError(f"Training stage failed ({result})")
        return result
    finally:
        try:
            if started and process.is_alive():
                process.terminate()
                process.join(timeout=5)
                if process.is_alive():
                    process.kill()
                    process.join(timeout=5)
                if process.is_alive():
                    raise WorkerError("Training child cleanup failed")
            process.close()
        finally:
            # Never wait indefinitely for a failed child/queue feeder thread.
            result_queue.cancel_join_thread()
            result_queue.close()


def create_worker_app(config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        PIPELINE_STORE=os.environ.get("PIPELINE_STORE", "/app/pipeline"),
        ARTIFACT_ROOT=os.environ.get("ARTIFACT_ROOT", "/app/models"),
        WORKER_TOKEN=os.environ.get("WORKER_TOKEN"),
        WORKER_TOKEN_FILE=os.environ.get("WORKER_TOKEN_FILE"),
        MAX_CONTENT_LENGTH=16 * 1024,
    )
    if config:
        app.config.update(config)
    if app.config["WORKER_TOKEN_FILE"]:
        app.config["WORKER_TOKEN"] = Path(
            app.config["WORKER_TOKEN_FILE"]).read_text(encoding="utf-8").strip()
    if not isinstance(app.config["WORKER_TOKEN"], str) or not app.config["WORKER_TOKEN"]:
        raise ValueError("WORKER_TOKEN must be configured")

    @app.get("/internal/v1/health")
    def health():
        return jsonify(status="ok")

    @app.post("/internal/v1/stages/<stage>")
    def execute_stage(stage):
        if not hmac.compare_digest(
                request.headers.get("Authorization", ""),
                f"Bearer {app.config['WORKER_TOKEN']}"):
            return jsonify(error="unauthorized"), 401, {"WWW-Authenticate": "Bearer"}
        if stage not in WORKER_STAGES:
            return jsonify(error="unsupported_stage"), 404
        if not request.is_json:
            return jsonify(error="invalid_request"), 415
        payload = request.get_json()
        if not isinstance(payload, dict) or set(payload) != {"context"}:
            return jsonify(error="invalid_request"), 400
        try:
            context = validate_run_context(payload["context"])
        except (TypeError, ValueError):
            return jsonify(error="invalid_run_context"), 400

        try:
            if stage == "train_candidate":
                result = _run_training_separately(app.config["PIPELINE_STORE"], context)
            else:
                with _single_job(app.config["PIPELINE_STORE"]):
                    if stage == "register_candidate":
                        result = PipelineRun(
                            app.config["PIPELINE_STORE"], context,
                        ).register_candidate(app.config["ARTIFACT_ROOT"])
                    else:
                        result = _run_stage(app.config["PIPELINE_STORE"], context, stage)
        except RunBusy:
            return jsonify(error="worker_busy"), 409
        except RunConflict:
            return jsonify(error="stage_conflict"), 409
        except Exception as exc:
            app.logger.error("pipeline_stage_failed stage=%s exception_type=%s",
                             stage, type(exc).__name__)
            return jsonify(error="stage_failed"), 500
        return jsonify(stage=stage, result=result), 200

    return app
