"""Linux-only production WSGI configuration; runtime verification is deferred."""
import os

bind = f"0.0.0.0:{int(os.environ.get('PORT', '5000'))}"
workers = 1
worker_class = "gthread"
threads = 2
timeout = 60
accesslog = None  # Application logs omit bodies, query strings, and raw paths.
errorlog = "-"
loglevel = os.environ.get("LOG_LEVEL", "INFO").lower()
preload_app = False
