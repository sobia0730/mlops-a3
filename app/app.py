"""Part A Flask application factory and safe JSON REST contracts."""
import json
import hmac
import os
import time
from uuid import uuid4

from flask import Flask, g, jsonify, request
from flask.json.provider import DefaultJSONProvider
from werkzeug.exceptions import HTTPException

from .model_service import ModelService, PROJECT_ROOT


class StrictJSONProvider(DefaultJSONProvider):
    def loads(self, value, **kwargs):
        def reject_constant(constant):
            raise ValueError("Nonfinite JSON number")

        def unique_object(pairs):
            result = {}
            for key, item in pairs:
                if key in result:
                    raise ValueError("Duplicate JSON field")
                result[key] = item
            return result

        kwargs.setdefault("parse_constant", reject_constant)
        kwargs.setdefault("object_pairs_hook", unique_object)
        return json.loads(value, **kwargs)

    def dumps(self, value, **kwargs):
        kwargs.setdefault("allow_nan", False)
        return super().dumps(value, **kwargs)


class APIFlask(Flask):
    json_provider_class = StrictJSONProvider


def create_app(config=None):
    app = APIFlask(__name__)
    app.config.from_mapping(
        ARTIFACT_ROOT=os.environ.get("ARTIFACT_ROOT", str(PROJECT_ROOT / "models")),
        MODEL_VERSION=os.environ.get("MODEL_VERSION") or None,
        FORECAST_DATA_PATH=os.environ.get("FORECAST_DATA_PATH") or None,
        MODEL_STATE_FILE=os.environ.get("MODEL_STATE_FILE") or None,
        MODEL_RELOAD_TOKEN=os.environ.get("MODEL_RELOAD_TOKEN") or None,
        MODEL_RELOAD_TOKEN_FILE=os.environ.get("MODEL_RELOAD_TOKEN_FILE") or None,
        MAX_CONTENT_LENGTH=int(os.environ.get("MAX_CONTENT_LENGTH", "1048576")),
        LOG_LEVEL=os.environ.get("LOG_LEVEL", "INFO"),
        DEBUG=False,
    )
    if config:
        app.config.update(config)
    if app.config["MODEL_RELOAD_TOKEN_FILE"]:
        from pathlib import Path
        app.config["MODEL_RELOAD_TOKEN"] = Path(
            app.config["MODEL_RELOAD_TOKEN_FILE"]).read_text(encoding="utf-8").strip()
    app.logger.setLevel(app.config["LOG_LEVEL"])
    started = time.monotonic()
    service = ModelService(app.config)
    app.extensions["model_service"] = service

    def error_response(status, code, message):
        response = jsonify(error={"code": code, "message": message,
                                  "request_id": getattr(g, "request_id", uuid4().hex)})
        response.status_code = status
        return response

    @app.before_request
    def begin_request():
        g.request_id = uuid4().hex
        g.started = time.monotonic()
        if request.args:
            return error_response(400, "invalid_request", "Query parameters are not supported.")

    @app.after_request
    def finish_request(response):
        response.headers["X-Request-ID"] = g.request_id
        response.headers["Cache-Control"] = "no-store"
        app.logger.info("request_id=%s route=%s status=%s duration_ms=%.2f model_version=%s",
                        g.request_id, request.url_rule.rule if request.url_rule else "unmatched",
                        response.status_code, (time.monotonic() - g.started) * 1000, service.version)
        return response

    @app.errorhandler(HTTPException)
    def http_error(exc):
        messages = {400: ("invalid_request", "Malformed or invalid JSON request."),
                    404: ("not_found", "Endpoint not found."),
                    405: ("method_not_allowed", "Method not allowed."),
                    413: ("payload_too_large", "Request exceeds the allowed size."),
                    415: ("unsupported_media_type", "Use Content-Type application/json.")}
        code, message = messages.get(exc.code, ("http_error", "Request could not be processed."))
        response = error_response(exc.code, code, message)
        if exc.code == 405:
            response.headers["Allow"] = ", ".join(exc.valid_methods or [])
        return response

    @app.errorhandler(Exception)
    def internal_error(exc):
        app.logger.error("request_id=%s internal_error exception_type=%s", g.request_id, type(exc).__name__)
        return error_response(500, "internal_error", "An internal error occurred.")

    @app.get("/health")
    def health():
        return jsonify(status="ok" if service.ready else "unavailable",
                       uptime_seconds=round(time.monotonic() - started, 3),
                       model_version=service.version, ready=service.ready), 200 if service.ready else 503

    @app.post("/predict")
    def predict():
        raw = request.get_data()
        if raw:
            if not request.is_json:
                return error_response(415, "unsupported_media_type", "Use Content-Type application/json.")
            payload = request.get_json()
        else:
            payload = {}
        if not isinstance(payload, dict):
            return error_response(400, "invalid_request", "Request JSON must be an object.")
        if set(payload) - {"forecast_days", "historical_data"}:
            return error_response(400, "invalid_request", "Unsupported request parameter.")
        days = payload.get("forecast_days", 7)
        if type(days) is not int or days != 7:
            return error_response(400, "invalid_request", "forecast_days must be the integer 7.")
        if not service.ready:
            return error_response(503, "model_unavailable", "Model artifacts are temporarily unavailable.")
        history = None
        if "historical_data" in payload:
            try:
                history = service.custom_history(payload["historical_data"])
            except ValueError as exc:
                return error_response(400, "invalid_history", str(exc))
        return jsonify(service.predict(history))

    @app.get("/metrics")
    def metrics():
        if not service.ready:
            return error_response(503, "model_unavailable", "Model artifacts are temporarily unavailable.")
        return jsonify(service.get_metrics())

    @app.post("/internal/v1/reload")
    def reload_model():
        token = app.config.get("MODEL_RELOAD_TOKEN")
        if not app.config.get("MODEL_STATE_FILE") or not isinstance(token, str) or not token:
            return error_response(503, "reload_unavailable", "Internal model reload is not configured.")
        if not hmac.compare_digest(request.headers.get("Authorization", ""), f"Bearer {token}"):
            response = error_response(401, "unauthorized", "Authentication is required.")
            response.headers["WWW-Authenticate"] = "Bearer"
            return response
        if not request.is_json:
            return error_response(415, "unsupported_media_type", "Use Content-Type application/json.")
        payload = request.get_json()
        if not isinstance(payload, dict):
            return error_response(400, "invalid_request", "Request JSON must be an object.")
        try:
            if set(payload) == {"model_version"}:
                service.activate(payload["model_version"])
            elif payload == {"action": "rollback"}:
                service.rollback()
            else:
                return error_response(400, "invalid_request", "Unsupported reload request.")
        except (ValueError, RuntimeError) as exc:
            app.logger.warning("request_id=%s model_reload_rejected exception_type=%s",
                               g.request_id, type(exc).__name__)
            return error_response(409, "model_reload_rejected",
                                  "The requested model could not be activated.")
        except Exception as exc:
            app.logger.error("request_id=%s model_reload_failed exception_type=%s",
                             g.request_id, type(exc).__name__)
            return error_response(500, "internal_error", "An internal error occurred.")
        return jsonify(active_model_version=service.version, ready=service.ready)

    return app
