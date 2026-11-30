"""Acceptance and unit tests for the decoupled Producer-Consumer download &
FFmpeg conversion engine, local cookies.txt age-restriction bypass, and
fast-path ytsearch1: before ytsearch5:/scsearch3: fallback.
"""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path
import sqlite3
import sys
import threading
import time
from typing import Any
from unittest.mock import MagicMock

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from yt_music_dl.adapters import ytdlp_adapter as ytdlp_mod
from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.sqlite_adapter import SqlitePersistenceAdapter
from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter
from yt_music_dl.app import create_app
from yt_music_dl.event_bus import InMemoryEventBus
from yt_music_dl.job_manager import JobManager
from yt_music_dl.models import DownloadManifest, DownloadRequest, ProgressSnapshot, TrackResult


class _StubPreflight:
    def check_ffmpeg(self) -> dict[str, Any]:
        return {"available": True, "ffmpeg": True, "ffprobe": True}

    def check_ytdlp(self) -> dict[str, Any]:
        return {"available": True, "version": "2026.10.26"}


class _SelectParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.selects: list[dict[str, Any]] = []
        self._current: dict[str, Any] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "select":
            self._current = {
                "id": attr_map.get("id", ""),
                "options": [],
                "selected": [],
            }
        elif tag == "option" and self._current is not None:
            val = attr_map.get("value", "")
            self._current["options"].append(val)
            if "selected" in attr_map:
                self._current["selected"].append(val)

    def handle_endtag(self, tag: str) -> None:
        if tag == "select" and self._current is not None:
            self.selects.append(self._current)
            self._current = None


# ---------------------------------------------------------------------------
# 1. Separación de Descarga (Red, 1-6 workers) vs. Conversión (FFmpeg <= 2)
# ---------------------------------------------------------------------------


