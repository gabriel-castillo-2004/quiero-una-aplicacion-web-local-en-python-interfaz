"""Real end-to-end integration tests for downloading and converting to MP3."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import time
from typing import Any

import pytest

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.sqlite_adapter import SqlitePersistenceAdapter
from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter
from yt_music_dl.event_bus import InMemoryEventBus
from yt_music_dl.job_manager import JobManager
from yt_music_dl.models import DownloadRequest


_MIN_MP3_BYTES = 100 * 1024  # 100 KB


def _wait_for_terminal(manager: JobManager, job_id: str, timeout: float = 180.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = manager.get_job(job_id)
        if job is not None and job.status in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(0.25)
    raise AssertionError(f"Timed out waiting for job {job_id} after {timeout}s")


def _assert_valid_mp3(path: Path) -> None:
    size = path.stat().st_size
    assert size > _MIN_MP3_BYTES, f"Expected {path.name} > 100 KB, got {size} bytes"
    header = path.read_bytes()[:4]
    is_id3 = header[:3] == b"ID3"
    is_mpeg_sync = len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0
    assert is_id3 or is_mpeg_sync, f"{path.name} does not have a valid MP3/ID3 header: {header!r}"


@pytest.mark.timeout(120)
def test_real_download_and_mp3_conversion_for_problematic_cases() -> None:
    """Execute real pipeline (yt-dlp + ffmpeg -> MP3 > 100 KB) for Caso A and Caso B."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        root = Path(tmp_dir)
        dest_dir = root / "music"
        dest_dir.mkdir(parents=True, exist_ok=True)
        staging_dir = root / "staging"
        db_path = root / "yt_music_dl.db"

        persistence = SqlitePersistenceAdapter(db_path)
        manager = JobManager(
            downloader=YtDlpAdapter(),
            fs=LocalFileSystemAdapter(),
            event_bus=InMemoryEventBus(),
            staging_root=staging_dir,
            store=persistence,
            max_workers=1,
        )
        try:
            # Caso A: Direct URL that requires fallback/cookies resilience
            job_a = manager.submit_job(
                DownloadRequest(
                    url="https://www.youtube.com/watch?v=3cPwtcAlxR4",
                    dest_dir=dest_dir,
                    audio_format="mp3",
                    is_playlist=False,
                    quality="192",
                )
            )
            term_a = _wait_for_terminal(manager, job_a.job_id)
            assert term_a.status == "completed", f"Caso A failed: {term_a.error}"

            mp3_files_a = list(dest_dir.rglob("*.mp3"))
            assert len(mp3_files_a) >= 1, "Caso A did not produce any .mp3 file"
            for mp3 in mp3_files_a:
                _assert_valid_mp3(mp3)

            # Caso B: Search by title ("Que Ganas de No Verte Nunca Mas")
            dest_b = root / "music_b"
            dest_b.mkdir(parents=True, exist_ok=True)
            query_b = "Que Ganas de No Verte Nunca Mas"
            job_b = manager.submit_job(
                DownloadRequest(
                    url=f"ytsearch1:{query_b}",
                    dest_dir=dest_b,
                    audio_format="mp3",
                    is_playlist=False,
                    quality="192",
                    track_metadata=(
                        {
                            "index": 1,
                            "id": "case_b_search",
                            "title": query_b,
                            "artist": "",
                            "url": f"ytsearch1:{query_b}",
                        },
                    ),
                )
            )
            term_b = _wait_for_terminal(manager, job_b.job_id)
            assert term_b.status == "completed", f"Caso B failed: {term_b.error}"

            mp3_files_b = list(dest_b.rglob("*.mp3"))
            assert len(mp3_files_b) >= 1, "Caso B did not produce any .mp3 file"
            for mp3 in mp3_files_b:
                _assert_valid_mp3(mp3)
        finally:
            manager.shutdown()
            conn = getattr(persistence, "_conn", None)
            if conn is not None:
                conn.close()
