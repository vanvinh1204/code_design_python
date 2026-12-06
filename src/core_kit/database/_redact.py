"""Keep database passwords out of log lines and exception messages.

Every migration entry point of ``core_kit.database`` runs its work through
``call_redacted``: if an exception (or any exception in its cause/context chain)
mentions a secret taken from the database URL, it is replaced by a
``RedactedDatabaseError`` whose message has the secret masked and which carries no
reference to the original exception. Exceptions that do not mention a secret pass
through unchanged, so callers keep catching the same types as before.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any, Optional, TypeVar, Union
from urllib.parse import quote, quote_plus

from sqlalchemy.engine import URL, make_url

MASK = "***"
UNPARSEABLE_URL = "<database URL không đọc được>"

# Query parameters whose value is a secret (psycopg accepts ``?password=...``).
_SECRET_QUERY_HINTS = ("pass", "pwd", "secret", "token")
# Fallback for strings make_url cannot parse: ``scheme://user:PASSWORD@host``.
_RAW_PASSWORD = re.compile(r"://[^:/@\s]*:([^@\s]+)@")

T = TypeVar("T")


class RedactedDatabaseError(Exception):
    """Raised in place of an error whose message contained the database password.

    The message keeps the original text with every secret replaced by ``***``;
    ``original_type`` is the class name of the replaced exception. The original
    exception is dropped on purpose (no ``__cause__``/``__context__``) so that no
    traceback printer can bring the password back.
    """

    def __init__(self, message: str, original_type: str) -> None:
        super().__init__(message)
        self.original_type = original_type


def _is_secret_key(key: str) -> bool:
    lowered = key.lower()
    return any(hint in lowered for hint in _SECRET_QUERY_HINTS)


def parse_url(url: Union[str, URL]) -> Optional[URL]:
    """Parse ``url`` with SQLAlchemy; None when it cannot be parsed."""
    if isinstance(url, URL):
        return url
    try:
        return make_url(url)
    except Exception:
        return None


def mask_database_url(url: Union[str, URL]) -> str:
    """Return ``url`` as a string that is safe to log: password and secret query values masked.

    An unparseable string is never echoed back; a fixed placeholder is returned instead.
    """
    parsed = parse_url(url)
    if parsed is None:
        return UNPARSEABLE_URL
    if parsed.query:
        masked_query = {key: (MASK if _is_secret_key(key) else value) for key, value in parsed.query.items()}
        parsed = parsed.set(query=masked_query)
    return parsed.render_as_string(hide_password=True)


def url_secrets(url: Union[str, URL, None]) -> tuple[str, ...]:
    """Collect the strings that must never appear in a log line or exception message."""
    if url is None:
        return ()
    found: list[str] = []
    parsed = parse_url(url)
    if parsed is not None:
        if parsed.password:
            found.append(str(parsed.password))
        for key, value in parsed.query.items():
            if _is_secret_key(key):
                found.extend([value] if isinstance(value, str) else list(value))
    if isinstance(url, str):
        match = _RAW_PASSWORD.search(url)
        if match:
            found.append(match.group(1))
        if parsed is None:
            found.append(url)
    variants: set[str] = set()
    for secret in found:
        if secret:
            variants.update({secret, quote(secret, safe=""), quote_plus(secret)})
    # Longest first, so an encoded form is replaced before a shorter raw form inside it.
    return tuple(sorted(variants, key=len, reverse=True))


def redact(text: str, secrets: Iterable[str]) -> str:
    """Replace every secret in ``text`` with ``***``."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, MASK)
    return text


def _exception_chain(exc: BaseException) -> Iterable[BaseException]:
    seen: set[int] = set()
    pending: list[Optional[BaseException]] = [exc]
    while pending:
        current = pending.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        pending.extend([current.__cause__, current.__context__])


def _describe(exc: BaseException) -> str:
    parts = []
    for item in (lambda: str(exc), lambda: repr(exc)):
        try:
            parts.append(item())
        except Exception:  # noqa: S110 - a broken __str__/__repr__ must not hide the real error
            pass
    return "\n".join(parts)


def leaks_secret(exc: BaseException, secrets: Iterable[str]) -> bool:
    """True when ``exc`` or any exception in its chain mentions one of ``secrets``."""
    secrets = [s for s in secrets if s]
    if not secrets:
        return False
    for item in _exception_chain(exc):
        text = _describe(item)
        if any(secret in text for secret in secrets):
            return True
    return False


def safe_error_text(exc: BaseException, secrets: Iterable[str]) -> str:
    """``str(exc)`` with every secret masked, for log lines."""
    try:
        text = str(exc)
    except Exception:
        text = type(exc).__name__
    return redact(text, secrets)


def call_redacted(secrets: tuple[str, ...], fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Run ``fn``; an exception that mentions a secret is replaced by ``RedactedDatabaseError``."""
    replacement: Optional[RedactedDatabaseError] = None
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        if not leaks_secret(exc, secrets):
            raise
        replacement = RedactedDatabaseError(
            f"{type(exc).__name__}: {safe_error_text(exc, secrets)}",
            original_type=type(exc).__name__,
        )
    # Raised outside the except block: the replacement has no __context__ to the original.
    raise replacement
