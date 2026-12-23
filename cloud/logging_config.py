"""
Logging configuration for Cloud Command Broker.
"""

import logging
import re

SENSITIVE_PATTERNS = [
    re.compile(r"(Bearer\s+)[^\s,;]+", re.IGNORECASE),
    re.compile(
        r"((?:authorization|auth)\s*[:=]\s*(?:Bearer\s+)?)[^\s,;]+",
        re.IGNORECASE,
    ),
    re.compile(
        r"((?:access_token|auth_token|token|password|secret|api_key)\s*[:=]\s*)"
        r"[^&\s,;]+",
        re.IGNORECASE,
    ),
]


class CloudSensitiveFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            if isinstance(record.args, dict):
                record.args = {
                    key: (
                        "[REDACTED]"
                        if any(
                            term in str(key).casefold()
                            for term in ("token", "password", "secret", "auth", "key")
                        )
                        else value
                    )
                    for key, value in record.args.items()
                }
            masked = record.getMessage()
            for pat in SENSITIVE_PATTERNS:
                masked = pat.sub(r"\1[REDACTED]", masked)
            record.msg = masked
            record.args = ()
        return True


def setup_logger(name: str = "cloud_broker", log_level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger(name)
    level = getattr(logging, log_level.upper(), logging.INFO)
    logger.setLevel(level)

    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setLevel(level)
        handler.setFormatter(
            logging.Formatter(
                fmt="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S"
            )
        )
        handler.addFilter(CloudSensitiveFilter())
        logger.addHandler(handler)

    return logger
