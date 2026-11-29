"""Acceptance and unit tests for UNAVAILABLE_VIDEO ytsearch1: fallback,
optional Brave cookies with automatic lock fallback, and quarantine retry in Telemetry.
"""

from __future__ import annotations

from pathlib import Path
import sqlite3
import sys
import time
from typing import Any
from unittest.mock import MagicMock

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.sqlite_adapter import SqlitePersistenceAdapter
from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter, classify_error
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
    def __init__(self) -> None:
        self.calls: list[DownloadRequest] = []

    def download(
        self,
        request: DownloadRequest,
        staging_dir: Path,
        archive_path: Path,
        on_progress: Any,
        is_cancelled: Any,
    ) -> DownloadManifest:
        self.calls.append(request)
        staging_dir.mkdir(parents=True, exist_ok=True)
        out_file = staging_dir / "02 - Rescued Track.mp3"
        out_file.write_bytes(b"ID3" + b"\x00" * 64)
        on_progress(
            ProgressSnapshot(
                job_id="stub",
                status="completed",
                progress=100.0,
                current_track="Rescued Track",
                message="Completado",
                downloaded_count=1,
            )
        )
        return DownloadManifest(
            downloaded=("Rescued Track",),
            tracks=(
                TrackResult(
                    track_id="vid_bad",
                    title="Rescued Track",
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


# ---------------------------------------------------------------------------
# 1. Fallback automático por búsqueda (ytsearch1:)
# ---------------------------------------------------------------------------


def test_ytsearch1_fallback_rescues_unavailable_playlist_track(tmp_path: Path) -> None:
    recorded_calls: list[tuple[str, dict[str, Any]]] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            recorded_calls.append((url, dict(opts)))
            if url.startswith("ytsearch1:"):
                return {
                    "_type": "playlist",
                    "entries": [
                        {
                            "id": "rescue_yt_002",
                            "title": "Bohemian Rhapsody",
                            "artist": "Queen",
                        }
                    ],
                }
            logger = opts["logger"]
            logger.error("[youtube] vid2abcdefg: Video unavailable")
            return {
                "_type": "playlist",
                "id": "PL123",
                "title": "Rock Classics",
                "entries": [
                    {"id": "vid1abcdefg", "title": "We Will Rock You"},
                    None,
                ],
            }

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL123",
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        is_playlist=True,
        quality="192",
        track_metadata=(
            {
                "index": 1,
                "id": "vid1abcdefg",
                "title": "We Will Rock You",
                "artist": "Queen",
                "url": "https://music.youtube.com/watch?v=vid1abcdefg",
            },
            {
                "index": 2,
                "id": "vid2abcdefg",
                "title": "Bohemian Rhapsody",
                "artist": "Queen",
                "url": "https://music.youtube.com/watch?v=vid2abcdefg",
            },
        ),
    )

    manifest = adapter.download(
        req,
        tmp_path / "staging",
        tmp_path / "archive.txt",
        lambda _snap: None,
        lambda: False,
    )

    search_calls = [(u, o) for u, o in recorded_calls if u.startswith("ytsearch1:")]
    assert len(search_calls) == 1
    search_url, search_opts = search_calls[0]
    assert "Queen - Bohemian Rhapsody audio" in search_url
    assert search_opts.get("noplaylist") is True
    assert "Rock Classics" in str(search_opts.get("outtmpl", ""))
    pp_keys = [pp["key"] for pp in search_opts.get("postprocessors", [])]
    assert "FFmpegMetadata" in pp_keys
    assert "EmbedThumbnail" in pp_keys

    assert len(manifest.failed) == 0
    assert len(manifest.downloaded) == 2
    assert all(t.status == "downloaded" for t in manifest.tracks)


def test_ytsearch1_fallback_still_quarantines_when_search_also_fails(tmp_path: Path) -> None:
    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            if url.startswith("ytsearch1:"):
                return {"_type": "playlist", "entries": []}
            logger = opts["logger"]
            logger.error("[youtube] vid2abcdefg: Video unavailable")
            return {
                "_type": "playlist",
                "id": "PL123",
                "title": "Rock Classics",
                "entries": [None],
            }

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL123",
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        is_playlist=True,
        quality="192",
        track_metadata=(
            {
                "index": 1,
                "id": "vid2abcdefg",
                "title": "Lost Song",
                "artist": "Unknown Artist",
                "url": "https://music.youtube.com/watch?v=vid2abcdefg",
            },
        ),
    )

    manifest = adapter.download(
        req,
        tmp_path / "staging",
        tmp_path / "archive.txt",
        lambda _snap: None,
        lambda: False,
    )

    assert len(manifest.failed) == 1
    assert classify_error(manifest.failed[0]["reason"]) == "UNAVAILABLE_VIDEO"
    assert manifest.tracks[0].status == "failed"


# ---------------------------------------------------------------------------
# 2. Cookies de Brave opcionales
# ---------------------------------------------------------------------------


def test_brave_cookies_option_passed_to_ytdlp_and_falls_back_when_locked(
    tmp_path: Path,
) -> None:
    seen_cookie_opts: list[Any] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            cookies_opt = opts.get("cookiesfrombrowser")
            seen_cookie_opts.append(cookies_opt)
            if cookies_opt is not None:
                raise PermissionError("Could not copy Chrome cookie database")
            return {"id": "vid00123456", "title": "Unlocked Track"}

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://www.youtube.com/watch?v=vid00123456",
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        quality="192",
        use_brave_cookies=True,
    )

    manifest = adapter.download(
        req,
        tmp_path / "staging",
        tmp_path / "archive.txt",
        lambda _snap: None,
        lambda: False,
    )

    assert len(seen_cookie_opts) == 2
    assert seen_cookie_opts[0] == ("brave",)
    assert seen_cookie_opts[1] is None
    assert manifest.downloaded == ("Unlocked Track",)


