"""Acceptance and unit tests for cookie-free ytsearch1: download engine,
automatic SoundCloud scsearch1: fallback, anti-burst rate control,
and Telemetry quarantine/failed rescue.
"""

from __future__ import annotations

from pathlib import Path
import sqlite3
import sys
import threading
import time
from typing import Any
from unittest.mock import MagicMock

import pytest

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.sqlite_adapter import SqlitePersistenceAdapter
from yt_music_dl.adapters.ytdlp_adapter import (
    YtDlpAdapter,
    build_ytdlp_options,
    classify_error,
)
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
    assert len(search_calls) == 2
    assert any("Queen - We Will Rock You audio" in u for u, _ in search_calls)
    rescue_matches = [(u, o) for u, o in search_calls if "Queen - Bohemian Rhapsody audio" in u]
    assert len(rescue_matches) == 1
    search_url, search_opts = rescue_matches[0]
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
# 2. Motor 100% sin cookies: ytsearch1: + --flat-playlist + android_vr,ios
# ---------------------------------------------------------------------------


def test_build_ytdlp_options_cookie_free_and_antiblock_defaults(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Even if a stray cookies.txt exists in cwd, the engine must stay 100% cookie-free.
    (tmp_path / "cookies.txt").write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL123",
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        is_playlist=True,
        quality="192",
    )
    opts = build_ytdlp_options(
        request=req,
        staging_dir=tmp_path / "staging",
        archive_path=tmp_path / "archive.txt",
        progress_hook=lambda _d: None,
    )
    assert "cookiefile" not in opts
    assert "cookiesfrombrowser" not in opts
    assert opts.get("sleep_interval") == 3
    assert opts.get("max_sleep_interval") == 6
    assert opts.get("sleep_interval_requests") == 1.5
    assert opts.get("extractor_args") == {"youtube": {"player_client": ["android_vr", "ios"]}}


def test_playlist_uses_flat_playlist_and_ytsearch1_without_direct_music_url_or_cookies(
    tmp_path: Path,
) -> None:
    recorded_calls: list[tuple[str, bool, dict[str, Any]]] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            recorded_calls.append((url, download, dict(opts)))
            if not download:
                return {
                    "_type": "playlist",
                    "id": "PL123",
                    "title": "Synthwave Hits",
                    "entries": [
                        {
                            "id": "vid1abcdefg",
                            "title": "Nightcall",
                            "artist": "Kavinsky",
                            "url": "https://music.youtube.com/watch?v=vid1abcdefg",
                        },
                        {
                            "id": "vid2abcdefg",
                            "title": "Resonance",
                            "artist": "HOME",
                            "url": "https://music.youtube.com/watch?v=vid2abcdefg",
                        },
                    ],
                }
            if url.startswith("ytsearch1:"):
                return {
                    "_type": "playlist",
                    "entries": [{"id": "yt_found", "title": url}],
                }
            raise AssertionError(f"Unexpected direct download call to {url}")

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL123",
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        is_playlist=True,
        quality="192",
    )

    manifest = adapter.download(
        req,
        tmp_path / "staging",
        tmp_path / "archive.txt",
        lambda _snap: None,
        lambda: False,
    )

    flat_calls = [(u, dl, o) for u, dl, o in recorded_calls if not dl]
    assert flat_calls, "Expected --flat-playlist metadata extraction call with download=False"
    assert any(o.get("extract_flat") for _, _, o in flat_calls)

    download_calls = [(u, o) for u, dl, o in recorded_calls if dl]
    assert len(download_calls) == 2
    assert all(u.startswith("ytsearch1:") for u, _ in download_calls)
    assert any("Kavinsky - Nightcall audio" in u for u, _ in download_calls)
    assert any("HOME - Resonance audio" in u for u, _ in download_calls)
    assert all(
        "music.youtube.com/watch" not in u for u, _ in download_calls
    )
    for _, o in download_calls:
        assert "cookiefile" not in o
        assert "cookiesfrombrowser" not in o
        assert o.get("extractor_args") == {"youtube": {"player_client": ["android_vr", "ios"]}}
        assert o.get("sleep_interval") == 3
        assert o.get("max_sleep_interval") == 6
        assert o.get("sleep_interval_requests") == 1.5

    assert len(manifest.failed) == 0
    assert len(manifest.downloaded) == 2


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


