"""Tests for playlist resilience: URL normalization, error title/reason preservation,
yt-dlp retry/sleep/player_client fallback, worker staggering, and sequential batch queuing.

All tests run completely offline using Flask's test_client(), tmp_path, and mocks.
"""

from __future__ import annotations

import io
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter, build_ytdlp_options
from yt_music_dl.app import create_app
from yt_music_dl.event_bus import InMemoryEventBus
from yt_music_dl.job_manager import JobManager
from yt_music_dl.models import DownloadManifest, DownloadRequest, TrackResult
from yt_music_dl.validation import normalize_youtube_url


class _FakePreflight:
    def check_ffmpeg(self) -> dict[str, Any]:
        return {"available": True, "ffmpeg": True, "ffprobe": True}


def test_normalize_youtube_url_converts_music_playlist_to_www() -> None:
    assert (
        normalize_youtube_url("https://music.youtube.com/playlist?list=PLabc123")
        == "https://www.youtube.com/playlist?list=PLabc123"
    )
    assert (
        normalize_youtube_url("http://music.youtube.com/playlist?list=PLabc123&si=xyz")
        == "https://www.youtube.com/playlist?list=PLabc123&si=xyz"
    )
    assert (
        normalize_youtube_url("https://music.youtube.com/watch?v=dQw4w9WgXcQ")
        == "https://music.youtube.com/watch?v=dQw4w9WgXcQ"
    )
    assert (
        normalize_youtube_url("https://www.youtube.com/playlist?list=PLabc123")
        == "https://www.youtube.com/playlist?list=PLabc123"
    )
    assert normalize_youtube_url("   ") == ""


def test_ytdlp_adapter_normalizes_music_playlist_url_in_preview_and_download(
    tmp_path: Path,
) -> None:
    seen_urls: list[tuple[str, bool]] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = False) -> dict[str, Any]:
            seen_urls.append((url, download))
            return {
                "_type": "playlist",
                "id": "PL123",
                "title": "Roadtrip Mix",
                "uploader": "Channel",
                "entries": [
                    {
                        "id": "vid1",
                        "title": "Song One",
                        "webpage_url": "https://www.youtube.com/watch?v=vid1",
                    }
                ],
            }

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    preview = adapter.preview("https://music.youtube.com/playlist?list=PL123")
    assert preview["title"] == "Roadtrip Mix"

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
    assert manifest.downloaded == ("Song One",)
    assert seen_urls == [
        ("https://www.youtube.com/playlist?list=PL123", False),
        ("https://www.youtube.com/playlist?list=PL123", True),
    ]


def test_build_ytdlp_options_sets_sleep_intervals_and_retries(tmp_path: Path) -> None:
    req = DownloadRequest(
        url="https://www.youtube.com/playlist?list=PL123",
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        is_playlist=True,
        quality="320",
    )
    opts = build_ytdlp_options(
        request=req,
        staging_dir=tmp_path / "staging",
        archive_path=tmp_path / "archive.txt",
        progress_hook=lambda _d: None,
    )
    assert opts["sleep_interval_requests"] == 0.75
    assert opts["sleep_interval"] == 1
    assert opts["max_sleep_interval"] == 2.5
    assert opts["extractor_args"] == {"youtube": {"player_client": ["android_vr", "ios"]}}
    assert "cookiefile" not in opts
    assert "cookiesfrombrowser" not in opts
    assert opts["retries"] == 3
    assert opts["fragment_retries"] == 3
    assert "%(playlist_title)s" in opts["outtmpl"]
    assert "%(playlist_index&{:02d} - |)s%(title)s.%(ext)s" in opts["outtmpl"]

    pp_keys = [pp["key"] for pp in opts["postprocessors"]]
    assert pp_keys == [
        "FFmpegExtractAudio",
        "FFmpegThumbnailsConvertor",
        "FFmpegMetadata",
        "EmbedThumbnail",
    ]


