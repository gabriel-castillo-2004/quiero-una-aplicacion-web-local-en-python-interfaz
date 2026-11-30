"""SQLite persistence adapter implementing PersistencePort."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, cast
import json
import sqlite3
import threading
import time

from yt_music_dl.models import (
    AudioFormat,
    DownloadManifest,
    DownloadRequest,
    JobState,
    JobStatus,
    ProgressSnapshot,
    TrackResult,
)


class SqlitePersistenceAdapter:
    """Thread-safe SQLite store for job history and downloaded video IDs."""

    def __init__(self, db_path: Path | str) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    request_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    progress_json TEXT,
                    manifest_json TEXT,
                    promoted_files_json TEXT NOT NULL,
                    error TEXT,
                    created_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS downloaded_videos (
                    video_id TEXT PRIMARY KEY,
                    downloaded_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS downloaded_tracks (
                    video_id TEXT NOT NULL,
                    audio_format TEXT NOT NULL DEFAULT '',
                    downloaded_at REAL NOT NULL,
                    PRIMARY KEY (video_id, audio_format)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS playlists (
                    folder_name TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    thumbnail_url TEXT,
                    expected_count INTEGER NOT NULL DEFAULT 0,
                    tracks_json TEXT,
                    dest_dir TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS queue_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    track_index INTEGER NOT NULL DEFAULT 0,
                    video_id TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL DEFAULT '',
                    dest_dir TEXT NOT NULL DEFAULT '',
                    audio_format TEXT NOT NULL DEFAULT 'mp3',
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    t_extract_ms REAL NOT NULL DEFAULT 0,
                    t_download_ms REAL NOT NULL DEFAULT 0,
                    t_ffmpeg_ms REAL NOT NULL DEFAULT 0,
                    total_ms REAL NOT NULL DEFAULT 0,
                    error_category TEXT,
                    error_detail TEXT,
                    failed_stage TEXT NOT NULL DEFAULT '',
                    ytdlp_command TEXT NOT NULL DEFAULT '',
                    latency_state TEXT NOT NULL DEFAULT 'HEALTHY',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(job_id, track_index, video_id)
                )
                """
            )
            existing_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(queue_items)").fetchall()
            }
            if "failed_stage" not in existing_cols:
                conn.execute(
                    "ALTER TABLE queue_items ADD COLUMN failed_stage TEXT NOT NULL DEFAULT ''"
                )
            if "ytdlp_command" not in existing_cols:
                conn.execute(
                    "ALTER TABLE queue_items ADD COLUMN ytdlp_command TEXT NOT NULL DEFAULT ''"
                )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cover_cache (
                    cache_key TEXT PRIMARY KEY,
                    thumbnail_url TEXT NOT NULL,
                    content_type TEXT NOT NULL DEFAULT 'image/jpeg',
                    local_path TEXT,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def save_job(self, job: JobState) -> None:
        """Insert or update a JobState record atomically."""
        request_payload = {
            "url": job.request.url,
            "dest_dir": str(job.request.dest_dir),
            "audio_format": job.request.audio_format,
            "is_playlist": job.request.is_playlist,
            "quality": job.request.quality,
            "selected_tracks": (
                list(job.request.selected_tracks)
                if job.request.selected_tracks is not None
                else None
            ),
            "skip_duplicates": job.request.skip_duplicates,
            "use_brave_cookies": job.request.use_brave_cookies,
            "cookies_file": job.request.cookies_file,
        }
        progress_json = (
            json.dumps(job.progress.to_dict()) if job.progress is not None else None
        )
        manifest_json = (
            json.dumps(job.manifest.to_dict()) if job.manifest is not None else None
        )
        promoted_json = json.dumps([str(p) for p in job.promoted_files])

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, request_json, status, progress_json,
                    manifest_json, promoted_files_json, error, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    request_json = excluded.request_json,
                    status = excluded.status,
                    progress_json = excluded.progress_json,
                    manifest_json = excluded.manifest_json,
                    promoted_files_json = excluded.promoted_files_json,
                    error = excluded.error,
                    created_at = excluded.created_at
                """,
                (
                    job.job_id,
                    json.dumps(request_payload),
                    job.status,
                    progress_json,
                    manifest_json,
                    promoted_json,
                    job.error,
                    job.created_at,
                ),
            )
            conn.commit()

    def load_jobs(self) -> list[JobState]:
        """Load all persisted jobs ordered from oldest to newest."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY created_at ASC"
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def get_job(self, job_id: str) -> JobState | None:
        """Load a single persisted job by ID."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
        return self._row_to_job(row) if row is not None else None

    def record_downloaded_ids(
        self, video_ids: Iterable[str], audio_format: str | None = None
    ) -> None:
        """Record downloaded video IDs (scoped by audio_format) for duplicate skipping."""
        now = time.time()
        fmt = (audio_format or "").strip().lower()
        clean_ids = [vid.strip() for vid in video_ids if vid and vid.strip()]
        if not clean_ids:
            return
        with self._lock, self._connect() as conn:
            conn.executemany(
                """
                INSERT OR IGNORE INTO downloaded_videos (video_id, downloaded_at)
                VALUES (?, ?)
                """,
                [(vid, now) for vid in clean_ids],
            )
            conn.executemany(
                """
                INSERT OR REPLACE INTO downloaded_tracks (video_id, audio_format, downloaded_at)
                VALUES (?, ?, ?)
                """,
                [(vid, fmt, now) for vid in clean_ids],
            )
            conn.commit()

    def get_downloaded_ids(self, audio_format: str | None = None) -> set[str]:
        """Return downloaded video IDs, optionally filtered by audio_format."""
        with self._lock, self._connect() as conn:
            if audio_format is None:
                rows = conn.execute(
                    """
                    SELECT video_id FROM downloaded_tracks
                    UNION
                    SELECT video_id FROM downloaded_videos
                    """
                ).fetchall()
            else:
                fmt = audio_format.strip().lower()
                rows = conn.execute(
                    "SELECT video_id FROM downloaded_tracks WHERE audio_format = ?",
                    (fmt,),
                ).fetchall()
        return {str(row["video_id"]) for row in rows}

    def delete_jobs_by_status(self, statuses: Iterable[str]) -> int:
        """Delete persisted jobs whose status is in statuses. Returns deleted count."""
        clean_statuses = [str(s).strip() for s in statuses if str(s).strip()]
        if not clean_statuses:
            return 0
        placeholders = ",".join("?" for _ in clean_statuses)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                f"DELETE FROM jobs WHERE status IN ({placeholders})",
                clean_statuses,
            )
            conn.commit()
            return int(cur.rowcount or 0)

    def save_playlist(
        self,
        *,
        folder_name: str,
        url: str,
        title: str = "",
        thumbnail_url: str | None = None,
        expected_count: int = 0,
        tracks: list[dict[str, Any]] | None = None,
        dest_dir: str = "",
    ) -> None:
        """Insert or update a playlist's source URL and metadata."""
        clean_folder = (folder_name or "").strip()
        clean_url = (url or "").strip()
        if not clean_folder or not clean_url:
            return
        now = time.time()
        tracks_json = json.dumps(tracks) if tracks is not None else None
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO playlists (
                    folder_name, url, title, thumbnail_url,
                    expected_count, tracks_json, dest_dir, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(folder_name) DO UPDATE SET
                    url = excluded.url,
                    title = CASE WHEN excluded.title != '' THEN excluded.title ELSE playlists.title END,
                    thumbnail_url = COALESCE(excluded.thumbnail_url, playlists.thumbnail_url),
                    expected_count = CASE
                        WHEN excluded.expected_count > 0 THEN excluded.expected_count
                        ELSE playlists.expected_count
                    END,
                    tracks_json = COALESCE(excluded.tracks_json, playlists.tracks_json),
                    dest_dir = CASE WHEN excluded.dest_dir != '' THEN excluded.dest_dir ELSE playlists.dest_dir END,
                    updated_at = excluded.updated_at
                """,
                (
                    clean_folder,
                    clean_url,
                    title or clean_folder,
                    thumbnail_url,
                    max(0, int(expected_count or 0)),
                    tracks_json,
                    dest_dir,
                    now,
                ),
            )
            conn.commit()

    def list_playlists(self) -> list[dict[str, Any]]:
        """Return all saved playlists ordered by most recently updated."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM playlists ORDER BY updated_at DESC"
            ).fetchall()
        return [self._row_to_playlist(row) for row in rows]

    def get_playlist(self, folder_name: str) -> dict[str, Any] | None:
        """Return a single saved playlist record by folder_name."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM playlists WHERE folder_name = ?",
                (folder_name,),
            ).fetchone()
        return self._row_to_playlist(row) if row is not None else None

    @staticmethod
    def _row_to_playlist(row: sqlite3.Row) -> dict[str, Any]:
        tracks: list[dict[str, Any]] = []
        if row["tracks_json"]:
            try:
                parsed = json.loads(row["tracks_json"])
                if isinstance(parsed, list):
                    tracks = [dict(t) for t in parsed if isinstance(t, dict)]
            except Exception:
                tracks = []
        return {
            "folder_name": str(row["folder_name"]),
            "url": str(row["url"]),
            "title": str(row["title"] or row["folder_name"]),
            "thumbnail_url": row["thumbnail_url"],
            "expected_count": int(row["expected_count"] or 0),
            "tracks": tracks,
            "dest_dir": str(row["dest_dir"] or ""),
            "updated_at": float(row["updated_at"]),
        }

    def _row_to_job(self, row: sqlite3.Row) -> JobState:
        req_data: dict[str, Any] = json.loads(row["request_json"])
        selected_raw = req_data.get("selected_tracks")
        selected_tracks = (
            tuple(int(i) for i in selected_raw)
            if isinstance(selected_raw, list)
            else None
        )
        request = DownloadRequest(
            url=str(req_data["url"]),
            dest_dir=Path(str(req_data["dest_dir"])),
            audio_format=cast(AudioFormat, req_data.get("audio_format", "mp3")),
            is_playlist=bool(req_data.get("is_playlist", False)),
            quality=str(req_data.get("quality", "192")),
            selected_tracks=selected_tracks,
            skip_duplicates=bool(req_data.get("skip_duplicates", False)),
            use_brave_cookies=bool(req_data.get("use_brave_cookies", False)),
            cookies_file=req_data.get("cookies_file"),
        )

        progress: ProgressSnapshot | None = None
        if row["progress_json"]:
            p_data = json.loads(row["progress_json"])
            progress = ProgressSnapshot(
                job_id=str(p_data.get("job_id", row["job_id"])),
                status=cast(JobStatus, p_data.get("status", row["status"])),
                progress=float(p_data.get("progress", 0.0)),
                current_track=p_data.get("current_track"),
                thumbnail_url=p_data.get("thumbnail_url"),
                message=str(p_data.get("message", "")),
                downloaded_count=int(p_data.get("downloaded_count", 0)),
                skipped_count=int(p_data.get("skipped_count", 0)),
                failed_count=int(p_data.get("failed_count", 0)),
                error=p_data.get("error"),
            )

        manifest: DownloadManifest | None = None
        if row["manifest_json"]:
            m_data = json.loads(row["manifest_json"])
            tracks = tuple(
                TrackResult(
                    track_id=str(t.get("track_id", "")),
                    title=str(t.get("title", "")),
                    status=t.get("status", "downloaded"),
                    file_path=t.get("file_path"),
                    reason=t.get("reason"),
                )
                for t in m_data.get("tracks", [])
            )
            manifest = DownloadManifest(
                downloaded=tuple(str(x) for x in m_data.get("downloaded", [])),
                skipped_archive=tuple(str(x) for x in m_data.get("skipped_archive", [])),
                failed=tuple(dict(item) for item in m_data.get("failed", [])),
                tracks=tracks,
            )

        promoted_raw = json.loads(row["promoted_files_json"] or "[]")
        promoted_files = tuple(Path(str(p)) for p in promoted_raw)

        return JobState(
            job_id=str(row["job_id"]),
            request=request,
            status=cast(JobStatus, row["status"]),
            progress=progress,
            manifest=manifest,
            promoted_files=promoted_files,
            error=row["error"],
            created_at=float(row["created_at"]),
        )

    def enqueue_items(self, job_id: str, items: list[dict[str, Any]]) -> None:
        """Persist granular queue items immediately upon job submission."""
        if not items:
            return
        now = time.time()
        rows = []
        for idx, item in enumerate(items, start=1):
            t_idx = item.get("track_index")
            if not isinstance(t_idx, int):
                t_idx = idx
            rows.append(
                (
                    job_id,
                    t_idx,
                    str(item.get("video_id") or ""),
                    str(item.get("title") or ""),
                    str(item.get("url") or ""),
                    str(item.get("dest_dir") or ""),
                    str(item.get("audio_format") or "mp3"),
                    str(item.get("status") or "PENDING"),
                    int(item.get("attempts") or 0),
                    float(item.get("t_extract_ms") or 0.0),
                    float(item.get("t_download_ms") or 0.0),
                    float(item.get("t_ffmpeg_ms") or 0.0),
                    float(item.get("total_ms") or 0.0),
                    item.get("error_category"),
                    item.get("error_detail"),
                    str(item.get("latency_state") or "HEALTHY"),
                    now,
                    now,
                )
            )
        with self._lock, self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO queue_items (
                    job_id, track_index, video_id, title, url, dest_dir,
                    audio_format, status, attempts, t_extract_ms, t_download_ms,
                    t_ffmpeg_ms, total_ms, error_category, error_detail,
                    latency_state, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id, track_index, video_id) DO UPDATE SET
                    status = excluded.status,
                    title = CASE WHEN excluded.title != '' THEN excluded.title ELSE queue_items.title END,
                    updated_at = excluded.updated_at
                """,
                rows,
            )
            conn.commit()

    def update_queue_item(
        self,
        job_id: str,
        *,
        track_index: int | None = None,
        video_id: str | None = None,
        status: str | None = None,
        attempts: int | None = None,
        t_extract_ms: float | None = None,
        t_download_ms: float | None = None,
        t_ffmpeg_ms: float | None = None,
        total_ms: float | None = None,
        error_category: str | None = None,
        error_detail: str | None = None,
        failed_stage: str | None = None,
        ytdlp_command: str | None = None,
        latency_state: str | None = None,
    ) -> None:
        """Update status, timings, or error details for queue items of a job."""
        assignments: list[str] = ["updated_at = ?"]
        params: list[Any] = [time.time()]
        field_map = {
            "status": status,
            "attempts": attempts,
            "t_extract_ms": t_extract_ms,
            "t_download_ms": t_download_ms,
            "t_ffmpeg_ms": t_ffmpeg_ms,
            "total_ms": total_ms,
            "error_category": error_category,
            "error_detail": error_detail,
            "failed_stage": failed_stage,
            "ytdlp_command": ytdlp_command,
            "latency_state": latency_state,
        }
        for col, val in field_map.items():
            if val is not None:
                assignments.append(f"{col} = ?")
                params.append(val)

        where_clauses = ["job_id = ?"]
        params.append(job_id)
        if track_index is not None:
            where_clauses.append("track_index = ?")
            params.append(track_index)
        if video_id is not None:
            where_clauses.append("video_id = ?")
            params.append(video_id)

        sql = f"UPDATE queue_items SET {', '.join(assignments)} WHERE {' AND '.join(where_clauses)}"
        with self._lock, self._connect() as conn:
            conn.execute(sql, params)
            conn.commit()

    def list_queue_items(
        self,
        *,
        statuses: Iterable[str] | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Return persisted queue_items ordered by most recently updated."""
        params: list[Any] = []
        where = ""
        if statuses:
            clean = [str(s).strip() for s in statuses if str(s).strip()]
            if clean:
                placeholders = ",".join("?" for _ in clean)
                where = f"WHERE status IN ({placeholders})"
                params.extend(clean)
        params.append(max(1, int(limit)))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM queue_items {where} ORDER BY updated_at DESC, id ASC LIMIT ?",
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def list_quarantined_items(self) -> list[dict[str, Any]]:
        """Return all queue_items currently in QUARANTINE status."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM queue_items WHERE status = 'QUARANTINE' ORDER BY id ASC"
            ).fetchall()
        return [dict(row) for row in rows]

    def reset_quarantined_to_pending(self) -> list[dict[str, Any]]:
        """Reset all QUARANTINE and FAILED queue_items back to PENDING and return the affected rows."""
        now = time.time()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM queue_items WHERE status IN ('QUARANTINE', 'FAILED') ORDER BY id ASC"
            ).fetchall()
            if not rows:
                return []
            conn.execute(
                """
                UPDATE queue_items
                SET status = 'PENDING',
                    error_category = NULL,
                    error_detail = NULL,
                    latency_state = 'HEALTHY',
                    updated_at = ?
                WHERE status IN ('QUARANTINE', 'FAILED')
                """,
                (now,),
            )
            conn.commit()
        return [dict(row) for row in rows]

    def clear_non_completed_queue(self) -> int:
        """Delete all non-completed queue_items and jobs while preserving completed tracks."""
        with self._lock, self._connect() as conn:
            cur_items = conn.execute(
                """
                DELETE FROM queue_items
                WHERE UPPER(COALESCE(status, '')) NOT IN ('COMPLETED', 'DOWNLOADED')
                """
            )
            conn.execute(
                """
                DELETE FROM jobs
                WHERE UPPER(COALESCE(status, '')) NOT IN ('COMPLETED', 'DOWNLOADED')
                """
            )
            conn.commit()
            return int(cur_items.rowcount or 0)

    def get_telemetry_summary(self) -> dict[str, Any]:
        """Compute aggregate track timings, success rate, quarantine count, and failure causes."""
        with self._lock, self._connect() as conn:
            agg = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_count,
                    SUM(CASE WHEN status = 'COMPLETED' THEN 1 ELSE 0 END) AS completed_count,
                    SUM(CASE WHEN status = 'QUARANTINE' THEN 1 ELSE 0 END) AS quarantine_count,
                    SUM(CASE WHEN status IN ('PENDING', 'EXTRACTING', 'DOWNLOADING', 'POSTPROCESSING') THEN 1 ELSE 0 END) AS pending_count,
                    AVG(CASE WHEN status = 'COMPLETED' AND total_ms > 0 THEN total_ms END) AS avg_track_ms,
                    AVG(CASE WHEN status = 'COMPLETED' AND t_extract_ms > 0 THEN t_extract_ms END) AS avg_extract_ms,
                    AVG(CASE WHEN status = 'COMPLETED' AND t_download_ms > 0 THEN t_download_ms END) AS avg_download_ms,
                    AVG(CASE WHEN status = 'COMPLETED' AND t_ffmpeg_ms > 0 THEN t_ffmpeg_ms END) AS avg_ffmpeg_ms,
                    MIN(CASE WHEN status = 'COMPLETED' THEN created_at END) AS first_ts,
                    MAX(CASE WHEN status = 'COMPLETED' THEN updated_at END) AS last_ts
                FROM queue_items
                """
            ).fetchone()

            cause_rows = conn.execute(
                """
                SELECT
                    COALESCE(error_category, 'UNKNOWN') AS category,
                    COUNT(*) AS count,
                    MAX(error_detail) AS last_detail
                FROM queue_items
                WHERE error_category IS NOT NULL AND error_category != ''
                GROUP BY error_category
                ORDER BY count DESC
                """
            ).fetchall()

            failed_rows = conn.execute(
                """
                SELECT
                    job_id,
                    track_index,
                    video_id,
                    title,
                    url,
                    dest_dir,
                    audio_format,
                    status,
                    error_category,
                    error_detail,
                    failed_stage,
                    ytdlp_command,
                    updated_at
                FROM queue_items
                WHERE status IN ('QUARANTINE', 'FAILED')
                   OR (error_detail IS NOT NULL AND error_detail != '')
                ORDER BY updated_at DESC, id DESC
                LIMIT 50
                """
            ).fetchall()

        completed_count = int((agg["completed_count"] or 0) if agg else 0)
        quarantine_count = int((agg["quarantine_count"] or 0) if agg else 0)
        pending_count = int((agg["pending_count"] or 0) if agg else 0)
        avg_track_ms = float((agg["avg_track_ms"] or 0.0) if agg else 0.0)
        avg_extract_ms = float((agg["avg_extract_ms"] or 0.0) if agg else 0.0)
        avg_download_ms = float((agg["avg_download_ms"] or 0.0) if agg else 0.0)
        avg_ffmpeg_ms = float((agg["avg_ffmpeg_ms"] or 0.0) if agg else 0.0)

        finished_total = completed_count + quarantine_count
        success_rate = (
            round((completed_count / finished_total) * 100.0, 1)
            if finished_total > 0
            else 100.0
        )

        tracks_per_min = 0.0
        if completed_count > 0 and avg_track_ms > 0:
            tracks_per_min = round(60000.0 / avg_track_ms, 2)

        failure_causes = [
            {
                "category": str(r["category"]),
                "count": int(r["count"]),
                "last_detail": str(r["last_detail"] or ""),
            }
            for r in cause_rows
        ]
        failed_tracks: list[dict[str, Any]] = []
        for r in failed_rows:
            detail_str = str(r["error_detail"] or "")
            cat_str = str(r["error_category"] or "UNKNOWN")
            raw_stage = str(r["failed_stage"] or "").strip()
            if not raw_stage:
                lower_det = detail_str.lower()
                if cat_str == "FFMPEG_ERROR" or "ffmpeg" in lower_det or "ffprobe" in lower_det:
                    raw_stage = "FFmpeg"
                elif "soundcloud" in lower_det or "scsearch" in lower_det:
                    raw_stage = "SoundCloud"
                elif "cookie" in lower_det:
                    raw_stage = "YT+Cookies"
                else:
                    raw_stage = "YT"
            url_str = str(r["url"] or "")
            title_str = str(r["title"] or "") or url_str or str(r["video_id"] or "Pista desconocida")
            fmt_str = str(r["audio_format"] or "mp3")
            cmd_str = str(r["ytdlp_command"] or "").strip()
            if not cmd_str:
                target_arg = url_str or title_str
                cmd_str = f'yt-dlp -f "bestaudio/best" -x --audio-format {fmt_str} "{target_arg}"'
            failed_tracks.append(
                {
                    "job_id": str(r["job_id"] or ""),
                    "track_index": int(r["track_index"] or 0),
                    "video_id": str(r["video_id"] or ""),
                    "title": title_str,
                    "query": title_str,
                    "url": url_str,
                    "dest_dir": str(r["dest_dir"] or ""),
                    "audio_format": fmt_str,
                    "status": str(r["status"] or "QUARANTINE"),
                    "error_category": cat_str,
                    "failed_stage": raw_stage,
                    "error_detail": detail_str,
                    "ytdlp_command": cmd_str,
                    "updated_at": float(r["updated_at"] or 0.0),
                }
            )
        return {
            "avg_track_ms": round(avg_track_ms, 1),
            "avg_extract_ms": round(avg_extract_ms, 1),
            "avg_download_ms": round(avg_download_ms, 1),
            "avg_ffmpeg_ms": round(avg_ffmpeg_ms, 1),
            "tracks_per_min": tracks_per_min,
            "success_rate": success_rate,
            "quarantine_count": quarantine_count,
            "completed_count": completed_count,
            "pending_count": pending_count,
            "failure_causes": failure_causes,
            "failed_tracks": failed_tracks,
        }

    def get_cached_cover(self, cache_key: str) -> dict[str, Any] | None:
        """Return cached cover metadata if present."""
        if not cache_key:
            return None
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM cover_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        return dict(row) if row is not None else None

    def save_cached_cover(
        self,
        *,
        cache_key: str,
        thumbnail_url: str,
        local_path: str | None = None,
        content_type: str = "image/jpeg",
    ) -> None:
        """Persist cover cache entry keyed by URL/album."""
        if not cache_key or not thumbnail_url:
            return
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO cover_cache (cache_key, thumbnail_url, content_type, local_path, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    thumbnail_url = excluded.thumbnail_url,
                    content_type = excluded.content_type,
                    local_path = COALESCE(excluded.local_path, cover_cache.local_path),
                    updated_at = excluded.updated_at
                """,
                (cache_key, thumbnail_url, content_type, local_path, time.time()),
            )
            conn.commit()