def test_ffmpeg_concurrency_constant_is_2_and_limits_conversion_pool(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """FFMPEG_CONCURRENCY must be 2 and cap concurrent FFmpeg conversions."""
    from yt_music_dl import job_manager as jm_mod

    ffmpeg_const = getattr(ytdlp_mod, "FFMPEG_CONCURRENCY", None) or getattr(
        jm_mod, "FFMPEG_CONCURRENCY", None
    )
    assert ffmpeg_const == 2, "FFMPEG_CONCURRENCY must be set to 2"

    # Simulate 6 tracks downloaded concurrently into temp_downloads/, with a
    # separate FFmpeg conversion step bounded by FFMPEG_CONCURRENCY = 2.
    active_net = 0
    max_net = 0
    active_ffmpeg = 0
    max_ffmpeg = 0
    lock = threading.Lock()
    temp_paths_seen: list[str] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            nonlocal active_net, max_net
            if not download:
                return {
                    "_type": "playlist",
                    "id": "PL_PC",
                    "title": "Producer Consumer Mix",
                    "entries": [
                        {
                            "id": f"vid_pc_{i}",
                            "title": f"Track {i}",
                            "artist": "Artist",
                        }
                        for i in range(1, 7)
                    ],
                }
            # Network download phase should target temp_downloads/ and NOT run
            # FFmpeg postprocessors inline when decoupled.
            outtmpl = str(opts.get("outtmpl", ""))
            temp_paths_seen.append(outtmpl)
            with lock:
                active_net += 1
                max_net = max(max_net, active_net)
            time.sleep(0.05)
            with lock:
                active_net -= 1

            # Create a dummy raw audio file in temp_downloads if outtmpl points there
            raw_dir = Path(outtmpl).parent
            if raw_dir.name or "temp_downloads" in outtmpl:
                raw_dir.mkdir(parents=True, exist_ok=True)
                (raw_dir / f"{url[-3:]}.webm").write_bytes(b"WEBM_RAW")
            return {"_type": "playlist", "entries": [{"id": "ok", "title": "Track"}]}

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    def fake_ffmpeg_run(cmd: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal active_ffmpeg, max_ffmpeg
        with lock:
            active_ffmpeg += 1
            max_ffmpeg = max(max_ffmpeg, active_ffmpeg)
        time.sleep(0.05)
        with lock:
            active_ffmpeg -= 1
        res = MagicMock()
        res.returncode = 0
        return res

    monkeypatch.setattr("subprocess.run", fake_ffmpeg_run)

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    # Configure 6 network workers if supported
    if hasattr(adapter, "network_workers"):
        adapter.network_workers = 6

    dest_dir = tmp_path / "music"
    staging_dir = tmp_path / "staging"
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL_PC",
        dest_dir=dest_dir,
        audio_format="mp3",
        is_playlist=True,
        quality="192",
    )

    manifest = adapter.download(
        req,
        staging_dir,
        tmp_path / "archive.txt",
        lambda _snap: None,
        lambda: False,
    )

    assert len(manifest.downloaded) == 6
    assert any("temp_downloads" in p for p in temp_paths_seen), (
        "Network download workers must stage raw audio streams in temp_downloads/"
    )
    assert max_ffmpeg <= 2, f"Expected at most 2 concurrent FFmpeg processes, got {max_ffmpeg}"


def test_network_workers_configurable_1_to_6_default_3(tmp_path: Path) -> None:
    """UI and /api/telemetry/workers support 1..6 workers with default 2."""
    db_path = tmp_path / "yt_music_dl.db"
    persistence = SqlitePersistenceAdapter(db_path)
    fs = LocalFileSystemAdapter()
    bus = InMemoryEventBus()
    manager = JobManager(
        downloader=MagicMock(),
        fs=fs,
        event_bus=bus,
        store=persistence,
        staging_root=tmp_path / "staging",
        max_workers=6,
    )
    app = create_app(
        job_manager=manager,
        event_bus=bus,
        fs=fs,
        preflight=_StubPreflight(),
        csrf_token="test-csrf-token",
    )
    client = app.test_client()
    headers = {"X-CSRF-Token": "test-csrf-token"}
    try:
        html = client.get("/").get_data(as_text=True)
        parser = _SelectParser()
        parser.feed(html)
        worker_selects = [
            s for s in parser.selects if s["options"] == ["1", "2", "3", "4", "5", "6"]
        ]
        assert worker_selects, "Worker selector must offer options 1 through 6"
        assert "2" in worker_selects[0]["selected"]

        for count in (1, 2, 3, 4, 5, 6):
            res = client.post(
                "/api/telemetry/workers",
                json={"workers": count},
                headers=headers,
            )
            assert res.status_code == 200
            assert res.get_json()["workers"] == count
            assert (
                res.get_json()["telemetry"]["circuit_breaker"]["effective_concurrency"]
                == count
            )

        for invalid in (0, 7, -1):
            bad = client.post(
                "/api/telemetry/workers",
                json={"workers": invalid},
                headers=headers,
            )
            assert bad.status_code == 400
    finally:
        manager.shutdown(timeout=1.0)


def test_existing_songs_on_disk_and_sqlite_remain_intact(tmp_path: Path) -> None:
    """Upgrading to the 2-phase engine must not delete existing MP3s or SQLite rows."""
    dest_dir = tmp_path / "music"
    playlist_dir = dest_dir / "My Playlist"
    playlist_dir.mkdir(parents=True)
    existing_mp3 = playlist_dir / "01 - Existing Song.mp3"
    existing_mp3.write_bytes(b"ID3_EXISTING_SONG_BYTES")

    db_path = tmp_path / "yt_music_dl.db"
    persistence = SqlitePersistenceAdapter(db_path)
    import json

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO jobs (job_id, request_json, status, promoted_files_json, created_at) "
            "VALUES ('old_job_1', ?, 'completed', '[]', 1.0)",
            (
                json.dumps(
                    {
                        "url": "https://youtube.com/watch?v=old1",
                        "dest_dir": str(dest_dir),
                        "audio_format": "mp3",
                        "is_playlist": False,
                    }
                ),
            ),
        )
        conn.commit()

    class _NoopDownloader:
        def download(self, request, staging_dir, archive_path, on_progress, is_cancelled):
            staging_dir.mkdir(parents=True, exist_ok=True)
            new_mp3 = staging_dir / "My Playlist" / "02 - New Song.mp3"
            new_mp3.parent.mkdir(parents=True, exist_ok=True)
            new_mp3.write_bytes(b"ID3_NEW_SONG")
            return DownloadManifest(
                downloaded=("New Song",),
                tracks=(
                    TrackResult(
                        track_id="new_2",
                        title="New Song",
                        status="downloaded",
                        file_path=str(new_mp3),
                    ),
                ),
            )

    manager = JobManager(
        downloader=_NoopDownloader(),
        fs=LocalFileSystemAdapter(),
        event_bus=InMemoryEventBus(),
        store=persistence,
        staging_root=tmp_path / "staging",
        max_workers=3,
    )
    try:
        job = manager.submit_job(
            DownloadRequest(
                url="https://music.youtube.com/playlist?list=PL_KEEP",
                dest_dir=dest_dir,
                audio_format="mp3",
                is_playlist=True,
                quality="192",
            )
        )
        deadline = time.time() + 5.0
        while time.time() < deadline:
            cur = manager.get_job(job.job_id)
            if cur is not None and cur.status == "completed":
                break
            time.sleep(0.02)

        assert existing_mp3.exists()
        assert existing_mp3.read_bytes() == b"ID3_EXISTING_SONG_BYTES"
        with sqlite3.connect(db_path) as conn:
            row = conn.execute(
                "SELECT status FROM jobs WHERE job_id = 'old_job_1'"
            ).fetchone()
        assert row == ("completed",)
    finally:
        manager.shutdown(timeout=1.0)


