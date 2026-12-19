"""Pino-compatible structured logging for Diwan.

Output matches Dwarpal's nestjs-pino setup so the same queries work across services:

    {"level":30,"time":1764850000123,"service":"diwan","env":"preview",
     "context":"NseIndexFetcher.fetch_index","reqId":"…","event":"index_fetched","index":"nifty50"}

- level: pino numbers (20 debug, 30 info, 40 warn, 50 error, 60 fatal).
- time: epoch milliseconds, pino's default; timezone-free, so it is UTC by definition.
- service/env: same `base` as Dwarpal (no pid/hostname).
- reqId: read from `request_id_var`; omitted outside a request (startup, workers).
- err: pino std error shape {type, message, stack, code?}.
- local env: single-line pretty output like pino-pretty (local clock, console only).
"""

import json
import logging
import sys
import traceback
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

# Set by HTTP middleware per request; copied into asyncio tasks automatically.
request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

PINO_LABELS = {20: "DEBUG", 30: "INFO", 40: "WARN", 50: "ERROR", 60: "FATAL"}

LEVEL_NAMES = {
    "trace": logging.DEBUG,
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warn": logging.WARNING,
    "warning": logging.WARNING,
    "error": logging.ERROR,
    "fatal": logging.CRITICAL,
    "critical": logging.CRITICAL,
}

# Dwarpal's redaction keys plus snake_case variants used in Python code. Matched
# case-insensitively at any depth (stricter than pino's one-level `*.key`).
CENSOR = "[REDACTED]"
REDACT_KEYS = frozenset(
    k.lower()
    for k in (
        "authorization",
        "cookie",
        "set-cookie",
        "password",
        "currentPassword",
        "newPassword",
        "passwordHash",
        "refreshToken",
        "accessToken",
        "tokenHash",
        "password_hash",
        "refresh_token",
        "access_token",
        "token_hash",
        "secret",
        "app_secret",
        "client_secret",
        "secret_key",
        "api_key",
    )
)

# Fields a caller may not overwrite.
PROTECTED_KEYS = frozenset({"level", "time", "service", "env"})

# Attributes every LogRecord has; anything else on a record came from `extra=`.
_RECORD_ATTRS = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime", "_pino"}


def _pino_level(levelno: int) -> int:
    if levelno >= logging.CRITICAL:
        return 60
    if levelno >= logging.ERROR:
        return 50
    if levelno >= logging.WARNING:
        return 40
    if levelno >= logging.INFO:
        return 30
    return 20


def serialize_error(exc: BaseException) -> dict[str, Any]:
    out: dict[str, Any] = {
        "type": type(exc).__name__,
        "message": str(exc),
        "stack": "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).rstrip(),
    }
    code = getattr(exc, "code", None)
    if code is not None:
        out["code"] = code
    return out


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: CENSOR if isinstance(k, str) and k.lower() in REDACT_KEYS else _redact(v)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_redact(v) for v in value]
    return value


def _json_default(obj: Any) -> Any:
    if isinstance(obj, datetime):
        if obj.tzinfo is None:
            return obj.isoformat()  # naive: cannot know its zone, emit as-is
        return obj.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    if isinstance(obj, BaseException):
        return serialize_error(obj)
    return str(obj)


def _dumps(obj: Any) -> str:
    return json.dumps(obj, default=_json_default, ensure_ascii=False, separators=(",", ":"))


class PinoJsonFormatter(logging.Formatter):
    def __init__(self, service: str, env: str) -> None:
        super().__init__()
        self.service = service
        self.env = env

    def build(self, record: logging.LogRecord) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "level": _pino_level(record.levelno),
            "time": int(record.created * 1000),
            "service": self.service,
            "env": self.env,
        }

        fields: dict[str, Any] = dict(getattr(record, "_pino", {}))
        for key, val in record.__dict__.items():
            if key not in _RECORD_ATTRS and not key.startswith("_"):
                fields.setdefault(key, val)

        # Non-scoped loggers (uvicorn, libraries) get their logger name as context.
        entry["context"] = fields.pop("context", record.name)
        req_id = request_id_var.get()
        if req_id:
            entry["reqId"] = req_id

        for key, val in fields.items():
            if key not in PROTECTED_KEYS:
                entry.setdefault(key, val)

        if isinstance(entry.get("err"), BaseException):
            entry["err"] = serialize_error(entry["err"])
        elif record.exc_info and record.exc_info[1] is not None and "err" not in entry:
            entry["err"] = serialize_error(record.exc_info[1])

        msg = record.getMessage()
        if msg:
            entry["msg"] = msg

        return _redact(entry)

    def format(self, record: logging.LogRecord) -> str:
        return _dumps(self.build(record))


