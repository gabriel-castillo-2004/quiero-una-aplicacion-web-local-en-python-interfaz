"""Tests for yt-dlp format selector, telemetry error inspector, live log, and download counters."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.sqlite_adapter import SqlitePersistenceAdapter
from yt_music_dl.adapters.ytdlp_adapter import build_ytdlp_options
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
    return app, persistence, manager


def test_ytdlp_format_selector_uses_unrestricted_bestaudio_best(tmp_path: Path) -> None:
    """Format selector must be 'bestaudio/best' without container constraints before FFmpeg."""
    for audio_format, quality in (
        ("mp3", "320"),
        ("mp3", "192"),
        ("m4a", "best"),
        ("original", "best"),
    ):
        req = DownloadRequest(
            url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            dest_dir=tmp_path / "music",
            audio_format=audio_format,  # type: ignore[arg-type]
            is_playlist=False,
            quality=quality,  # type: ignore[arg-type]
        )
        opts = build_ytdlp_options(
            request=req,
            staging_dir=tmp_path / "staging",
            archive_path=tmp_path / "archive.txt",
            progress_hook=lambda _d: None,
        )
        assert opts["format"] == "bestaudio/best"
        assert "[ext=" not in opts["format"]


def test_telemetry_retains_last_50_failed_tracks_with_stage_and_error(tmp_path: Path) -> None:
    """Telemetry must keep a history of up to 50 failed tracks (not only a single last_detail)."""
    app, persistence, _ = _make_test_app(tmp_path)
    client = app.test_client()

    for idx in range(55):
        job_id = f"job-fail-{idx:03d}"
        persistence.enqueue_items(
            job_id,
            [
                {
                    "url": f"https://www.youtube.com/watch?v=fail{idx:07d}",
                    "title": f"Failed Track {idx:03d}",
                }
            ],
        )
        persistence.update_queue_item(
            job_id,
            status="QUARANTINE",
            error_category="FORMAT_ERROR",
            error_detail=f"ERROR: Requested format is not available for track {idx:03d}",
        )

    telemetry = client.get("/api/telemetry").get_json()
    assert telemetry is not None

    # Find the failed tracks collection in telemetry response
    history = None
    for key in ("failed_tracks", "failed_history", "error_history", "recent_failures"):
        if isinstance(telemetry.get(key), list):
            history = telemetry[key]
            break

    assert history is not None, "Telemetry response must include a failed tracks history list"
    assert len(history) == 50
    serialized = json.dumps(history)
    # Most recent entries should be preserved, oldest evicted
    assert (
        "Failed Track 054" in serialized
        or "Requested format is not available for track 054" in serialized
    )
    assert "Failed Track 000" not in serialized


def test_telemetry_ui_contains_detailed_error_inspector_and_copy_buttons(tmp_path: Path) -> None:
    """Telemetría UI must render the error inspector table with required columns and action buttons."""
    app, _, _ = _make_test_app(tmp_path)
    client = app.test_client()

    html = client.get("/").get_data(as_text=True)
    js = client.get("/static/app.js").get_data(as_text=True)
    combined = html + "\n" + js

    for required_text in (
        "Pista / Query",
        "Etapa fallida",
        "Error exacto de yt-dlp",
        "Copiar detalle",
        "Reintentar pista",
        "Copiar todos los errores",
    ):
        assert required_text in combined, (
            f"Missing Telemetría error inspector element: {required_text}"
        )


def test_telemetry_ui_contains_live_log_panel_with_filters_and_copy(tmp_path: Path) -> None:
    """Telemetría UI must include a Live Log panel (200 lines) with Todos/Errores/Advertencias filters and Copiar log."""
    app, _, _ = _make_test_app(tmp_path)
    client = app.test_client()

    html = client.get("/").get_data(as_text=True)
    js = client.get("/static/app.js").get_data(as_text=True)
    combined = html + "\n" + js

    assert "Live Log" in combined
    assert "Todos" in combined
    assert "Errores" in combined
    assert "Advertencias" in combined
    assert "Copiar log" in combined


def test_downloads_counter_and_completion_card_sync(tmp_path: Path) -> None:
    """Active downloads counter must derive from pending_count + active_downloads and card must show completion counts."""
    app, _, _ = _make_test_app(tmp_path)
    client = app.test_client()

    html = client.get("/").get_data(as_text=True)
    js = client.get("/static/app.js").get_data(as_text=True)
    combined = html + "\n" + js

    assert "pending_count" in js
    assert "active_downloads" in js
    assert "Descarga completada" in combined
    assert "Descargadas:" in combined
    assert "Ya existían:" in combined
    assert "En cuarentena:" in combined


def test_telemetry_failed_tracks_infer_stages_and_ytdlp_command(tmp_path: Path) -> None:
    """failed_tracks in /api/telemetry must infer YT, YT+Cookies, SoundCloud, FFmpeg stages and ytdlp_command."""
    app, persistence, _ = _make_test_app(tmp_path)
    client = app.test_client()

    cases = [
        ("job-yt", "Track YT", "EXTRACTION_ERROR", "ERROR: Video unavailable"),
        (
            "job-cookies",
            "Track Cookies",
            "AUTH_ERROR",
            "ERROR: Sign in to confirm you're not a bot (cookies required)",
        ),
        ("job-sc", "Track SC", "NETWORK_ERROR", "ERROR: SoundCloud scsearch1 fallback failed"),
        (
            "job-ffmpeg",
            "Track FFmpeg",
            "FFMPEG_ERROR",
            "ERROR: Postprocessing: ffmpeg exited with code 1",
        ),
    ]
    for job_id, title, cat, detail in cases:
        persistence.enqueue_items(
            job_id,
            [{"url": f"https://www.youtube.com/watch?v={job_id}", "title": title}],
        )
        persistence.update_queue_item(
            job_id,
            status="QUARANTINE",
            error_category=cat,
            error_detail=detail,
        )

    telemetry = client.get("/api/telemetry").get_json()
    assert telemetry is not None
    by_job = {item["job_id"]: item for item in telemetry["failed_tracks"]}

    assert by_job["job-yt"]["failed_stage"] == "YT"
    assert by_job["job-cookies"]["failed_stage"] == "YT+Cookies"
    assert by_job["job-sc"]["failed_stage"] == "SoundCloud"
    assert by_job["job-ffmpeg"]["failed_stage"] == "FFmpeg"
    for item in by_job.values():
        assert 'yt-dlp -f "bestaudio/best"' in item["ytdlp_command"]


def test_telemetry_live_logs_record_transitions_and_cap_at_200(tmp_path: Path) -> None:
    """live_logs in /api/telemetry must record structured entries and stay bounded to 200 lines."""
    app, _, manager = _make_test_app(tmp_path)
    client = app.test_client()

    for idx in range(215):
        level = "error" if idx % 3 == 0 else ("warning" if idx % 3 == 1 else "info")
        manager._append_live_log(
            level,
            f"Worker transition #{idx:03d}",
            worker_id=1,
            stage="YT",
            track=f"Track {idx:03d}",
            job_id="job-log",
        )

    telemetry = client.get("/api/telemetry").get_json()
    assert telemetry is not None
    logs = telemetry["live_logs"]
    assert len(logs) == 200
    assert "Worker transition #000" not in json.dumps(logs)
    assert "Worker transition #214" in json.dumps(logs)
    assert logs[-1]["stage"] == "YT"
    assert logs[-1]["level"] in {"info", "warning", "error"}


def test_telemetry_active_and_pending_counts_zero_when_idle(tmp_path: Path) -> None:
    """/api/telemetry must report active_downloads=0 and pending_count=0 when idle."""
    app, _, _ = _make_test_app(tmp_path)
    client = app.test_client()

    telemetry = client.get("/api/telemetry").get_json()
    assert telemetry is not None
    assert telemetry["active_downloads"] == 0
    assert telemetry["pending_count"] == 0