# ---------------------------------------------------------------------------
# 4. Fallback automático a SoundCloud (scsearch1:), concurrencia 1 y rescate
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "yt_error_msg",
    [
        "Sign in to confirm you're not a bot",
        "Video unavailable",
        "HTTP Error 403: Forbidden",
    ],
)
def test_scsearch1_fallback_rescues_track_on_bot_unavailable_or_network_block(
    tmp_path: Path,
    yt_error_msg: str,
) -> None:
    recorded_urls: list[tuple[str, dict[str, Any]]] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            recorded_urls.append((url, dict(opts)))
            if not download:
                return {
                    "_type": "playlist",
                    "id": "PL123",
                    "title": "Rescue Mix",
                    "entries": [
                        {
                            "id": "vid_bad00001",
                            "title": "Digital Love",
                            "artist": "Daft Punk",
                        }
                    ],
                }
            if url.startswith("ytsearch1:"):
                raise RuntimeError(yt_error_msg)
            if url.startswith("scsearch1:"):
                return {
                    "_type": "playlist",
                    "entries": [
                        {
                            "id": "sc_12345",
                            "title": "Digital Love",
                            "uploader": "Daft Punk",
                        }
                    ],
                }
            raise AssertionError(f"Unexpected URL: {url}")

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL123",
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        is_playlist=True,
        quality="192",
    )

    manifest = adapter.download(
        req,
        tmp_path / "staging",
        tmp_path / "archive.txt",
        lambda _snap: None,
        lambda: False,
    )

    yt_calls = [u for u, _ in recorded_urls if u.startswith("ytsearch1:")]
    sc_calls = [(u, o) for u, o in recorded_urls if u.startswith("scsearch1:")]
    assert len(yt_calls) >= 1
    assert "Daft Punk - Digital Love audio" in yt_calls[0]
    assert len(sc_calls) == 1
    assert sc_calls[0][0] == "scsearch1:Daft Punk - Digital Love"
    assert "cookiefile" not in sc_calls[0][1]
    assert "cookiesfrombrowser" not in sc_calls[0][1]

    assert len(manifest.failed) == 0
    assert manifest.downloaded == ("Digital Love",)
    assert manifest.tracks[0].status == "downloaded"


def test_scsearch1_fallback_marks_failed_when_soundcloud_also_fails(tmp_path: Path) -> None:
    recorded_urls: list[str] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            recorded_urls.append(url)
            if not download:
                return {
                    "_type": "playlist",
                    "id": "PL123",
                    "title": "Rescue Mix",
                    "entries": [
                        {
                            "id": "vid_bad00002",
                            "title": "Lost Track",
                            "artist": "Unknown",
                        }
                    ],
                }
            if url.startswith("ytsearch1:"):
                raise RuntimeError("Video unavailable")
            if url.startswith("scsearch1:"):
                return {"_type": "playlist", "entries": []}
            return {}

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL123",
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        is_playlist=True,
        quality="192",
    )

    manifest = adapter.download(
        req,
        tmp_path / "staging",
        tmp_path / "archive.txt",
        lambda _snap: None,
        lambda: False,
    )

    assert any(u.startswith("ytsearch1:") for u in recorded_urls)
    assert any(u == "scsearch1:Unknown - Lost Track" for u in recorded_urls)
    assert len(manifest.failed) == 1
    assert manifest.tracks[0].status == "failed"


