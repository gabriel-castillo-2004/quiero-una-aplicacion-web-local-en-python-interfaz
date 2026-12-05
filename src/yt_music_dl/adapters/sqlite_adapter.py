"""SQLite persistence adapter implementing PersistencePort."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any, cast

from yt_music_dl.models import (
    AudioFormat,
    DownloadManifest,
    DownloadRequest,
    JobState,
    JobStatus,
    ProgressSnapshot,
    TrackResult,
)

_SCHEMA_DDL: tuple[str, ...] = (
    "CREATE TABLE IF NOT EXISTS jobs (job_id TEXT PRIMARY KEY, request_json TEXT NOT NULL, status TEXT NOT NULL, progress_json TEXT, manifest_json TEXT, promoted_files_json TEXT NOT NULL, error TEXT, created_at REAL NOT NULL)",
    "CREATE TABLE IF NOT EXISTS downloaded_videos (video_id TEXT PRIMARY KEY, downloaded_at REAL NOT NULL)",
    "CREATE TABLE IF NOT EXISTS downloaded_tracks (video_id TEXT NOT NULL, audio_format TEXT NOT NULL DEFAULT '', downloaded_at REAL NOT NULL, PRIMARY KEY (video_id, audio_format))",
    "CREATE TABLE IF NOT EXISTS playlists (folder_name TEXT PRIMARY KEY, url TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', thumbnail_url TEXT, expected_count INTEGER NOT NULL DEFAULT 0, tracks_json TEXT, dest_dir TEXT NOT NULL DEFAULT '', updated_at REAL NOT NULL)",
    "CREATE TABLE IF NOT EXISTS queue_items (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, track_index INTEGER NOT NULL DEFAULT 0, video_id TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '', dest_dir TEXT NOT NULL DEFAULT '', audio_format TEXT NOT NULL DEFAULT 'mp3', status TEXT NOT NULL DEFAULT 'PENDING', attempts INTEGER NOT NULL DEFAULT 0, t_extract_ms REAL NOT NULL DEFAULT 0, t_download_ms REAL NOT NULL DEFAULT 0, t_ffmpeg_ms REAL NOT NULL DEFAULT 0, total_ms REAL NOT NULL DEFAULT 0, error_category TEXT, error_detail TEXT, failed_stage TEXT NOT NULL DEFAULT '', ytdlp_command TEXT NOT NULL DEFAULT '', latency_state TEXT NOT NULL DEFAULT 'HEALTHY', created_at REAL NOT NULL, updated_at REAL NOT NULL, UNIQUE(job_id, track_index, video_id))",
    "CREATE TABLE IF NOT EXISTS cover_cache (cache_key TEXT PRIMARY KEY, thumbnail_url TEXT NOT NULL, content_type TEXT NOT NULL DEFAULT 'image/jpeg', local_path TEXT, updated_at REAL NOT NULL)",
)


def _ensure_queue_items_columns(conn: sqlite3.Connection) -> None:
    """Apply additive column migrations on queue_items for older databases."""
    existing_cols = {
        str(r["name"]) for r in conn.execute("PRAGMA table_info(queue_items)").fetchall()
    }
    if "failed_stage" not in existing_cols:
        conn.execute("ALTER TABLE queue_items ADD COLUMN failed_stage TEXT NOT NULL DEFAULT ''")
    if "ytdlp_command" not in existing_cols:
        conn.execute("ALTER TABLE queue_items ADD COLUMN ytdlp_command TEXT NOT NULL DEFAULT ''")


def _infer_failed_stage(detail: str, cat: str, raw_stage: str) -> str:
    """Infer a concise failure stage label when none was explicitly recorded."""
    if raw_stage:
        return raw_stage
    low = detail.lower()
    if cat == "FFMPEG_ERROR" or "ffmpeg" in low or "ffprobe" in low:
        return "FFmpeg"
    return "SoundCloud" if ("soundcloud" in low or "scsearch" in low) else ("YT+Cookies" if "cookie" in low else "YT")


def _format_failed_track_row(row: sqlite3.Row) -> dict[str, Any]:
    """Convert a failed queue_items row into the telemetry API payload shape."""
    detail, cat = str(row["error_detail"] or ""), str(row["error_category"] or "UNKNOWN")
    url, fmt = str(row["url"] or ""), str(row["audio_format"] or "mp3")
    title = str(row["title"] or "") or url or str(row["video_id"] or "Pista desconocida")
    cmd = str(row["ytdlp_command"] or "").strip() or f'yt-dlp -f "bestaudio/best" -x --audio-format {fmt} "{url or title}"'
    return {
        "job_id": str(row["job_id"] or ""), "track_index": int(row["track_index"] or 0),
        "video_id": str(row["video_id"] or ""), "title": title, "query": title, "url": url,
        "dest_dir": str(row["dest_dir"] or ""), "audio_format": fmt, "status": str(row["status"] or "QUARANTINE"),
        "error_category": cat, "failed_stage": _infer_failed_stage(detail, cat, str(row["failed_stage"] or "").strip()),
        "error_detail": detail, "ytdlp_command": cmd, "updated_at": float(row["updated_at"] or 0.0),
    }


def _query_telemetry_rows(conn: sqlite3.Connection) -> tuple[sqlite3.Row | None, list[sqlite3.Row], list[sqlite3.Row]]:
    """Fetch aggregate metrics, failure causes, and recent failed tracks."""
    agg = conn.execute(
        "SELECT COUNT(*) AS total_count, SUM(CASE WHEN status='COMPLETED' THEN 1 ELSE 0 END) AS completed_count,"
        " SUM(CASE WHEN status IN ('QUARANTINE','FAILED') THEN 1 ELSE 0 END) AS quarantine_count,"
        " SUM(CASE WHEN status IN ('PENDING','EXTRACTING','DOWNLOADING','POSTPROCESSING') THEN 1 ELSE 0 END) AS pending_count,"
        " AVG(CASE WHEN status='COMPLETED' AND total_ms>0 THEN total_ms END) AS avg_track_ms,"
        " AVG(CASE WHEN status='COMPLETED' AND t_extract_ms>0 THEN t_extract_ms END) AS avg_extract_ms,"
        " AVG(CASE WHEN status='COMPLETED' AND t_download_ms>0 THEN t_download_ms END) AS avg_download_ms,"
        " AVG(CASE WHEN status='COMPLETED' AND t_ffmpeg_ms>0 THEN t_ffmpeg_ms END) AS avg_ffmpeg_ms FROM queue_items"
    ).fetchone()
    causes = conn.execute("SELECT COALESCE(error_category,'UNKNOWN') AS category, COUNT(*) AS count, MAX(error_detail) AS last_detail FROM queue_items WHERE status IN ('QUARANTINE','FAILED') AND error_category IS NOT NULL AND error_category != '' GROUP BY error_category ORDER BY count DESC").fetchall()
    failed = conn.execute("SELECT job_id,track_index,video_id,title,url,dest_dir,audio_format,status,error_category,error_detail,failed_stage,ytdlp_command,updated_at FROM queue_items WHERE status IN ('QUARANTINE','FAILED') ORDER BY updated_at DESC, id DESC LIMIT 50").fetchall()
    return agg, causes, failed


def _serialize_job_row(job: JobState) -> tuple[Any, ...]:
    """Serialize a JobState into a tuple matching the jobs table columns."""
    req = job.request
    req_json = json.dumps({
        "url": req.url, "dest_dir": str(req.dest_dir), "audio_format": req.audio_format, "is_playlist": req.is_playlist,
        "quality": req.quality, "selected_tracks": list(req.selected_tracks) if req.selected_tracks is not None else None,
        "skip_duplicates": req.skip_duplicates, "use_brave_cookies": req.use_brave_cookies, "cookies_file": req.cookies_file,
    })
    return (
        job.job_id, req_json, job.status,
        json.dumps(job.progress.to_dict()) if job.progress is not None else None,
        json.dumps(job.manifest.to_dict()) if job.manifest is not None else None,
        json.dumps([str(p) for p in job.promoted_files]), job.error, job.created_at,
    )


def _deserialize_request(raw_json: str) -> DownloadRequest:
    """Reconstruct a DownloadRequest from persisted JSON."""
    d: dict[str, Any] = json.loads(raw_json)
    sel = d.get("selected_tracks")
    return DownloadRequest(
        url=str(d["url"]), dest_dir=Path(str(d["dest_dir"])), audio_format=cast(AudioFormat, d.get("audio_format", "mp3")),
        is_playlist=bool(d.get("is_playlist", False)), quality=str(d.get("quality", "192")),
        selected_tracks=tuple(int(i) for i in sel) if isinstance(sel, list) else None,
        skip_duplicates=bool(d.get("skip_duplicates", False)),
        use_brave_cookies=bool(d.get("use_brave_cookies", False)), cookies_file=d.get("cookies_file"),
    )


def _deserialize_progress(raw_json: str | None, job_id: str, status: str) -> ProgressSnapshot | None:
    """Reconstruct a ProgressSnapshot from persisted JSON if present."""
    if not raw_json:
        return None
    p = json.loads(raw_json)
    return ProgressSnapshot(
        job_id=str(p.get("job_id", job_id)), status=cast(JobStatus, p.get("status", status)),
        progress=float(p.get("progress", 0.0)), current_track=p.get("current_track"), thumbnail_url=p.get("thumbnail_url"),
        message=str(p.get("message", "")), downloaded_count=int(p.get("downloaded_count", 0)),
        skipped_count=int(p.get("skipped_count", 0)), failed_count=int(p.get("failed_count", 0)), error=p.get("error"),
    )


def _deserialize_manifest(raw_json: str | None) -> DownloadManifest | None:
    """Reconstruct a DownloadManifest from persisted JSON if present."""
    if not raw_json:
        return None
    m = json.loads(raw_json)
    tracks = tuple(TrackResult(track_id=str(t.get("track_id", "")), title=str(t.get("title", "")), status=t.get("status", "downloaded"), file_path=t.get("file_path"), reason=t.get("reason")) for t in m.get("tracks", []))
    return DownloadManifest(downloaded=tuple(str(x) for x in m.get("downloaded", [])), skipped_archive=tuple(str(x) for x in m.get("skipped_archive", [])), failed=tuple(dict(item) for item in m.get("failed", [])), tracks=tracks)


def _queue_row_from_item(job_id: str, idx: int, item: dict[str, Any], now: float) -> tuple[Any, ...]:
    """Build an INSERT parameter tuple for queue_items from an item dict."""
    t_idx = item.get("track_index")
    return (
        job_id, t_idx if isinstance(t_idx, int) else idx, str(item.get("video_id") or ""), str(item.get("title") or ""),
        str(item.get("url") or ""), str(item.get("dest_dir") or ""), str(item.get("audio_format") or "mp3"),
        str(item.get("status") or "PENDING"), int(item.get("attempts") or 0), float(item.get("t_extract_ms") or 0.0),
        float(item.get("t_download_ms") or 0.0), float(item.get("t_ffmpeg_ms") or 0.0), float(item.get("total_ms") or 0.0),
        item.get("error_category"), item.get("error_detail"), str(item.get("latency_state") or "HEALTHY"), now, now,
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

    def _exec(self, sql: str, params: Any = (), *, many: bool = False) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.executemany(sql, params) if many else conn.execute(sql, params)
            conn.commit()
            return int(cur.rowcount or 0)

    def _fetch(self, sql: str, params: Any = (), *, one: bool = False) -> Any:
        with self._lock, self._connect() as conn:
            cur = conn.execute(sql, params)
            return cur.fetchone() if one else cur.fetchall()

    def _init_schema(self) -> None:
        """Create required SQLite tables and apply additive column migrations."""
        with self._lock, self._connect() as conn:
            for ddl in _SCHEMA_DDL:
                conn.execute(ddl)
            cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(queue_items)").fetchall()}
            for col in ("failed_stage", "ytdlp_command"):
                if col not in cols:
                    conn.execute(f"ALTER TABLE queue_items ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
            conn.commit()

    def save_job(self, job: JobState) -> None:
        """Insert or update a JobState record atomically."""
        self._exec("INSERT INTO jobs (job_id,request_json,status,progress_json,manifest_json,promoted_files_json,error,created_at) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET request_json=excluded.request_json, status=excluded.status, progress_json=excluded.progress_json, manifest_json=excluded.manifest_json, promoted_files_json=excluded.promoted_files_json, error=excluded.error, created_at=excluded.created_at", _serialize_job_row(job))

    def load_jobs(self) -> list[JobState]:
        """Load all persisted jobs ordered from oldest to newest."""
        return [self._row_to_job(r) for r in self._fetch("SELECT * FROM jobs ORDER BY created_at ASC")]

    def get_job(self, job_id: str) -> JobState | None:
        """Load a single persisted job by ID."""
        row = self._fetch("SELECT * FROM jobs WHERE job_id = ?", (job_id,), one=True)
        return self._row_to_job(row) if row is not None else None

    def record_downloaded_ids(self, video_ids: Iterable[str], audio_format: str | None = None) -> None:
        """Record downloaded video IDs (scoped by audio_format) for duplicate skipping."""
        clean_ids = [vid.strip() for vid in video_ids if vid and vid.strip()]
        if not clean_ids:
            return
        now, fmt = time.time(), (audio_format or "").strip().lower()
        self._exec("INSERT OR IGNORE INTO downloaded_videos (video_id, downloaded_at) VALUES (?, ?)", [(v, now) for v in clean_ids], many=True)
        self._exec("INSERT OR REPLACE INTO downloaded_tracks (video_id, audio_format, downloaded_at) VALUES (?, ?, ?)", [(v, fmt, now) for v in clean_ids], many=True)

    def get_downloaded_ids(self, audio_format: str | None = None) -> set[str]:
        """Return downloaded video IDs, optionally filtered by audio_format."""
        if audio_format is None:
            rows = self._fetch("SELECT video_id FROM downloaded_tracks UNION SELECT video_id FROM downloaded_videos")
        else:
            rows = self._fetch("SELECT video_id FROM downloaded_tracks WHERE audio_format = ?", (audio_format.strip().lower(),))
        return {str(row["video_id"]) for row in rows}

    def delete_jobs_by_status(self, statuses: Iterable[str]) -> int:
        """Delete persisted jobs whose status is in statuses. Returns deleted count."""
        clean = [str(s).strip() for s in statuses if str(s).strip()]
        return self._exec(f"DELETE FROM jobs WHERE status IN ({','.join('?' for _ in clean)})", clean) if clean else 0

    def save_playlist(self, *, folder_name: str, url: str, title: str = "", thumbnail_url: str | None = None, expected_count: int = 0, tracks: list[dict[str, Any]] | None = None, dest_dir: str = "") -> None:
        """Insert or update a playlist's source URL and metadata."""
        clean_folder, clean_url = (folder_name or "").strip(), (url or "").strip()
        if not clean_folder or not clean_url:
            return
        self._exec(
            "INSERT INTO playlists (folder_name,url,title,thumbnail_url,expected_count,tracks_json,dest_dir,updated_at) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(folder_name) DO UPDATE SET url=excluded.url, title=CASE WHEN excluded.title!='' THEN excluded.title ELSE playlists.title END, thumbnail_url=COALESCE(excluded.thumbnail_url,playlists.thumbnail_url), expected_count=CASE WHEN excluded.expected_count>0 THEN excluded.expected_count ELSE playlists.expected_count END, tracks_json=COALESCE(excluded.tracks_json,playlists.tracks_json), dest_dir=CASE WHEN excluded.dest_dir!='' THEN excluded.dest_dir ELSE playlists.dest_dir END, updated_at=excluded.updated_at",
            (clean_folder, clean_url, title or clean_folder, thumbnail_url, max(0, int(expected_count or 0)), json.dumps(tracks) if tracks is not None else None, dest_dir, time.time()),
        )

    def list_playlists(self) -> list[dict[str, Any]]:
        """Return all saved playlists ordered by most recently updated."""
        return [self._row_to_playlist(r) for r in self._fetch("SELECT * FROM playlists ORDER BY updated_at DESC")]

    def get_playlist(self, folder_name: str) -> dict[str, Any] | None:
        """Return a single saved playlist record by folder_name."""
        row = self._fetch("SELECT * FROM playlists WHERE folder_name = ?", (folder_name,), one=True)
        return self._row_to_playlist(row) if row is not None else None

    @staticmethod
    def _row_to_playlist(row: sqlite3.Row) -> dict[str, Any]:
        tracks: list[dict[str, Any]] = []
        if row["tracks_json"]:
            try:
                parsed = json.loads(row["tracks_json"])
                if isinstance(parsed, list):
                    tracks = [dict(t) for t in parsed if isinstance(t, dict)]
            except (ValueError, TypeError):
                tracks = []
        return {"folder_name": str(row["folder_name"]), "url": str(row["url"]), "title": str(row["title"] or row["folder_name"]), "thumbnail_url": row["thumbnail_url"], "expected_count": int(row["expected_count"] or 0), "tracks": tracks, "dest_dir": str(row["dest_dir"] or ""), "updated_at": float(row["updated_at"])}

    def _row_to_job(self, row: sqlite3.Row) -> JobState:
        job_id = str(row["job_id"])
        return JobState(job_id=job_id, request=_deserialize_request(row["request_json"]), status=cast(JobStatus, row["status"]), progress=_deserialize_progress(row["progress_json"], job_id, str(row["status"])), manifest=_deserialize_manifest(row["manifest_json"]), promoted_files=tuple(Path(str(p)) for p in json.loads(row["promoted_files_json"] or "[]")), error=row["error"], created_at=float(row["created_at"]))

    def enqueue_items(self, job_id: str, items: list[dict[str, Any]]) -> None:
        """Persist granular queue items immediately upon job submission."""
        if not items:
            return
        now = time.time()
        self._exec("INSERT INTO queue_items (job_id,track_index,video_id,title,url,dest_dir,audio_format,status,attempts,t_extract_ms,t_download_ms,t_ffmpeg_ms,total_ms,error_category,error_detail,latency_state,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(job_id,track_index,video_id) DO UPDATE SET status=excluded.status, title=CASE WHEN excluded.title!='' THEN excluded.title ELSE queue_items.title END, updated_at=excluded.updated_at", [_queue_row_from_item(job_id, idx, item, now) for idx, item in enumerate(items, start=1)], many=True)

    def update_queue_item(self, job_id: str, *, track_index: int | None = None, video_id: str | None = None, status: str | None = None, attempts: int | None = None, t_extract_ms: float | None = None, t_download_ms: float | None = None, t_ffmpeg_ms: float | None = None, total_ms: float | None = None, error_category: str | None = None, error_detail: str | None = None, failed_stage: str | None = None, ytdlp_command: str | None = None, latency_state: str | None = None) -> None:
        """Update status, timings, or error details for queue items of a job."""
        fields = {"status": status, "attempts": attempts, "t_extract_ms": t_extract_ms, "t_download_ms": t_download_ms, "t_ffmpeg_ms": t_ffmpeg_ms, "total_ms": total_ms, "error_category": error_category, "error_detail": error_detail, "failed_stage": failed_stage, "ytdlp_command": ytdlp_command, "latency_state": latency_state}
        assigns = ["updated_at = ?"] + [f"{k} = ?" for k, v in fields.items() if v is not None]
        params: list[Any] = [time.time()] + [v for v in fields.values() if v is not None] + [job_id] + [v for v in (track_index, video_id) if v is not None]
        where = ["job_id = ?"] + [f"{c} = ?" for c, v in (("track_index", track_index), ("video_id", video_id)) if v is not None]
        self._exec(f"UPDATE queue_items SET {', '.join(assigns)} WHERE {' AND '.join(where)}", params)

    def list_queue_items(self, *, statuses: Iterable[str] | None = None, limit: int = 200) -> list[dict[str, Any]]:
        """Return persisted queue_items ordered by most recently updated."""
        clean = [str(s).strip() for s in (statuses or ()) if str(s).strip()]
        where = f"WHERE status IN ({','.join('?' for _ in clean)})" if clean else ""
        return [dict(r) for r in self._fetch(f"SELECT * FROM queue_items {where} ORDER BY updated_at DESC, id ASC LIMIT ?", [*clean, max(1, int(limit))])]

    def list_quarantined_items(self) -> list[dict[str, Any]]:
        """Return all queue_items currently in QUARANTINE status."""
        return [dict(r) for r in self._fetch("SELECT * FROM queue_items WHERE status = 'QUARANTINE' ORDER BY id ASC")]

    def reset_quarantined_to_pending(self) -> list[dict[str, Any]]:
        """Reset all QUARANTINE and FAILED queue_items back to PENDING and return the affected rows."""
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM queue_items WHERE status IN ('QUARANTINE', 'FAILED') ORDER BY id ASC").fetchall()
            if rows:
                conn.execute("UPDATE queue_items SET status='PENDING', error_category=NULL, error_detail=NULL, latency_state='HEALTHY', updated_at=? WHERE status IN ('QUARANTINE', 'FAILED')", (time.time(),))
                conn.commit()
        return [dict(r) for r in rows]

    def dismiss_failed_item(self, *, job_id: str | None = None, video_id: str | None = None, url: str | None = None) -> int:
        """Delete matching QUARANTINE/FAILED queue_items so failure counts and success rate stay consistent."""
        clauses = ["status IN ('QUARANTINE', 'FAILED')"]
        params: list[Any] = []
        if job_id:
            clauses.append("job_id = ?")
            params.append(job_id)
        if video_id:
            clauses.append("video_id = ?")
            params.append(video_id)
        elif url:
            clauses.append("url = ?")
            params.append(url)
        if len(params) == 0:
            return 0
        sql = f"DELETE FROM queue_items WHERE {' AND '.join(clauses)}"
        with self._lock, self._connect() as conn:
            cur = conn.execute(sql, tuple(params))
            conn.commit()
            return int(cur.rowcount or 0)

    def clear_non_completed_queue(self) -> int:
        """Delete all non-completed queue_items and jobs while preserving completed tracks."""
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM queue_items WHERE UPPER(COALESCE(status, '')) NOT IN ('COMPLETED', 'DOWNLOADED')")
            conn.execute("DELETE FROM jobs WHERE UPPER(COALESCE(status, '')) NOT IN ('COMPLETED', 'DOWNLOADED')")
            conn.commit()
            return int(cur.rowcount or 0)

    def get_telemetry_summary(self) -> dict[str, Any]:
        """Compute aggregate track timings, success rate, quarantine count, and failure causes."""
        with self._lock, self._connect() as conn:
            agg, cause_rows, failed_rows = _query_telemetry_rows(conn)
        completed, quarantine = int((agg["completed_count"] or 0) if agg else 0), int((agg["quarantine_count"] or 0) if agg else 0)
        avg_ms, finished = float((agg["avg_track_ms"] or 0.0) if agg else 0.0), completed + quarantine
        return {
            "avg_track_ms": round(avg_ms, 1), "avg_extract_ms": round(float((agg["avg_extract_ms"] or 0.0) if agg else 0.0), 1),
            "avg_download_ms": round(float((agg["avg_download_ms"] or 0.0) if agg else 0.0), 1),
            "avg_ffmpeg_ms": round(float((agg["avg_ffmpeg_ms"] or 0.0) if agg else 0.0), 1),
            "tracks_per_min": round(60000.0 / avg_ms, 2) if completed > 0 and avg_ms > 0 else 0.0,
            "success_rate": round((completed / finished) * 100.0, 1) if finished > 0 else 100.0,
            "quarantine_count": quarantine, "completed_count": completed, "pending_count": int((agg["pending_count"] or 0) if agg else 0),
            "failure_causes": [{"category": str(r["category"]), "count": int(r["count"]), "last_detail": str(r["last_detail"] or "")} for r in cause_rows],
            "failed_tracks": [_format_failed_track_row(r) for r in failed_rows],
        }

    def get_cached_cover(self, cache_key: str) -> dict[str, Any] | None:
        """Return cached cover metadata if present."""
        if not cache_key:
            return None
        row = self._fetch("SELECT * FROM cover_cache WHERE cache_key = ?", (cache_key,), one=True)
        return dict(row) if row is not None else None

    def save_cached_cover(self, *, cache_key: str, thumbnail_url: str, local_path: str | None = None, content_type: str = "image/jpeg") -> None:
        """Persist cover cache entry keyed by URL/album."""
        if not cache_key or not thumbnail_url:
            return
        self._exec("INSERT INTO cover_cache (cache_key,thumbnail_url,content_type,local_path,updated_at) VALUES (?,?,?,?,?) ON CONFLICT(cache_key) DO UPDATE SET thumbnail_url=excluded.thumbnail_url, content_type=excluded.content_type, local_path=COALESCE(excluded.local_path,cover_cache.local_path), updated_at=excluded.updated_at", (cache_key, thumbnail_url, content_type, local_path, time.time()))
