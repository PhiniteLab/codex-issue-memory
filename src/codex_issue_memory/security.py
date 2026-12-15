from __future__ import annotations

from collections.abc import Callable
import json
import logging
import os
from pathlib import Path
import re
from typing import Any

_logger = logging.getLogger(__name__)

_SECRET_KEY_RE = re.compile(
    r"(?:^|[_\-\s])(?:pass(?:word)?|secret|token|api[_\-]?key|client[_\-]?secret|authorization|auth[_\-]?token|credential|private[_\-]?key)(?:$|[_\-\s])",
    re.IGNORECASE,
)

_SECRET_VALUE_RE = re.compile(
    r"^(?:sk-[A-Za-z0-9]{8,}|ghp_[A-Za-z0-9]{12,}|xox[baprs]-[A-Za-z0-9\-]{10,}|AKIA[0-9A-Z]{8,}|AIza[0-9A-Za-z\-_]{20,}|eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+)$"
)

# Inline secrets inside free text. Each pattern is anchored on a vendor token
# prefix, a secret-named key followed by ``=`` or ``:``, or URL userinfo, so
# ordinary error text and code (``primary_key=True``, ``KeyError: 'token'``,
# hashes, UUIDs) is left as it is. A bare long token with no such anchor is
# only redacted as a whole JSON value (``_looks_secret_value``).
_NOT_ALNUM_BEFORE = r"(?<![A-Za-z0-9])"
_INLINE_TOKEN_RE = re.compile(
    _NOT_ALNUM_BEFORE
    + r"(?:"
    + r"gh[pousr]_[A-Za-z0-9]{20,}"  # GitHub classic tokens
    + r"|github_pat_[A-Za-z0-9_]{20,}"  # GitHub fine-grained tokens
    + r"|glpat-[A-Za-z0-9_\-]{20,}"  # GitLab personal access tokens
    + r"|sk-[A-Za-z0-9_\-]{20,}"  # OpenAI-style secret keys
    + r"|[sr]k_(?:live|test)_[A-Za-z0-9]{16,}"  # Stripe-style secret keys
    + r"|(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])"  # AWS access key ids
    + r"|xox[abposr]-[A-Za-z0-9\-]{10,}"  # Slack tokens
    + r"|AIza[0-9A-Za-z_\-]{30,}"  # Google API keys
    + r"|hf_[A-Za-z0-9]{30,}"  # Hugging Face tokens
    + r"|eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"  # JWTs
    + r")"
)
# Environment-style assignment of a variable whose name ends in a secret word
# (SECRET, TOKEN, PASSWORD, PASSWD, CREDENTIAL[S]), in ``_PWD`` or in ``_KEY``:
# OPENAI_API_KEY=..., AWS_SECRET_ACCESS_KEY=..., GITHUB_TOKEN: ..., DB_PASSWORD='...'.
# A bare ``PWD`` is the shell's working directory, not a secret, and is not
# matched. ``_redact_env_assignment`` decides which ``*_KEY`` names are secrets.
_ENV_SECRET_RE = re.compile(
    r"(?<![A-Za-z0-9_])((?:[A-Z][A-Z0-9]*_)*(?:[A-Z0-9]+_(?:KEY|PWD)|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIALS?))"
    r"(\s*[:=]\s*)([\"']?)([^\s\"',;]+)"
)
# An underscore-separated word of the variable name that makes the value a secret.
_ENV_SECRET_WORDS = frozenset(
    {"SECRET", "TOKEN", "PASSWORD", "PASSWD", "PWD", "CREDENTIAL", "CREDENTIALS"}
)
# ``<word>_KEY`` names that carry a secret. Any other ``*_KEY`` (PRIMARY_KEY,
# CACHE_KEY, SORT_KEY, FOREIGN_KEY, ...) is an identifier or a cache key, and is
# redacted only when its value itself looks like a secret.
_ENV_SECRET_KEY_QUALIFIERS = frozenset(
    {"API", "ACCESS", "AUTH", "CLIENT", "ENCRYPTION", "MASTER", "PRIVATE", "SIGNING"}
)
# 20+ characters mixing letters and digits, with no path separator, colon or dot.
_RANDOM_VALUE_RE = re.compile(r"[A-Za-z0-9_\-+=]{20,}")
# A bare lowercase ``token: <value>`` keeps prose such as ``token: expected``
# by requiring a value of 12+ characters with a digit in it.
_TOKEN_FIELD_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])((?:auth[_\-]?|bearer[_\-]?|private[_\-]?|personal[_\-]?access[_\-]?)?token)"
    r"(\s*[:=]\s*)([\"']?)(?=[^\s\"',;]*\d)([^\s\"',;]{12,})"
)
# scheme://user:password@host -> the password part.
_URL_USERINFO_RE = re.compile(
    r"(?i)\b([a-z][a-z0-9+.\-]*://[^\s/:@\"']+:)([^\s/@\"']+)(@)"
)