def test_brave_cookies_checkbox_in_ui_and_api(tmp_path: Path) -> None:
    dl = _StubDownloader()
    app, _, manager, _ = _make_test_app(tmp_path, downloader=dl)
    client = app.test_client()

    html = client.get("/").get_data(as_text=True)
    js = client.get("/static/app.js").get_data(as_text=True)

    assert "Usar cookies de Brave para evitar bloqueos" in html
    assert "brave" in js.lower()

    dest_dir = tmp_path / "music"
    dest_dir.mkdir()
    resp = client.post(
        "/api/jobs",
        json={
            "url": "https://www.youtube.com/watch?v=vid00123456",
            "dest_dir": str(dest_dir),
            "audio_format": "mp3",
            "quality": "192",
            "use_brave_cookies": True,
        },
        headers={"X-CSRF-Token": "test-csrf-token"},
    )
    assert resp.status_code in (200, 201, 202)
    job_id = resp.get_json()["job_id"]
    job = manager.get_job(job_id)
    assert job is not None
    assert job.request.use_brave_cookies is True


# ---------------------------------------------------------------------------
# 3. Botón para reintentar cuarentena en Telemetría
# ---------------------------------------------------------------------------


def test_telemetry_retry_quarantine_button_in_ui(tmp_path: Path) -> None:
    app, _, _, _ = _make_test_app(tmp_path)
    client = app.test_client()

    html = client.get("/").get_data(as_text=True)
    js = client.get("/static/app.js").get_data(as_text=True)

    assert "Reintentar pistas en cuarentena" in html
    assert "kpi-quarantine" in html
    assert "quarantine" in js.lower()


def test_retry_quarantine_endpoint_resets_quarantined_tracks_without_duplicating_completed(
    tmp_path: Path,
) -> None:
    dl = _StubDownloader()
    app, persistence, _, db_path = _make_test_app(tmp_path, downloader=dl)
    client = app.test_client()

    dest_dir = tmp_path / "music"
    playlist_dir = dest_dir / "My Playlist"
    playlist_dir.mkdir(parents=True)
    existing_mp3 = playlist_dir / "01 - Already Done.mp3"
    existing_mp3.write_bytes(b"ID3" + b"\x00" * 64)

    persistence.enqueue_items(
        "job-done",
        [{"url": "https://www.youtube.com/watch?v=vid_done0001", "title": "Already Done"}],
    )
    persistence.update_queue_item(
        "job-done",
        status="COMPLETED",
        t_extract_ms=10.0,
        t_download_ms=20.0,
        t_ffmpeg_ms=15.0,
        total_ms=45.0,
    )

    persistence.enqueue_items(
        "job-quar",
        [{"url": "https://music.youtube.com/watch?v=vid_bad00002", "title": "Rescued Track"}],
    )
    persistence.update_queue_item(
        "job-quar",
        status="QUARANTINE",
        error_category="UNAVAILABLE_VIDEO",
        error_detail="Video unavailable",
    )

    before_telemetry = client.get("/api/telemetry").get_json()
    assert before_telemetry["quarantine_count"] == 1

    resp = client.post(
        "/api/telemetry/retry-quarantine",
        json={"dest_dir": str(dest_dir)},
        headers={"X-CSRF-Token": "test-csrf-token"},
    )
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload.get("retried_count", 0) >= 1

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        after_telemetry = client.get("/api/telemetry").get_json()
        if after_telemetry["quarantine_count"] == 0 and len(dl.calls) >= 1:
            break
        time.sleep(0.05)

    with sqlite3.connect(str(db_path)) as conn:
        done_rows = conn.execute(
            "SELECT status FROM queue_items WHERE job_id = 'job-done'"
        ).fetchall()
        quar_rows = conn.execute(
            "SELECT status FROM queue_items WHERE job_id = 'job-quar'"
        ).fetchall()

    assert done_rows == [("COMPLETED",)]
    assert quar_rows[0][0] in ("PENDING", "IN_PROGRESS", "COMPLETED")
    assert existing_mp3.exists()
    assert all(
        "vid_done0001" not in call.url for call in dl.calls
    )
