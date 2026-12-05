"""Contract and acceptance tests for observability, heartbeat watchdog,
color latency traffic light, granular queue persistence, cover cache,
circuit breaker, quarantine, and telemetry/diagnostics endpoints.
"""

from __future__ import annotations

import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.sqlite_adapter import SqlitePersistenceAdapter
from yt_music_dl.app import create_app
from yt_music_dl.event_bus import InMemoryEventBus
from yt_music_dl.job_manager import JobManager
from yt_music_dl.models import DownloadManifest, DownloadRequest, ProgressSnapshot, TrackResult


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
        staging_dir.mkdir(parents=True, exist_ok=True)
        out_file = staging_dir / "01 - Track One.mp3"
        out_file.write_bytes(b"ID3" + b"\x00" * 64)
        on_progress(
            ProgressSnapshot(
                job_id="stub",
                status="completed",
                progress=100.0,
                current_track="Track One",
                message="Completado",
                downloaded_count=1,
            )
        )
        return DownloadManifest(
            downloaded=("vid001",),
            tracks=(
                TrackResult(
                    track_id="vid001",
                    title="Track One",
                    status="downloaded",
                    file_path=str(out_file),
                ),
            ),
        )


def _make_test_app(tmp_path: Path, downloader: Any | None = None):
    db_path = tmp_path / "yt_music_dl.db"
    persistence = SqlitePersistenceAdapter(db_path)
    fs = LocalFileSystemAdapter()
    bus = InMemoryEventBus()
    dl = downloader or _StubDownloader()
    manager = JobManager(
        downloader=dl,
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
    return app, persistence, manager, db_path


def test_sqlite_preserves_existing_tables_and_adds_queue_items(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS playlists (id INTEGER PRIMARY KEY, name TEXT, url TEXT, dest_dir TEXT)"
        )
        conn.execute(
            "INSERT INTO playlists (name, url, dest_dir) VALUES (?, ?, ?)",
            ("Mi Playlist", "https://www.youtube.com/playlist?list=PL123", str(tmp_path)),
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS downloaded_tracks (id INTEGER PRIMARY KEY, video_id TEXT, title TEXT)"
        )
        conn.execute(
            "INSERT INTO downloaded_tracks (video_id, title) VALUES (?, ?)",
            ("vid999", "Existing Song"),
        )
        conn.commit()

    SqlitePersistenceAdapter(db_path)

    with sqlite3.connect(str(db_path)) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert "playlists" in tables
        assert "downloaded_tracks" in tables
        assert "queue_items" in tables

        pl_row = conn.execute("SELECT name FROM playlists WHERE name='Mi Playlist'").fetchone()
        assert pl_row is not None
        tr_row = conn.execute(
            "SELECT video_id FROM downloaded_tracks WHERE video_id='vid999'"
        ).fetchone()
        assert tr_row is not None

        cols = {row[1] for row in conn.execute("PRAGMA table_info(queue_items)").fetchall()}
        for required_col in (
            "status",
            "t_extract_ms",
            "t_download_ms",
            "t_ffmpeg_ms",
            "total_ms",
            "error_category",
            "error_detail",
        ):
            assert required_col in cols, f"Missing column {required_col} in queue_items"


def test_telemetry_and_health_diagnostics_endpoints(tmp_path: Path) -> None:
    app, _, _, _ = _make_test_app(tmp_path)
    client = app.test_client()

    telemetry_resp = client.get("/api/telemetry")
    assert telemetry_resp.status_code == 200
    telemetry = telemetry_resp.get_json()
    assert isinstance(telemetry, dict)
    for key in (
        "avg_track_ms",
        "avg_download_ms",
        "avg_ffmpeg_ms",
        "tracks_per_min",
        "success_rate",
        "quarantine_count",
        "failure_causes",
        "workers",
    ):
        assert key in telemetry, f"Missing telemetry key: {key}"

    diag_resp = client.get("/api/health/diagnostics")
    assert diag_resp.status_code == 200
    diag = diag_resp.get_json()
    assert isinstance(diag, dict)
    assert "yt_dlp_version" in diag or ("yt_dlp" in diag and "version" in diag["yt_dlp"])
    assert "ffmpeg" in diag
    assert "disk_free_bytes" in diag or "disk" in diag


def test_playlist_enqueue_persists_queue_items_immediately(tmp_path: Path) -> None:
    gate = threading.Event()

    class _BlockingDownloader(_StubDownloader):
        def download(self, request, staging_dir, archive_path, on_progress, is_cancelled):
            gate.wait(timeout=2.0)
            return super().download(request, staging_dir, archive_path, on_progress, is_cancelled)

    app, _, _, db_path = _make_test_app(tmp_path, downloader=_BlockingDownloader())
    client = app.test_client()

    dest_dir = tmp_path / "music"
    dest_dir.mkdir()
    try:
        resp = client.post(
            "/api/jobs",
            headers={"X-CSRF-Token": "test-csrf-token"},
            json={
                "url": "https://www.youtube.com/playlist?list=PLTEST123",
                "dest_dir": str(dest_dir),
                "format": "mp3",
                "quality": "192",
                "tracks": [
                    {"index": 1, "id": "vidA", "title": "Song A"},
                    {"index": 2, "id": "vidB", "title": "Song B"},
                ],
            },
        )
        assert resp.status_code in (200, 201, 202)
        with sqlite3.connect(str(db_path)) as conn:
            rows = conn.execute("SELECT status FROM queue_items").fetchall()
        assert len(rows) >= 2
        allowed_states = {
            "PENDING",
            "EXTRACTING",
            "DOWNLOADING",
            "POSTPROCESSING",
            "COMPLETED",
            "QUARANTINE",
        }
        assert all(row[0] in allowed_states for row in rows)
    finally:
        gate.set()


def test_quarantine_after_three_failures_without_stopping_queue(tmp_path: Path) -> None:
    class _QuarantineDownloader:
        def download(self, request, staging_dir, archive_path, on_progress, is_cancelled):
            if "bad" in request.url:
                raise RuntimeError("HTTP Error 429: Too Many Requests")
            staging_dir.mkdir(parents=True, exist_ok=True)
            out_file = staging_dir / "01 - Good.mp3"
            out_file.write_bytes(b"ID3" + b"\x00" * 64)
            return DownloadManifest(
                downloaded=("good1",),
                tracks=(
                    TrackResult(
                        track_id="good1", title="Good", status="downloaded", file_path=str(out_file)
                    ),
                ),
            )

    _app, _, manager, db_path = _make_test_app(tmp_path, downloader=_QuarantineDownloader())
    dest_dir = tmp_path / "music"
    dest_dir.mkdir()

    bad_req = DownloadRequest(
        url="https://www.youtube.com/watch?v=bad12345678",
        dest_dir=dest_dir,
        audio_format="mp3",
        quality="192",
    )
    good_req = DownloadRequest(
        url="https://www.youtube.com/watch?v=good1234567",
        dest_dir=dest_dir,
        audio_format="mp3",
        quality="192",
    )

    manager.submit_job(bad_req)
    good_job = manager.submit_job(good_req)

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        g = manager.get_job(good_job.job_id)
        if g is not None and g.status == "completed":
            break
        time.sleep(0.02)

    g = manager.get_job(good_job.job_id)
    assert g is not None and g.status == "completed"

    with sqlite3.connect(str(db_path)) as conn:
        q_rows = conn.execute(
            "SELECT status, error_category FROM queue_items WHERE status = 'QUARANTINE'"
        ).fetchall()
    assert len(q_rows) >= 1
    assert q_rows[0][1] in {"HTTP_429", "STALLED_HEARTBEAT", "UNAVAILABLE_VIDEO", "FFMPEG_ERROR"}


def test_ui_contains_engine_health_pill_and_telemetry_tab(tmp_path: Path) -> None:
    app, _, _, _ = _make_test_app(tmp_path)
    client = app.test_client()

    html = client.get("/").get_data(as_text=True)
    assert "Salud del motor" in html
    assert "Telemetría" in html
    assert "Principales causas de falla" in html
    assert "s/pista" in html
    assert "pistas/min" in html
    assert "ETA" in html

    js = client.get("/static/app.js").get_data(as_text=True)
    assert "/api/telemetry" in js
    assert "/api/health/diagnostics" in js
    assert "Lento / Throttling" in js
    assert "Atascado" in js
    assert "progressCard.hidden = true" in js
    assert "retryBtn.hidden = true" in js


def test_compute_latency_state_and_classify_error() -> None:
    from yt_music_dl.adapters.ytdlp_adapter import classify_error, compute_latency_state

    assert compute_latency_state(
        phase_elapsed_s=5.0, heartbeat_idle_s=1.0, speed_bps=250_000.0
    ) == (
        "HEALTHY",
        "Normal",
    )
    assert compute_latency_state(
        phase_elapsed_s=15.0, heartbeat_idle_s=2.0, speed_bps=250_000.0
    ) == (
        "SLOW",
        "Lento / Throttling",
    )
    assert compute_latency_state(phase_elapsed_s=4.0, heartbeat_idle_s=1.0, speed_bps=40_000.0) == (
        "SLOW",
        "Lento / Throttling",
    )
    assert compute_latency_state(phase_elapsed_s=25.0, heartbeat_idle_s=21.0, speed_bps=0.0) == (
        "STALLED",
        "Atascado · Reintentando",
    )

    assert classify_error("HTTP Error 429: Too Many Requests") == "HTTP_429"
    assert classify_error("Stalled heartbeat (>20s sin avance)") == "STALLED_HEARTBEAT"
    assert classify_error("ffmpeg postprocessing codec failure") == "FFMPEG_ERROR"
    assert classify_error("Video unavailable") == "UNAVAILABLE_VIDEO"


def test_circuit_breaker_progressive_cooldown_and_reset() -> None:
    from yt_music_dl.job_manager import CircuitBreaker

    cb = CircuitBreaker(max_workers=3)
    assert cb.effective_concurrency == 3
    assert cb.snapshot()["state"] == "CLOSED"

    snap1 = cb.record_throttle()
    assert snap1["state"] == "OPEN"
    assert snap1["effective_concurrency"] == 1
    assert snap1["cooldown_seconds"] == 60.0
    assert snap1["consecutive_throttles"] == 1

    snap2 = cb.record_throttle()
    assert snap2["state"] == "OPEN"
    assert snap2["effective_concurrency"] == 1
    assert snap2["cooldown_seconds"] == 60.0
    assert snap2["consecutive_throttles"] == 2

    snap3 = cb.record_throttle()
    assert snap3["state"] == "OPEN"
    assert snap3["effective_concurrency"] == 1
    assert snap3["cooldown_seconds"] == 60.0
    assert snap3["consecutive_throttles"] == 3

    cb.record_success()
    reset_snap = cb.snapshot()
    assert reset_snap["state"] == "CLOSED"
    assert reset_snap["effective_concurrency"] == 3
    assert reset_snap["cooldown_seconds"] == 0.0
    assert reset_snap["consecutive_throttles"] == 0


def test_cover_cache_persistence_and_dedup(tmp_path: Path) -> None:
    from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter

    db_path = tmp_path / "covers.db"
    persistence = SqlitePersistenceAdapter(db_path)

    persistence.save_cached_cover(
        cache_key="album:Test Album",
        thumbnail_url="https://i.ytimg.com/vi/abc/hqdefault.jpg",
        local_path=str(tmp_path / "cover.jpg"),
    )
    persistence.save_cached_cover(
        cache_key="album:Test Album",
        thumbnail_url="https://i.ytimg.com/vi/abc/hqdefault.jpg",
    )

    cached = persistence.get_cached_cover("album:Test Album")
    assert cached is not None
    assert cached["thumbnail_url"] == "https://i.ytimg.com/vi/abc/hqdefault.jpg"
    assert cached["local_path"] == str(tmp_path / "cover.jpg")

    with sqlite3.connect(str(db_path)) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM cover_cache WHERE cache_key = 'album:Test Album'"
        ).fetchone()[0]
    assert count == 1

    downloader = YtDlpAdapter()
    first = downloader._cache_cover_key(
        "https://i.ytimg.com/vi/111/hqdefault.jpg", album="Shared Album"
    )
    second = downloader._cache_cover_key(
        "https://i.ytimg.com/vi/222/hqdefault.jpg", album="Shared Album"
    )
    assert first == "https://i.ytimg.com/vi/111/hqdefault.jpg"
    assert second == "https://i.ytimg.com/vi/111/hqdefault.jpg"