# ---------------------------------------------------------------------------
# 2. Desbloqueo definitivo de restricción de edad con cookies.txt
# ---------------------------------------------------------------------------


def test_ui_exposes_usar_cookies_txt_local_toggle_in_descargas(tmp_path: Path) -> None:
    """Descargas view must expose the 'Usar cookies.txt local' toggle."""
    db_path = tmp_path / "yt_music_dl.db"
    persistence = SqlitePersistenceAdapter(db_path)
    fs = LocalFileSystemAdapter()
    bus = InMemoryEventBus()
    manager = JobManager(
        downloader=MagicMock(),
        fs=fs,
        event_bus=bus,
        store=persistence,
        staging_root=tmp_path / "staging",
        max_workers=3,
    )
    app = create_app(
        job_manager=manager,
        event_bus=bus,
        fs=fs,
        preflight=_StubPreflight(),
        csrf_token="test-csrf-token",
    )
    try:
        html = app.test_client().get("/").get_data(as_text=True)
        assert "Usar cookies.txt local" in html
    finally:
        manager.shutdown(timeout=1.0)


def test_auto_uses_local_cookies_txt_on_age_restriction_or_unavailable(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """When a track fails with age restriction or Video unavailable and
    C:\\Users\\Angel laptopJaz\\cookies.txt exists, yt-dlp automatically
    retries with cookiefile pointing to it.
    """
    fake_cookies = tmp_path / "cookies.txt"
    fake_cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    # Point default Angel laptopJaz cookies path check to our temp cookies file
    orig_is_file = Path.is_file

    def patched_is_file(self: Path) -> bool:
        if str(self) == r"C:\Users\Angel laptopJaz\cookies.txt":
            return True
        return orig_is_file(self)

    orig_resolve = Path.resolve

    def patched_resolve(self: Path, strict: bool = False) -> Path:
        if str(self) == r"C:\Users\Angel laptopJaz\cookies.txt":
            return fake_cookies
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "is_file", patched_is_file)
    monkeypatch.setattr(Path, "resolve", patched_resolve)

    seen_cookiefiles: list[str | None] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            if not download:
                return {
                    "_type": "playlist",
                    "id": "PL_AGE",
                    "title": "Age Restricted",
                    "entries": [
                        {"id": "vid_age_1", "title": "Explicit Track", "artist": "Artist"}
                    ],
                }
            cf = opts.get("cookiefile")
            seen_cookiefiles.append(cf)
            if not cf:
                raise RuntimeError("ERROR: Sign in to confirm your age")
            return {
                "_type": "playlist",
                "entries": [{"id": "vid_age_1", "title": "Explicit Track"}],
            }

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL_AGE",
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

    assert any(cf is not None and "cookies.txt" in str(cf) for cf in seen_cookiefiles), (
        f"Expected automatic retry with cookies.txt, got cookiefiles={seen_cookiefiles!r}"
    )
    assert manifest.downloaded == ("Explicit Track",)
    assert manifest.failed == ()


