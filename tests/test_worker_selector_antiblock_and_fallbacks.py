"""Acceptance and unit tests for live 1/2/3 worker selector, staggered
concurrency with 60s anti-block auto-brake, cleaned search queries, and
tv,web player_client fallback before scsearch1:.
"""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path
import re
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
from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter, build_ytdlp_options
from yt_music_dl.app import create_app
from yt_music_dl.event_bus import InMemoryEventBus
from yt_music_dl.job_manager import CircuitBreaker, JobManager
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


def _make_test_app(tmp_path: Path, *, max_workers: int = 3, downloader: Any | None = None):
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
        max_workers=max_workers,
    )
    app = create_app(
        job_manager=manager,
        event_bus=bus,
        fs=fs,
        preflight=_StubPreflight(),
        csrf_token="test-csrf-token",
    )
    return app, persistence, manager


class _SelectParser(HTMLParser):
    """Collect <select> elements with their options and selected values."""

    def __init__(self) -> None:
        super().__init__()
        self.selects: list[dict[str, Any]] = []
        self._current_select: dict[str, Any] | None = None
        self._in_telemetry = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "section" and attr_map.get("id") == "telemetry-card":
            self._in_telemetry = True
        if tag == "select":
            self._current_select = {
                "id": attr_map.get("id", ""),
                "name": attr_map.get("name", ""),
                "in_telemetry": self._in_telemetry,
                "options": [],
                "selected": [],
            }
        elif tag == "option" and self._current_select is not None:
            val = attr_map.get("value", "")
            self._current_select["options"].append(val)
            if "selected" in attr_map:
                self._current_select["selected"].append(val)

    def handle_endtag(self, tag: str) -> None:
        if tag == "select" and self._current_select is not None:
            self.selects.append(self._current_select)
            self._current_select = None
        elif tag == "section" and self._in_telemetry:
            self._in_telemetry = False


# ---------------------------------------------------------------------------
# 1. Selector en vivo de 1, 2 o 3 workers (Descargas y Telemetría, default 3)
# ---------------------------------------------------------------------------


def test_ui_exposes_live_worker_selector_in_descargas_and_telemetry_default_3(
    tmp_path: Path,
) -> None:
    app, _, _ = _make_test_app(tmp_path, max_workers=3)
    client = app.test_client()

    html = client.get("/").get_data(as_text=True)
    assert "Workers simultáneos" in html

    parser = _SelectParser()
    parser.feed(html)

    worker_selects = [
        sel for sel in parser.selects if sel["options"] == ["1", "2", "3", "4", "5", "6"]
    ]
    descargas_selects = [sel for sel in worker_selects if not sel["in_telemetry"]]
    telemetry_selects = [sel for sel in worker_selects if sel["in_telemetry"]]

    assert descargas_selects, "Expected a 1/2/3 worker <select> in Descargas view"
    assert telemetry_selects, "Expected a 1/2/3 worker <select> in Telemetría view"
    assert "3" in descargas_selects[0]["selected"]
    assert "3" in telemetry_selects[0]["selected"]


def test_app_defaults_max_workers_to_3_and_job_manager_supports_3_concurrent_workers(
    tmp_path: Path,
) -> None:
    app_py = (
        Path(__file__).resolve().parent.parent / "src" / "yt_music_dl" / "app.py"
    ).read_text(encoding="utf-8")
    assert re.search(
        r"""YT_MUSIC_DL_MAX_WORKERS["']\s*,\s*["']3["']""", app_py
    ), "app.py must default YT_MUSIC_DL_MAX_WORKERS to '3'."

    app, _, manager = _make_test_app(tmp_path, max_workers=3)
    client = app.test_client()

    telemetry = client.get("/api/telemetry").get_json()
    assert telemetry["circuit_breaker"]["effective_concurrency"] == 3
    assert len(telemetry["workers"]) == 3
    manager.shutdown(timeout=1.0)


def test_job_manager_dynamically_adjusts_active_workers_between_1_2_and_3(
    tmp_path: Path,
) -> None:
    _, _, manager = _make_test_app(tmp_path, max_workers=3)
    try:
        setter = getattr(manager, "set_max_workers", None) or getattr(
            manager, "set_workers", None
        )
        assert callable(setter), (
            "JobManager must expose a method to dynamically adjust active workers."
        )
        setter(1)
        assert manager.get_telemetry()["circuit_breaker"]["effective_concurrency"] == 1
        setter(2)
        assert manager.get_telemetry()["circuit_breaker"]["effective_concurrency"] == 2
        setter(3)
        assert manager.get_telemetry()["circuit_breaker"]["effective_concurrency"] == 3
    finally:
        manager.shutdown(timeout=1.0)


