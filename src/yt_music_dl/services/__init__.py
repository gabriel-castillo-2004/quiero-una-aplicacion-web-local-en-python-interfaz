"""Decoupled domain services for storage, media integrity, resilience, and library curation."""

from __future__ import annotations

from yt_music_dl.services.library_curator import LibraryCurator
from yt_music_dl.services.media_integrity import IntegrityCheckResult, MediaIntegrityService
from yt_music_dl.services.resilience_guard import ResilienceGuard
from yt_music_dl.services.storage_manager import (
    InsufficientDiskSpaceError,
    StorageManager,
    UnsafePathError,
)

__all__ = [
    "InsufficientDiskSpaceError",
    "IntegrityCheckResult",
    "LibraryCurator",
    "MediaIntegrityService",
    "ResilienceGuard",
    "StorageManager",
    "UnsafePathError",
]