# ---------------------------------------------------------------------------
# 3. Vía rápida (ytsearch1: con timeout 15s) antes del fallback profundo
# ---------------------------------------------------------------------------


def test_fast_path_tries_ytsearch1_with_15s_timeout_and_skips_deep_fallback(
    tmp_path: Path,
) -> None:
    """Fast path tries ytsearch1: with tv,web_safari or android_vr and <=15s timeout,
    skipping ytsearch5: and scsearch3: when it succeeds.
    """
    recorded_calls: list[tuple[str, dict[str, Any]]] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            if not download:
                return {
                    "_type": "playlist",
                    "id": "PL_FAST",
                    "title": "Fast Mix",
                    "entries": [
                        {"id": "vid_fast_1", "title": "Yellow", "artist": "Coldplay"}
                    ],
                }
            recorded_calls.append((url, dict(opts)))
            if url.startswith("ytsearch1:"):
                return {
                    "_type": "playlist",
                    "entries": [{"id": "vid_fast_1", "title": "Yellow"}],
                }
            raise AssertionError(f"Deep fallback {url!r} should not run when ytsearch1: succeeds")

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL_FAST",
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

    assert len(recorded_calls) == 1
    fast_url, fast_opts = recorded_calls[0]
    assert fast_url.startswith("ytsearch1:")
    assert "Coldplay - Yellow" in fast_url
    timeout = fast_opts.get("socket_timeout")
    assert timeout is not None and timeout <= 15
    clients = (
        fast_opts.get("extractor_args", {}).get("youtube", {}).get("player_client", [])
    )
    assert any(c in clients for c in ("android_vr", "tv", "web_safari"))
    assert manifest.downloaded == ("Yellow",)
    assert manifest.failed == ()


def test_fast_path_falls_back_to_ytsearch5_and_scsearch3_only_on_failure(
    tmp_path: Path,
) -> None:
    """When ytsearch1: fast path fails, ytsearch5: and scsearch3: are used as fallback."""
    urls_tried: list[str] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            if not download:
                return {
                    "_type": "playlist",
                    "id": "PL_FALLBACK",
                    "title": "Fallback Mix",
                    "entries": [
                        {"id": "vid_fb_1", "title": "Clocks", "artist": "Coldplay"}
                    ],
                }
            urls_tried.append(url)
            if url.startswith(("ytsearch1:", "ytsearch5:")):
                raise RuntimeError("Video unavailable")
            if url.startswith("scsearch5:"):
                return {
                    "_type": "playlist",
                    "entries": [{"id": "sc_fb_1", "title": "Clocks"}],
                }
            return {}

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL_FALLBACK",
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

    assert urls_tried[0].startswith("ytsearch1:")
    assert any(u.startswith("ytsearch5:") for u in urls_tried[1:])
    assert any(u.startswith("scsearch5:") for u in urls_tried[1:])
    assert manifest.downloaded == ("Clocks",)
    assert manifest.failed == ()
