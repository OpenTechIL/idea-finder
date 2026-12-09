# Bound the accepted sockets and the kernel listen backlog for this threaded worker.
worker_connections = 32
backlog = 32

logconfig_dict = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": "idea_finder.operations.JsonFormatter"}},
    "handlers": {
        "discard": {"class": "logging.NullHandler"},
        "stderr": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stderr",
            "formatter": "json",
        },
    },
    "root": {"level": "INFO", "handlers": ["stderr"]},
    "loggers": {
        "gunicorn.error": {"level": "INFO", "handlers": ["stderr"], "propagate": False},
        "gunicorn.access": {"handlers": ["discard"], "propagate": False},
    },
}
