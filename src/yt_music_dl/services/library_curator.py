"""Library curator service: reconciles valid files on disk with SQLite records and saved playlists."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from yt_music_dl.ports import FileSystemPort, PersistencePort
from yt_music_dl.services.media_integrity import MediaIntegrityService
from yt_music_dl.validation import clean_track_title

_TRACK_INDEX_PREFIX_RE = re.compile(r"^(\d{1,3})\s*-\s*(.+)$")


class LibraryCurator:
    """Reconciles valid audio files on disk with SQLite persistence to compute missing playlist tracks."""

    def __init__(self, *, integrity: MediaIntegrityService | None = None) -> None:
        self._integrity = integrity or MediaIntegrityService()

    def _collect_valid_disk_state(
        self,
        pl_dir: Path,
        *,
        verify_integrity: bool = True,
    ) -> tuple[set[int], set[str], list[str], list[str]]:
        present_indices: set[int] = set()
        present_stems: set[str] = set()
        valid_files: list[str] = []
        corrupt_removed: list[str] = []
        if not pl_dir.exists() or not pl_dir.is_dir():
            return present_indices, present_stems, valid_files, corrupt_removed

        for fpath in sorted(pl_dir.iterdir(), key=lambda p: p.name.lower()):
            if not fpath.is_file() or fpath.name.startswith("."):
                continue
            if verify_integrity:
                chk = self._integrity.verify_track(fpath, delete_corrupt=True)
                if not chk.ok:
                    corrupt_removed.append(fpath.name)
                    continue
            valid_files.append(fpath.name)
            stem_low = fpath.stem.lower()
            present_stems.add(stem_low)
            match = _TRACK_INDEX_PREFIX_RE.match(fpath.stem)
            if match:
                present_indices.add(int(match.group(1)))
                present_stems.add(match.group(2).strip().lower())
        return present_indices, present_stems, valid_files, corrupt_removed

    def reconcile_playlist_missing(
        self,
        tracks: list[Any],
        pl_dir: Path,
        fs: FileSystemPort,
        *,
        persistence: PersistencePort | None = None,
        audio_format: str = "",
        verify_integrity: bool = True,
    ) -> dict[str, Any]:
        """Compute missing track indices and metadata by reconciling disk files and SQLite records."""
        present_indices, present_stems, valid_files, corrupt_removed = (
            self._collect_valid_disk_state(
                pl_dir,
                verify_integrity=verify_integrity,
            )
        )

        downloaded_ids: set[str] = set()
        if persistence is not None and hasattr(persistence, "get_downloaded_ids"):
            downloaded_ids = set(persistence.get_downloaded_ids(audio_format=audio_format or None))

        missing_indices: list[int] = []
        missing_tracks: list[dict[str, Any]] = []
        seen_indices: set[int] = set()
        seen_ids: set[str] = set()

        for idx_pos, tr in enumerate(tracks, start=1):
            if not isinstance(tr, dict):
                continue
            t_idx = int(tr.get("index") or idx_pos)
            vid = str(tr.get("id") or "").strip()
            t_title = clean_track_title(str(tr.get("title") or f"Pista {t_idx}"))
            sanitized_stem = fs.sanitize_name(t_title).lower()

            on_disk = t_idx in present_indices or sanitized_stem in present_stems
            if not on_disk and vid and any(vid.lower() in fname.lower() for fname in valid_files):
                on_disk = True

            # Only trust SQLite record when there is a corresponding valid file on disk
            in_sqlite = bool(vid and on_disk and vid in downloaded_ids)

            if on_disk or in_sqlite:
                continue

            if t_idx in seen_indices or (vid and vid in seen_ids):
                continue
            seen_indices.add(t_idx)
            if vid:
                seen_ids.add(vid)
            missing_indices.append(t_idx)
            missing_tracks.append(dict(tr))

        return {
            "present_count": len(valid_files),
            "valid_files": valid_files,
            "corrupt_removed": corrupt_removed,
            "missing_indices": missing_indices,
            "missing_tracks": missing_tracks,
        }
