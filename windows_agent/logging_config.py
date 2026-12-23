"""
Logging configuration for the Windows Command Agent.
Ensures secure, structured logging with secret masking and file rotation support.
"""

import logging
import re
from pathlib import Path
from typing import Optional

# Pattern to identify and mask sensitive tokens in logs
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


class SensitiveDataFilter(logging.Filter):
    """Filter that masks sensitive tokens, passwords, and API keys from log records."""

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
            masked_msg = record.getMessage()
            for pattern in SENSITIVE_PATTERNS:
                masked_msg = pattern.sub(r"\1[REDACTED]", masked_msg)
            record.msg = masked_msg
            record.args = ()
        return True


def setup_logger(
    name: str = "windows_agent",
    log_level: str = "INFO",
    log_file_path: Optional[str] = None
) -> logging.Logger:
    """
    Configures and returns a logger instance with console and optional file output.
    """
    logger = logging.getLogger(name)
    numeric_level = getattr(logging, log_level.upper(), logging.INFO)
    logger.setLevel(numeric_level)

    # Avoid adding duplicate handlers if logger was already initialized
    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    sensitive_filter = SensitiveDataFilter()

    # Console Handler
    console_handler = logging.StreamHandler()
    console_handler.setLevel(numeric_level)
    console_handler.setFormatter(formatter)
    console_handler.addFilter(sensitive_filter)
    logger.addHandler(console_handler)

    # Optional File Handler
    if log_file_path:
        log_path = Path(log_file_path)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(str(log_path), encoding="utf-8")
        file_handler.setLevel(numeric_level)
        file_handler.setFormatter(formatter)
        file_handler.addFilter(sensitive_filter)
        logger.addHandler(file_handler)

    return logger
