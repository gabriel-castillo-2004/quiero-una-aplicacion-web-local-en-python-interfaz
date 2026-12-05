"""Tests for the minimalist UX redesign, 4-tab monitor, queue controls, and failed-track actions."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.sqlite_adapter import SqlitePersistenceAdapter
from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter, _YtdlpCaptureLogger
from yt_music_dl.app import create_app
from yt_music_dl.event_bus import InMemoryEventBus
from yt_music_dl.job_manager import JobManager
from yt_music_dl.models import DownloadRequest

_REPO_ROOT = Path(__file__).resolve().parent.parent


class _FakePreflight:
    def check_ffmpeg(self) -> dict[str, Any]:
        return {"available": True, "ffmpeg": True, "ffprobe": True}


class _NoopDownloader(YtDlpAdapter):
    def download(self, request: DownloadRequest, **kwargs: Any) -> Any:
        raise RuntimeError("Should not execute download in unit test")


def _build_app_with_store(tmp_path: Path) -> tuple[Any, JobManager, SqlitePersistenceAdapter]:
    fs = LocalFileSystemAdapter()
    event_bus = InMemoryEventBus()
    store = SqlitePersistenceAdapter(tmp_path / "state.db")
    manager = JobManager(
        downloader=_NoopDownloader(),
        fs=fs,
        event_bus=event_bus,
        staging_root=tmp_path / "staging",
        store=store,
        max_workers=1,
    )
    app = create_app(
        job_manager=manager,
        event_bus=event_bus,
        fs=fs,
        preflight=_FakePreflight(),
        csrf_token="test-csrf-token",
    )
    app.config["TESTING"] = True
    return app, manager, store


def test_ui_minimalist_layout_and_four_tab_activity_monitor() -> None:
    index_html = (_REPO_ROOT / "src" / "yt_music_dl" / "templates" / "index.html").read_text(
        encoding="utf-8"
    )
    app_js = (_REPO_ROOT / "src" / "yt_music_dl" / "static" / "app.js").read_text(encoding="utf-8")

    # Advanced options collapsible wraps secondary controls
    adv_match = re.search(
        r'<details id="advanced-options-details"[^>]*>(?P<body>[\s\S]*?)</details>',
        index_html,
    )
    assert adv_match is not None, "advanced-options-details collapsible must exist"
    adv_body = adv_match.group("body")
    assert "Opciones avanzadas" in adv_body
    for control_id in (
        'id="format-quality-select"',
        'id="concurrency-select"',
        'id="normalize-audio-checkbox"',
        'id="cookies-file-input"',
    ):
        assert control_id in adv_body, f"{control_id} must be inside Opciones avanzadas"

    # 4-tab unified monitor
    for tab_filter, label in (
        ("active", "En curso"),
        ("queued", "En cola"),
        ("completed", "Completadas"),
        ("failed", "Fallidas"),
    ):
        assert f'data-queue-filter="{tab_filter}"' in index_html
        assert label in index_html

    assert 'id="active-workers-cards"' in index_html
    assert 'id="pause-queue-btn"' in index_html
    assert "Reintentar todas" in index_html
    assert "Sincronizar faltantes" in index_html

    # Telemetry Xm Ys defaults and collapsed Live Log toggle
    assert 'id="kpi-avg-track" class="kpi-value">0m 0s<' in index_html
    assert 'id="kpi-breakdown" class="kpi-value">0m 0s / 0m 0s<' in index_html
    assert '<details id="worker-live-log-details" class="worker-live-log-details">' in index_html
    assert "Ver consola" in index_html

    # app.js exposes Xm Ys formatting and actionable track buttons
    assert "formatDurationXmYs" in app_js
    assert "Buscar alternativa" in app_js
    assert "Descartar" in app_js
    assert "Priorizar" in app_js


def test_queue_pause_resume_and_prioritize_endpoints(tmp_path: Path) -> None:
    app, manager, _ = _build_app_with_store(tmp_path)
    try:
        client = app.test_client()
        headers = {"X-CSRF-Token": "test-csrf-token"}

        pause_resp = client.post("/api/queue/pause", headers=headers)
        assert pause_resp.status_code == 200
        assert pause_resp.get_json() == {"ok": True, "paused": True}
        assert manager.is_queue_paused() is True
        assert manager.get_telemetry()["paused"] is True

        # Enqueue two jobs while paused and prioritize the second one
        with manager._lock:
            manager._queue.put("job-first")
            manager._queue.put("job-second")

        prio_resp = client.post("/api/jobs/job-second/prioritize", headers=headers)
        assert prio_resp.status_code == 200
        assert prio_resp.get_json() == {
            "ok": True,
            "job_id": "job-second",
            "prioritized": True,
        }
        assert manager._queue.get_nowait() == "job-second"
        assert manager._queue.get_nowait() == "job-first"
        manager._queue.task_done()
        manager._queue.task_done()

        resume_resp = client.post("/api/queue/resume", headers=headers)
        assert resume_resp.status_code == 200
        assert resume_resp.get_json() == {"ok": True, "paused": False}
        assert manager.is_queue_paused() is False
        assert manager.get_telemetry()["paused"] is False
    finally:
        manager.shutdown()


def test_search_alternative_endpoint_and_adapter(tmp_path: Path) -> None:
    class _FakeYdl:
        def __init__(self, opts: dict[str, Any]) -> None:
            self.opts = opts

        def __enter__(self) -> _FakeYdl:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
            assert url.startswith("ytsearch5:")
            assert download is False
            return {
                "entries": [
                    {
                        "id": "alt123",
                        "title": "Song Title (Official Audio)",
                        "artist": "Artist Name",
                        "duration": 210,
                    }
                ]
            }

    adapter = YtDlpAdapter(ydl_factory=_FakeYdl)
    direct_results = adapter.search_alternatives("Artist Name - Song Title", limit=5)
    assert len(direct_results) == 1
    assert direct_results[0]["id"] == "alt123"
    assert direct_results[0]["url"] == "https://music.youtube.com/watch?v=alt123"
    assert direct_results[0]["artist"] == "Artist Name"

    app, manager, _ = _build_app_with_store(tmp_path)
    try:
        manager._downloader = adapter
        client = app.test_client()
        resp = client.post(
            "/api/search-alternative",
            json={"title": "Song Title", "artist": "Artist Name"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert len(data["results"]) == 1
        assert data["results"][0]["id"] == "alt123"
    finally:
        manager.shutdown()


def test_dismiss_failed_track_updates_telemetry_and_success_rate(tmp_path: Path) -> None:
    app, manager, store = _build_app_with_store(tmp_path)
    try:
        dest_dir = str(tmp_path / "music")
        store.enqueue_items(
            "job-1",
            [
                {
                    "track_index": 1,
                    "video_id": "vid-ok",
                    "title": "Completed Track",
                    "url": "https://www.youtube.com/watch?v=vid-ok",
                    "dest_dir": dest_dir,
                    "audio_format": "mp3",
                    "status": "COMPLETED",
                },
                {
                    "track_index": 2,
                    "video_id": "vid-bad",
                    "title": "Broken Track",
                    "url": "https://www.youtube.com/watch?v=vid-bad",
                    "dest_dir": dest_dir,
                    "audio_format": "mp3",
                    "status": "QUARANTINE",
                },
            ],
        )
        store.update_queue_item(
            "job-1",
            track_index=2,
            video_id="vid-bad",
            status="QUARANTINE",
            error_category="FORMAT_UNAVAILABLE",
            error_detail="Requested format is not available",
            failed_stage="EXTRACT",
        )

        before = manager.get_telemetry()
        assert before["completed_count"] == 1
        assert before["quarantine_count"] == 1
        assert before["failed_count"] == 1
        assert before["success_rate"] == 50.0
        assert len(before["failed_tracks"]) == 1

        client = app.test_client()
        resp = client.post(
            "/api/telemetry/dismiss-failed",
            json={"job_id": "job-1", "video_id": "vid-bad"},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        assert resp.status_code == 200
        payload = resp.get_json()
        assert payload["ok"] is True
        assert payload["deleted"] == 1
        after = payload["telemetry"]
        assert after["completed_count"] == 1
        assert after["quarantine_count"] == 0
        assert after["failed_count"] == 0
        assert after["success_rate"] == 100.0
        assert after["failed_tracks"] == []
    finally:
        manager.shutdown()


def test_resolve_track_metadata_for_search_extracts_title_when_missing(tmp_path: Path) -> None:
    class _FakeYdl:
        def __init__(self, opts: dict[str, Any]) -> None:
            self.opts = opts

        def __enter__(self) -> _FakeYdl:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
            assert download is False
            return {
                "id": "abc123",
                "title": "My Track (Official Video)",
                "artist": "Some Artist",
            }

    adapter = YtDlpAdapter(ydl_factory=_FakeYdl)
    req = DownloadRequest(
        url="https://www.youtube.com/watch?v=abc123",
        dest_dir=tmp_path,
        audio_format="mp3",
        is_playlist=False,
    )
    title, artist, track_id = adapter._resolve_track_metadata_for_search(
        request=req,
        capture_logger=_YtdlpCaptureLogger(),
    )
    assert title == "My Track"
    assert artist == "Some Artist"
    assert track_id == "abc123"