class PinoPrettyFormatter(PinoJsonFormatter):
    """Local only: `[HH:MM:SS.mmm] INFO: msg {fields}` on one line, like pino-pretty singleLine."""

    COLORS = {20: "\x1b[34m", 30: "\x1b[32m", 40: "\x1b[33m", 50: "\x1b[31m", 60: "\x1b[35m"}
    RESET = "\x1b[0m"

    def __init__(self, service: str, env: str, colorize: bool) -> None:
        super().__init__(service, env)
        self.colorize = colorize

    def format(self, record: logging.LogRecord) -> str:
        entry = self.build(record)
        level = entry.pop("level")
        ms = entry.pop("time")
        msg = entry.pop("msg", "")

        clock = datetime.fromtimestamp(ms / 1000).strftime("%H:%M:%S") + f".{ms % 1000:03d}"
        label = PINO_LABELS[level]
        if self.colorize:
            label = f"{self.COLORS[level]}{label}{self.RESET}"

        head = f"[{clock}] {label}:"
        if msg:
            head = f"{head} {msg}"
        return f"{head} {_dumps(entry)}"


class _MethodLogger:
    __slots__ = ("_context", "_logger")

    def __init__(self, logger: logging.Logger, context: str) -> None:
        self._logger = logger
        self._context = context

    def _log(self, level: int, event: str, data: dict[str, Any]) -> None:
        if not self._logger.isEnabledFor(level):
            return
        # Fields travel in `_pino` so keys like "name" or "message" cannot collide
        # with LogRecord attributes (which would raise KeyError).
        fields = {"context": self._context, "event": event, **data}
        self._logger.log(level, "", extra={"_pino": fields}, stacklevel=3)

    def debug(self, event: str, **data: Any) -> None:
        self._log(logging.DEBUG, event, data)

    def info(self, event: str, **data: Any) -> None:
        self._log(logging.INFO, event, data)

    def warn(self, event: str, **data: Any) -> None:
        self._log(logging.WARNING, event, data)

    def error(self, event: str, err: BaseException | None = None, **data: Any) -> None:
        if err is not None:
            data["err"] = err
        self._log(logging.ERROR, event, data)


class ScopedLogger:
    """Python counterpart of Dwarpal's ScopedLogger.

    log = ScopedLogger("NseIndexFetcher")
    log.at("fetch_index").info("index_fetched", index="nifty50", members=50)
    -> context="NseIndexFetcher.fetch_index", event="index_fetched", index=…, members=…

    `at` instead of `in`, because `in` is a Python keyword.
    """

    def __init__(self, class_name: str) -> None:
        self._class_name = class_name
        self._logger = logging.getLogger(f"diwan.{class_name}")

    def at(self, method: str) -> _MethodLogger:
        return _MethodLogger(self._logger, f"{self._class_name}.{method}")


def configure_logging(*, app_env: str, log_level: str = "info", service: str = "diwan") -> None:
    """Call once at startup, before the app starts serving. Safe to call again."""
    level = LEVEL_NAMES.get(log_level.lower())
    if level is None:
        raise ValueError(f"unknown log level {log_level!r}")

    handler = logging.StreamHandler(sys.stdout)
    if app_env == "local":
        handler.setFormatter(PinoPrettyFormatter(service, app_env, colorize=sys.stdout.isatty()))
    else:
        handler.setFormatter(PinoJsonFormatter(service, app_env))

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)

    # Route uvicorn's own logs through the same formatter.
    for name in ("uvicorn", "uvicorn.error"):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True

    # Plain-text access lines would break the format; request logs come from
    # middleware (pino-http equivalent) instead.
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
    access.disabled = True

    # httpx logs every request URL at INFO (query strings can carry tokens).
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)

    logging.captureWarnings(True)