def test_watchdog_aborts_stalled_download_and_allows_advancing_track(tmp_path: Path) -> None:
    from yt_music_dl.adapters.ytdlp_adapter import (
        FatalDownloadError,
        StalledDownloadError,
        YtDlpAdapter,
    )

    stalled_snapshots: list[ProgressSnapshot] = []

    class _StalledYdl:
        def __init__(self, opts: dict[str, Any]) -> None:
            self._hooks = opts.get("progress_hooks", [])

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url: str, download: bool = True) -> dict[str, Any]:
            # Sleep longer than watchdog_timeout_s without advancing bytes, then fire hook
            time.sleep(0.25)
            for hook in self._hooks:
                hook(
                    {
                        "status": "downloading",
                        "downloaded_bytes": 0,
                        "total_bytes": 1000,
                        "info_dict": {"title": "Stuck"},
                    }
                )
            return {}

    stalled_dl = YtDlpAdapter(
        ydl_factory=lambda opts: _StalledYdl(opts),
        max_retries=0,
        backoff_base=0.01,
        watchdog_timeout_s=0.1,
    )
    req = DownloadRequest(
        url="https://www.youtube.com/watch?v=stuck123456",
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        quality="192",
    )
    try:
        stalled_dl.download(
            req,
            tmp_path / "staging_stall",
            tmp_path / "archive.txt",
            stalled_snapshots.append,
            lambda: False,
        )
        raise AssertionError("Expected FatalDownloadError wrapping StalledDownloadError")
    except FatalDownloadError as exc:
        assert isinstance(exc.__cause__, StalledDownloadError)
    assert any(s.latency_state == "STALLED" for s in stalled_snapshots)

    class _AdvancingYdl:
        def __init__(self, opts: dict[str, Any]) -> None:
            self._hooks = opts.get("progress_hooks", [])

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url: str, download: bool = True) -> dict[str, Any]:
            for step in range(1, 5):
                time.sleep(0.05)
                for hook in self._hooks:
                    hook(
                        {
                            "status": "downloading",
                            "downloaded_bytes": step * 50_000,
                            "total_bytes": 200_000,
                            "speed": 200_000.0,
                            "info_dict": {"id": "long1", "title": "Long Advancing Track"},
                        }
                    )
            out = tmp_path / "staging_ok" / "01 - Long Advancing Track.mp3"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"ID3" + b"\x00" * 32)
            return {"id": "long1", "title": "Long Advancing Track"}

        def prepare_filename(self, entry: dict[str, Any]) -> str:
            return str(tmp_path / "staging_ok" / "01 - Long Advancing Track.mp3")

    adv_snapshots: list[ProgressSnapshot] = []
    adv_dl = YtDlpAdapter(
        ydl_factory=lambda opts: _AdvancingYdl(opts),
        max_retries=0,
        backoff_base=0.01,
        watchdog_timeout_s=0.12,
    )
    manifest = adv_dl.download(
        req,
        tmp_path / "staging_ok",
        tmp_path / "archive_ok.txt",
        adv_snapshots.append,
        lambda: False,
    )
    assert manifest.downloaded == ("Long Advancing Track",)
    assert not any(s.latency_state == "STALLED" for s in adv_snapshots)


