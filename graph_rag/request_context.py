"""Per-request dataset override (ephemeral demo sessions)."""

from contextvars import ContextVar
from typing import Optional

_request_dataset: ContextVar[Optional[str]] = ContextVar("request_dataset", default=None)


def set_request_dataset(dataset: Optional[str]) -> None:
    _request_dataset.set(dataset.strip() if dataset else None)


def get_request_dataset() -> Optional[str]:
    return _request_dataset.get()


def clear_request_dataset() -> None:
    _request_dataset.set(None)
