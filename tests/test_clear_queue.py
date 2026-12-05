"""Acceptance and integration tests for the 'Vaciar cola' feature (POST /api/queue/clear).

Verifies:
1. UI placement of the secondary 'Vaciar cola' button in Biblioteca, Descargas,
   and Telemetría, plus the confirmation prompt and immediate counter/banner reset
   in static/app.js.
2. Security enforcement (CSRF token and same-origin checks) on POST /api/queue/clear.
3. Safe backend clearing: stops/clears pending/retrying jobs in memory so workers
   return to 'idle', deletes only non-completed rows from SQLite, and preserves
   completed records and existing .mp3 files on disk.
4. Immediate telemetry counter reset (quarantine_count=0, pending_count=0) and
   readiness to run a fresh playlist job afterwards.
"""

from __future__ import annotations

import re
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.sqlite_adapter import SqlitePersistenceAdapter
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
    def __init__(self, gate: threading.Event | None = None) -> None:
        self.gate = gate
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
        if self.gate is not None:
            while not self.gate.is_set():
                if is_cancelled():
                    raise InterruptedError("cancelled")
                time.sleep(0.02)
        if is_cancelled():
            raise InterruptedError("cancelled")

        staging_dir.mkdir(parents=True, exist_ok=True)
        out_file = staging_dir / "01 - Fresh Track.mp3"
        out_file.write_bytes(b"ID3" + b"\x00" * 64)
        on_progress(
            ProgressSnapshot(
                job_id="stub",
                status="completed",
                progress=100.0,
                current_track="Fresh Track",
                message="Completado",
                downloaded_count=1,
            )
        )
        return DownloadManifest(
            downloaded=("vid_fresh",),
            tracks=(
                TrackResult(
                    track_id="vid_fresh",
                    title="Fresh Track",
                    status="downloaded",
                    file_path=str(out_file),
                ),
            ),
        )


def _make_test_app(
    tmp_path: Path,
    downloader: Any | None = None,
    max_workers: int = 2,
):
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
    return app, persistence, manager, db_path


def test_ui_has_vaciar_cola_buttons_in_library_downloads_and_telemetry(tmp_path: Path) -> None:
    app, _, manager, _ = _make_test_app(tmp_path)
    try:
        client = app.test_client()
        resp = client.get("/")
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)

        # 1. Biblioteca: banner de pistas pendientes en cola (junto a Mostrar/Ocultar)
        lib_match = re.search(
            r'id="library-queue-section".*?id="library-queue-list"',
            html,
            re.DOTALL,
        )
        assert lib_match is not None, "Missing #library-queue-section in Biblioteca"
        assert "Vaciar cola" in lib_match.group(0), (
            "Missing 'Vaciar cola' button inside #library-queue-section"
        )

        # 2. Descargas: cabecera de la cola en Descargas
        dl_match = re.search(
            r'id="progress-card".*?id="live-track-queue"',
            html,
            re.DOTALL,
        )
        assert dl_match is not None, "Missing #progress-card queue section in Descargas"
        assert "Vaciar cola" in dl_match.group(0), (
            "Missing 'Vaciar cola' button in Descargas queue header"
        )

        # 3. Telemetría: cabecera o sección de Telemetría
        tel_match = re.search(
            r'id="telemetry-card".*?id="worker-live-log"',
            html,
            re.DOTALL,
        )
        assert tel_match is not None, "Missing #telemetry-card section"
        assert "Vaciar cola" in tel_match.group(0), (
            "Missing 'Vaciar cola' button in Telemetría"
        )

        # Should appear at least 3 times with secondary button styling
        assert len(re.findall(r"Vaciar cola", html)) >= 3

        js_resp = client.get("/static/app.js")
        assert js_resp.status_code == 200
        js = js_resp.get_data(as_text=True)
        assert "¿Vaciar todas las pistas pendientes y en cuarentena?" in js
        assert "/api/queue/clear" in js
    finally:
        manager.shutdown()


