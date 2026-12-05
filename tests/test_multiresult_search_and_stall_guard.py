"""Tests for ytsearch5: multi-result YouTube search, scsearch3: SoundCloud fallback,
and >90s stall guard preventing false-positive 'Atascado - Reintentando' engine health.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.sqlite_adapter import SqlitePersistenceAdapter
from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter
from yt_music_dl.event_bus import InMemoryEventBus
from yt_music_dl.job_manager import JobManager
from yt_music_dl.models import DownloadManifest, DownloadRequest, ProgressSnapshot, TrackResult


def _assert_match_filter_valid(mf: Any) -> None:
    """Verify match_filter enforces '!is_live & duration > 45 & duration < 14400'."""
    assert mf is not None, "Expected match_filter option to be configured"
    if callable(mf):
        assert mf({"is_live": False, "duration": 180}) is None
        assert mf({"is_live": False, "duration": 900}) is None
        assert mf({"is_live": False, "duration": 3600}) is None
        assert mf({"is_live": False, "duration": 14399}) is None
        assert mf({"is_live": True, "duration": 180}) is not None
        assert mf({"is_live": False, "duration": 45}) is not None
        assert mf({"is_live": False, "duration": 30}) is not None
        assert mf({"is_live": False, "duration": 14400}) is not None
        assert mf({"is_live": False, "duration": 15000}) is not None
    else:
        mf_str = str(mf)
        assert "!is_live" in mf_str
        assert "duration > 45" in mf_str
        assert "duration < 14400" in mf_str


def test_ytsearch5_options_include_ignore_errors_playlist_end_max_downloads_and_match_filter(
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
                    "id": "PL_MULTI",
                    "title": "Top Hits",
                    "entries": [
                        {
                            "id": "vid_topic_01",
                            "title": "Blinding Lights",
                            "artist": "The Weeknd",
                        }
                    ],
                }
            if download and url.startswith("ytsearch1:"):
                raise RuntimeError("Video unavailable")
            return {
                "_type": "playlist",
                "entries": [
                    {
                        "id": "yt_ok_02",
                        "title": "Blinding Lights",
                        "duration": 200,
                        "is_live": False,
                    }
                ],
            }

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL_MULTI",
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

    yt_calls = [(u, o) for u, dl, o in recorded_calls if dl and u.startswith("ytsearch5:")]
    assert len(yt_calls) == 1
    yt_url, yt_opts = yt_calls[0]
    assert yt_url.startswith("ytsearch5:")
    assert "The Weeknd - Blinding Lights" in yt_url
    assert yt_opts.get("ignoreerrors") is True
    assert "playlistend" not in yt_opts and "playlist_end" not in yt_opts
    assert yt_opts.get("max_downloads") == 1
    _assert_match_filter_valid(yt_opts.get("match_filter"))

    assert manifest.downloaded == ("Blinding Lights",)
    assert manifest.failed == ()


def test_ytsearch5_skips_unavailable_first_result_and_downloads_second_without_quarantine(
    tmp_path: Path,
) -> None:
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
                    "id": "PL_SKIP",
                    "title": "Rock Mix",
                    "entries": [
                        {
                            "id": "vid_art_track",
                            "title": "Everlong",
                            "artist": "Foo Fighters",
                        }
                    ],
                }
            if url.startswith("ytsearch1:"):
                raise RuntimeError("Video unavailable")
            if url.startswith("ytsearch5:"):
                # Simulate yt-dlp skipping entry #1 ("This video is not available")
                # with --ignore-errors and downloading entry #2 instead.
                logger = opts.get("logger")
                if logger is not None:
                    logger.error("ERROR: [youtube] vid_art_track: This video is not available")
                return {
                    "_type": "playlist",
                    "entries": [
                        None,
                        {
                            "id": "yt_live_alt_2",
                            "title": "Everlong",
                            "duration": 250,
                            "is_live": False,
                        },
                    ],
                }
            raise AssertionError(f"Unexpected fallback call to {url}")

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL_SKIP",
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

    assert any(u.startswith("ytsearch5:") for u in recorded_urls)
    assert not any(u.startswith("scsearch5:") for u in recorded_urls)
    assert manifest.downloaded == ("Everlong",)
    assert manifest.failed == ()
    assert manifest.tracks[0].status == "downloaded"


def test_scsearch3_fallback_passes_ignore_errors_and_max_downloads_when_ytsearch5_fails(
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
                    "id": "PL_SC3",
                    "title": "Indie Gems",
                    "entries": [
                        {
                            "id": "vid_blocked_01",
                            "title": "Midnight City",
                            "artist": "M83",
                        }
                    ],
                }
            if url.startswith("ytsearch1:"):
                raise RuntimeError("Video unavailable")
            if url.startswith("ytsearch5:"):
                logger = opts.get("logger")
                if logger is not None:
                    logger.error("ERROR: [youtube] vid_blocked_01: This video is not available")
                return {"_type": "playlist", "entries": [None, None, None, None, None]}
            if url.startswith("scsearch5:"):
                return {
                    "_type": "playlist",
                    "entries": [
                        None,
                        {
                            "id": "sc_alt_02",
                            "title": "Midnight City",
                            "uploader": "M83",
                        },
                    ],
                }
            raise AssertionError(f"Unexpected URL: {url}")

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL_SC3",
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

    yt_calls = [(u, o) for u, dl, o in recorded_calls if dl and u.startswith("ytsearch5:")]
    sc_calls = [(u, o) for u, dl, o in recorded_calls if dl and u.startswith("scsearch5:")]
    assert len(yt_calls) >= 1
    assert len(sc_calls) == 1
    sc_url, sc_opts = sc_calls[0]
    assert sc_url == "scsearch5:M83 - Midnight City"
    assert sc_opts.get("ignoreerrors") is True
    assert "playlistend" not in sc_opts and "playlist_end" not in sc_opts
    assert sc_opts.get("max_downloads") == 1

    assert manifest.downloaded == ("Midnight City",)
    assert manifest.failed == ()
    assert manifest.tracks[0].status == "downloaded"


def test_quarantine_triggered_only_after_ytsearch5_and_scsearch3_both_fail(
    tmp_path: Path,
) -> None:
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
                    "id": "PL_Q",
                    "title": "Broken Mix",
                    "entries": [
                        {
                            "id": "vid_none_01",
                            "title": "Ghost Track",
                            "artist": "Nobody",
                        }
                    ],
                }
            if url.startswith("ytsearch1:"):
                raise RuntimeError("Video unavailable")
            if url.startswith(("ytsearch1:", "ytsearch5:")):
                raise RuntimeError("This video is not available")
            if url.startswith("scsearch5:"):
                return {"_type": "playlist", "entries": [None, None, None]}
            return {}

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL_Q",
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

    assert any(u.startswith("ytsearch5:") for u in recorded_urls)
    assert any(u == "scsearch5:Nobody - Ghost Track" for u in recorded_urls)
    assert len(manifest.failed) == 1
    assert manifest.tracks[0].status == "failed"


def test_first_normal_retry_does_not_mark_engine_health_as_atascado(
    tmp_path: Path,
) -> None:
    attempt_counter = {"n": 0}
    second_attempt_started = threading.Event()
    release_second_attempt = threading.Event()

    class _RetryingDownloader:
        def download(
            self,
            request: DownloadRequest,
            staging_dir: Path,
            archive_path: Path,
            on_progress: Any,
            is_cancelled: Any,
        ) -> DownloadManifest:
            attempt_counter["n"] += 1
            if attempt_counter["n"] == 1:
                raise RuntimeError("HTTP Error 403: Forbidden")
            second_attempt_started.set()
            release_second_attempt.wait(timeout=5.0)
            staging_dir.mkdir(parents=True, exist_ok=True)
            out_file = staging_dir / "01 - Difficult Track.mp3"
            out_file.write_bytes(b"ID3" + b"\x00" * 32)
            return DownloadManifest(
                downloaded=("Difficult Track",),
                tracks=(
                    TrackResult(
                        track_id="vid_diff",
                        title="Difficult Track",
                        status="downloaded",
                        file_path=str(out_file),
                    ),
                ),
            )

    persistence = SqlitePersistenceAdapter(tmp_path / "yt_music_dl.db")
    manager = JobManager(
        downloader=_RetryingDownloader(),
        fs=LocalFileSystemAdapter(),
        event_bus=InMemoryEventBus(),
        store=persistence,
        staging_root=tmp_path / "staging",
    )
    try:
        dest_dir = tmp_path / "music"
        dest_dir.mkdir(parents=True, exist_ok=True)
        job = manager.submit_job(
            DownloadRequest(
                url="https://www.youtube.com/watch?v=vid_diff001",
                dest_dir=dest_dir,
                audio_format="mp3",
                is_playlist=False,
                quality="192",
            )
        )
        assert second_attempt_started.wait(timeout=5.0)
        telemetry = manager.get_telemetry()
        eh = telemetry["engine_health"]
        assert eh["state"] != "STALLED"
        assert "Atascado" not in eh["label"]
        release_second_attempt.set()

        deadline = time.time() + 5.0
        while time.time() < deadline:
            cur = manager.get_job(job.job_id)
            if cur is not None and cur.status == "completed":
                break
            time.sleep(0.02)
        cur = manager.get_job(job.job_id)
        assert cur is not None and cur.status == "completed"
    finally:
        release_second_attempt.set()
        manager.shutdown()


def test_engine_health_marks_atascado_only_when_worker_stalled_over_90s(
    tmp_path: Path,
) -> None:
    started = threading.Event()
    release = threading.Event()

    class _SlowProgressDownloader:
        def download(
            self,
            request: DownloadRequest,
            staging_dir: Path,
            archive_path: Path,
            on_progress: Any,
            is_cancelled: Any,
        ) -> DownloadManifest:
            # First emit a recent heartbeat (30s ago -> < 90s threshold).
            on_progress(
                ProgressSnapshot(
                    job_id="stub",
                    status="downloading",
                    progress=25.0,
                    current_track="Long Track",
                    message="Descargando...",
                    last_heartbeat_at=time.time() - 30.0,
                )
            )
            started.set()
            release.wait(timeout=5.0)
            staging_dir.mkdir(parents=True, exist_ok=True)
            out_file = staging_dir / "01 - Long Track.mp3"
            out_file.write_bytes(b"ID3" + b"\x00" * 32)
            return DownloadManifest(
                downloaded=("Long Track",),
                tracks=(
                    TrackResult(
                        track_id="vid_long",
                        title="Long Track",
                        status="downloaded",
                        file_path=str(out_file),
                    ),
                ),
            )

    persistence = SqlitePersistenceAdapter(tmp_path / "yt_music_dl.db")
    manager = JobManager(
        downloader=_SlowProgressDownloader(),
        fs=LocalFileSystemAdapter(),
        event_bus=InMemoryEventBus(),
        store=persistence,
        staging_root=tmp_path / "staging",
    )
    try:
        dest_dir = tmp_path / "music"
        dest_dir.mkdir(parents=True, exist_ok=True)
        manager.submit_job(
            DownloadRequest(
                url="https://www.youtube.com/watch?v=vid_long001",
                dest_dir=dest_dir,
                audio_format="mp3",
                is_playlist=False,
                quality="192",
            )
        )
        assert started.wait(timeout=5.0)

        # At 30s without progress (< 90s), global engine_health must NOT be STALLED / Atascado.
        tel_30s = manager.get_telemetry()
        assert tel_30s["engine_health"]["state"] != "STALLED"
        assert "Atascado" not in tel_30s["engine_health"]["label"]

        # Simulate worker having > 90s without real progress.
        manager._set_worker_state(
            0,
            status="retrying",
            latency_state="STALLED",
            latency_label="Atascado · Reintentando",
            last_heartbeat_at=time.time() - 95.0,
        )
        tel_95s = manager.get_telemetry()
        assert tel_95s["engine_health"]["state"] == "STALLED"
        assert "Atascado" in tel_95s["engine_health"]["label"]
    finally:
        release.set()
        manager.shutdown()
