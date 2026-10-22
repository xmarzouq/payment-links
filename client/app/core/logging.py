from logging.config import dictConfig

_configured = False


def configure_logging(level: str) -> None:
    global _configured
    if _configured:
        return
    dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {
                "standard": {
                    "format": "%(asctime)s %(levelname)s %(name)s %(message)s",
                },
            },
            "handlers": {
                "stdout": {
                    "class": "logging.StreamHandler",
                    "stream": "ext://sys.stdout",
                    "formatter": "standard",
                },
            },
            "root": {
                "handlers": ["stdout"],
                "level": level.upper(),
            },
        }
    )
    _configured = True