def test_clear_queue_endpoint_enforces_csrf_and_same_origin(tmp_path: Path) -> None:
    app, _, manager, _ = _make_test_app(tmp_path)
    try:
        client = app.test_client()

        no_csrf = client.post("/api/queue/clear", json={})
        assert no_csrf.status_code == 403

        cross_origin = client.post(
            "/api/queue/clear",
            json={},
            headers={
                "X-CSRF-Token": "test-csrf-token",
                "Origin": "http://evil.example",
            },
        )
        assert cross_origin.status_code == 403

        valid = client.post(
            "/api/queue/clear",
            json={},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        assert valid.status_code == 200
    finally:
        manager.shutdown()


def test_clear_queue_preserves_completed_db_records_and_mp3_files(tmp_path: Path) -> None:
    app, _, manager, db_path = _make_test_app(tmp_path)
    try:
        music_dir = tmp_path / "music"
        playlist_dir = music_dir / "Mi Playlist"
        playlist_dir.mkdir(parents=True, exist_ok=True)
        mp3_root = music_dir / "01 - Completed Song.mp3"
        mp3_pl = playlist_dir / "02 - Saved Song.mp3"
        mp3_root.write_bytes(b"ID3-COMPLETED-ROOT")
        mp3_pl.write_bytes(b"ID3-COMPLETED-PLAYLIST")

        now = time.time()
        with sqlite3.connect(str(db_path)) as conn:
            # Completed track records that MUST be preserved
            conn.execute(
                "INSERT INTO downloaded_videos (video_id, downloaded_at) VALUES (?, ?)",
                ("vid_done_1", now),
            )
            conn.execute(
                "INSERT INTO downloaded_tracks (video_id, audio_format, downloaded_at) VALUES (?, ?, ?)",
                ("vid_done_1", "mp3", now),
            )
            conn.execute(
                """
                INSERT INTO queue_items (
                    job_id, track_index, video_id, title, url, dest_dir,
                    audio_format, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "job_done",
                    1,
                    "vid_done_1",
                    "Completed Song",
                    "https://www.youtube.com/watch?v=vid_done_1",
                    str(music_dir),
                    "mp3",
                    "COMPLETED",
                    now,
                    now,
                ),
            )
            # Non-completed queue_items across all pending/error/quarantine states
            non_completed_statuses = [
                "PENDING",
                "QUEUED",
                "DOWNLOADING",
                "RETRYING",
                "ERROR",
                "FAILED",
                "QUARANTINE",
            ]
            for idx, st in enumerate(non_completed_statuses, start=2):
                conn.execute(
                    """
                    INSERT INTO queue_items (
                        job_id, track_index, video_id, title, url, dest_dir,
                        audio_format, status, error_category, error_detail,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"job_{st.lower()}",
                        idx,
                        f"vid_{idx}",
                        f"Track {st}",
                        f"https://www.youtube.com/watch?v=vid_{idx}",
                        str(music_dir),
                        "mp3",
                        st,
                        "NETWORK" if st in {"ERROR", "FAILED", "QUARANTINE"} else None,
                        "Simulated error" if st in {"ERROR", "FAILED", "QUARANTINE"} else None,
                        now,
                        now,
                    ),
                )
            conn.commit()

        client = app.test_client()
        resp = client.post(
            "/api/queue/clear",
            json={},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        assert resp.status_code == 200

        # Verify SQLite state
        with sqlite3.connect(str(db_path)) as conn:
            remaining_statuses = [
                row[0]
                for row in conn.execute("SELECT status FROM queue_items").fetchall()
            ]
            assert remaining_statuses == ["COMPLETED"]

            dv_count = conn.execute(
                "SELECT COUNT(*) FROM downloaded_videos WHERE video_id = 'vid_done_1'"
            ).fetchone()[0]
            dt_count = conn.execute(
                "SELECT COUNT(*) FROM downloaded_tracks WHERE video_id = 'vid_done_1'"
            ).fetchone()[0]
            assert dv_count == 1
            assert dt_count == 1

        # Verify MP3 files on disk are completely untouched
        assert mp3_root.is_file() and mp3_root.read_bytes() == b"ID3-COMPLETED-ROOT"
        assert mp3_pl.is_file() and mp3_pl.read_bytes() == b"ID3-COMPLETED-PLAYLIST"

        # Verify telemetry counters are immediately reset
        tel_resp = client.get("/api/telemetry")
        assert tel_resp.status_code == 200
        tel = tel_resp.get_json()
        assert tel["quarantine_count"] == 0
        assert tel["pending_count"] == 0
    finally:
        manager.shutdown()


def test_clear_queue_stops_pending_jobs_returns_workers_to_idle_and_allows_fresh_playlist(
    tmp_path: Path,
) -> None:
    gate = threading.Event()
    dl = _StubDownloader(gate=gate)
    app, _, manager, _ = _make_test_app(tmp_path, downloader=dl, max_workers=2)
    try:
        client = app.test_client()
        dest_dir = tmp_path / "downloads"
        dest_dir.mkdir(parents=True, exist_ok=True)

        # Submit two jobs while the downloader is blocked on `gate`
        for idx in (1, 2):
            r = client.post(
                "/api/jobs",
                json={
                    "url": f"https://www.youtube.com/watch?v=dQw4w9WgXc{idx}",
                    "format": "mp3",
                    "quality": "192",
                    "dest_dir": str(dest_dir),
                },
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
            assert r.status_code == 201

        # Give worker a moment to pick up the job
        time.sleep(0.1)

        clear_resp = client.post(
            "/api/queue/clear",
            json={},
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        assert clear_resp.status_code == 200

        # Workers should return to idle promptly
        deadline = time.monotonic() + 3.0
        workers_idle = False
        while time.monotonic() < deadline:
            tel = client.get("/api/telemetry").get_json()
            workers = tel.get("workers") or []
            if workers and all(w.get("status") == "idle" for w in workers):
                workers_idle = True
                break
            time.sleep(0.05)
        assert workers_idle, "Workers did not return to 'idle' after /api/queue/clear"

        # Unblock gate and submit a fresh playlist from scratch
        gate.set()
        fresh_resp = client.post(
            "/api/jobs",
            json={
                "url": "https://www.youtube.com/playlist?list=PLfresh12345",
                "format": "mp3",
                "quality": "192",
                "dest_dir": str(dest_dir),
            },
            headers={"X-CSRF-Token": "test-csrf-token"},
        )
        assert fresh_resp.status_code == 201
        fresh_job_id = fresh_resp.get_json()["job_id"]

        deadline = time.monotonic() + 5.0
        final_status = None
        while time.monotonic() < deadline:
            job = manager.get_job(fresh_job_id)
            if job is not None and job.status in {"completed", "failed", "cancelled"}:
                final_status = job.status
                break
            time.sleep(0.05)
        assert final_status == "completed"
    finally:
        gate.set()
        manager.shutdown()