def test_watchdog_updates_heartbeat_on_out_time_ms_postprocessing(tmp_path: Path) -> None:
    from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter

    class _PostProcYdl:
        def __init__(self, opts: dict[str, Any]) -> None:
            self._hooks = opts.get("progress_hooks", [])
            self._pp_hooks = opts.get("postprocessor_hooks", [])

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url: str, download: bool = True) -> dict[str, Any]:
            for hook in self._hooks:
                hook(
                    {
                        "status": "finished",
                        "downloaded_bytes": 100_000,
                        "total_bytes": 100_000,
                        "info_dict": {"id": "pp1", "title": "FFmpeg Track"},
                    }
                )
            for pp_hook in self._pp_hooks:
                pp_hook({"status": "started", "postprocessor": "FFmpegExtractAudio"})
            for step in range(1, 5):
                time.sleep(0.05)
                for pp_hook in self._pp_hooks:
                    pp_hook({"status": "processing", "out_time_ms": step * 500_000})
            for pp_hook in self._pp_hooks:
                pp_hook({"status": "finished", "postprocessor": "FFmpegExtractAudio"})
            out = tmp_path / "staging_pp" / "01 - FFmpeg Track.mp3"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"ID3" + b"\x00" * 32)
            return {"id": "pp1", "title": "FFmpeg Track"}

        def prepare_filename(self, entry: dict[str, Any]) -> str:
            return str(tmp_path / "staging_pp" / "01 - FFmpeg Track.mp3")

    snapshots: list[ProgressSnapshot] = []
    dl = YtDlpAdapter(
        ydl_factory=lambda opts: _PostProcYdl(opts),
        max_retries=0,
        backoff_base=0.01,
        watchdog_timeout_s=0.12,
    )
    req = DownloadRequest(
        url="https://www.youtube.com/watch?v=pp123456789",
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        quality="192",
    )
    manifest = dl.download(
        req,
        tmp_path / "staging_pp",
        tmp_path / "archive_pp.txt",
        snapshots.append,
        lambda: False,
    )
    assert manifest.downloaded == ("FFmpeg Track",)
    assert not any(s.latency_state == "STALLED" for s in snapshots)
    assert any(s.last_heartbeat_at is not None for s in snapshots)


