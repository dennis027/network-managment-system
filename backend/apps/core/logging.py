"""Log filter that redacts credentials before any handler writes them."""
import logging
import re

_PATTERNS = [
    # RouterOS API words: =password=xxx
    (re.compile(r"(=password=)[^'\"\s]+", re.I), r"\1***"),
    # key=value / key: value / "key": "value" style secrets
    (
        re.compile(
            r"((?:password|passwd|secret|community|auth_password|priv_password|auth_key|priv_key|token|api_key)"
            r"['\"]?\s*[:=]\s*['\"]?)([^'\"\s,}]+)",
            re.I,
        ),
        r"\1***",
    ),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+"), r"\1***"),
]


def redact(text: str) -> str:
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


class RedactSecretsFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - malformed log call; let logging report it
            return True
        cleaned = redact(message)
        if cleaned != message:
            record.msg, record.args = cleaned, None
        return True
