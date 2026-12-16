"""Remove recognizable credentials and personal identifiers from shared text."""

import re


_SECRET = re.compile(
    r"(?im)(\bbearer\s+)[^\s,;\"']+|"
    r"((?:['\"])?\b(?:api[_-]?key|token|secret|password|authorization|account|username)\b"
    r"(?:['\"])?\s*[:=]\s*(?:bearer\s+)?)(?:\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s,;'\"}]+)|"
    r"-----BEGIN [^-\r\n]*PRIVATE KEY-----[\s\S]*?-----END [^-\r\n]*PRIVATE KEY-----|"
    r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b|"
    r"(?<!\w)[A-Z]:[\\/](?:Users|Documents and Settings)[\\/][^\\/\s]+"
)


def redact(value):
    return _SECRET.sub(lambda match: (match[1] or match[2] or "") + "[REDACTED]", value)
