import re
from typing import Any

import structlog

SENSITIVE_KEY_PATTERN = re.compile(
    r"(token|secret|password|api_key|apikey|authorization|cookie|encrypted_credentials|client_secret)",
    re.IGNORECASE,
)
BEARER_VALUE_PATTERN = re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)

REDACTED = "[REDACTED]"


def scrub_sensitive_data(value: Any) -> Any:
    """Recursively scrub credentials, OAuth tokens, and Bearer headers from log payloads."""
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            if SENSITIVE_KEY_PATTERN.search(str(k)):
                sanitized[k] = REDACTED
            else:
                sanitized[k] = scrub_sensitive_data(v)
        return sanitized
    if isinstance(value, list):
        return [scrub_sensitive_data(item) for item in value]
    if isinstance(value, tuple):
        return tuple(scrub_sensitive_data(item) for item in value)
    if isinstance(value, str):
        return BEARER_VALUE_PATTERN.sub(r"\1[REDACTED]", value)
    return value


def redact_secrets_processor(
    _logger: Any, _method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    return scrub_sensitive_data(event_dict)


def configure_logging() -> None:
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            redact_secrets_processor,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(20),
        cache_logger_on_first_use=True,
    )