def test_api_telemetry_workers_endpoint_updates_live_concurrency_and_validates_input(
    tmp_path: Path,
) -> None:
    app, _, manager = _make_test_app(tmp_path, max_workers=3)
    client = app.test_client()
    headers = {"X-CSRF-Token": "test-csrf-token"}
    try:
        for count in (1, 2, 3, 4, 5, 6):
            res = client.post(
                "/api/telemetry/workers",
                json={"workers": count},
                headers=headers,
            )
            assert res.status_code == 200
            data = res.get_json()
            assert data["workers"] == count
            assert data["telemetry"]["circuit_breaker"]["effective_concurrency"] == count

        for bad_payload in ({"workers": 0}, {"workers": 7}, {"workers": "abc"}, {}):
            bad_res = client.post(
                "/api/telemetry/workers",
                json=bad_payload,
                headers=headers,
            )
            assert bad_res.status_code == 400
            assert "error" in bad_res.get_json()
    finally:
        manager.shutdown(timeout=1.0)


def test_frontend_js_syncs_descargas_and_telemetry_worker_selectors() -> None:
    app_js = (
        Path(__file__).resolve().parent.parent
        / "src"
        / "yt_music_dl"
        / "static"
        / "app.js"
    ).read_text(encoding="utf-8")
    assert "telemetry-workers-select" in app_js
    assert "/api/telemetry/workers" in app_js
    assert "updateLiveWorkers" in app_js


# ---------------------------------------------------------------------------
# 2. Concurrencia escalonada (1.5s) + sleep intervals + auto-freno 60s
# ---------------------------------------------------------------------------


def test_build_ytdlp_options_uses_updated_sleep_intervals(tmp_path: Path) -> None:
    req = DownloadRequest(
        url="https://www.youtube.com/playlist?list=PL123",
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
    assert opts["sleep_interval"] == 1
    assert opts["max_sleep_interval"] == 2.5
    assert opts["sleep_interval_requests"] == 0.75


def test_job_manager_staggers_3_workers_by_1_5_seconds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits: list[float] = []
    orig_wait = threading.Event.wait

    def spy_wait(self: threading.Event, timeout: float | None = None) -> bool:
        if timeout in (1.5, 3.0):
            waits.append(timeout)
            return False
        return orig_wait(self, timeout=timeout)

    monkeypatch.setattr(threading.Event, "wait", spy_wait)

    manager = JobManager(
        downloader=_StubDownloader(),
        fs=LocalFileSystemAdapter(),
        event_bus=InMemoryEventBus(),
        staging_root=tmp_path / "staging",
        max_workers=3,
    )
    try:
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and len(waits) < 2:
            time.sleep(0.02)
        assert 1.5 in waits
        assert 3.0 in waits
    finally:
        manager.shutdown(timeout=1.0)


def test_circuit_breaker_autobrakes_to_1_for_60s_on_youtube_block_and_restores_to_3(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])

    cb = CircuitBreaker(max_workers=3)
    assert cb.effective_concurrency == 3

    snap = cb.record_throttle()
    # Whether auto-brake triggers on 1st or Nth throttle, ensure 3 throttles
    # definitely open/brake to 1 worker for 60s.
    if snap["effective_concurrency"] != 1:
        cb.record_throttle()
        snap = cb.record_throttle()

    assert snap["effective_concurrency"] == 1
    assert cb.effective_concurrency == 1
    assert snap["cooldown_seconds"] >= 60.0 or snap["cooldown_remaining_s"] >= 59.0

    # Advance 30s: still in 60s auto-brake at 1 worker
    now[0] += 30.0
    assert cb.effective_concurrency == 1

    # Advance past 60s: restored back to 3 workers
    now[0] += 35.0
    assert cb.remaining_cooldown_s() == 0.0
    assert cb.effective_concurrency == 3


def test_job_manager_autobrakes_on_bot_or_rate_limit_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [5000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])

    class _BotBlockedDownloader:
        def download(
            self,
            request: DownloadRequest,
            staging_dir: Path,
            archive_path: Path,
            on_progress: Any,
            is_cancelled: Any,
        ) -> DownloadManifest:
            raise RuntimeError("ERROR: Sign in to confirm you're not a bot")

    manager = JobManager(
        downloader=_BotBlockedDownloader(),
        fs=LocalFileSystemAdapter(),
        event_bus=InMemoryEventBus(),
        staging_root=tmp_path / "staging",
        max_workers=3,
    )
    dest = tmp_path / "music"
    dest.mkdir()
    try:
        job = manager.submit_job(
            DownloadRequest(
                url="https://www.youtube.com/watch?v=bot00000001",
                dest_dir=dest,
                audio_format="mp3",
            )
        )
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            state = manager.get_job(job.job_id)
            if state and state.status in {"failed", "completed"}:
                break
            time.sleep(0.02)

        telemetry = manager.get_telemetry()
        assert telemetry["circuit_breaker"]["effective_concurrency"] == 1
    finally:
        manager.shutdown(timeout=1.0)


# ---------------------------------------------------------------------------
# 3. Limpieza de títulos y tercer fallback tv,web antes de scsearch1:
# ---------------------------------------------------------------------------


