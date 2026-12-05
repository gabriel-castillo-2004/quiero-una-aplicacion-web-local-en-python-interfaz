"""Resilience guard service: strict YouTube domain validation, exponential backoff, and track isolation."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import TypeVar
from urllib.parse import urlparse

from yt_music_dl.models import TrackResult
from yt_music_dl.validation import ValidationError, validate_youtube_url

_T = TypeVar("_T")

ALLOWED_YOUTUBE_DOMAINS: frozenset[str] = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtu.be",
    }
)

_TRANSIENT_MARKERS: tuple[str, ...] = (
    "429",
    "too many requests",
    "rate limit",
    "connection reset",
    "connection aborted",
    "timed out",
    "timeout",
    "temporarily unavailable",
    "temporary failure",
    "http error 502",
    "http error 503",
    "http error 504",
    "broken pipe",
    "incomplete read",
    "network is unreachable",
)


def is_transient_network_error(err: Exception | str) -> bool:
    """Return True if err represents a transient network or rate-limit failure."""
    lower = str(err or "").lower()
    return any(marker in lower for marker in _TRANSIENT_MARKERS)


class ResilienceGuard:
    """Validates YouTube URLs, retries transient extraction/network errors, and isolates track failures."""

    def __init__(
        self,
        *,
        max_attempts: int = 3,
        base_delay_s: float = 1.0,
        max_delay_s: float = 16.0,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.max_attempts = max(1, int(max_attempts))
        self.base_delay_s = max(0.0, float(base_delay_s))
        self.max_delay_s = max(self.base_delay_s, float(max_delay_s))
        self._sleep_fn = sleep_fn

    def validate_url(self, raw_url: str) -> str:
        """Validate that raw_url belongs strictly to an allowed YouTube / YouTube Music domain."""
        clean = validate_youtube_url(raw_url)
        parsed = urlparse(clean)
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in {"http", "https"} or host not in ALLOWED_YOUTUBE_DOMAINS:
            raise ValidationError(
                f"Dominio no permitido '{host or '(vacío)'}'; usa youtube.com, music.youtube.com o youtu.be."
            )
        return clean

    def run_with_backoff(
        self,
        fn: Callable[[], _T],
        *,
        max_attempts: int | None = None,
        cancel_event: threading.Event | None = None,
    ) -> _T:
        """Execute fn() with exponential backoff on transient network/extraction errors."""
        attempts = max(1, self.max_attempts if max_attempts is None else int(max_attempts))
        last_exc: Exception | None = None
        for attempt in range(1, attempts + 1):
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("Operación cancelada")
            try:
                return fn()
            except Exception as exc:
                last_exc = exc
                if attempt >= attempts or not is_transient_network_error(exc):
                    raise
                delay = min(self.max_delay_s, self.base_delay_s * (2 ** (attempt - 1)))
                if cancel_event is not None:
                    if cancel_event.wait(delay):
                        raise RuntimeError("Operación cancelada") from exc
                else:
                    self._sleep_fn(delay)
        assert last_exc is not None  # pragma: no cover
        raise last_exc

    def run_isolated_track(
        self,
        track_fn: Callable[[], TrackResult],
        *,
        track_index: int = 0,
        track_id: str = "",
        track_title: str = "",
        retry_transient: bool = True,
    ) -> TrackResult:
        """Execute a single track download in isolation so unavailable tracks do not abort playlists."""
        try:
            if retry_transient:
                return self.run_with_backoff(track_fn)
            return track_fn()
        except Exception as exc:  # noqa: BLE001
            err_msg = str(exc) or exc.__class__.__name__
            return TrackResult(
                track_id=track_id or f"track-{track_index}",
                title=track_title or f"Pista {track_index}",
                status="failed",
                reason=err_msg,
                error_detail=err_msg,
            )