def test_job_manager_defaults_to_single_concurrent_download(tmp_path: Path) -> None:
    active_count = 0
    max_observed = 0
    lock = threading.Lock()
    first_started = threading.Event()
    release_first = threading.Event()

    class _ConcurrencyProbeDownloader:
        def download(
            self,
            request: DownloadRequest,
            staging_dir: Path,
            archive_path: Path,
            on_progress: Any,
            is_cancelled: Any,
        ) -> DownloadManifest:
            nonlocal active_count, max_observed
            with lock:
                active_count += 1
                max_observed = max(max_observed, active_count)
            try:
                if "first" in request.url:
                    first_started.set()
                    release_first.wait(timeout=2.0)
                return DownloadManifest(downloaded=(request.url,))
            finally:
                with lock:
                    active_count -= 1

    manager = JobManager(
        downloader=_ConcurrencyProbeDownloader(),
        fs=LocalFileSystemAdapter(),
        event_bus=InMemoryEventBus(),
        staging_root=tmp_path / "staging",
    )
    dest = tmp_path / "music"
    dest.mkdir()

    j1 = manager.submit_job(
        DownloadRequest(url="https://www.youtube.com/watch?v=first000001", dest_dir=dest, audio_format="mp3")
    )
    assert first_started.wait(timeout=2.0)
    j2 = manager.submit_job(
        DownloadRequest(url="https://www.youtube.com/watch?v=second00002", dest_dir=dest, audio_format="mp3")
    )
    time.sleep(0.1)
    release_first.set()

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        s1 = manager.get_job(j1.job_id)
        s2 = manager.get_job(j2.job_id)
        if s1 and s2 and s1.status == "completed" and s2.status == "completed":
            break
        time.sleep(0.05)

    assert max_observed == 1
    telemetry = manager.get_telemetry()
    assert telemetry["circuit_breaker"]["effective_concurrency"] == 1


def test_retry_quarantine_resets_both_failed_and_quarantined_to_pending_without_duplicating(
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
        "job-done-c",
        [{"url": "https://www.youtube.com/watch?v=vid_done0001", "title": "Already Done"}],
    )
    persistence.update_queue_item("job-done-c", status="COMPLETED", total_ms=10.0)

    persistence.enqueue_items(
        "job-quar-c",
        [{"url": "https://music.youtube.com/watch?v=vid_quar0002", "title": "Bot Blocked Track"}],
    )
    persistence.update_queue_item(
        "job-quar-c",
        status="QUARANTINE",
        error_category="UNAVAILABLE_VIDEO",
        error_detail="Sign in to confirm you're not a bot",
    )

    persistence.enqueue_items(
        "job-fail-c",
        [{"url": "https://music.youtube.com/watch?v=vid_fail0003", "title": "Failed Track"}],
    )
    persistence.update_queue_item(
        "job-fail-c",
        status="FAILED",
        error_category="UNAVAILABLE_VIDEO",
        error_detail="Video unavailable",
    )

    resp = client.post(
        "/api/telemetry/retry-quarantine",
        json={"dest_dir": str(dest_dir)},
        headers={"X-CSRF-Token": "test-csrf-token"},
    )
    assert resp.status_code == 200
    assert resp.get_json().get("retried_count", 0) >= 2

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and len(dl.calls) < 2:
        time.sleep(0.05)

    with sqlite3.connect(str(db_path)) as conn:
        done_rows = conn.execute(
            "SELECT status FROM queue_items WHERE job_id = 'job-done-c'"
        ).fetchall()
        quar_rows = conn.execute(
            "SELECT status FROM queue_items WHERE job_id = 'job-quar-c'"
        ).fetchall()
        fail_rows = conn.execute(
            "SELECT status FROM queue_items WHERE job_id = 'job-fail-c'"
        ).fetchall()

    assert done_rows == [("COMPLETED",)]
    assert quar_rows[0][0] in ("PENDING", "IN_PROGRESS", "COMPLETED")
    assert fail_rows[0][0] in ("PENDING", "IN_PROGRESS", "COMPLETED")
    assert existing_mp3.exists()
    assert all("vid_done0001" not in call.url for call in dl.calls)