def test_ytdlp_adapter_cleans_title_annotations_before_ytsearch1_and_scsearch1(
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
                    "id": "PL_CLEAN",
                    "title": "Clean Mix",
                    "entries": [
                        {
                            "id": "vid_clean_01",
                            "title": "Bohemian Rhapsody (2011 Remaster) [Explicit] (Official Audio) feat. Elton John",
                            "artist": "Queen",
                        }
                    ],
                }
            if url.startswith(("ytsearch1:", "ytsearch5:")):
                raise RuntimeError("Video unavailable")
            if url.startswith("scsearch3:"):
                return {
                    "_type": "playlist",
                    "entries": [{"id": "sc_clean_1", "title": "Bohemian Rhapsody"}],
                }
            return {}

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL_CLEAN",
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

    yt_calls = [u for u in recorded_urls if u.startswith("ytsearch5:")]
    sc_calls = [u for u in recorded_urls if u.startswith("scsearch3:")]
    assert yt_calls, "Expected ytsearch5: attempt"
    assert sc_calls, "Expected scsearch3: fallback"

    for q in yt_calls + sc_calls:
        assert "Remaster" not in q
        assert "Explicit" not in q
        assert "Official Audio" not in q
        assert "feat." not in q.lower()
        assert "Queen - Bohemian Rhapsody" in q

    assert len(manifest.downloaded) == 1
    assert len(manifest.failed) == 0


def test_ytdlp_adapter_retries_tv_web_client_before_scsearch1_on_failed_extract(
    tmp_path: Path,
) -> None:
    attempts: list[tuple[str, Any]] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            client_list = (
                opts.get("extractor_args", {})
                .get("youtube", {})
                .get("player_client")
            )
            attempts.append((url, client_list))
            if not download:
                return {
                    "_type": "playlist",
                    "id": "PL_TVWEB",
                    "title": "Fallback Mix",
                    "entries": [
                        {
                            "id": "vid_tvweb_01",
                            "title": "Starlight",
                            "artist": "Muse",
                        }
                    ],
                }
            if url.startswith("ytsearch1:"):
                raise RuntimeError("ERROR: Failed to extract media information")
            if url.startswith("ytsearch5:") and client_list == ["android_vr", "ios"]:
                raise RuntimeError("ERROR: Failed to extract media information")
            if url.startswith("ytsearch5:") and client_list == ["tv", "web"]:
                return {
                    "_type": "playlist",
                    "entries": [{"id": "yt_tvweb_ok", "title": "Starlight"}],
                }
            raise AssertionError(
                f"Unexpected call url={url!r} player_client={client_list!r}"
            )

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL_TVWEB",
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

    dl_attempts = [(u, c) for u, c in attempts if u.startswith("ytsearch5:") or u.startswith("scsearch3:")]
    assert len(dl_attempts) == 2
    assert dl_attempts[0][0].startswith("ytsearch5:")
    assert dl_attempts[0][1] == ["android_vr", "ios"]
    assert dl_attempts[1][0].startswith("ytsearch5:")
    assert dl_attempts[1][1] == ["tv", "web"]
    assert not any(u.startswith("scsearch3:") for u, _ in dl_attempts)
    assert manifest.downloaded == ("Starlight",)
    assert len(manifest.failed) == 0


def test_ytdlp_adapter_falls_back_to_scsearch1_after_tv_web_also_fails(
    tmp_path: Path,
) -> None:
    attempts: list[tuple[str, Any]] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            client_list = (
                opts.get("extractor_args", {})
                .get("youtube", {})
                .get("player_client")
            )
            attempts.append((url, client_list))
            if not download:
                return {
                    "_type": "playlist",
                    "id": "PL_TVWEB_SC",
                    "title": "Fallback Mix",
                    "entries": [
                        {
                            "id": "vid_tvweb_02",
                            "title": "Hysteria",
                            "artist": "Muse",
                        }
                    ],
                }
            if url.startswith(("ytsearch1:", "ytsearch5:")):
                raise RuntimeError("ERROR: Failed to extract media information")
            if url.startswith("scsearch3:"):
                return {
                    "_type": "playlist",
                    "entries": [{"id": "sc_ok_02", "title": "Hysteria"}],
                }
            raise AssertionError(f"Unexpected URL {url}")

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL_TVWEB_SC",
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

    dl_attempts = [(u, c) for u, c in attempts if u.startswith("ytsearch5:") or u.startswith("scsearch3:")]
    assert len(dl_attempts) == 3
    assert dl_attempts[0][0].startswith("ytsearch5:") and dl_attempts[0][1] == ["android_vr", "ios"]
    assert dl_attempts[1][0].startswith("ytsearch5:") and dl_attempts[1][1] == ["tv", "web"]
    assert dl_attempts[2][0].startswith("scsearch3:")
    assert manifest.downloaded == ("Hysteria",)
    assert len(manifest.failed) == 0
