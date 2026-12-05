"""Unit tests for Sencillos/ single-track organization, title tag cleanup,
history placeholder filtering, and playlist missing-track detection.

All tests run completely offline using Flask's test_client(), tmp_path, and mocks.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.sqlite_adapter import SqlitePersistenceAdapter
from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter, build_ytdlp_options
from yt_music_dl.app import create_app
from yt_music_dl.event_bus import InMemoryEventBus
from yt_music_dl.job_manager import JobManager
from yt_music_dl.models import DownloadManifest, DownloadRequest, JobState, TrackResult
from yt_music_dl.validation import clean_track_title, sanitize_filename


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


def test_clean_track_title_strips_noise_tags() -> None:
    """clean_track_title removes (Official Video), (Audio), [Lyrics], (Letra), [HD], etc."""
    assert clean_track_title("Artist - Song (Official Video) [HD]") == "Artist - Song"
    assert clean_track_title("Track (Official Music Video) [4K]") == "Track"
    assert clean_track_title("Mi Cancion (Audio) [Lyrics]") == "Mi Cancion"
    assert clean_track_title("Balada (Letra)") == "Balada"


def test_sqlite_saved_playlists_persistence_and_upsert(tmp_path: Path) -> None:
    """Saved playlists persist across adapter restarts and upsert cleanly by folder_name."""
    db_path = tmp_path / "state.db"
    store1 = SqlitePersistenceAdapter(db_path)
    store1.save_playlist(
        folder_name="Roadtrip Mix",
        url="https://www.youtube.com/playlist?list=PLroad123",
        title="Roadtrip Mix",
        thumbnail_url="https://i.ytimg.com/vi/abc/default.jpg",
        expected_count=5,
        tracks=[{"index": 1, "title": "Track One"}],
        dest_dir=str(tmp_path / "music"),
    )

    store2 = SqlitePersistenceAdapter(db_path)
    saved = store2.get_playlist("Roadtrip Mix")
    assert saved is not None
    assert saved["url"] == "https://www.youtube.com/playlist?list=PLroad123"
    assert saved["expected_count"] == 5
    assert len(saved["tracks"]) == 1

    store2.save_playlist(
        folder_name="Roadtrip Mix",
        url="https://www.youtube.com/playlist?list=PLroad123",
        title="Roadtrip Mix",
        expected_count=8,
    )
    all_saved = store2.list_playlists()
    assert len(all_saved) == 1
    assert all_saved[0]["expected_count"] == 8


def test_sync_playlist_queues_only_missing_tracks(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """POST /api/library/sync-playlist inspects saved URL and queues only missing track indices."""
    music_dir = tmp_path / "downloads"
    pl_dir = music_dir / "Roadtrip Mix"
    pl_dir.mkdir(parents=True, exist_ok=True)
    (pl_dir / "01 - Track One.mp3").write_bytes(b"ID3" + b"a" * 32)

    recorded_requests: list[DownloadRequest] = []

    class _SyncDownloader:
        def download(
            self,
            request: DownloadRequest,
            staging_dir: Path,
            archive_path: Path,
            on_progress: Any,
            is_cancelled: Any,
        ) -> DownloadManifest:
            recorded_requests.append(request)
            return DownloadManifest(downloaded=("02 - Track Two.mp3",), skipped=(), failed=())

    store = SqlitePersistenceAdapter(tmp_path / "state.db")
    fs = _ScopedFSAdapter(music_dir)
    manager = JobManager(
        downloader=_SyncDownloader(),
        fs=fs,
        event_bus=InMemoryEventBus(),
        staging_root=tmp_path / "staging",
        store=store,
    )
    manager.save_playlist_meta(
        folder_name="Roadtrip Mix",
        url="https://www.youtube.com/playlist?list=PLroad123",
        title="Roadtrip Mix",
        expected_count=3,
        dest_dir=str(music_dir),
    )
    app = create_app(
        job_manager=manager,
        event_bus=InMemoryEventBus(),
        fs=fs,
        preflight=_FakePreflight(),
        csrf_token="test-csrf-token",
    )
    app.config["TESTING"] = True

    monkeypatch.setattr(
        YtDlpAdapter,
        "preview",
        lambda self, url, refresh=False: {
            "title": "Roadtrip Mix",
            "is_playlist": True,
            "tracks": [
                {"index": 1, "title": "Track One (Official Video)"},
                {"index": 2, "title": "Track Two"},
                {"index": 3, "title": "Track Three"},
            ],
        },
    )

    try:
        client = app.test_client()
        resp = client.post(
            "/api/library/sync-playlist",
            json={"folder": "Roadtrip Mix", "dest_dir": str(music_dir)},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        assert resp.status_code == 201
        data = resp.get_json()
        assert data["status"] == "queued"
        assert data["missing_count"] == 2
        job = manager.get_job(data["job_id"])
        assert job is not None
        assert job.request.selected_tracks == (2, 3)
    finally:
        manager.shutdown()


def test_sync_playlist_up_to_date_when_all_tracks_exist(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """POST /api/library/sync-playlist returns up_to_date without queueing when complete."""
    music_dir = tmp_path / "downloads"
    pl_dir = music_dir / "Complete Mix"
    pl_dir.mkdir(parents=True, exist_ok=True)
    (pl_dir / "01 - Alpha.mp3").write_bytes(b"ID3" + b"a" * 32)
    (pl_dir / "02 - Beta.mp3").write_bytes(b"ID3" + b"b" * 32)

    store = SqlitePersistenceAdapter(tmp_path / "state.db")
    fs = _ScopedFSAdapter(music_dir)
    manager = JobManager(
        downloader=YtDlpAdapter(),
        fs=fs,
        event_bus=InMemoryEventBus(),
        staging_root=tmp_path / "staging",
        store=store,
    )
    manager.save_playlist_meta(
        folder_name="Complete Mix",
        url="https://www.youtube.com/playlist?list=PLcomplete",
        title="Complete Mix",
        expected_count=2,
        dest_dir=str(music_dir),
    )
    app = create_app(
        job_manager=manager,
        event_bus=InMemoryEventBus(),
        fs=fs,
        preflight=_FakePreflight(),
        csrf_token="test-csrf-token",
    )
    app.config["TESTING"] = True

    monkeypatch.setattr(
        YtDlpAdapter,
        "preview",
        lambda self, url, refresh=False: {
            "title": "Complete Mix",
            "is_playlist": True,
            "tracks": [
                {"index": 1, "title": "Alpha"},
                {"index": 2, "title": "Beta"},
            ],
        },
    )

    try:
        client = app.test_client()
        resp = client.post(
            "/api/library/sync-playlist",
            json={"folder": "Complete Mix", "dest_dir": str(music_dir)},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "up_to_date"
        assert data["missing_count"] == 0
    finally:
        manager.shutdown()


def test_sync_all_playlists_queues_missing_and_reports_up_to_date(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """POST /api/library/sync-all syncs all saved playlists and separates queued vs up_to_date."""
    music_dir = tmp_path / "downloads"
    (music_dir / "Full List").mkdir(parents=True, exist_ok=True)
    (music_dir / "Full List" / "01 - One.mp3").write_bytes(b"ID3" + b"a" * 32)
    (music_dir / "Partial List").mkdir(parents=True, exist_ok=True)
    (music_dir / "Partial List" / "01 - First.mp3").write_bytes(b"ID3" + b"a" * 32)

    store = SqlitePersistenceAdapter(tmp_path / "state.db")
    fs = _ScopedFSAdapter(music_dir)
    manager = JobManager(
        downloader=YtDlpAdapter(),
        fs=fs,
        event_bus=InMemoryEventBus(),
        staging_root=tmp_path / "staging",
        store=store,
    )
    manager.save_playlist_meta(
        folder_name="Full List",
        url="https://www.youtube.com/playlist?list=PLfull",
        title="Full List",
        dest_dir=str(music_dir),
    )
    manager.save_playlist_meta(
        folder_name="Partial List",
        url="https://www.youtube.com/playlist?list=PLpartial",
        title="Partial List",
        dest_dir=str(music_dir),
    )
    app = create_app(
        job_manager=manager,
        event_bus=InMemoryEventBus(),
        fs=fs,
        preflight=_FakePreflight(),
        csrf_token="test-csrf-token",
    )
    app.config["TESTING"] = True

    def fake_preview(self: Any, url: str, refresh: bool = False) -> dict[str, Any]:
        if "PLfull" in url:
            return {
                "title": "Full List",
                "is_playlist": True,
                "tracks": [{"index": 1, "title": "One"}],
            }
        return {
            "title": "Partial List",
            "is_playlist": True,
            "tracks": [
                {"index": 1, "title": "First"},
                {"index": 2, "title": "Second"},
            ],
        }

    monkeypatch.setattr(YtDlpAdapter, "preview", fake_preview)

    try:
        client = app.test_client()
        resp = client.post(
            "/api/library/sync-all",
            json={"dest_dir": str(music_dir)},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert "Full List" in data["up_to_date"]
        assert len(data["queued_jobs"]) == 1
        assert data["queued_jobs"][0]["folder"] == "Partial List"
        assert data["queued_jobs"][0]["missing_count"] == 1
    finally:
        manager.shutdown()


def test_clear_failed_jobs_removes_failed_and_cancelled_only(tmp_path: Path) -> None:
    """POST /api/jobs/clear-failed removes failed/cancelled jobs while keeping completed ones."""
    music_dir = tmp_path / "downloads"
    music_dir.mkdir(parents=True, exist_ok=True)
    store = SqlitePersistenceAdapter(tmp_path / "state.db")

    req = DownloadRequest(
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        dest_dir=music_dir,
        audio_format="mp3",
        is_playlist=False,
    )
    store.save_job(JobState(job_id="job-ok", request=req, status="completed"))
    store.save_job(JobState(job_id="job-err", request=req, status="failed", error="boom"))
    store.save_job(JobState(job_id="job-can", request=req, status="cancelled"))

    fs = _ScopedFSAdapter(music_dir)
    manager = JobManager(
        downloader=YtDlpAdapter(),
        fs=fs,
        event_bus=InMemoryEventBus(),
        staging_root=tmp_path / "staging",
        store=store,
    )
    app = create_app(
        job_manager=manager,
        event_bus=InMemoryEventBus(),
        fs=fs,
        preflight=_FakePreflight(),
        csrf_token="test-csrf-token",
    )
    app.config["TESTING"] = True

    try:
        client = app.test_client()
        resp = client.post(
            "/api/jobs/clear-failed",
            json={},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        assert resp.status_code == 200
        assert resp.get_json()["cleared"] == 2

        remaining = client.get("/api/jobs").get_json()["jobs"]
        assert [j["job_id"] for j in remaining] == ["job-ok"]
    finally:
        manager.shutdown()


def test_loudnorm_postprocessor_args_when_normalize_enabled(tmp_path: Path) -> None:
    """build_ytdlp_options adds ffmpeg loudnorm filter when normalize=True for mp3/m4a."""
    dest_dir = tmp_path / "music"
    dest_dir.mkdir(parents=True, exist_ok=True)

    for fmt in ("mp3", "m4a"):
        req_norm = DownloadRequest(
            url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            dest_dir=dest_dir,
            audio_format=fmt,
            is_playlist=False,
            normalize=True,
        )
        opts_norm = build_ytdlp_options(
            request=req_norm,
            staging_dir=tmp_path / "staging",
            archive_path=tmp_path / "archive.txt",
            progress_hook=lambda _d: None,
        )
        assert opts_norm.get("postprocessor_args") == {"extractaudio": ["-af", "loudnorm"]}

    req_plain = DownloadRequest(
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        dest_dir=dest_dir,
        audio_format="mp3",
        is_playlist=False,
        normalize=False,
    )
    opts_plain = build_ytdlp_options(
        request=req_plain,
        staging_dir=tmp_path / "staging",
        archive_path=tmp_path / "archive.txt",
        progress_hook=lambda _d: None,
    )
    assert "postprocessor_args" not in opts_plain


def test_api_jobs_accepts_normalize_and_auto_saves_playlist(tmp_path: Path) -> None:
    """POST /api/jobs propagates normalize=True and auto-persists playlists in saved_playlists."""
    music_dir = tmp_path / "downloads"
    music_dir.mkdir(parents=True, exist_ok=True)
    store = SqlitePersistenceAdapter(tmp_path / "state.db")

    class _PlaylistDownloader:
        def download(
            self,
            request: DownloadRequest,
            staging_dir: Path,
            archive_path: Path,
            on_progress: Any,
            is_cancelled: Any,
        ) -> DownloadManifest:
            pl_dir = staging_dir / "Synthwave Mix"
            pl_dir.mkdir(parents=True, exist_ok=True)
            (pl_dir / "01 - Nightcall.mp3").write_bytes(b"ID3" + b"a" * 32)
            return DownloadManifest(
                downloaded=("01 - Nightcall.mp3",),
                skipped_archive=(),
                failed=(),
            )

    fs = _ScopedFSAdapter(music_dir)
    manager = JobManager(
        downloader=_PlaylistDownloader(),
        fs=fs,
        event_bus=InMemoryEventBus(),
        staging_root=tmp_path / "staging",
        store=store,
    )
    app = create_app(
        job_manager=manager,
        event_bus=InMemoryEventBus(),
        fs=fs,
        preflight=_FakePreflight(),
        csrf_token="test-csrf-token",
    )
    app.config["TESTING"] = True

    try:
        client = app.test_client()
        resp = client.post(
            "/api/jobs",
            json={
                "url": "https://www.youtube.com/playlist?list=PLsynth123",
                "dest_dir": str(music_dir),
                "format": "mp3",
                "quality": "320",
                "normalize": True,
                "playlist_title": "Synthwave Mix",
            },
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        assert resp.status_code == 201
        job_id = resp.get_json()["job_id"]

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            job = manager.get_job(job_id)
            if job and job.status in {"completed", "failed"}:
                break
            time.sleep(0.05)

        final_job = manager.get_job(job_id)
        assert final_job is not None
        assert final_job.status == "completed", final_job.error
        assert final_job.request.normalize is True

        saved = store.list_playlists()
        assert len(saved) >= 1
        assert any(
            pl["url"] == "https://www.youtube.com/playlist?list=PLsynth123"
            and pl["folder_name"] == "Synthwave Mix"
            for pl in saved
        )
    finally:
        manager.shutdown()


def test_redesign_ui_contracts_served_over_http(tmp_path: Path) -> None:
    """Verify 2-column layout, history filtering/pagination, sync buttons, and single-row player."""
    app, manager, _ = _build_test_app(tmp_path)
    try:
        client = app.test_client()

        html_resp = client.get("/")
        assert html_resp.status_code == 200
        html = html_resp.get_data(as_text=True)
        for expected in (
            "normalize-audio-checkbox",
            "Normalizar volumen (ReplayGain)",
            "queued-playlists-list",
            "show-more-history-btn",
            "Mostrar más",
            "clear-failed-history-btn",
            "Limpiar fallidos/cancelados",
            "library-sync-all-btn",
            "Sincronizar todas las playlists",
            "player-bar",
        ):
            assert expected in html

        css_resp = client.get("/static/styles.css")
        assert css_resp.status_code == 200
        css = css_resp.get_data(as_text=True)
        assert "@media (min-width: 960px)" in css
        assert ".downloader-workspace" in css
        assert "max-height: 185px" in css
        assert "height: 60px" in css

        js_resp = client.get("/static/app.js")
        assert js_resp.status_code == 200
        js = js_resp.get_data(as_text=True)
        assert "status !== 'completed' && status !== 'failed'" in js
        assert "20" in js
        assert "Reproducir lista" in js
        assert "Completar faltantes" in js
    finally:
        manager.shutdown()