def test_ytdlp_adapter_preserves_real_title_and_url_on_error(tmp_path: Path) -> None:
    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            logger = opts["logger"]
            logger.error("[youtube] vid2abcdefg: Video unavailable")
            return {
                "_type": "playlist",
                "id": "PL123",
                "title": "My Playlist",
                "entries": [
                    {"id": "vid1abcdefg", "title": "First Song"},
                    None,
                    {"id": "vid3abcdefg", "title": "Third Song"},
                ],
            }

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://www.youtube.com/playlist?list=PL123",
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        is_playlist=True,
        quality="192",
        track_metadata=(
            {
                "index": 1,
                "id": "vid1abcdefg",
                "title": "First Song",
                "url": "https://www.youtube.com/watch?v=vid1abcdefg",
            },
            {
                "index": 2,
                "id": "vid2abcdefg",
                "title": "Second Song",
                "url": "https://www.youtube.com/watch?v=vid2abcdefg",
            },
            {
                "index": 3,
                "id": "vid3abcdefg",
                "title": "Third Song",
                "url": "https://www.youtube.com/watch?v=vid3abcdefg",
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

    assert manifest.downloaded == ("First Song", "Third Song")
    assert len(manifest.failed) == 1
    assert manifest.failed[0] == {
        "id": "vid2abcdefg",
        "title": "Second Song",
        "reason": "Video unavailable",
    }
    failed_track = manifest.tracks[1]
    assert failed_track.track_id == "vid2abcdefg"
    assert failed_track.title == "Second Song"
    assert failed_track.status == "failed"
    assert failed_track.reason == "Video unavailable"
    assert failed_track.url == "https://www.youtube.com/watch?v=vid2abcdefg"


def test_ytdlp_adapter_falls_back_to_scsearch1_on_403_and_recovers(
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            calls.append((url, dict(opts)))
            if not download:
                return {
                    "_type": "playlist",
                    "id": "PL123",
                    "title": "My Playlist",
                    "entries": [
                        {"id": "vid1", "title": "Song 1", "artist": "Artist 1"},
                        {"id": "vid2", "title": "Song 2", "artist": "Artist 2"},
                    ],
                }
            if url.startswith(("ytsearch1:", "ytsearch5:")) and "Song 2" in url:
                raise RuntimeError("HTTP Error 403: Forbidden")
            if url.startswith("scsearch5:") and "Song 2" in url:
                return {"_type": "playlist", "entries": [{"id": "sc_vid2", "title": "Song 2"}]}
            return {"_type": "playlist", "entries": [{"id": "yt_vid1", "title": "Song 1"}]}

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://www.youtube.com/playlist?list=PL123",
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        is_playlist=True,
        quality="192",
        track_metadata=(
            {"index": 1, "id": "vid1", "title": "Song 1", "artist": "Artist 1"},
            {"index": 2, "id": "vid2", "title": "Song 2", "artist": "Artist 2"},
        ),
    )
    manifest = adapter.download(
        req,
        tmp_path / "staging",
        tmp_path / "archive.txt",
        lambda _snap: None,
        lambda: False,
    )

    yt_fast_calls = [(u, o) for u, o in calls if u.startswith("ytsearch1:")]
    yt_deep_calls = [(u, o) for u, o in calls if u.startswith("ytsearch5:")]
    sc_calls = [(u, o) for u, o in calls if u.startswith("scsearch5:")]
    assert len(yt_fast_calls) >= 2
    assert len(yt_deep_calls) >= 1
    assert all(
        o.get("extractor_args") == {"youtube": {"player_client": ["android_vr", "ios"]}}
        for _, o in yt_deep_calls
    )
    assert len(sc_calls) == 1
    assert "Artist 2 - Song 2" in sc_calls[0][0]
    assert manifest.downloaded == ("Song 1", "Song 2")
    assert manifest.failed == ()


def test_ytdlp_adapter_captures_bot_error_reason_when_fallback_also_fails(
    tmp_path: Path,
) -> None:
    calls: list[str] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            calls.append(url)
            if not download:
                return {
                    "_type": "playlist",
                    "id": "PL123",
                    "title": "My Playlist",
                    "entries": [
                        {"id": "vid1", "title": "Song 1", "artist": "Artist 1"},
                        {"id": "vid2", "title": "Song 2", "artist": "Artist 2"},
                    ],
                }
            if url.startswith(("ytsearch1:", "ytsearch5:")) and "Song 2" in url:
                raise RuntimeError("Sign in to confirm you're not a bot")
            if url.startswith("scsearch5:") and "Song 2" in url:
                return {"_type": "playlist", "entries": []}
            return {"_type": "playlist", "entries": [{"id": "yt_vid1", "title": "Song 1"}]}

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://www.youtube.com/playlist?list=PL123",
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        is_playlist=True,
        quality="192",
        track_metadata=(
            {"index": 1, "id": "vid1", "title": "Song 1", "artist": "Artist 1"},
            {"index": 2, "id": "vid2", "title": "Song 2", "artist": "Artist 2"},
        ),
    )
    manifest = adapter.download(
        req,
        tmp_path / "staging",
        tmp_path / "archive.txt",
        lambda _snap: None,
        lambda: False,
    )

    assert any(u.startswith("ytsearch5:") and "Song 2" in u for u in calls)
    assert any(u.startswith("scsearch5:") and "Song 2" in u for u in calls)
    assert len(manifest.failed) == 1
    assert manifest.failed[0]["title"] == "Song 2"
    assert "Sign in to confirm you're not a bot" in manifest.failed[0]["reason"]


def test_sequential_batch_queue_does_not_interrupt_active_job(tmp_path: Path) -> None:
    dest_dir = tmp_path / "music"
    dest_dir.mkdir()
    first_started = threading.Event()
    release_first = threading.Event()
    execution_order: list[str] = []

    class _SequentialDownloader:
        def download(
            self,
            request: DownloadRequest,
            staging_dir: Path,
            archive_path: Path,
            on_progress: Any,
            is_cancelled: Any,
        ) -> DownloadManifest:
            execution_order.append(request.url)
            if "PL1" in request.url:
                first_started.set()
                release_first.wait(timeout=5.0)
            out = staging_dir / f"{len(execution_order)}.mp3"
            out.write_bytes(b"ID3" + b"\x00" * 64)
            return DownloadManifest(
                downloaded=(f"Track {len(execution_order)}",),
                tracks=(
                    TrackResult(
                        track_id=f"id{len(execution_order)}",
                        title=f"Track {len(execution_order)}",
                        status="downloaded",
                    ),
                ),
            )

    fs = LocalFileSystemAdapter()
    event_bus = InMemoryEventBus()
    manager = JobManager(
        downloader=_SequentialDownloader(),
        fs=fs,
        event_bus=event_bus,
        staging_root=tmp_path / "staging",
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
    client = app.test_client()
    headers = {"X-CSRF-Token": "test-csrf-token"}

    try:
        r1 = client.post(
            "/api/jobs",
            json={
                "url": "https://music.youtube.com/playlist?list=PL1",
                "dest_dir": str(dest_dir),
                "format": "mp3",
                "quality": "192",
            },
            headers=headers,
        )
        assert r1.status_code == 201
        job1_id = r1.get_json()["job_id"]
        assert first_started.wait(timeout=2.0)

        # Enqueue two more playlists while job 1 is actively downloading
        r2 = client.post(
            "/api/jobs",
            json={
                "url": "https://music.youtube.com/playlist?list=PL2",
                "dest_dir": str(dest_dir),
                "format": "mp3",
                "quality": "192",
            },
            headers=headers,
        )
        r3 = client.post(
            "/api/jobs",
            json={
                "url": "https://www.youtube.com/playlist?list=PL3",
                "dest_dir": str(dest_dir),
                "format": "mp3",
                "quality": "192",
            },
            headers=headers,
        )
        assert r2.status_code == 201
        assert r3.status_code == 201
        job2_id = r2.get_json()["job_id"]
        job3_id = r3.get_json()["job_id"]

        # Job 1 must remain downloading and jobs 2/3 must stay pending
        assert manager.get_job(job1_id).status == "downloading"
        assert manager.get_job(job2_id).status == "pending"
        assert manager.get_job(job3_id).status == "pending"

        release_first.set()

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            statuses = [manager.get_job(jid).status for jid in (job1_id, job2_id, job3_id)]
            if all(s == "completed" for s in statuses):
                break
            time.sleep(0.02)

        assert [manager.get_job(jid).status for jid in (job1_id, job2_id, job3_id)] == [
            "completed",
            "completed",
            "completed",
        ]
        assert execution_order == [
            "https://music.youtube.com/playlist?list=PL1",
            "https://music.youtube.com/playlist?list=PL2",
            "https://www.youtube.com/playlist?list=PL3",
        ]
    finally:
        release_first.set()
        manager.shutdown(timeout=2.0)


def test_job_manager_staggers_additional_workers_by_1_5s(tmp_path: Path) -> None:
    fs = LocalFileSystemAdapter()
    event_bus = InMemoryEventBus()
    manager = JobManager(
        downloader=YtDlpAdapter(),
        fs=fs,
        event_bus=event_bus,
        staging_root=tmp_path / "staging",
        max_workers=1,
    )
    try:
        recorded_timeouts: list[float] = []

        class _FakeShutdownEvent:
            def set(self) -> None:
                pass

            def wait(self, timeout: float | None = None) -> bool:
                if timeout is not None:
                    recorded_timeouts.append(timeout)
                return True

        manager._shutdown_event = _FakeShutdownEvent()  # type: ignore[assignment]
        manager._worker_loop(1)
        manager._worker_loop(2)
        assert recorded_timeouts == [1.5, 3.0]
    finally:
        manager.shutdown(timeout=2.0)


def test_playlist_job_generates_m3u_with_relative_paths_and_zip_includes_it(
    tmp_path: Path,
) -> None:
    dest_dir = tmp_path / "music"
    dest_dir.mkdir()

    class _PlaylistSubfolderDownloader:
        def download(
            self,
            request: DownloadRequest,
            staging_dir: Path,
            archive_path: Path,
            on_progress: Any,
            is_cancelled: Any,
        ) -> DownloadManifest:
            playlist_dir = staging_dir / "Roadtrip_Mix"
            playlist_dir.mkdir(parents=True, exist_ok=True)
            (playlist_dir / "01 - Artist - First.mp3").write_bytes(b"ID3" + b"\x01" * 64)
            (playlist_dir / "02 - Artist - Second.mp3").write_bytes(b"ID3" + b"\x02" * 64)
            return DownloadManifest(
                downloaded=("First", "Second"),
                tracks=(
                    TrackResult(track_id="vid1", title="First", status="downloaded"),
                    TrackResult(track_id="vid2", title="Second", status="downloaded"),
                ),
            )

    fs = LocalFileSystemAdapter()
    event_bus = InMemoryEventBus()
    manager = JobManager(
        downloader=_PlaylistSubfolderDownloader(),
        fs=fs,
        event_bus=event_bus,
        staging_root=tmp_path / "staging",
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
    client = app.test_client()
    headers = {"X-CSRF-Token": "test-csrf-token"}

    try:
        resp = client.post(
            "/api/jobs",
            json={
                "url": "https://music.youtube.com/playlist?list=PLroadtrip",
                "dest_dir": str(dest_dir),
                "format": "mp3",
                "quality": "192",
            },
            headers=headers,
        )
        assert resp.status_code == 201
        job_id = resp.get_json()["job_id"]

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if manager.get_job(job_id).status == "completed":
                break
            time.sleep(0.02)
        assert manager.get_job(job_id).status == "completed"

        m3u_path = dest_dir / "Roadtrip_Mix" / "Roadtrip_Mix.m3u"
        assert m3u_path.is_file()
        assert m3u_path.read_text(encoding="utf-8") == (
            "#EXTM3U\n01 - Artist - First.mp3\n02 - Artist - Second.mp3\n"
        )

        zip_resp = client.get(f"/api/jobs/{job_id}/zip?include_m3u=1")
        assert zip_resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_resp.data), mode="r") as zf:
            names = {name.replace("\\", "/") for name in zf.namelist()}
            assert "Roadtrip_Mix/01 - Artist - First.mp3" in names
            assert "Roadtrip_Mix/02 - Artist - Second.mp3" in names
            assert "Roadtrip_Mix/Roadtrip_Mix.m3u" in names
            assert zf.read("Roadtrip_Mix/Roadtrip_Mix.m3u").decode("utf-8").splitlines() == [
                "#EXTM3U",
                "01 - Artist - First.mp3",
                "02 - Artist - Second.mp3",
            ]

        zip_without_m3u = client.get(f"/api/jobs/{job_id}/zip")
        assert zip_without_m3u.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_without_m3u.data), mode="r") as zf:
            names = {name.replace("\\", "/") for name in zf.namelist()}
            assert "Roadtrip_Mix/Roadtrip_Mix.m3u" not in names
    finally:
        manager.shutdown(timeout=2.0)


