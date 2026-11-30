"""Tests for ytsearch5/scsearch5 without playlist_end, cookies.txt fallback,
Biblioteca quarantine separation, default 2 workers, and background yt-dlp auto-update.
"""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys
import threading
from typing import Any
from unittest.mock import MagicMock

import pytest

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

import yt_music_dl.adapters.ytdlp_adapter as ytdlp_adapter_mod
from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter
import yt_music_dl.app as app_mod
from yt_music_dl.models import DownloadRequest


# ---------------------------------------------------------------------------
# 1. No playlistend / playlist_end in ytsearch5 and scsearch5
# ---------------------------------------------------------------------------


def test_ytsearch5_and_scsearch5_omit_playlist_end(tmp_path: Path) -> None:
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
                    "id": "PL_NO_PE",
                    "title": "Test Mix",
                    "entries": [
                        {"id": "v1", "title": "Track One", "artist": "Artist A"}
                    ],
                }
            if url.startswith("ytsearch"):
                return {"_type": "playlist", "entries": [None, None, None, None, None]}
            if url.startswith("scsearch5:"):
                return {
                    "_type": "playlist",
                    "entries": [{"id": "sc_1", "title": "Track One"}],
                }
            raise AssertionError(f"Unexpected URL: {url}")

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL_NO_PE",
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
    assert yt_calls, "Expected ytsearch5: call"
    assert sc_calls, "Expected scsearch5: fallback call"

    for _, opts in yt_calls:
        assert "playlistend" not in opts and "playlist_end" not in opts
        assert opts.get("ignoreerrors") is True
        assert opts.get("max_downloads") == 1
        assert opts.get("match_filter") is not None

    for sc_url, sc_opts in sc_calls:
        assert sc_url == "scsearch5:Artist A - Track One"
        assert "playlistend" not in sc_opts and "playlist_end" not in sc_opts
        assert sc_opts.get("ignoreerrors") is True
        assert sc_opts.get("max_downloads") == 1

    assert manifest.downloaded == ("Track One",)
    assert manifest.failed == ()


