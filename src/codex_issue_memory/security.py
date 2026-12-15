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

# Inline secrets inside free text. Each rule is anchored on a vendor token
# prefix, a private-key block, URL userinfo, a secret-named key followed by
# ``=`` or ``:`` (any case, quoted or not), or the word ``bearer``, so ordinary
# error text and code (``primary_key=True``, ``KeyError: 'token'``, hashes,
# UUIDs) is left as it is. A bare long token with no such anchor is only
# redacted as a whole JSON value (``_looks_secret_value``). docs/THREAT_MODEL.md
# lists the rules and what they do not cover.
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
# A private-key block (PEM, OpenSSH, PGP ``PRIVATE KEY BLOCK``). With no END
# line (a truncated paste) the rest of the text is redacted.
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY[A-Z ]*-----.*?"
    r"(?:-----END [A-Z0-9 ]*PRIVATE KEY[A-Z ]*-----|\Z)",
    re.IGNORECASE | re.DOTALL,
)
# ``name`` followed by ``=``, ``:``, ``:=``, ``?=`` or ``+=`` (not ``==``, ``=>``
# or ``::``); the name may be quoted (``"password":``, ``'api_key':``,
# ``\"token\":``). ``_name_policy`` decides whether the name holds a secret.
_ASSIGNMENT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?P<quote>\\?[\"']?)(?P<name>[A-Za-z][A-Za-z0-9_\-]*)(?P=quote)"
    r"(?P<sep>\s*(?::=|[?+]=|:(?![:=])|=(?![=>]))\s*)"
)
_UNQUOTED_VALUE_RE = re.compile(r"[^\s\"']*")
# The word after an auth scheme word (``Bearer <credential>``) on the same line.
_NEXT_WORD_RE = re.compile(r"[ \t]+([^\s\"']+)")
# A YAML block scalar indicator (``|``, ``>``, ``|-``, ``>+``, ``|2``): the value
# is on the more-indented lines that follow.
_BLOCK_INDICATOR_RE = re.compile(r"[|>](?:[1-9][+-]?|[+-][1-9]?)?")
# The last word of a name (split on ``_``/``-``, upper-cased) that makes the
# value a secret. ``PWD`` counts only after a prefix (``MYSQL_PWD``): a bare
# ``PWD`` is the shell's working directory.
_SECRET_WORDS = frozenset(
    {"SECRET", "TOKEN", "PASSWORD", "PASSWD", "CREDENTIAL", "CREDENTIALS"}
)
# A glued last word ending in one of these is a secret name too
# (``PGPASSWORD``, ``clientSecret``, ``accessToken``, ``apiKey``).
_GLUED_SECRET_ENDINGS = ("PASSWORD", "PASSWD", "SECRET", "TOKEN", "APIKEY")
# A ``*_KEY`` value is redacted by default: the name list of secret keys is open
# ended (HMAC_KEY, SSH_KEY, STRIPE_KEY, ...). Only these full names (compared
# upper-cased) are known identifiers or cache keys; their value is still
# redacted when it looks like a secret (``_looks_secret_blob``). A prefixed name
# (``APP_CACHE_KEY``) is not on the list and is redacted.
_ENV_KEY_ALLOWLIST = frozenset(
    {
        "PRIMARY_KEY", "FOREIGN_KEY", "SORT_KEY", "CACHE_KEY", "PARTITION_KEY",
        "HASH_KEY", "RANGE_KEY", "UNIQUE_KEY", "INDEX_KEY", "LOOKUP_KEY",
        "GROUP_KEY", "ORDER_KEY", "ROW_KEY", "COMPOSITE_KEY", "IDEMPOTENCY_KEY",
        "DEDUP_KEY", "SHARD_KEY", "ROUTING_KEY", "MAP_KEY", "DICT_KEY",
        "TRANSLATION_KEY", "I18N_KEY",
    }
)  # fmt: skip
# A value that is not a secret whatever the name: a SQL or format placeholder
# (``?``, ``:name``, ``%s``, ``%(name)s``, ``$1``), a null or boolean literal,
# or a value already redacted.
_PLACEHOLDER_RE = re.compile(
    r"\?|:[A-Za-z_]\w*|%s|%\([A-Za-z_]\w*\)s|\$\d+"
    r"|(?i:none|null|nil|undefined|true|false)|\[REDACTED[A-Z_]*\]"
)
# After ``name:`` (a colon, name and value unquoted) or after ``bearer``, one of
# these words is prose (``invalid password: too short``, ``missing bearer token``)
# or a type annotation (``db_password: str``), not a credential. Any other word
# is redacted.
_PROSE_WORDS = frozenset(
    """a an the is are was were be been not no must should cannot can could does
    did do has have had too required missing invalid incorrect wrong expired empty
    unknown unset denied rejected failed failure mismatch expected provided given
    needed needs for of to in on at with from by field value length format token
    tokens header scheme auth authentication authorization credentials credential
    error ok valid changed updated reset str bytes string secretstr any
    optional[str] optional[secretstr]""".split()
)
# Authorization schemes whose credential follows as the next word.
_AUTH_SCHEMES = frozenset(
    {"basic", "bearer", "token", "negotiate", "ntlm", "bot", "apikey", "key", "hoba", "mutual"}
)
_SCHEME_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9\-]*")
_BEARER_RE = re.compile(r"(?i)(?<![A-Za-z0-9])(bearer\s+)([A-Za-z0-9\-._~+/=]+)")
# 24+ base64 / base64url characters: no space, colon (so no ``scheme://``) or comma.
_BLOB_VALUE_RE = re.compile(r"[A-Za-z0-9_\-+=/.]{24,}")
# ``scheme://`` and the rest of the URL up to whitespace, a quote, ``<>`` or
# the next ``scheme://`` (``?url=https://u:p@h``, ``a,https://u:p@h``).
_URL_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9+.\-])([a-z][a-z0-9+.\-]*://)"
    r"((?:(?![a-z][a-z0-9+.\-]*://)[^\s\"'<>])+)"  # stops before a second ``scheme://``
)
# A user name with no password (``ssh://git@host``) that is not a token.
_PLAIN_USER_RE = re.compile(r"[a-z][a-z0-9._\-]{0,19}")
# A readable identifier in a JSON value: lowercase words of letters only or
# digits only, joined by ``_``, ``-`` or ``.`` (``research_environment_2024``,
# ``internationalization_enabled``). Each word is word-sized (at most 22
# letters, digit runs at most 8), so a random lowercase token with ``_`` or
# ``-`` separators (``abcdefghijklmnopqrstuvwx-qwert``) is not mistaken for one
# and is redacted. A value with a ``.``, ``/``, ``+`` or ``=`` in it is never
# opaque (``_looks_secret_value``), so ``abcdefghijklmnopqrstuvwx.qwert`` is
# kept: a known gap, listed in docs/THREAT_MODEL.md.
_IDENTIFIER_VALUE_RE = re.compile(r"[a-z]{1,22}(?:[_\-.](?:[a-z]{1,22}|[0-9]{1,8}))+")
_HEX_VALUE_RE = re.compile(r"[0-9a-fA-F]{7,64}")
# A name word of a JSON key whose hex value is a revision, not a secret
# (``GIT_COMMIT``, ``CI_COMMIT_SHA``, ``GIT_SHA1``, ``sha256``).
_REVISION_WORD_RE = re.compile(r"COMMIT|SHA[0-9]*|REV|REVISION")
# Key words that make a hex value a secret even next to a revision word
# (``WEBHOOK_SECRET_SHA256``, ``HMAC_KEY_SHA256``).
_SECRET_CONTEXT_WORDS = _SECRET_WORDS | {"KEY", "HMAC", "SIGNING", "SIGNATURE", "PRIVATE", "PWD"}
# A run of five consonants (``y`` counts as a vowel): long English words have
# none, random lowercase letters almost always do.
_CONSONANT_RUN_RE = re.compile(r"[b-df-hj-np-tv-xz]{5}")
# An environment variable name (``TF_FORCE_GPU_ALLOW_GROWTH``): a JSON key of
# this shape is a name, not a secret, whatever its length.
_ENV_NAME_RE = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")