def test_telemetry_records_phase_timings_and_engine_health(tmp_path: Path) -> None:
    class _TimedDownloader(_StubDownloader):
        def download(self, request, staging_dir, archive_path, on_progress, is_cancelled):
            staging_dir.mkdir(parents=True, exist_ok=True)
            out_file = staging_dir / "01 - Track One.mp3"
            out_file.write_bytes(b"ID3" + b"\x00" * 64)
            on_progress(
                ProgressSnapshot(
                    job_id="stub",
                    status="downloading",
                    progress=50.0,
                    current_track="Track One",
                    message="Descargando",
                    t_extract_ms=12.5,
                    t_download_ms=45.0,
                    t_ffmpeg_ms=18.0,
                )
            )
            return DownloadManifest(
                downloaded=("vid001",),
                tracks=(
                    TrackResult(
                        track_id="vid001",
                        title="Track One",
                        status="downloaded",
                        file_path=str(out_file),
                    ),
                ),
            )

    app, _, manager, db_path = _make_test_app(tmp_path, downloader=_TimedDownloader())
    client = app.test_client()

    dest_dir = tmp_path / "music"
    dest_dir.mkdir()
    req = DownloadRequest(
        url="https://www.youtube.com/watch?v=vid00123456",
        dest_dir=dest_dir,
        audio_format="mp3",
        quality="192",
    )
    job = manager.submit_job(req)

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        cur = manager.get_job(job.job_id)
        if cur is not None and cur.status == "completed":
            break
        time.sleep(0.02)

    cur = manager.get_job(job.job_id)
    assert cur is not None and cur.status == "completed"

    with sqlite3.connect(str(db_path)) as conn:
        row = conn.execute(
            "SELECT status, t_extract_ms, t_download_ms, t_ffmpeg_ms, total_ms FROM queue_items WHERE job_id = ?",
            (job.job_id,),
        ).fetchone()
    assert row is not None
    assert row[0] == "COMPLETED"
    assert row[1] == 12.5
    assert row[2] == 45.0
    assert row[3] == 18.0
    assert row[4] >= 0.0

    telemetry = client.get("/api/telemetry").get_json()
    assert "engine_health" in telemetry
    eh = telemetry["engine_health"]
    for key in ("state", "label", "avg_track_s", "tracks_per_min", "eta_seconds"):
        assert key in eh, f"Missing engine_health key: {key}"


