"""Tests for live downloads monitor, queue filters, worker activity, and 4h podcast match_filter."""

from __future__ import annotations

from pathlib import Path
import sys
import time
from typing import Any

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.sqlite_adapter import SqlitePersistenceAdapter
from yt_music_dl.adapters.ytdlp_adapter import _build_yt_search_match_filter
from yt_music_dl.app import create_app
from yt_music_dl.event_bus import InMemoryEventBus
from yt_music_dl.job_manager import JobManager
from yt_music_dl.models import DownloadManifest, DownloadRequest, TrackResult


class _StubPreflight:
    def check_ffmpeg(self) -> dict[str, Any]:
        return {"available": True, "ffmpeg": True, "ffprobe": True}

    def check_ytdlp(self) -> dict[str, Any]:
        return {"available": True, "version": "2026.10.26"}


class _StubDownloader:
    def download(
        self,
        request: DownloadRequest,
        staging_dir: Path,
        archive_path: Path,
        on_progress: Any,
        is_cancelled: Any,
    ) -> DownloadManifest:
        return DownloadManifest(downloaded=(), tracks=())


def _make_test_app(tmp_path: Path):
    persistence = SqlitePersistenceAdapter(tmp_path / "yt_music_dl.db")
    fs = LocalFileSystemAdapter()
    bus = InMemoryEventBus()
    manager = JobManager(
        downloader=_StubDownloader(),
        fs=fs,
        event_bus=bus,
        store=persistence,
        staging_root=tmp_path / "staging",
    )
    app = create_app(
        job_manager=manager,
        event_bus=bus,
        fs=fs,
        preflight=_StubPreflight(),
        csrf_token="test-csrf-token",
    )
    return app, manager


def test_match_filter_supports_podcasts_up_to_4_hours() -> None:
    mf = _build_yt_search_match_filter()
    assert mf is not None
    if callable(mf):
        # Podcast episodes (e.g. 1h, 2h, 3h59m) must be allowed
        assert mf({"is_live": False, "duration": 3600}) is None
        assert mf({"is_live": False, "duration": 7200}) is None
        assert mf({"is_live": False, "duration": 14399}) is None
        # >= 4h (14400s), <= 45s, and live streams must be rejected
        assert mf({"is_live": False, "duration": 14400}) is not None
        assert mf({"is_live": False, "duration": 18000}) is not None
        assert mf({"is_live": False, "duration": 45}) is not None
        assert mf({"is_live": True, "duration": 3600}) is not None
    else:
        mf_str = str(mf)
        assert "!is_live" in mf_str
        assert "duration > 45" in mf_str
        assert "duration < 14400" in mf_str


def test_downloads_ui_exposes_granular_track_states_and_worker_activity_monitor(
    tmp_path: Path,
) -> None:
    app, manager = _make_test_app(tmp_path)
    try:
        client = app.test_client()
        html = client.get("/").get_data(as_text=True)
        js = client.get("/static/app.js").get_data(as_text=True)
        combined = html + "\n" + js

        for label in (
            "En cola",
            "Extrayendo enlace",
            "Descargando",
            "Convirtiendo FFmpeg",
            "Completado",
            "Omitido (ya existe)",
            "Error:",
        ):
            assert label in combined, f"Missing granular track state label: {label}"

        assert "Worker #" in combined
    finally:
        manager.shutdown()


def test_downloads_ui_exposes_queue_status_filters_and_retry_failed_button(
    tmp_path: Path,
) -> None:
    app, manager = _make_test_app(tmp_path)
    try:
        client = app.test_client()
        html = client.get("/").get_data(as_text=True)
        js = client.get("/static/app.js").get_data(as_text=True)
        combined = html + "\n" + js

        for filter_label in ("Todas", "Activas", "En cola", "Completadas", "Errores"):
            assert filter_label in combined, f"Missing queue filter label: {filter_label}"

        assert "Reintentar fallidas" in combined
    finally:
        manager.shutdown()


def test_downloads_ui_deduplicates_resumed_playlist_progress_bar(tmp_path: Path) -> None:
    app, manager = _make_test_app(tmp_path)
    try:
        client = app.test_client()
        js = client.get("/static/app.js").get_data(as_text=True)
        assert "queuedPlaylistsState" in js
        # When resuming/updating the same playlist, existing entry should be matched/updated
        # rather than blindly pushing duplicate bars.
        assert "queuedPlaylistsState.findIndex" in js or "queuedPlaylistsState.find(" in js
    finally:
        manager.shutdown()


def test_engine_health_stalled_only_when_all_active_workers_exceed_90s(tmp_path: Path) -> None:
    app, manager = _make_test_app(tmp_path)
    try:
        now = time.time()
        with manager._lock:
            manager._worker_states[1] = {
                "worker_id": 1,
                "status": "downloading",
                "last_heartbeat_at": now - 120.0,
                "latency_state": "OK",
            }
            manager._worker_states[2] = {
                "worker_id": 2,
                "status": "downloading",
                "last_heartbeat_at": now - 5.0,
                "latency_state": "OK",
            }

        # Worker #2 is still reporting progress within 90s -> must NOT report STALLED
        telemetry_partial = manager.get_telemetry()
        assert telemetry_partial["engine_health"]["state"] == "HEALTHY"
        assert "Atascado" not in telemetry_partial["engine_health"]["label"]

        # Both active workers exceed 90s without heartbeat -> must report STALLED / Atascado
        with manager._lock:
            manager._worker_states[2]["last_heartbeat_at"] = now - 95.0

        telemetry_all_stalled = manager.get_telemetry()
        assert telemetry_all_stalled["engine_health"]["state"] == "STALLED"
        assert "Atascado" in telemetry_all_stalled["engine_health"]["label"]
    finally:
        manager.shutdown()
