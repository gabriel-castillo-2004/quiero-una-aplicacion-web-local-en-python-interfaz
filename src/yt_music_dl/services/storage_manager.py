"""Storage management service: filename sanitization, path traversal guard, disk space, and .part cleanup."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from yt_music_dl.validation import sanitize_filename


class UnsafePathError(ValueError):
    """Raised when a target path attempts to escape the configured base directory."""


class InsufficientDiskSpaceError(OSError):
    """Raised when free disk space is below the required threshold."""


def sanitize_storage_name(name: str, max_len: int = 120) -> str:
    """Sanitize a filename or folder component safely."""
    return sanitize_filename(name, max_len=max_len)


def ensure_safe_destination(base_dir: Path, target_path: Path | str) -> Path:
    """Resolve target_path and verify it stays strictly within base_dir."""
    resolved_base = base_dir.resolve()
    raw = Path(target_path)
    candidate = raw if raw.is_absolute() else (resolved_base / raw)
    resolved_target = candidate.resolve()
    if resolved_target != resolved_base and resolved_base not in resolved_target.parents:
        raise UnsafePathError(f"Path escapes base download directory: {target_path}")
    return resolved_target


def check_disk_space(dest_dir: Path, min_free_mb: float = 50.0) -> int:
    """Verify at least min_free_mb megabytes are available at dest_dir, returning free bytes."""
    probe = dest_dir
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    usage = shutil.disk_usage(probe)
    required_bytes = max(0, int(float(min_free_mb) * 1024 * 1024))
    if usage.free < required_bytes:
        free_mb = usage.free / (1024 * 1024)
        raise InsufficientDiskSpaceError(
            f"Espacio insuficiente en disco: {free_mb:.1f} MB libres (mínimo {min_free_mb:.1f} MB)."
        )
    return int(usage.free)


def cleanup_orphan_part_files(
    base_dir: Path,
    *,
    max_age_seconds: float = 3600.0,
    now: float | None = None,
) -> list[Path]:
    """Remove stale .part temporary files under base_dir without escaping it."""
    if not base_dir.exists() or not base_dir.is_dir():
        return []
    resolved_base = base_dir.resolve()
    ref_now = time.time() if now is None else float(now)
    removed: list[Path] = []
    for entry in resolved_base.rglob("*.part*"):
        try:
            resolved = entry.resolve()
            resolved.relative_to(resolved_base)
        except (OSError, ValueError):
            continue
        if not resolved.is_file():
            continue
        name_low = resolved.name.lower()
        if not (name_low.endswith(".part") or ".part-" in name_low):
            continue
        try:
            age = ref_now - resolved.stat().st_mtime
            if max_age_seconds <= 0.0 or age >= max_age_seconds:
                resolved.unlink(missing_ok=True)
                removed.append(resolved)
        except OSError:
            continue
    return removed


class StorageManager:
    """High-level storage guard for yt_music_dl download and staging directories."""

    def __init__(self, *, min_free_mb: float = 50.0, orphan_max_age_s: float = 3600.0) -> None:
        self.min_free_mb = float(min_free_mb)
        self.orphan_max_age_s = float(orphan_max_age_s)

    def sanitize_name(self, name: str, max_len: int = 120) -> str:
        """Sanitize a filename or directory component."""
        return sanitize_storage_name(name, max_len=max_len)

    def resolve_safe_path(self, base_dir: Path, target_path: Path | str) -> Path:
        """Resolve target_path inside base_dir, raising UnsafePathError on traversal."""
        return ensure_safe_destination(base_dir, target_path)

    def verify_free_space(self, dest_dir: Path, min_free_mb: float | None = None) -> int:
        """Ensure minimum free disk space before starting a download."""
        threshold = self.min_free_mb if min_free_mb is None else float(min_free_mb)
        return check_disk_space(dest_dir, min_free_mb=threshold)

    def cleanup_orphan_parts(
        self,
        base_dir: Path,
        *,
        max_age_seconds: float | None = None,
        now: float | None = None,
    ) -> list[Path]:
        """Clean up orphaned .part temporary files under base_dir."""
        age = self.orphan_max_age_s if max_age_seconds is None else float(max_age_seconds)
        return cleanup_orphan_part_files(base_dir, max_age_seconds=age, now=now)