# ---------------------------------------------------------------------------
# 2. Automatic cookies.txt fallback with default yt-dlp clients
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "error_message",
    [
        "ERROR: Failed to extract media information",
        "ERROR: Sign in to confirm your age. This video may be inappropriate for some users.",
        "ERROR: Video unavailable",
    ],
)
def test_cookies_txt_fallback_runs_with_default_clients_on_extraction_error(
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

    attempts: list[tuple[str, str | None, Any]] = []

    def fake_factory(opts: dict[str, Any]) -> Any:
        mock_ydl = MagicMock()
        mock_ydl.__enter__.return_value = mock_ydl
        mock_ydl.__exit__.return_value = False

        def fake_extract(url: str, download: bool = True) -> dict[str, Any]:
            if not download:
                return {
                    "_type": "playlist",
                    "id": "PL_COOKIES",
                    "title": "Cookies Mix",
                    "entries": [
                        {
                            "id": "vid_cookie_1",
                            "title": "Restricted Song",
                            "artist": "Some Artist",
                        }
                    ],
                }
            cookiefile = opts.get("cookiefile")
            player_client = (
                opts.get("extractor_args", {})
                .get("youtube", {})
                .get("player_client")
            )
            attempts.append((url, cookiefile, player_client))

            if cookiefile == expected_cookies:
                return {
                    "_type": "playlist",
                    "entries": [{"id": "yt_cookie_ok", "title": "Restricted Song"}],
                }
            raise RuntimeError(error_message)

        mock_ydl.extract_info.side_effect = fake_extract
        return mock_ydl

    adapter = YtDlpAdapter(ydl_factory=fake_factory)
    req = DownloadRequest(
        url="https://music.youtube.com/playlist?list=PL_COOKIES",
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

    cookie_attempts = [
        (u, c, pc) for u, c, pc in attempts if c == expected_cookies and u.startswith("ytsearch")
    ]
    assert cookie_attempts, f"Expected cookies.txt fallback attempt for error: {error_message}"
    # Default yt-dlp clients means no forced player_client override
    assert any(pc is None for _, _, pc in cookie_attempts), (
        f"Expected cookies.txt attempt to use default yt-dlp clients, got player_client={cookie_attempts}"
    )
    assert manifest.downloaded == ("Restricted Song",)
    assert manifest.failed == ()


# ---------------------------------------------------------------------------
# 3. Biblioteca queue excludes QUARANTINE from pending banner & default 2 workers
# ---------------------------------------------------------------------------


def test_biblioteca_excludes_quarantine_from_pending_count_and_shows_separate_label() -> None:
    app_js = (
        Path(__file__).resolve().parent.parent
        / "src"
        / "yt_music_dl"
        / "static"
        / "app.js"
    ).read_text(encoding="utf-8")

    fn_match = re.search(
        r"function renderLibraryQueue\(queueItems\)\s*\{(?P<body>[\s\S]*?)\n\}",
        app_js,
    )
    assert fn_match is not None, "renderLibraryQueue must exist in app.js"
    body = fn_match.group("body")

    assert "QUARANTINE" in body, "renderLibraryQueue must handle QUARANTINE items explicitly"
    assert "pistas pendientes en cola" in body
    assert "pistas en cuarentena" in body or "pista en cuarentena" in body
    # Ensure QUARANTINE is filtered out of pending count rather than counting all non-COMPLETED
    assert re.search(r"!==\s*['\"]QUARANTINE['\"]", body) or re.search(
        r"===\s*['\"]QUARANTINE['\"]", body
    ), "renderLibraryQueue must separate QUARANTINE from pending queue count"


def test_default_workers_is_2_in_html_and_app_py() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    index_html = (repo_root / "src" / "yt_music_dl" / "templates" / "index.html").read_text(
        encoding="utf-8"
    )
    app_py = (repo_root / "src" / "yt_music_dl" / "app.py").read_text(encoding="utf-8")

    assert re.search(
        r"""YT_MUSIC_DL_MAX_WORKERS["']\s*,\s*["']2["']""", app_py
    ), "app.py must default YT_MUSIC_DL_MAX_WORKERS to '2'"

    assert re.search(
        r'<select id="concurrency-select"[\s\S]*?<option value="2" selected>',
        index_html,
    ), "concurrency-select must default to 2 selected"
    assert re.search(
        r'<select id="telemetry-workers-select"[\s\S]*?<option value="2" selected>',
        index_html,
    ), "telemetry-workers-select must default to 2 selected"


# ---------------------------------------------------------------------------
# 4. Auto-update yt-dlp in background on server startup
# ---------------------------------------------------------------------------


def test_server_startup_triggers_background_ytdlp_pip_upgrade(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("YT_MUSIC_DL_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "8081")

    pip_commands: list[list[str]] = []
    serve_called = threading.Event()

    class _FakePopen:
        def __init__(self, cmd: list[str], *args: Any, **kwargs: Any) -> None:
            pip_commands.append(list(cmd))

        def poll(self) -> None:
            return None

    def _fake_run(cmd: list[str], *args: Any, **kwargs: Any) -> MagicMock:
        pip_commands.append(list(cmd))
        return MagicMock(returncode=0)

    monkeypatch.setattr(subprocess, "Popen", _FakePopen)
    monkeypatch.setattr(subprocess, "run", _fake_run)

    fake_waitress = MagicMock()
    fake_waitress.serve.side_effect = lambda app, host, port: serve_called.set()
    monkeypatch.setitem(sys.modules, "waitress", fake_waitress)

    app_mod.main()

    assert serve_called.is_set(), "waitress.serve must be called without blocking"
    # Give a daemon thread (if used) a brief moment to invoke subprocess
    deadline = threading.Event()
    if not pip_commands:
        deadline.wait(0.2)

    assert any(
        cmd[:5] == [sys.executable, "-m", "pip", "install", "-U"] and "yt-dlp" in cmd
        for cmd in pip_commands
    ), f"Expected background 'python -m pip install -U yt-dlp' on startup, got: {pip_commands}"