def test_telemetry_excludes_instantaneous_skipped_tracks_from_speed_metrics(tmp_path: Path) -> None:
    app, persistence, _, _ = _make_test_app(tmp_path)
    client = app.test_client()

    persistence.enqueue_items(
        "job-skip-only",
        [
            {"url": "https://www.youtube.com/watch?v=skip0000001", "title": "Skipped 1"},
            {"url": "https://www.youtube.com/watch?v=skip0000002", "title": "Skipped 2"},
        ],
    )
    persistence.update_queue_item(
        "job-skip-only",
        status="COMPLETED",
        t_extract_ms=0.0,
        t_download_ms=0.0,
        t_ffmpeg_ms=0.0,
        total_ms=0.0,
    )

    summary_only_skipped = persistence.get_telemetry_summary()
    assert summary_only_skipped["avg_track_ms"] == 0.0
    assert summary_only_skipped["tracks_per_min"] == 0.0

    persistence.enqueue_items(
        "job-real-track",
        [{"url": "https://www.youtube.com/watch?v=real0000001", "title": "Real Track"}],
    )
    persistence.update_queue_item(
        "job-real-track",
        status="COMPLETED",
        t_extract_ms=500.0,
        t_download_ms=3500.0,
        t_ffmpeg_ms=2000.0,
        total_ms=6000.0,
    )

    summary_with_real = persistence.get_telemetry_summary()
    assert summary_with_real["avg_track_ms"] == 6000.0
    assert summary_with_real["tracks_per_min"] == 10.0

    telemetry = client.get("/api/telemetry").get_json()
    assert telemetry["engine_health"]["avg_track_s"] == 6.0
    assert telemetry["engine_health"]["tracks_per_min"] == 10.0