def _env_name_is_secret(name: str) -> bool:
    words = name.split("_")
    if _ENV_SECRET_WORDS.intersection(words):
        return True
    return len(words) > 1 and words[-2] in _ENV_SECRET_KEY_QUALIFIERS


def _looks_random_value(value: str) -> bool:
    return bool(
        _RANDOM_VALUE_RE.fullmatch(value)
        and re.search(r"[A-Za-z]", value)
        and re.search(r"[0-9]", value)
    )


def _redact_env_assignment(match: re.Match[str]) -> str:
    name, separator, quote, value = match.groups()
    if _env_name_is_secret(name) or _looks_random_value(value):
        return f"{name}{separator}{quote}[REDACTED]"
    return match.group(0)


_TEXT_REPLACEMENTS: list[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]]] = [
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
            re.IGNORECASE | re.DOTALL,
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (_INLINE_TOKEN_RE, "[REDACTED]"),
    (_URL_USERINFO_RE, r"\1[REDACTED]\3"),
    (_ENV_SECRET_RE, _redact_env_assignment),
    (_TOKEN_FIELD_RE, r"\1\2\3[REDACTED]"),
    (re.compile(r"(?i)(\bbearer\s+)([A-Za-z0-9\-\._~\+/=]+)"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(\bauthorization\s*[:=]\s*)([^\s,;]+)"), r"\1[REDACTED]"),
    (
        re.compile(
            r"(?i)(\b(?:api[_\-]?key|access[_\-]?token|refresh[_\-]?token|client[_\-]?secret|password|passwd|secret)\b\s*[:=]\s*)([^\s,;]+)"
        ),
        r"\1[REDACTED]",
    ),
]


def _truncate_text(text: str, *, max_chars: int) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    suffix = f" … [truncated {omitted} chars]"
    keep = max(max_chars - len(suffix), 0)
    return text[:keep].rstrip() + suffix


def _looks_secret_key(key: str) -> bool:
    return bool(_SECRET_KEY_RE.search(key.strip()))


def _looks_secret_value(value: str) -> bool:
    candidate = value.strip()
    if not candidate:
        return False
    if _SECRET_VALUE_RE.match(candidate):
        return True
    if len(candidate) >= 24 and re.fullmatch(r"[A-Za-z0-9_\-]{24,}", candidate):
        return True
    return False


def _redact_text(text: str) -> str:
    redacted = text
    for pattern, replacement in _TEXT_REPLACEMENTS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def _redact_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): _redact_by_key(str(key), subvalue)
            for key, subvalue in value.items()
        }
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, str):
        redacted = _redact_text(value)
        if _looks_secret_value(redacted):
            return "[REDACTED]"
        return redacted
    return value


def _redact_by_key(key: str, value: Any) -> Any:
    if _looks_secret_key(key):
        return "[REDACTED]"
    return _redact_value(value)


def sanitize_text(text: str, *, enabled: bool = True, max_chars: int = 0) -> str:
    normalized = str(text or "")
    if not enabled:
        return _truncate_text(normalized, max_chars=max_chars)
    redacted = _redact_text(normalized)
    return _truncate_text(redacted, max_chars=max_chars)



def sanitize_strings(value: Any, *, enabled: bool = True) -> Any:
    """Apply ``sanitize_text`` to every string inside a JSON-like value."""
    if not enabled:
        return value
    if isinstance(value, dict):
        return {key: sanitize_strings(item) for key, item in value.items()}
    if isinstance(value, list):
        return [sanitize_strings(item) for item in value]
    if isinstance(value, str):
        return sanitize_text(value)
    return value


def sanitize_json_text(text: str, *, enabled: bool = True, max_chars: int = 0) -> str:
    normalized = str(text or "").strip()
    if not enabled:
        return _truncate_text(normalized, max_chars=max_chars)
    if not normalized:
        return normalized
    try:
        payload = json.loads(normalized)
    except (TypeError, ValueError, json.JSONDecodeError):
        return sanitize_text(normalized, enabled=enabled, max_chars=max_chars)
    redacted = _redact_value(payload)
    return _truncate_text(
        json.dumps(redacted, ensure_ascii=False, sort_keys=True), max_chars=max_chars
    )


def restrict_permissions(path: Path, mode: int) -> None:
    """Best-effort ``chmod``: a filesystem without POSIX modes logs and continues.

    The store must keep working where modes cannot be set (for example a
    Windows-mounted mirror), so a failure is logged, never raised.
    """
    try:
        os.chmod(path, mode)
    except (OSError, NotImplementedError) as exc:
        _logger.warning(
            "could not restrict permissions of %s to %s: %r", path, oct(mode), exc
        )


def ensure_private_dir(path: Path) -> None:
    """Create ``path`` (and parents) if missing; a directory created here is 0700.

    A directory that already exists keeps its mode.
    """
    if path.is_dir():
        return
    path.mkdir(parents=True, exist_ok=True)
    restrict_permissions(path, 0o700)