def _name_words(name: str) -> list[str]:
    return [word for word in re.split(r"[_\-]+", name.upper()) if word]


def _name_policy(name: str) -> str | None:
    """How a value under ``name`` is judged: ``None`` for a name that holds no secret."""
    words = _name_words(name)
    if not words:
        return None
    last = words[-1]
    if last == "AUTHORIZATION":
        return "authorization"
    if words == ["TOKEN"] and name != "TOKEN":
        return "bare_token"
    if last == "KEY" and len(words) > 1:
        return "secret" if _SECRET_WORDS.intersection(words) else "key"
    if last in _SECRET_WORDS or (last == "PWD" and len(words) > 1):
        return "secret"
    if last.endswith(_GLUED_SECRET_ENDINGS):
        return "secret"
    return None


def _looks_secret_blob(value: str) -> bool:
    """True for a long base64-like value that is not a plain path."""
    if not _BLOB_VALUE_RE.fullmatch(value) or value.startswith(("/", "./", "~")):
        return False
    classes = (r"[a-z]", r"[A-Z]", r"[0-9]")
    return sum(bool(re.search(pattern, value)) for pattern in classes) >= 2


def _keep_value(policy: str, name: str, value: str, *, prose: bool) -> bool:
    """True when the value under a secret-looking name is not a secret."""
    word = value.rstrip(",;.)]}")  # ``authorization=None)``, ``password: too,``
    if not value or _PLACEHOLDER_RE.fullmatch(word):
        return True
    if prose and _PROSE_WORDS.intersection((word.lower(), value.lower().rstrip(",;"))):
        return True
    if policy == "key":
        return "_".join(_name_words(name)) in _ENV_KEY_ALLOWLIST and not _looks_secret_blob(value)
    if policy == "bare_token":  # ``token: expected`` is prose; a token has 12+ chars and a digit
        return len(value) < 12 or not any(char.isdigit() for char in value)
    return False


