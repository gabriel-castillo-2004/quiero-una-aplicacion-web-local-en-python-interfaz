"""Media integrity service: verifies downloaded audio files and quarantines corrupt outputs."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from yt_music_dl.ports import PersistencePort

_LOGGER = logging.getLogger(__name__)

VALID_AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {".mp3", ".m4a", ".opus", ".ogg", ".wav", ".flac", ".aac", ".webm", ".mp4"}
)


@dataclass(frozen=True, slots=True)
class IntegrityCheckResult:
    """Outcome of validating a downloaded audio artifact."""

    ok: bool
    reason: str = ""
    removed: bool = False
    retry_pending: bool = False
    size_bytes: int = 0


def has_valid_audio_header(file_path: Path) -> bool:
    """Inspect magic bytes of file_path against its audio extension."""
    ext = file_path.suffix.lower()
    if ext not in VALID_AUDIO_EXTENSIONS:
        return False
    try:
        with file_path.open("rb") as fh:
            head = fh.read(16)
    except OSError as exc:
        _LOGGER.debug("No se pudo leer encabezado de %s: %s", file_path, exc)
        return False
    if not head:
        return False

    if ext == ".mp3":
        if head.startswith(b"ID3"):
            return True
        return len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0
    if ext in {".m4a", ".mp4"}:
        return len(head) >= 8 and head[4:8] == b"ftyp"
    if ext in {".ogg", ".opus"}:
        return head.startswith(b"OggS")
    if ext == ".flac":
        return head.startswith(b"fLaC")
    if ext == ".wav":
        return len(head) >= 12 and head.startswith(b"RIFF") and head[8:12] == b"WAVE"
    if ext == ".webm":
        return head.startswith(b"\x1a\x45\xdf\xa3")
    if ext == ".aac":
        if head.startswith(b"ADIF"):
            return True
        return len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xF6) == 0xF0
    return False


class MediaIntegrityService:
    """Validates audio files on disk and safely deletes corrupt/incomplete tracks for retry."""

    def __init__(self, *, min_bytes: int = 1) -> None:
        self.min_bytes = max(1, int(min_bytes))

    def _inspect_failure_reason(self, file_path: Path, ext: str, size: int) -> str:
        """Return a human-readable failure reason or empty string when valid."""
        if ext not in VALID_AUDIO_EXTENSIONS:
            return f"Extensión de audio inválida: {ext or '(sin extensión)'}"
        if size < self.min_bytes:
            return f"Archivo vacío o incompleto ({size} bytes)."
        if not has_valid_audio_header(file_path):
            return f"Encabezado de audio corrupto o inválido ({ext})."
        return ""

    @staticmethod
    def _remove_corrupt_file(file_path: Path) -> bool:
        """Delete a corrupt audio file from disk, returning True on success."""
        try:
            file_path.unlink(missing_ok=True)
            return True
        except OSError as exc:
            _LOGGER.warning("No se pudo eliminar archivo corrupto %s: %s", file_path, exc)
            return False

    def verify_track(
        self,
        file_path: Path,
        *,
        delete_corrupt: bool = True,
    ) -> IntegrityCheckResult:
        """Verify existence, minimum byte size, audio extension, and magic header."""
        if not file_path.exists() or not file_path.is_file():
            return IntegrityCheckResult(
                ok=False,
                reason="Archivo de audio inexistente en disco.",
                removed=False,
                retry_pending=True,
                size_bytes=0,
            )

        ext = file_path.suffix.lower()
        try:
            size = int(file_path.stat().st_size)
        except OSError as exc:
            return IntegrityCheckResult(
                ok=False,
                reason=f"No se pudo leer tamaño del archivo: {exc}",
                removed=False,
                retry_pending=True,
                size_bytes=0,
            )

        failure_reason = self._inspect_failure_reason(file_path, ext, size)
        if failure_reason:
            removed = self._remove_corrupt_file(file_path) if delete_corrupt else False
            return IntegrityCheckResult(
                ok=False,
                reason=failure_reason,
                removed=removed,
                retry_pending=True,
                size_bytes=size,
            )

        return IntegrityCheckResult(
            ok=True,
            reason="ok",
            removed=False,
            retry_pending=False,
            size_bytes=size,
        )

    def verify_and_mark_pending(
        self,
        file_path: Path,
        persistence: PersistencePort | None = None,
        *,
        job_id: str = "",
        track_index: int = 0,
        video_id: str = "",
        title: str = "",
        url: str = "",
        dest_dir: str = "",
        audio_format: str = "mp3",
    ) -> IntegrityCheckResult:
        """Validate file_path and mark queue item PENDING for retry when corrupt/incomplete."""
        res = self.verify_track(file_path, delete_corrupt=True)
        if not res.ok and persistence is not None and job_id:
            enqueue_fn = getattr(persistence, "enqueue_items", None)
            if callable(enqueue_fn):
                enqueue_fn(
                    job_id,
                    [
                        {
                            "track_index": track_index,
                            "video_id": video_id,
                            "title": title,
                            "url": url,
                            "dest_dir": dest_dir,
                            "audio_format": audio_format,
                            "status": "PENDING",
                        }
                    ],
                )
            update_fn = getattr(persistence, "update_queue_item", None)
            if callable(update_fn):
                update_fn(
                    job_id,
                    track_index=track_index,
                    video_id=video_id or None,
                    status="PENDING",
                    error_category="CORRUPT_MEDIA",
                    error_detail=res.reason,
                )
        return res
