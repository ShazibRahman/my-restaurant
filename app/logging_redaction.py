"""Log formatter that masks password-reset tokens in query strings."""

import logging
import re

_TOKEN_QUERY_RE = re.compile(r"([?&]token=)[^&\s\"']+", re.IGNORECASE)


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return _TOKEN_QUERY_RE.sub(r"\1[redacted]", super().format(record))