def _quoted_value_span(text: str, start: int) -> tuple[int, int, int] | None:
    """(inner start, inner end, end) of a quoted value; an unclosed quote runs to the line end."""
    for quote in ('\\"', "\\'", '"', "'"):
        if text.startswith(quote, start):
            inner = start + len(quote)
            close = scanned = inner
            while True:
                close = text.find(quote, close)
                # Search each stretch for a newline once, and only up to the
                # closing quote, so many values on one long line stay linear.
                newline = text.find("\n", scanned, len(text) if close == -1 else close)
                if close == -1 or newline != -1:
                    line_end = len(text) if newline == -1 else newline
                    return inner, line_end, line_end
                if len(quote) == 2 or text[close - 1] != "\\":
                    return inner, close, close + len(quote)
                close = scanned = close + 1
    return None


def _authorization_end(text: str, start: int, colon: bool) -> int | None:
    """End of an unquoted Authorization value (scheme and credential), or None to keep it."""
    first = _UNQUOTED_VALUE_RE.match(text, start)
    assert first is not None
    word = first.group(0)
    rest = _NEXT_WORD_RE.match(text, first.end())
    # After ``:`` any non-prose word may be a scheme; after ``=`` (``{Authorization=Bearer X}``,
    # ``HTTP_AUTHORIZATION=Basic X``) only a known scheme word is.
    if rest and _SCHEME_WORD_RE.fullmatch(word):
        if word.lower() == "digest":  # Digest parameters follow, separated by commas
            line_end = text.find("\n", start)
            return len(text) if line_end == -1 else line_end
        if word.lower() in _AUTH_SCHEMES or (colon and word.lower() not in _PROSE_WORDS):
            return rest.end()
    if _keep_value("authorization", "authorization", word, prose=colon):
        return None
    return first.end()


def _block_scalar_end(text: str, indicator_end: int) -> int | None:
    """End of the more-indented lines after a YAML block indicator, or None if there are none.

    ``db_password: |`` followed by lines indented deeper than the key's line: those
    lines are the value. The indicator must end its line (a ``#`` comment may follow).
    """
    line_end = text.find("\n", indicator_end)
    if line_end == -1:
        return None
    rest = text[indicator_end:line_end].strip()
    if rest and not rest.startswith("#"):
        return None
    line_start = text.rfind("\n", 0, indicator_end) + 1
    key_line = text[line_start:indicator_end]
    indent = len(key_line) - len(key_line.lstrip(" \t"))
    end = None
    position = line_end
    while position < len(text):
        next_newline = text.find("\n", position + 1)
        if next_newline == -1:
            next_newline = len(text)
        line = text[position + 1 : next_newline].rstrip("\r")
        if line.strip():
            if len(line) - len(line.lstrip(" \t")) <= indent:
                break
            end = position + 1 + len(line)
        position = next_newline
    return end


