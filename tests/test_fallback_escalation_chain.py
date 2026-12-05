"""Tests for the direct-URL retry & fallback escalation chain and Live Log tags."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

import itertools

import yt_music_dl.adapters.ytdlp_adapter as ytdlp_adapter_mod
from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.sqlite_adapter import SqlitePersistenceAdapter
from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter
from yt_music_dl.event_bus import InMemoryEventBus
from yt_music_dl.job_manager import JobManager
from yt_music_dl.models import DownloadRequest


def _wait_for_terminal(manager: JobManager, job_id: str, timeout: float = 5.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = manager.get_job(job_id)
        if job is not None and job.status in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(0.02)
    raise AssertionError(f"Timed out waiting for job {job_id}")


def _extract_player_client(opts: dict[str, Any]) -> Any:
    return (opts.get("extractor_args") or {}).get("youtube", {}).get("player_client")


@pytest.mark.parametrize(
    "error_message",
    [
        "ERROR: Failed to extract media information",
        "ERROR: Requested format is not available",
    ],
)
def test_direct_url_does_not_repeat_identical_attempts_and_escalates_all_five_steps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error_message: str,
) -> None:
    expected_cookies = r"C:\Users\Angel laptopJaz\cookies.txt"
    monkeypatch.setattr(
        ytdlp_adapter_mod,
        "resolve_cookies_file",
        lambda explicit=None: expected_cookies,
    )

    recorded_attempts: list[dict[str, Any]] = []
    progress_messages: list[str] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            if download:
                recorded_attempts.append(
                    {
                        "url": url,
                        "format": opts.get("format"),
                        "player_client": _extract_player_client(opts),
                        "cookiefile": opts.get("cookiefile"),
                        "ignoreerrors": opts.get("ignoreerrors"),
                        "max_downloads": opts.get("max_downloads"),
                    }
                )
                if url.startswith("scsearch5:"):
                    return {
                        "_type": "playlist",
                        "entries": [{"id": "sc_ok_1", "title": "Midnight City"}],
                    }
            raise RuntimeError(error_message)

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory, max_retries=3, backoff_base=0.0)
    direct_url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    req = DownloadRequest(
        url=direct_url,
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        is_playlist=False,
        quality="192",
        track_metadata=(
            {
                "index": 1,
                "id": "dQw4w9WgXcQ",
                "title": "Midnight City",
                "artist": "M83",
                "url": direct_url,
            },
        ),
    )

    manifest = adapter.download(
        req,
        tmp_path / "staging",
        tmp_path / "archive.txt",
        lambda snap: progress_messages.append(snap.message),
        lambda: False,
    )

    # No consecutive identical strategy calls
    signatures = [
        (a["url"], tuple(a["player_client"] or ()), a["cookiefile"])
        for a in recorded_attempts
    ]
    for prev, curr in itertools.pairwise(signatures):
        assert prev != curr, f"Repeated identical strategy attempt: {curr}"

    assert len(recorded_attempts) == 5

    # Step 1: YT Directo
    step1 = recorded_attempts[0]
    assert step1["url"] == direct_url
    assert step1["format"] == "bestaudio/best"
    assert step1["cookiefile"] is None

    # Step 2: YT Cliente Alternativo (android_vr,tv)
    step2 = recorded_attempts[1]
    assert step2["url"] == direct_url
    assert step2["player_client"] == ["android_vr", "tv"]

    # Step 3: YT + Cookies
    step3 = recorded_attempts[2]
    assert step3["url"] == direct_url
    assert step3["cookiefile"] == expected_cookies

    # Step 4: YT Busqueda por Titulo (ytsearch5:<artist> <title> audio)
    step4 = recorded_attempts[3]
    assert step4["url"].startswith("ytsearch5:")
    assert "M83" in step4["url"]
    assert "Midnight City" in step4["url"]
    assert "audio" in step4["url"].lower()
    assert step4["ignoreerrors"] is True
    assert step4["max_downloads"] == 1

    # Step 5: SoundCloud (scsearch5:<artist> <title>)
    step5 = recorded_attempts[4]
    assert step5["url"].startswith("scsearch5:")
    assert "M83" in step5["url"]
    assert "Midnight City" in step5["url"]
    assert step5["ignoreerrors"] is True
    assert step5["max_downloads"] == 1

    # Live Log strategy tags recorded in order
    joined_logs = "\n".join(progress_messages)
    for tag in (
        "[YT Directo]",
        "[YT Cliente Alternativo]",
        "[YT + Cookies]",
        "[YT Búsqueda por Título]",
        "[SoundCloud]",
    ):
        assert tag in joined_logs, f"Missing Live Log tag {tag} in: {progress_messages}"

    assert manifest.downloaded == ("Midnight City",)
    assert manifest.failed == ()


def test_direct_url_recovers_at_step2_android_vr_tv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ytdlp_adapter_mod, "resolve_cookies_file", lambda explicit=None: None)
    attempts: list[tuple[str, Any]] = []
    messages: list[str] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            pc = _extract_player_client(opts)
            attempts.append((url, pc))
            if pc == ["android_vr", "tv"]:
                return {"id": "vid_step2", "title": "Starlight"}
            raise RuntimeError("ERROR: Failed to extract media information")

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory, max_retries=3, backoff_base=0.0)
    direct_url = "https://www.youtube.com/watch?v=vid_step2"
    req = DownloadRequest(
        url=direct_url,
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        is_playlist=False,
        quality="192",
    )

    manifest = adapter.download(
        req,
        tmp_path / "staging",
        tmp_path / "archive.txt",
        lambda snap: messages.append(snap.message),
        lambda: False,
    )

    assert len(attempts) == 2
    assert attempts[0][0] == direct_url
    assert attempts[1] == (direct_url, ["android_vr", "tv"])
    assert any("[YT Directo]" in m for m in messages)
    assert any("[YT Cliente Alternativo]" in m for m in messages)
    assert manifest.downloaded == ("Starlight",)
    assert manifest.failed == ()


def test_direct_url_skips_cookies_step_when_missing_and_recovers_via_ytsearch5(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ytdlp_adapter_mod, "resolve_cookies_file", lambda explicit=None: None)
    attempts: list[tuple[str, Any, str | None]] = []
    messages: list[str] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            pc = _extract_player_client(opts)
            cookiefile = opts.get("cookiefile")
            attempts.append((url, pc, cookiefile))
            if url.startswith("ytsearch5:"):
                return {
                    "_type": "playlist",
                    "entries": [{"id": "yt_alt_01", "title": "Digital Love"}],
                }
            raise RuntimeError("ERROR: Requested format is not available")

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory, max_retries=3, backoff_base=0.0)
    direct_url = "https://www.youtube.com/watch?v=blocked123"
    req = DownloadRequest(
        url=direct_url,
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        is_playlist=False,
        quality="320",
        track_metadata=(
            {
                "index": 1,
                "id": "blocked123",
                "title": "Digital Love",
                "artist": "Daft Punk",
                "url": direct_url,
            },
        ),
    )

    manifest = adapter.download(
        req,
        tmp_path / "staging",
        tmp_path / "archive.txt",
        lambda snap: messages.append(snap.message),
        lambda: False,
    )

    assert len(attempts) == 3
    assert attempts[0][0] == direct_url
    assert attempts[1][:2] == (direct_url, ["android_vr", "tv"])
    assert attempts[2][0].startswith("ytsearch5:")
    assert all(c is None for _, _, c in attempts)
    assert any("[YT Búsqueda por Título]" in m for m in messages)
    assert not any("[YT + Cookies]" in m for m in messages)
    assert manifest.downloaded == ("Digital Love",)


def test_direct_url_recovers_at_step3_cookies_without_carrying_alt_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected_cookies = r"C:\Users\Angel laptopJaz\cookies.txt"
    monkeypatch.setattr(
        ytdlp_adapter_mod,
        "resolve_cookies_file",
        lambda explicit=None: expected_cookies,
    )
    attempts: list[tuple[str, Any, str | None]] = []
    messages: list[str] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            pc = _extract_player_client(opts)
            cookiefile = opts.get("cookiefile")
            attempts.append((url, pc, cookiefile))
            if cookiefile == expected_cookies:
                return {"id": "vid_step3", "title": "Instant Crush"}
            raise RuntimeError("ERROR: Failed to extract media information")

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory, max_retries=3, backoff_base=0.0)
    direct_url = "https://www.youtube.com/watch?v=vid_step3"
    req = DownloadRequest(
        url=direct_url,
        dest_dir=tmp_path / "music",
        audio_format="mp3",
        is_playlist=False,
        quality="192",
    )

    manifest = adapter.download(
        req,
        tmp_path / "staging",
        tmp_path / "archive.txt",
        lambda snap: messages.append(snap.message),
        lambda: False,
    )

    assert len(attempts) == 3
    assert attempts[0][0] == direct_url
    assert attempts[0][1] != ["android_vr", "tv"]
    assert attempts[0][2] is None
    assert attempts[1] == (direct_url, ["android_vr", "tv"], None)
    assert attempts[2] == (direct_url, None, expected_cookies)
    assert any("[YT Directo]" in m for m in messages)
    assert any("[YT Cliente Alternativo]" in m for m in messages)
    assert any("[YT + Cookies]" in m for m in messages)
    assert not any("[YT Búsqueda por Título]" in m for m in messages)
    assert not any("[SoundCloud]" in m for m in messages)
    assert manifest.downloaded == ("Instant Crush",)
    assert manifest.failed == ()


def test_direct_url_all_steps_fail_preserves_disk_files_sqlite_and_records_live_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected_cookies = r"C:\Users\Angel laptopJaz\cookies.txt"
    monkeypatch.setattr(
        ytdlp_adapter_mod,
        "resolve_cookies_file",
        lambda explicit=None: expected_cookies,
    )

    music_dir = tmp_path / "music"
    music_dir.mkdir(parents=True, exist_ok=True)
    existing_song = music_dir / "Existing Song.mp3"
    existing_payload = b"ID3-EXISTING-SONG-DATA"
    existing_song.write_bytes(existing_payload)

    persistence = SqlitePersistenceAdapter(tmp_path / "yt_music_dl.db")
    persistence.enqueue_items(
        "existing-job",
        [
            {
                "track_index": 1,
                "video_id": "existing123",
                "title": "Existing Song",
                "url": "https://www.youtube.com/watch?v=existing123",
                "dest_dir": str(music_dir),
                "audio_format": "mp3",
                "status": "COMPLETED",
            }
        ],
    )
    persistence.record_downloaded_ids(["existing123"], "mp3")

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False
        mock_ydl.extract_info.side_effect = RuntimeError(
            "ERROR: Failed to extract media information"
        )
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory, max_retries=3, backoff_base=0.0)
    manager = JobManager(
        downloader=adapter,
        fs=LocalFileSystemAdapter(),
        event_bus=InMemoryEventBus(),
        staging_root=tmp_path / "staging",
        store=persistence,
        max_workers=1,
    )
    try:
        job = manager.submit_job(
            DownloadRequest(
                url="https://www.youtube.com/watch?v=failAll001",
                dest_dir=music_dir,
                audio_format="mp3",
                is_playlist=False,
                quality="192",
                track_metadata=(
                    {
                        "index": 1,
                        "id": "failAll001",
                        "title": "Blocked Track",
                        "artist": "Unknown Artist",
                        "url": "https://www.youtube.com/watch?v=failAll001",
                    },
                ),
            )
        )
        terminal = _wait_for_terminal(manager, job.job_id)
        assert terminal.status == "failed"

        # Existing disk file and SQLite completed track remain intact
        assert existing_song.exists()
        assert existing_song.read_bytes() == existing_payload
        completed = persistence.list_queue_items(statuses=("COMPLETED",))
        assert any(row["video_id"] == "existing123" for row in completed)
        assert "existing123" in persistence.get_downloaded_ids("mp3")

        telemetry = manager.get_telemetry()
        live_log_text = "\n".join(entry["message"] for entry in telemetry["live_logs"])
        for tag in (
            "[YT Directo]",
            "[YT Cliente Alternativo]",
            "[YT + Cookies]",
            "[YT Búsqueda por Título]",
            "[SoundCloud]",
        ):
            assert tag in live_log_text, f"Expected {tag} in live_logs: {live_log_text}"
    finally:
        manager.shutdown()


def test_retry_job_executes_same_five_step_escalation_chain(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retrying a failed track must run the same 5-step escalation chain and log all stages."""
    expected_cookies = r"C:\Users\Angel laptopJaz\cookies.txt"
    monkeypatch.setattr(
        ytdlp_adapter_mod,
        "resolve_cookies_file",
        lambda explicit=None: expected_cookies,
    )

    attempt_urls: list[str] = []
    allow_soundcloud_on_retry = False

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            if download:
                attempt_urls.append(url)
                if allow_soundcloud_on_retry and url.startswith("scsearch5:"):
                    return {
                        "_type": "playlist",
                        "entries": [{"id": "sc_retry_1", "title": "Retry Track"}],
                    }
            raise RuntimeError("ERROR: Failed to extract media information")

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    music_dir = tmp_path / "music"
    music_dir.mkdir(parents=True, exist_ok=True)
    persistence = SqlitePersistenceAdapter(tmp_path / "yt_music_dl.db")
    adapter = YtDlpAdapter(ydl_factory=fake_factory, max_retries=3, backoff_base=0.0)
    manager = JobManager(
        downloader=adapter,
        fs=LocalFileSystemAdapter(),
        event_bus=InMemoryEventBus(),
        staging_root=tmp_path / "staging",
        store=persistence,
        max_workers=1,
    )
    try:
        initial = manager.submit_job(
            DownloadRequest(
                url="https://www.youtube.com/watch?v=retryMe001",
                dest_dir=music_dir,
                audio_format="mp3",
                is_playlist=False,
                quality="192",
                track_metadata=(
                    {
                        "index": 1,
                        "id": "retryMe001",
                        "title": "Retry Track",
                        "artist": "Test Artist",
                        "url": "https://www.youtube.com/watch?v=retryMe001",
                    },
                ),
            )
        )
        first_terminal = _wait_for_terminal(manager, initial.job_id)
        assert first_terminal.status == "failed"
        assert len(attempt_urls) == 5

        attempt_urls.clear()
        allow_soundcloud_on_retry = True

        retried = manager.retry_job(initial.job_id)
        assert retried is not None
        retry_terminal = _wait_for_terminal(manager, retried.job_id)
        assert retry_terminal.status == "completed"
        assert len(attempt_urls) == 5
        assert attempt_urls[3].startswith("ytsearch5:")
        assert attempt_urls[4].startswith("scsearch5:")

        telemetry = manager.get_telemetry()
        live_log_text = "\n".join(entry["message"] for entry in telemetry["live_logs"])
        for tag in (
            "[YT Directo]",
            "[YT Cliente Alternativo]",
            "[YT + Cookies]",
            "[YT Búsqueda por Título]",
            "[SoundCloud]",
        ):
            assert tag in live_log_text, f"Expected {tag} in live_logs after retry"
    finally:
        manager.shutdown()
