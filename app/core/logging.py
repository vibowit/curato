import logging
import re
import sys
from typing import Optional, Set

from app.core.config import settings

_runtime_secrets: Set[str] = set()
_KEY_QUERY_RE = re.compile(r"([?&]key=)[^&\s\"']+")


def register_log_secret(secret: Optional[str]) -> None:
    """Register a dynamic secret (e.g. from app_settings) for log redaction."""
    if secret and len(secret) > 4:
        _runtime_secrets.add(secret)


def _redact_text(text: str, secrets_to_redact: list[str]) -> str:
    redacted = _KEY_QUERY_RE.sub(r"\1***REDACTED***", text)
    for secret_val in secrets_to_redact:
        redacted = redacted.replace(secret_val, "***REDACTED***")
    return redacted


class RedactingFilter(logging.Filter):
    """Filter that obscures sensitive token-like strings in log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        secrets_to_redact = list(_runtime_secrets)
        for secret_attr in [
            settings.SIMKL_ACCESS_TOKEN,
            settings.SIMKL_CLIENT_SECRET,
            settings.GEMINI_API_KEY,
            settings.LLM_API_KEY,
            settings.TMDB_API_KEY,
            settings.TMDB_READ_ACCESS_TOKEN,
        ]:
            if secret_attr is not None:
                secret_val = secret_attr.get_secret_value()
                if secret_val and len(secret_val) > 4:
                    secrets_to_redact.append(secret_val)

        if isinstance(record.msg, str):
            record.msg = _redact_text(record.msg, secrets_to_redact)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    _redact_text(arg, secrets_to_redact) if isinstance(arg, str) else arg
                    for arg in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: _redact_text(v, secrets_to_redact) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def setup_logging() -> None:
    """Configure structured console logging with redaction."""
    log_level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)

    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)

    # Avoid duplicate handlers if setup_logging is called multiple times
    if not root_logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        formatter = logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(formatter)
        handler.addFilter(RedactingFilter())
        root_logger.addHandler(handler)
    else:
        for handler in root_logger.handlers:
            handler.setLevel(log_level)
            handler.addFilter(RedactingFilter())

    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