def _redact_assignments(text: str) -> str:
    """Redact the value after every secret-named ``name=`` / ``name:`` in free text."""
    parts: list[str] = []
    position = 0
    for match in _ASSIGNMENT_RE.finditer(text):
        if match.start() < position:
            continue  # inside a value redacted already
        policy = _name_policy(match.group("name"))
        if policy is None:
            continue
        start = match.end()
        colon = match.group("sep").strip() == ":"
        quoted = _quoted_value_span(text, start)
        if quoted is not None:
            inner_start, inner_end, end = quoted
            value = text[inner_start:inner_end]
            if _keep_value(policy, match.group("name"), value, prose=False):
                continue
            replacement = text[start:inner_start] + "[REDACTED]" + text[inner_end:end]
        elif policy == "authorization":
            auth_end = _authorization_end(text, start, colon)
            if auth_end is None:
                continue
            end, replacement = auth_end, "[REDACTED]"
        else:
            value_match = _UNQUOTED_VALUE_RE.match(text, start)
            assert value_match is not None
            value, end = value_match.group(0), value_match.end()
            prose = colon and not match.group("quote")
            block_end = (
                _block_scalar_end(text, end) if _BLOCK_INDICATOR_RE.fullmatch(value) else None
            )
            if block_end is not None:
                # ``db_password: |`` and its more-indented lines: always redacted,
                # so the scan of those lines is never repeated (linear time).
                end = block_end
            else:
                if value.lower() in _AUTH_SCHEMES:
                    # ``api_token=Basic X``, ``ACCESS_TOKEN: Bearer X``: the scheme
                    # word and the credential after it go together.
                    credential = _NEXT_WORD_RE.match(text, end)
                    name = match.group("name")
                    if credential and not _keep_value(
                        policy, name, credential.group(1), prose=prose
                    ):
                        value, end, prose = text[start : credential.end()], credential.end(), False
                if _keep_value(policy, match.group("name"), value, prose=prose):
                    continue
            replacement = "[REDACTED]"
        parts.append(text[position:start])
        parts.append(replacement)
        position = end
    parts.append(text[position:])
    return "".join(parts)


def _redact_inline_token(match: re.Match[str]) -> str:
    token = match.group(0)
    # ``/srv/models/sk-classifier-weights/x.pt``: a lowercase path segment, not a key.
    before = match.string[match.start() - 1 : match.start()]
    after = match.string[match.end() : match.end() + 1]
    if (
        token.startswith("sk-")
        and before in ("/", "\\")
        and after in ("/", "\\")
        and re.fullmatch(r"sk-[a-z\-]+", token)  # a key has digits or capitals
    ):
        return token
    return "[REDACTED]"


def _redact_url_userinfo(match: re.Match[str]) -> str:
    """``scheme://user:password@host`` and ``scheme://token@host``.

    The userinfo runs to the LAST ``@`` of the URL, so a raw ``@`` or ``/`` in a
    password is covered. Kept: a user part containing ``/``, ``?`` or ``#`` (an
    ``@`` in a path or query), a ``host:port/...`` form, and a plain user name
    with no password (``ssh://git@host``). A user part that is a vendor token is
    already ``[REDACTED]`` here; its password is still redacted.
    """
    scheme, rest = match.group(1), match.group(2)
    at = rest.rfind("@")
    if at <= 0:
        return match.group(0)
    userinfo, host = rest[:at], rest[at + 1 :]
    user, colon, password = userinfo.partition(":")
    if any(char in user for char in "/?#"):
        return match.group(0)
    if colon:
        if not password or password == "[REDACTED]" or re.match(r"\d+/", password):
            return match.group(0)
        return f"{scheme}{user}:[REDACTED]@{host}"
    plain_user = _PLAIN_USER_RE.fullmatch(user) and sum(c.isdigit() for c in user) <= 3
    if plain_user:
        return match.group(0)
    return f"{scheme}[REDACTED]@{host}"


