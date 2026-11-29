"""Unit tests for Sencillos/ single-track organization, title tag cleanup,
history placeholder filtering, and playlist missing-track detection.

All tests run completely offline using Flask's test_client(), tmp_path, and mocks.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
import sys
import time

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter, build_ytdlp_options
from yt_music_dl.app import create_app
from yt_music_dl.event_bus import InMemoryEventBus
from yt_music_dl.job_manager import JobManager
from yt_music_dl.models import DownloadRequest, TrackResult
from yt_music_dl.validation import sanitize_filename


class _FakePreflight:
    def check_ffmpeg(self) -> dict[str, Any]:
        return {"available": True, "ffmpeg": True, "ffprobe": True}

    def check_ytdlp(self) -> dict[str, Any]:
        return {"available": True, "version": "2026.01.01", "path": "yt-dlp"}


class _ScopedFSAdapter(LocalFileSystemAdapter):
    """LocalFileSystemAdapter scoped to a temporary default music directory."""

    def __init__(self, music_dir: Path) -> None:
        self._music_dir = music_dir

    def default_music_dir(self) -> Path:
        return self._music_dir


def _build_test_app(
    tmp_path: Path,
    downloader: Any | None = None,
) -> tuple[Any, JobManager, Path]:
    music_dir = tmp_path / "downloads"
    music_dir.mkdir(parents=True, exist_ok=True)
    fs = _ScopedFSAdapter(music_dir)
    event_bus = InMemoryEventBus()
    manager = JobManager(
        downloader=downloader or YtDlpAdapter(),
        fs=fs,
        event_bus=event_bus,
        staging_root=tmp_path / "staging",
    )
    app = create_app(
        job_manager=manager,
        event_bus=event_bus,
        fs=fs,
        preflight=_FakePreflight(),
        csrf_token="test-csrf-token",
    )
    app.config["TESTING"] = True
    return app, manager, music_dir


def test_single_track_saved_in_sencillos_and_updates_m3u(tmp_path: Path) -> None:
    """Single-track URLs should save under <dest>/Sencillos/ and update Sencillos.m3u."""
    dest_dir = tmp_path / "music"
    dest_dir.mkdir(parents=True, exist_ok=True)

    req = DownloadRequest(
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        dest_dir=dest_dir,
        audio_format="mp3",
        is_playlist=False,
        quality="192",
    )

    opts = build_ytdlp_options(
        request=req,
        staging_dir=tmp_path / "staging",
        archive_path=tmp_path / "archive.txt",
        progress_hook=lambda _d: None,
    )
    assert "Sencillos" in opts["outtmpl"]

    def fake_factory(ydl_opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            sencillos_dir = tmp_path / "staging" / "Sencillos"
            sencillos_dir.mkdir(parents=True, exist_ok=True)
            (sencillos_dir / "Mi Cancion.mp3").write_bytes(b"ID3" + b"a" * 32)
            return {
                "id": "dQw4w9WgXcQ",
                "title": "Mi Cancion",
                "webpage_url": url,
            }

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    fs = _ScopedFSAdapter(dest_dir)
    manager = JobManager(
        downloader=adapter,
        fs=fs,
        event_bus=InMemoryEventBus(),
        staging_root=tmp_path / "staging",
    )
    try:
        job = manager.submit_job(req)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            current = manager.get_job(job.job_id)
            if current and current.status in {"completed", "failed"}:
                break
            time.sleep(0.05)

        final_job = manager.get_job(job.job_id)
        assert final_job is not None
        assert final_job.status == "completed"
        assert (dest_dir / "Sencillos" / "Mi Cancion.mp3").is_file()
        m3u_path = dest_dir / "Sencillos" / "Sencillos.m3u"
        assert m3u_path.is_file()
        assert "Mi Cancion.mp3" in m3u_path.read_text(encoding="utf-8")
    finally:
        manager.shutdown()


def test_sanitize_filename_strips_video_and_audio_tags() -> None:
    """Common YouTube tags like (Official Video), (Audio), [Lyrics], (Letra), [HD] are stripped."""
    assert sanitize_filename("Artist - Track (Official Video) [HD]") == "Artist - Track"
    assert sanitize_filename("Song Name (Audio) [Lyrics]") == "Song Name"
    assert sanitize_filename("Cancion Bonita (Letra)") == "Cancion Bonita"


def test_history_filters_undefined_and_entry_n_placeholders(tmp_path: Path) -> None:
    """Download history (/api/jobs) must never expose 'undefined' or 'entry-N' placeholders."""

    class _PlaceholderDownloader:
        def preview(self, url: str) -> dict[str, Any]:
            return {"title": "Roadtrip Mix", "is_playlist": True, "entries": []}

        def download(
            self,
            request: DownloadRequest,
            staging_dir: Path,
            archive_path: Path,
            on_progress: Any,
            is_cancelled: Any,
        ) -> Any:
            from yt_music_dl.models import DownloadManifest

            return DownloadManifest(
                downloaded=("Real Song",),
                skipped=(),
                failed=(),
                tracks=(
                    TrackResult(
                        index=1,
                        track_id="vid1",
                        title="entry-1",
                        status="downloaded",
                        url=request.url,
                    ),
                    TrackResult(
                        index=2,
                        track_id="vid2",
                        title="undefined",
                        status="failed",
                        reason="Video unavailable",
                        url="https://www.youtube.com/watch?v=vid2",
                    ),
                ),
            )

    app, manager, music_dir = _build_test_app(tmp_path, downloader=_PlaceholderDownloader())
    try:
        client = app.test_client()
        create_resp = client.post(
            "/api/jobs",
            json={
                "url": "https://www.youtube.com/playlist?list=PL123",
                "dest_dir": str(music_dir),
                "format": "mp3",
                "quality": "192",
            },
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        assert create_resp.status_code == 201
        job_id = create_resp.get_json()["job_id"]

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            job_resp = client.get(f"/api/jobs/{job_id}")
            if job_resp.get_json()["status"] in {"completed", "failed"}:
                break
            time.sleep(0.05)

        history_resp = client.get("/api/jobs")
        assert history_resp.status_code == 200
        jobs = history_resp.get_json()["jobs"]
        assert len(jobs) == 1
        tracks = jobs[0].get("tracks", [])
        titles = [str(t.get("title", "")).lower() for t in tracks]
        assert "entry-1" not in titles
        assert "undefined" not in titles
    finally:
        manager.shutdown()


def test_library_detects_missing_playlist_tracks(tmp_path: Path) -> None:
    """Library endpoint should group playlists and report missing tracks vs expected total."""
    app, manager, music_dir = _build_test_app(tmp_path)
    try:
        pl_dir = music_dir / "Rock Classics"
        pl_dir.mkdir(parents=True, exist_ok=True)
        (pl_dir / "01 - Track One.mp3").write_bytes(b"ID3" + b"a" * 32)
        (pl_dir / "03 - Track Three.mp3").write_bytes(b"ID3" + b"c" * 32)

        client = app.test_client()
        resp = client.get("/api/library", query_string={"dest_dir": str(music_dir)})
        assert resp.status_code == 200
        data = resp.get_json()
        assert "playlists" in data
        playlists = data["playlists"]
        assert any(
            pl.get("name") == "Rock Classics"
            and pl.get("downloaded_count") == 2
            and "missing" in pl
            for pl in playlists
        )
    finally:
        manager.shutdown()