def test_single_track_job_does_not_generate_m3u(tmp_path: Path) -> None:
    dest_dir = tmp_path / "music"
    dest_dir.mkdir()

    class _SingleTrackDownloader:
        def download(
            self,
            request: DownloadRequest,
            staging_dir: Path,
            archive_path: Path,
            on_progress: Any,
            is_cancelled: Any,
        ) -> DownloadManifest:
            (staging_dir / "Single Song.mp3").write_bytes(b"ID3" + b"\x01" * 64)
            return DownloadManifest(
                downloaded=("Single Song",),
                tracks=(TrackResult(track_id="vid1", title="Single Song", status="downloaded"),),
            )

    fs = LocalFileSystemAdapter()
    event_bus = InMemoryEventBus()
    manager = JobManager(
        downloader=_SingleTrackDownloader(),
        fs=fs,
        event_bus=event_bus,
        staging_root=tmp_path / "staging",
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
    client = app.test_client()

    try:
        resp = client.post(
            "/api/jobs",
            json={
                "url": "https://www.youtube.com/watch?v=vid1abcdefg",
                "dest_dir": str(dest_dir),
                "format": "mp3",
                "quality": "192",
            },
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        assert resp.status_code == 201
        job_id = resp.get_json()["job_id"]

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if manager.get_job(job_id).status == "completed":
                break
            time.sleep(0.02)
        assert manager.get_job(job_id).status == "completed"
        assert list(dest_dir.rglob("*.m3u")) == []
    finally:
        manager.shutdown(timeout=2.0)