def _redact_bearer(match: re.Match[str]) -> str:
    value = match.group(2)
    if value.lower() in _PROSE_WORDS or _PLACEHOLDER_RE.fullmatch(value):
        return match.group(0)
    return match.group(1) + "[REDACTED]"


_TEXT_REPLACEMENTS: list[Callable[[str], str]] = [
    lambda text: _PRIVATE_KEY_RE.sub("[REDACTED_PRIVATE_KEY]", text),
    lambda text: _INLINE_TOKEN_RE.sub(_redact_inline_token, text),
    lambda text: _URL_RE.sub(_redact_url_userinfo, text),
    _redact_assignments,
    lambda text: _BEARER_RE.sub(_redact_bearer, text),
]


def _truncate_text(text: str, *, max_chars: int) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    suffix = f" … [truncated {omitted} chars]"
    keep = max(max_chars - len(suffix), 0)
    return text[:keep].rstrip() + suffix


def _looks_secret_value(value: str, key: str = "") -> bool:
    candidate = value.strip()
    if not candidate:
        return False
    if _SECRET_VALUE_RE.match(candidate):
        return True
    if _IDENTIFIER_VALUE_RE.fullmatch(candidate) and not any(
        len(word) > 16 and _CONSONANT_RUN_RE.search(word)
        for word in re.split(r"[_\-.]", candidate)
    ):
        return False
    key_words = _name_words(key)
    if (
        _HEX_VALUE_RE.fullmatch(candidate)
        and any(_REVISION_WORD_RE.fullmatch(word) for word in key_words)
        and not _SECRET_CONTEXT_WORDS.intersection(key_words)
    ):
        return False
    if len(candidate) >= 24 and re.fullmatch(r"[A-Za-z0-9_\-]{24,}", candidate):
        return True
    return False


def _redact_text(text: str) -> str:
    redacted = text
    for replace in _TEXT_REPLACEMENTS:
        redacted = replace(redacted)
    return redacted


def _key_carries_secret(key: str) -> bool:
    """True for a JSON key that is a secret itself (a token, ``name=secret``, a URL password)."""
    if _redact_text(key) != key:
        return True
    return not _ENV_NAME_RE.fullmatch(key) and _looks_secret_value(key)


def _redact_value(value: Any, key: str = "") -> Any:
    if isinstance(value, dict):
        # A key that carries a secret is replaced by ``[REDACTED]``; its value is
        # still judged by the original key. Colliding replacements are numbered
        # (``[REDACTED_2]``, ...) in the order of their values, so the result does
        # not depend on the input order.
        result: dict[str, Any] = {}
        hidden: list[Any] = []
        for subkey, subvalue in value.items():
            new_value = _redact_by_key(str(subkey), subvalue)
            if _key_carries_secret(str(subkey)):
                hidden.append(new_value)
            else:
                result[str(subkey)] = new_value
        hidden.sort(key=lambda item: json.dumps(item, sort_keys=True, ensure_ascii=False))
        for item in hidden:
            name, number = "[REDACTED]", 1
            while name in result:
                number += 1
                name = f"[REDACTED_{number}]"
            result[name] = item
        return result
    if isinstance(value, list):
        return [_redact_value(item, key) for item in value]
    if isinstance(value, str):
        redacted = _redact_text(value)
        if _looks_secret_value(redacted, key):
            return "[REDACTED]"
        return redacted
    return value


def _redact_by_key(key: str, value: Any) -> Any:
    """A JSON value under ``key``: the free-text name rule, then the older key rule."""
    policy = _name_policy(key)
    if policy is not None:
        if isinstance(value, str):
            if not _keep_value(policy, key, value.strip(), prose=False):
                return "[REDACTED]"
        elif value is not None and not isinstance(value, bool):
            if not (policy == "key" and "_".join(_name_words(key)) in _ENV_KEY_ALLOWLIST):
                return "[REDACTED]"
    elif _SECRET_KEY_RE.search(key.strip()):
        return "[REDACTED]"
    return _redact_value(value, key)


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