def test_circuit_breaker_cooldown_reports_amber_enfriamiento_youtube(tmp_path: Path) -> None:
    app, _, manager, _ = _make_test_app(tmp_path)
    client = app.test_client()

    manager._circuit_breaker.record_throttle()
    manager._circuit_breaker.record_throttle()
    manager._circuit_breaker.record_throttle()

    telemetry = client.get("/api/telemetry").get_json()
    assert telemetry["circuit_breaker"]["state"] == "OPEN"
    assert telemetry["circuit_breaker"]["cooldown_remaining_s"] > 0

    eh = telemetry["engine_health"]
    assert eh["state"] != "STALLED"
    assert "Enfriamiento YouTube" in eh["label"]
    assert "Atascado" not in eh["label"]


def test_ui_clean_tabs_collapsible_queue_and_cooldown_pill(tmp_path: Path) -> None:
    app, _, _, _ = _make_test_app(tmp_path)
    client = app.test_client()

    html = client.get("/").get_data(as_text=True)
    js = client.get("/static/app.js").get_data(as_text=True)
    css = client.get("/static/styles.css").get_data(as_text=True)

    # 1. Clean tab navigation: progress card hidden when switching away from Descargas
    assert "progressCard.hidden = true" in js
    assert (
        ("display: none !important" in css and "[hidden]" in css)
        or "progress-card[hidden]" in css
        or "progressCard.classList.remove('visible')" in js
    )

    # 2. Collapsible persisted queue in Biblioteca by default
    assert "library-queue-section" in html
    assert "library-queue-list" in html
    assert "pistas pendientes en cola" in js
    assert "Mostrar" in js and "Ocultar" in js

    # 3. Cooldown pill label and retry button hidden while active
    assert "Enfriamiento YouTube" in js
    assert "retryBtn.hidden = true" in js
