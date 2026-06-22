"""Shared logging setup + log-line sanitizer for LyricVibe (Pass 6 / C3).

Both the local app (``src/local_app.py``) and the cloud proxy
(``src/cloud_app.py``) configure a rotating file handler here so previously
swallowed errors are captured WITH context. ONLY the local app ever surfaces
logs — via ``GET /api/logs`` (``src/local_app.py``); the cloud proxy must never
expose a log route (P0 security, enforced by a negative contract test in
``tests/test_phase3_endpoints.py``).

The local process writes ``lyricvibe.log`` and the cloud process writes its own
``lyricvibe_cloud.log`` (separate files avoid cross-process rotation races and
keep the surfaced local tail focused). Both live under the log directory, which
is overridable via ``LYRICVIBE_LOG_DIR`` (used by the endpoint test for
determinism) and defaults to ``~/.lyricvibe/logs``.
"""
from __future__ import annotations

import logging
import os
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

try:
    _home = Path.home()
except Exception:  # HOME unset — never crash app startup (F5)
    _home = Path.cwd()
LOG_DIR = Path(os.getenv("LYRICVIBE_LOG_DIR") or (_home / ".lyricvibe" / "logs"))
LOG_PATH = LOG_DIR / "lyricvibe.log"

_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def setup_logging(filename: str = "lyricvibe.log", logger_name: str = "lyricvibe") -> logging.Logger:
    """Configure (idempotently) a named logger with a ``RotatingFileHandler``.

    Rotation: ~1 MB × 3 backups. ``propagate=False`` keeps these logs off stderr
    (the local uvicorn runs at ``log_level="error"``). Never raises — logging
    must not break app startup; on any filesystem error it falls back to a
    ``NullHandler`` so the app still runs.
    """
    logger = logging.getLogger(logger_name)
    if getattr(logger, "_lyricvibe_configured", False):
        return logger
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            LOG_DIR / filename, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter(_LOG_FORMAT))
        logger.addHandler(handler)
    except Exception:  # read-only fs / permissions / etc. — never crash startup
        if not logger.handlers:
            logger.addHandler(logging.NullHandler())
    logger._lyricvibe_configured = True  # type: ignore[attr-defined]
    return logger


# ── log-line sanitizer (LOCAL /api/logs only) ─────────────────────────────────
# Patterns applied in order. Each masks:
#   * ``Bearer <token>`` and ``Authorization: <value>`` headers
#   * ``key=`` / ``token=`` / ``MUSIXMATCH_API_KEY=`` / ``secret=`` / ``password=``
#     style key=value pairs (and the same as URL query params: ``?key=...``)
#   * home-directory usernames: ``/Users/<name>``, ``/home/<name>``,
#     ``C:\\Users\\<name>`` → ``<redacted>``
#   * long hex (md5/sha1/sha256 — 32+) and base64-ish (40+) tokens
# The long-token patterns intentionally over-redact: masking a benign 40+ char
# string is far safer than leaking a credential.
_BEARER_RE = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-+=]+")
_AUTH_HEADER_RE = re.compile(r"(?i)\b(authorization)\s*:\s*\S+")
# Tolerates JSON-quoted forms (``"api_key":"..."``) and ``api_key=...`` /
# ``api_key: ...`` / ``?key=...`` by allowing optional quotes around the
# separator (F4 hardening).
_SECRET_KEY_RE = re.compile(
    r"(?i)\b(musixmatch_api_key|api[_-]?key|access_token|refresh_token|"
    r"client_secret|secret|password|passwd|token|key)\b\s*[\"']?\s*[:=]\s*[\"']?"
    r"[^\s,;}\]]+"
)
_HOME_MAC_RE = re.compile(r"/Users/[A-Za-z0-9._\-]+")
_HOME_LINUX_RE = re.compile(r"/home/[A-Za-z0-9._\-]+")
_HOME_WIN_RE = re.compile(r"(?i)([A-Za-z]):[\\/]+Users[\\/]+[A-Za-z0-9._\-]+")
_LONG_HEX_RE = re.compile(r"\b[0-9a-fA-F]{32,}\b")
_LONG_B64_RE = re.compile(r"\b[A-Za-z0-9_\-]{40,}\b")


def sanitize_log_line(s: str) -> str:
    """Redact secrets + home-directory prefixes from a single log line.

    Used only by the LOCAL ``GET /api/logs`` endpoint before returning a tail to
    the UI; never applied to the raw file on disk (so the on-disk log keeps full
    context for local debugging).
    """
    if not s:
        return s
    s = _BEARER_RE.sub(r"\1 <redacted>", s)
    s = _AUTH_HEADER_RE.sub(r"\1: <redacted>", s)
    s = _SECRET_KEY_RE.sub(r"\1=<redacted>", s)
    s = _HOME_MAC_RE.sub("/Users/<redacted>", s)
    s = _HOME_LINUX_RE.sub("/home/<redacted>", s)
    s = _HOME_WIN_RE.sub(r"\1:\\Users\\<redacted>", s)
    s = _LONG_HEX_RE.sub("<redacted>", s)
    s = _LONG_B64_RE.sub("<redacted>", s)
    return s
