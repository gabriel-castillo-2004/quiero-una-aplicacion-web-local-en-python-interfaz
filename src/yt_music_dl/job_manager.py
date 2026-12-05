"""Serialized FIFO job queue manager with isolated staging and atomic promotion."""

from __future__ import annotations

import os
import queue
import tempfile
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

from yt_music_dl.adapters.ytdlp_adapter import (
    CancelledDownloadError,
    FatalDownloadError,
    YtDlpAdapter,
    classify_error,
)
from yt_music_dl.models import (
    ALLOWED_AUDIO_FORMATS,
    TERMINAL_STATUSES,
    AudioFormat,
    DownloadManifest,
    DownloadRequest,
    JobState,
    ProgressSnapshot,
)
from yt_music_dl.ports import DownloaderPort, EventBusPort, FileSystemPort, PersistencePort
from yt_music_dl.validation import is_playlist_url

AUDIO_EXTENSIONS = frozenset(
    {".mp3", ".m4a", ".webm", ".opus", ".ogg", ".aac", ".flac", ".wav", ".mp4"}
)


def _is_youtube_block_error(err_str: str, category: str = "") -> bool:
    """Return True when an error indicates YouTube bot detection or rate limiting."""
    lower = (err_str or "").lower()
    return (
        category == "HTTP_429"
        or "throttl" in lower
        or "rate limit" in lower
        or "too many requests" in lower
        or "429" in lower
        or "not a bot" in lower
        or "sign in to confirm" in lower
    )


def _infer_failed_stage_and_cmd(
    err_str: str,
    category: str = "",
    request: DownloadRequest | None = None,
    track_ref: str = "",
) -> tuple[str, str]:
    """Infer the pipeline stage where a track failed and reconstruct the yt-dlp command."""
    lower = (err_str or "").lower()
    if category == "FFMPEG_ERROR" or "ffmpeg" in lower or "ffprobe" in lower:
        stage = "FFmpeg"
    elif "soundcloud" in lower or "scsearch" in lower:
        stage = "SoundCloud"
    elif "cookie" in lower or (
        request is not None and (request.use_brave_cookies or bool(request.cookies_file))
    ):
        stage = "YT+Cookies"
    else:
        stage = "YT"

    target = track_ref or (request.url if request is not None else "")
    fmt = request.audio_format if request is not None else "mp3"
    cookies_flag = ""
    if request is not None:
        if request.cookies_file:
            cookies_flag = f' --cookies "{request.cookies_file}"'
        elif request.use_brave_cookies:
            cookies_flag = " --cookies-from-browser brave"
    cmd = f'yt-dlp -f "bestaudio/best" -x --audio-format {fmt}{cookies_flag} "{target}"'
    return stage, cmd


class CircuitBreaker:
    """60-second anti-block circuit breaker for YouTube bot / rate-limit responses."""

    COOLDOWN_STAGES: tuple[float, ...] = (60.0,)

    def __init__(self, max_workers: int = 1) -> None:
        self._max_workers = max(1, int(max_workers))
        self._lock = threading.Lock()
        self._consecutive_throttles = 0
        self._stage_idx = 0
        self._state = "CLOSED"
        self._effective_concurrency = self._max_workers
        self._cooldown_seconds = 0.0
        self._cooldown_until_mono = 0.0

    def _refresh_cooldown_unlocked(self) -> None:
        if self._state == "OPEN" and (self._cooldown_until_mono - time.monotonic()) <= 0.0:
            self._state = "CLOSED"
            self._effective_concurrency = self._max_workers
            self._consecutive_throttles = 0
            self._cooldown_seconds = 0.0
            self._cooldown_until_mono = 0.0

    @property
    def effective_concurrency(self) -> int:
        with self._lock:
            self._refresh_cooldown_unlocked()
            return self._effective_concurrency

    def set_max_workers(self, max_workers: int) -> None:
        with self._lock:
            self._max_workers = max(1, min(int(max_workers), 6))
            self._refresh_cooldown_unlocked()
            if self._state != "OPEN":
                self._effective_concurrency = self._max_workers

    def record_throttle(self) -> dict[str, Any]:
        with self._lock:
            self._consecutive_throttles += 1
            self._state = "OPEN"
            self._effective_concurrency = 1
            self._cooldown_seconds = self.COOLDOWN_STAGES[
                min(self._stage_idx, len(self.COOLDOWN_STAGES) - 1)
            ]
            self._stage_idx = min(self._stage_idx + 1, len(self.COOLDOWN_STAGES) - 1)
            self._cooldown_until_mono = time.monotonic() + self._cooldown_seconds
            return self._snapshot_unlocked()

    def record_success(self) -> None:
        with self._lock:
            self._consecutive_throttles = 0
            self._stage_idx = 0
            self._state = "CLOSED"
            self._effective_concurrency = self._max_workers
            self._cooldown_seconds = 0.0
            self._cooldown_until_mono = 0.0

    def remaining_cooldown_s(self) -> float:
        with self._lock:
            self._refresh_cooldown_unlocked()
            if self._state != "OPEN":
                return 0.0
            rem = self._cooldown_until_mono - time.monotonic()
            return round(max(0.0, rem), 1)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            self._refresh_cooldown_unlocked()
            return self._snapshot_unlocked()

    def _snapshot_unlocked(self) -> dict[str, Any]:
        rem = (
            max(0.0, self._cooldown_until_mono - time.monotonic()) if self._state == "OPEN" else 0.0
        )
        return {
            "state": self._state,
            "consecutive_throttles": self._consecutive_throttles,
            "effective_concurrency": self._effective_concurrency,
            "cooldown_seconds": self._cooldown_seconds,
            "cooldown_remaining_s": round(rem, 1),
        }


class JobManager:
    """Orchestrates serialized FIFO downloads, cooperative cancellation, and atomic promotion."""

    def __init__(
        self,
        *,
        downloader: DownloaderPort,
        fs: FileSystemPort,
        event_bus: EventBusPort,
        staging_root: Path,
        store: PersistencePort | None = None,
        max_workers: int = 1,
    ) -> None:
        self._downloader = downloader
        self._fs = fs
        self._event_bus = event_bus
        self._staging_root = staging_root
        self._staging_root.mkdir(parents=True, exist_ok=True)
        self._store = store
        self._max_workers = max(1, min(int(max_workers), 6))
        if hasattr(self._downloader, "network_workers"):
            self._downloader.network_workers = self._max_workers

        self._lock = threading.Lock()
        self._archive_lock = threading.Lock()
        self._store_lock = threading.Lock()
        self._jobs: dict[str, JobState] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._shutdown_called = False
        self._shutdown_event = threading.Event()
        self._paused = False
        self._circuit_breaker = CircuitBreaker(max_workers=self._max_workers)
        self._live_logs: deque[dict[str, Any]] = deque(maxlen=200)
        self._failed_history: deque[dict[str, Any]] = deque(maxlen=50)
        self._last_worker_log_sig: dict[int, str] = {}
        self._worker_states: dict[int, dict[str, Any]] = {
            idx: {
                "worker_id": idx + 1,
                "status": "idle",
                "job_id": None,
                "current_track": None,
                "phase": None,
                "progress": 0.0,
                "attempt": 1,
                "max_attempts": 3,
                "latency_state": "HEALTHY",
                "latency_label": "Normal",
                "speed_bps": None,
                "last_heartbeat_at": None,
                "message": "En espera",
            }
            for idx in range(self._max_workers)
        }

        if self._store is not None:
            for persisted in self._store.load_jobs():
                restored = persisted
                if persisted.status not in TERMINAL_STATUSES:
                    err_msg = "Interrupted by server restart"
                    snap = ProgressSnapshot(
                        job_id=persisted.job_id,
                        status="failed",
                        progress=persisted.progress.progress if persisted.progress else 0.0,
                        message=err_msg,
                        error=err_msg,
                    )
                    restored = persisted.transition("failed", progress=snap, error=err_msg)
                    self._store.save_job(restored)
                self._jobs[restored.job_id] = restored
                self._cancel_events[restored.job_id] = threading.Event()

        self._workers: list[threading.Thread] = []
        for idx in range(self._max_workers):
            worker = threading.Thread(
                target=self._worker_loop,
                args=(idx,),
                name=f"yt-music-dl-worker-{idx + 1}",
                daemon=True,
            )
            worker.start()
            self._workers.append(worker)

    def _persist_job(self, job: JobState) -> None:
        if self._store is not None:
            with self._store_lock:
                self._store.save_job(job)

    def get_downloaded_ids(self, audio_format: str | None = None) -> set[str]:
        """Return downloaded video IDs from persistence store, optionally scoped by format."""
        if self._store is None:
            return set()
        with self._store_lock:
            try:
                return set(self._store.get_downloaded_ids(audio_format=audio_format))
            except TypeError:
                return set(self._store.get_downloaded_ids())

    def submit_job(self, request: DownloadRequest) -> JobState:
        """Enqueue a validated download request and return its initial pending state."""
        if request.track_metadata:
            known_ids = self.get_downloaded_ids(audio_format=request.audio_format)
            annotated_tracks = tuple(
                {
                    **dict(track),
                    "already_downloaded": bool(
                        track.get("id") and str(track.get("id")) in known_ids
                    ),
                }
                for track in request.track_metadata
            )
            request = replace(request, track_metadata=annotated_tracks)

        job_id = uuid.uuid4().hex[:12]
        snapshot = ProgressSnapshot(
            job_id=job_id,
            status="pending",
            progress=0.0,
            message="Queued for download",
        )
        job = JobState(job_id=job_id, request=request, status="pending", progress=snapshot)

        with self._lock:
            if self._shutdown_called:
                raise RuntimeError("JobManager has been shut down.")
            self._jobs[job_id] = job
            self._cancel_events[job_id] = threading.Event()

        self._persist_job(job)
        self._enqueue_granular_items(job_id, request)
        self._event_bus.publish(job_id, "status", snapshot.to_dict())
        self._queue.put(job_id)
        return job

    def _enqueue_granular_items(self, job_id: str, request: DownloadRequest) -> None:
        if self._store is None or not hasattr(self._store, "enqueue_items"):
            return
        items: list[dict[str, Any]] = []
        if request.track_metadata:
            for pos, track in enumerate(request.track_metadata, start=1):
                if not isinstance(track, dict):
                    continue
                idx_val = track.get("index")
                track_index = idx_val if isinstance(idx_val, int) else pos
                vid = str(track.get("id") or "")
                title = str(track.get("title") or f"Pista {track_index}")
                url = str(track.get("url") or request.url)
                already = bool(track.get("already_downloaded"))
                items.append(
                    {
                        "track_index": track_index,
                        "video_id": vid,
                        "title": title,
                        "url": url,
                        "dest_dir": str(request.dest_dir),
                        "audio_format": request.audio_format,
                        "status": "COMPLETED" if already else "PENDING",
                    }
                )
        if not items:
            items.append(
                {
                    "track_index": 1,
                    "video_id": "",
                    "title": request.url,
                    "url": request.url,
                    "dest_dir": str(request.dest_dir),
                    "audio_format": request.audio_format,
                    "status": "PENDING",
                }
            )
        with self._store_lock:
            self._store.enqueue_items(job_id, items)

    def _update_queue_item(self, job_id: str, **kwargs: Any) -> None:
        if self._store is None or not hasattr(self._store, "update_queue_item"):
            return
        with self._store_lock:
            self._store.update_queue_item(job_id, **kwargs)

    def list_queue_items(
        self, *, statuses: list[str] | None = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        if self._store is None or not hasattr(self._store, "list_queue_items"):
            return []
        with self._store_lock:
            return list(self._store.list_queue_items(statuses=statuses, limit=limit))

    def get_telemetry(self) -> dict[str, Any]:
        """Return live telemetry KPIs, failure causes, circuit breaker, and worker states."""
        summary: dict[str, Any] = {
            "avg_track_ms": 0.0,
            "avg_extract_ms": 0.0,
            "avg_download_ms": 0.0,
            "avg_ffmpeg_ms": 0.0,
            "tracks_per_min": 0.0,
            "success_rate": 100.0,
            "quarantine_count": 0,
            "completed_count": 0,
            "pending_count": 0,
            "failure_causes": [],
        }
        if self._store is not None and hasattr(self._store, "get_telemetry_summary"):
            with self._store_lock:
                summary = dict(self._store.get_telemetry_summary())

        cb = self._circuit_breaker.snapshot()
        with self._lock:
            workers = [dict(w) for _, w in sorted(self._worker_states.items())]

        now = time.time()
        active_workers = [w for w in workers if w.get("status") not in {"idle"}]
        stalled_worker = bool(active_workers) and all(
            w.get("last_heartbeat_at") is not None and (now - float(w["last_heartbeat_at"])) > 90.0
            for w in active_workers
        )

        health_state = "HEALTHY"
        health_label = "Saludable"
        if cb["state"] == "OPEN":
            rem_s = max(
                0, round(float(cb.get("cooldown_remaining_s") or cb.get("cooldown_seconds") or 0))
            )
            health_state = "COOLDOWN"
            health_label = f"Enfriamiento YouTube · {rem_s}s"
        elif stalled_worker:
            health_state = "STALLED"
            health_label = "Atascado · Reintentando"
        elif any(w.get("latency_state") == "SLOW" for w in workers):
            health_state = "SLOW"
            health_label = "Lento / Throttling"

        avg_ms = float(summary.get("avg_track_ms") or 0.0)
        pending_count = int(summary.get("pending_count") or 0)
        active_downloads = len(active_workers)
        eff_conc = max(1, int(cb.get("effective_concurrency") or 1))
        eta_seconds = (
            round((pending_count * (avg_ms / 1000.0)) / eff_conc, 1)
            if pending_count > 0 and avg_ms > 0
            else 0.0
        )

        with self._lock:
            live_logs = list(self._live_logs)
            mem_failed = list(self._failed_history)

        result = {
            **summary,
            "active_downloads": active_downloads,
            "paused": self._paused,
            "failed_count": int(summary.get("quarantine_count") or 0),
            "eta_seconds": eta_seconds,
            "circuit_breaker": cb,
            "workers": workers,
            "live_logs": live_logs,
            "engine_health": {
                "state": health_state,
                "label": health_label,
                "avg_track_s": round(avg_ms / 1000.0, 1) if avg_ms > 0 else 0.0,
                "tracks_per_min": summary.get("tracks_per_min", 0.0),
                "eta_seconds": eta_seconds,
            },
        }
        if "failed_tracks" not in result:
            result["failed_tracks"] = list(reversed(mem_failed))
        return result

    def _append_live_log(
        self,
        level: str,
        message: str,
        *,
        worker_id: int | None = None,
        stage: str = "",
        track: str = "",
        job_id: str = "",
    ) -> None:
        """Append a structured entry to the bounded 200-line live log buffer."""
        clean_msg = (message or "").strip()
        if not clean_msg:
            return
        entry = {
            "ts": time.strftime("%H:%M:%S"),
            "timestamp": time.time(),
            "level": level if level in {"info", "warning", "error"} else "info",
            "worker_id": worker_id,
            "stage": stage,
            "track": track,
            "job_id": job_id,
            "message": clean_msg,
        }
        with self._lock:
            self._live_logs.append(entry)

    def _record_failed_track(
        self,
        *,
        job_id: str,
        title: str,
        url: str,
        audio_format: str,
        dest_dir: str,
        error_category: str,
        failed_stage: str,
        error_detail: str,
        ytdlp_command: str,
        track_index: int = 0,
        video_id: str = "",
    ) -> None:
        """Record a failed track in the bounded 50-item in-memory history."""
        entry = {
            "job_id": job_id,
            "track_index": track_index,
            "video_id": video_id,
            "title": title or url or video_id or "Pista desconocida",
            "query": title or url or "",
            "url": url,
            "dest_dir": dest_dir,
            "audio_format": audio_format,
            "status": "QUARANTINE",
            "error_category": error_category,
            "failed_stage": failed_stage,
            "error_detail": error_detail,
            "ytdlp_command": ytdlp_command,
            "updated_at": time.time(),
        }
        with self._lock:
            self._failed_history.append(entry)

    def set_max_workers(self, max_workers: int) -> int:
        """Dynamically adjust the active worker concurrency (1 to 6)."""
        target = max(1, min(int(max_workers), 6))
        with self._lock:
            self._max_workers = target
            self._circuit_breaker.set_max_workers(target)
            if hasattr(self._downloader, "network_workers"):
                self._downloader.network_workers = target
            if not self._shutdown_called and target > len(self._workers):
                for idx in range(len(self._workers), target):
                    self._worker_states[idx] = {
                        "worker_id": idx + 1,
                        "status": "idle",
                        "job_id": None,
                        "current_track": None,
                        "phase": None,
                        "latency_state": "HEALTHY",
                        "latency_label": "Normal",
                        "speed_bps": None,
                        "last_heartbeat_at": None,
                        "message": "En espera",
                    }
                    worker = threading.Thread(
                        target=self._worker_loop,
                        args=(idx,),
                        name=f"yt-music-dl-worker-{idx + 1}",
                        daemon=True,
                    )
                    worker.start()
                    self._workers.append(worker)
        return target

    def get_job(self, job_id: str) -> JobState | None:
        """Return the current immutable JobState for job_id, or None if unknown."""
        with self._lock:
            return self._jobs.get(job_id)

    def list_jobs(self) -> list[JobState]:
        """Return all known jobs ordered from newest to oldest."""
        with self._lock:
            jobs = list(self._jobs.values())
        jobs.sort(key=lambda j: j.created_at, reverse=True)
        return jobs

    def clear_failed_jobs(self) -> int:
        """Remove all failed and cancelled jobs from memory and persistence store."""
        with self._lock:
            to_remove = [
                jid for jid, job in self._jobs.items() if job.status in {"failed", "cancelled"}
            ]
            for jid in to_remove:
                self._jobs.pop(jid, None)
                self._cancel_events.pop(jid, None)
        if self._store is not None and hasattr(self._store, "delete_jobs_by_status"):
            with self._store_lock:
                self._store.delete_jobs_by_status(("failed", "cancelled"))
        return len(to_remove)

    def clear_queue(self) -> dict[str, int]:
        """Stop pending/retrying jobs, drain queue, and clear non-completed SQLite records."""
        drained_count = 0
        cancelled_count = 0
        with self._lock:
            while True:
                try:
                    queued_id = self._queue.get_nowait()
                except queue.Empty:
                    break
                if queued_id is None:
                    self._queue.put(None)
                    break
                self._queue.task_done()
                drained_count += 1

            for jid, job in list(self._jobs.items()):
                if job.status in TERMINAL_STATUSES:
                    continue
                cancel_ev = self._cancel_events.get(jid)
                if cancel_ev is not None:
                    cancel_ev.set()
                if job.status == "pending":
                    snap = ProgressSnapshot(
                        job_id=jid,
                        status="cancelled",
                        progress=job.progress.progress if job.progress else 0.0,
                        message="Cola vaciada por el usuario",
                    )
                    updated = job.transition("cancelled", progress=snap)
                    self._jobs[jid] = updated
                    self._event_bus.publish(jid, "cancelled", snap.to_dict())
                cancelled_count += 1

            self._circuit_breaker.record_success()

        deleted_items = 0
        if self._store is not None and hasattr(self._store, "clear_non_completed_queue"):
            with self._store_lock:
                deleted_items = int(self._store.clear_non_completed_queue())

        return {
            "cancelled_jobs": cancelled_count,
            "drained_jobs": drained_count,
            "deleted_items": deleted_items,
        }

    def pause_queue(self) -> bool:
        """Pause dispatching new queued jobs while allowing active workers to finish."""
        with self._lock:
            self._paused = True
        self._append_live_log("info", "Cola pausada por el usuario")
        return True

    def resume_queue(self) -> bool:
        """Resume dispatching queued jobs."""
        with self._lock:
            self._paused = False
        self._append_live_log("info", "Cola reanudada por el usuario")
        return True

    def is_queue_paused(self) -> bool:
        """Return True when queue dispatch is paused."""
        return self._paused

    def prioritize_job(self, job_id: str) -> bool:
        """Move a pending job_id to the front of the dispatch queue."""
        with self._lock:
            items: list[str | None] = []
            found = False
            while True:
                try:
                    queued_id = self._queue.get_nowait()
                except queue.Empty:
                    break
                if queued_id == job_id and not found:
                    found = True
                else:
                    items.append(queued_id)
                self._queue.task_done()
            if found:
                self._queue.put(job_id)
            for item in items:
                self._queue.put(item)
            return found

    def dismiss_failed_track(
        self,
        *,
        job_id: str | None = None,
        video_id: str | None = None,
        url: str | None = None,
    ) -> int:
        """Remove a failed/quarantined track from in-memory history and SQLite."""
        with self._lock:
            remaining = deque(
                (
                    entry
                    for entry in self._failed_history
                    if not (
                        (job_id and entry.get("job_id") == job_id)
                        and (
                            (video_id and entry.get("video_id") == video_id)
                            or (url and entry.get("url") == url)
                            or (not video_id and not url)
                        )
                    )
                ),
                maxlen=50,
            )
            self._failed_history = remaining
        deleted = 0
        if self._store is not None and hasattr(self._store, "dismiss_failed_item"):
            with self._store_lock:
                deleted = int(
                    self._store.dismiss_failed_item(job_id=job_id, video_id=video_id, url=url)
                )
        return deleted

    def save_playlist_meta(
        self,
        *,
        folder_name: str,
        url: str,
        title: str = "",
        thumbnail_url: str | None = None,
        expected_count: int = 0,
        tracks: list[dict] | None = None,
        dest_dir: str = "",
    ) -> None:
        """Persist playlist source URL and metadata if store supports it."""
        if self._store is not None and hasattr(self._store, "save_playlist"):
            with self._store_lock:
                self._store.save_playlist(
                    folder_name=folder_name,
                    url=url,
                    title=title,
                    thumbnail_url=thumbnail_url,
                    expected_count=expected_count,
                    tracks=tracks,
                    dest_dir=dest_dir,
                )

    def list_saved_playlists(self) -> list[dict]:
        """Return saved playlists from persistence store if supported."""
        if self._store is not None and hasattr(self._store, "list_playlists"):
            with self._store_lock:
                return list(self._store.list_playlists())
        return []

    def get_saved_playlist(self, folder_name: str) -> dict | None:
        """Return a single saved playlist from persistence store if supported."""
        if self._store is not None and hasattr(self._store, "get_playlist"):
            with self._store_lock:
                return self._store.get_playlist(folder_name)
        return None

    def retry_job(self, job_id: str) -> JobState | None:
        """Re-enqueue a finished job using its original request. Returns None if unknown."""
        with self._lock:
            existing = self._jobs.get(job_id)
        if existing is None:
            return None
        if existing.status not in TERMINAL_STATUSES:
            raise ValueError(f"Job {job_id} is still active ({existing.status}).")
        return self.submit_job(existing.request)

    def retry_quarantined(
        self,
        *,
        dest_dir: Path | None = None,
        audio_format: AudioFormat = "mp3",
        quality: str = "192",
        use_brave_cookies: bool = False,
        cookies_file: str | None = None,
    ) -> dict[str, Any]:
        """Reset QUARANTINE queue items to PENDING and re-queue them without duplicating completed tracks."""
        if self._store is None or not hasattr(self._store, "reset_quarantined_to_pending"):
            return {"retried_count": 0, "job_ids": []}

        with self._store_lock:
            quarantined_items = list(self._store.reset_quarantined_to_pending())

        if not quarantined_items:
            return {"retried_count": 0, "job_ids": []}

        job_ids: list[str] = []
        for item in quarantined_items:
            item_url = str(item.get("url") or "").strip()
            if not item_url:
                continue
            raw_dest = str(item.get("dest_dir") or "").strip()
            item_dest = (
                dest_dir
                if dest_dir is not None
                else (Path(raw_dest) if raw_dest else self._fs.default_music_dir())
            )
            raw_fmt = str(item.get("audio_format") or audio_format).strip().lower()
            item_fmt = cast(
                AudioFormat,
                raw_fmt if raw_fmt in ALLOWED_AUDIO_FORMATS else audio_format,
            )
            t_idx = int(item.get("track_index") or 1)
            v_id = str(item.get("video_id") or "")
            t_title = str(item.get("title") or f"Pista {t_idx}")
            req = DownloadRequest(
                url=item_url,
                dest_dir=item_dest,
                audio_format=item_fmt,
                is_playlist=is_playlist_url(item_url),
                quality=quality,
                skip_duplicates=True,
                use_brave_cookies=use_brave_cookies,
                cookies_file=cookies_file,
                track_metadata=(
                    {
                        "index": t_idx,
                        "id": v_id,
                        "title": t_title,
                        "url": item_url,
                    },
                ),
            )
            job = self.submit_job(req)
            job_ids.append(job.job_id)

        return {"retried_count": len(quarantined_items), "job_ids": job_ids}

    def cancel_job(self, job_id: str) -> bool:
        """Request cooperative cancellation of a job. Returns False if not found."""
        with self._lock:
            job = self._jobs.get(job_id)
            cancel_ev = self._cancel_events.get(job_id)
            if job is None or cancel_ev is None:
                return False

            cancel_ev.set()
            if job.status == "pending":
                snap = ProgressSnapshot(
                    job_id=job_id,
                    status="cancelled",
                    progress=job.progress.progress if job.progress else 0.0,
                    message="Cancelled while queued",
                )
                updated = job.transition("cancelled", progress=snap)
                self._jobs[job_id] = updated
                self._persist_job(updated)
                self._event_bus.publish(job_id, "cancelled", snap.to_dict())
            return True

    def shutdown(self, timeout: float = 5.0) -> None:
        """Stop accepting new jobs and wait for all worker threads to exit."""
        with self._lock:
            if self._shutdown_called:
                return
            self._shutdown_called = True
        self._shutdown_event.set()
        for _ in self._workers:
            self._queue.put(None)
        for worker in self._workers:
            worker.join(timeout=timeout)

    def _set_worker_state(self, worker_idx: int, **updates: Any) -> None:
        with self._lock:
            state = self._worker_states.get(worker_idx)
            if state is not None:
                state.update(updates)

    def _worker_loop(self, worker_idx: int = 0) -> None:
        if worker_idx > 0 and self._shutdown_event.wait(timeout=worker_idx * 1.5):
            return
        while True:
            while (
                (self._paused or worker_idx >= self._circuit_breaker.effective_concurrency)
                and not self._shutdown_event.is_set()
            ):
                self._shutdown_event.wait(timeout=0.3)
            try:
                job_id = self._queue.get(timeout=0.5)
            except queue.Empty:
                if self._shutdown_event.is_set():
                    break
                continue
            if job_id is None:
                self._queue.task_done()
                break
            if (
                (self._paused or worker_idx >= self._circuit_breaker.effective_concurrency)
                and not self._shutdown_event.is_set()
            ):
                self._queue.put(job_id)
                self._queue.task_done()
                continue
            try:
                self._execute_job(job_id, worker_idx=worker_idx)
            finally:
                self._set_worker_state(
                    worker_idx,
                    status="idle",
                    job_id=None,
                    current_track=None,
                    phase=None,
                    progress=0.0,
                    attempt=1,
                    max_attempts=3,
                    latency_state="HEALTHY",
                    latency_label="Normal",
                    speed_bps=None,
                    message="En espera",
                )
                self._queue.task_done()

    def _wait_for_circuit_breaker(
        self,
        job_id: str,
        worker_idx: int,
        cancel_ev: threading.Event,
    ) -> bool:
        """Wait for any active circuit-breaker cooldown; return False if cancelled."""
        if not isinstance(self._downloader, YtDlpAdapter):
            return True
        rem_cooldown = self._circuit_breaker.remaining_cooldown_s()
        if rem_cooldown <= 0:
            return True
        self._set_worker_state(
            worker_idx,
            status="cooldown",
            job_id=job_id,
            latency_state="SLOW",
            latency_label="Enfriamiento Circuit Breaker",
            message=f"Enfriamiento HTTP 429 ({rem_cooldown}s)",
        )
        self._shutdown_event.wait(timeout=rem_cooldown)
        if cancel_ev.is_set() or self._shutdown_event.is_set():
            self._mark_cancelled(job_id)
            return False
        return True

    def _prepare_job_staging(self, job: JobState, job_id: str) -> tuple[Path, Path]:
        """Create the isolated staging directory and seed archive.txt if requested."""
        staging_dir = self._staging_root / job_id
        staging_dir.mkdir(parents=True, exist_ok=True)
        archive_path = job.request.dest_dir / "archive.txt"
        if job.request.skip_duplicates and self._store is not None:
            with self._archive_lock:
                self._seed_archive_from_store(archive_path, audio_format=job.request.audio_format)
        return staging_dir, archive_path

    def _make_progress_callback(
        self,
        job_id: str,
        worker_idx: int,
        last_timings: dict[str, float],
    ) -> Callable[[ProgressSnapshot], None]:
        """Build the progress callback that updates worker telemetry, state, and SSE."""

        def on_progress(snap: ProgressSnapshot) -> None:
            normalized = replace(
                snap,
                job_id=job_id,
                last_heartbeat_at=snap.last_heartbeat_at or time.time(),
            )
            last_timings["t_extract_ms"] = max(
                last_timings["t_extract_ms"], normalized.t_extract_ms
            )
            last_timings["t_download_ms"] = max(
                last_timings["t_download_ms"], normalized.t_download_ms
            )
            last_timings["t_ffmpeg_ms"] = max(last_timings["t_ffmpeg_ms"], normalized.t_ffmpeg_ms)

            if normalized.latency_state == "SLOW":
                self._circuit_breaker.record_throttle()

            self._set_worker_state(
                worker_idx,
                status=normalized.status,
                job_id=job_id,
                current_track=normalized.current_track,
                phase=normalized.phase or normalized.status,
                progress=round(float(normalized.progress or 0.0), 1),
                latency_state=normalized.latency_state,
                latency_label=normalized.latency_label or "Normal",
                speed_bps=normalized.speed_bps,
                last_heartbeat_at=normalized.last_heartbeat_at,
                message=normalized.message,
            )
            phase_str = str(normalized.phase or normalized.status or "")
            msg_str = str(normalized.message or "").strip()
            track_str = str(normalized.current_track or "").strip()
            sig = f"{phase_str}|{track_str}|{msg_str}"
            if msg_str and self._last_worker_log_sig.get(worker_idx) != sig:
                self._last_worker_log_sig[worker_idx] = sig
                lower_msg = f"{phase_str} {msg_str}".lower()
                log_stage = "YT"
                if (
                    "ffmpeg" in lower_msg
                    or "postprocess" in lower_msg
                    or "recodif" in lower_msg
                    or "convirtiendo" in lower_msg
                ):
                    log_stage = "FFmpeg"
                elif "soundcloud" in lower_msg or "scsearch" in lower_msg:
                    log_stage = "SoundCloud"
                elif "cookie" in lower_msg:
                    log_stage = "YT+Cookies"
                log_level = (
                    "warning"
                    if normalized.latency_state in {"SLOW", "RETRYING", "STALLED"}
                    else "info"
                )
                if normalized.status == "failed" or normalized.error:
                    log_level = "error"
                self._append_live_log(
                    log_level,
                    f"[Worker #{worker_idx + 1}] {track_str + ' — ' if track_str else ''}{msg_str}",
                    worker_id=worker_idx + 1,
                    stage=log_stage,
                    track=track_str,
                    job_id=job_id,
                )
            with self._lock:
                current = self._jobs.get(job_id)
                if current is None or current.status in TERMINAL_STATUSES:
                    return
                if normalized.status != current.status:
                    try:
                        updated = current.transition(normalized.status, progress=normalized)
                    except Exception:
                        updated = replace(current, progress=normalized)
                else:
                    updated = replace(current, progress=normalized)
                self._jobs[job_id] = updated
            self._event_bus.publish(job_id, "progress", normalized.to_dict())

        return on_progress

    def _emit_retry_state(
        self,
        job: JobState,
        job_id: str,
        worker_idx: int,
        attempt: int,
        max_attempts: int,
        failed_stage: str,
        category: str,
        err_str: str,
    ) -> None:
        """Log and publish worker/job progress for a scheduled download retry."""
        self._append_live_log(
            "warning",
            f"[Worker #{worker_idx + 1}] Reintento {attempt}/{max_attempts} ({failed_stage}): {err_str}",
            worker_id=worker_idx + 1,
            stage=failed_stage,
            track=job.request.url,
            job_id=job_id,
        )
        retry_lat_state = "STALLED" if category == "STALLED_HEARTBEAT" else "RETRYING"
        self._set_worker_state(
            worker_idx,
            status="retrying",
            job_id=job_id,
            attempt=attempt,
            max_attempts=max_attempts,
            latency_state=retry_lat_state,
            latency_label="Reintentando",
            message=f"Reintentando ({attempt}/{max_attempts})",
        )
        self._event_bus.publish(
            job_id,
            "progress",
            ProgressSnapshot(
                job_id=job_id,
                status="downloading",
                progress=0.0,
                message=f"Reintentando ({attempt}/{max_attempts}): {err_str}",
                latency_state=retry_lat_state,
                latency_label="Reintentando",
                last_heartbeat_at=time.time(),
            ).to_dict(),
        )
        time.sleep(0.02)

    def _record_definitive_failure(
        self,
        job: JobState,
        job_id: str,
        worker_idx: int,
        attempt: int,
        failed_stage: str,
        category: str,
        ytdlp_cmd: str,
        err_str: str,
    ) -> None:
        """Persist definitive download failure and quarantine status."""
        self._append_live_log(
            "error",
            f"[Worker #{worker_idx + 1}] Fallo definitivo ({failed_stage}): {err_str}",
            worker_id=worker_idx + 1,
            stage=failed_stage,
            track=job.request.url,
            job_id=job_id,
        )
        self._record_failed_track(
            job_id=job_id,
            title=job.request.url,
            url=job.request.url,
            audio_format=job.request.audio_format,
            dest_dir=str(job.request.dest_dir),
            error_category=category,
            failed_stage=failed_stage,
            error_detail=err_str[:500],
            ytdlp_command=ytdlp_cmd,
        )
        self._update_queue_item(
            job_id,
            status="QUARANTINE",
            attempts=attempt,
            error_category=category,
            error_detail=err_str[:500],
            failed_stage=failed_stage,
            ytdlp_command=ytdlp_cmd,
            latency_state="ERROR",
        )

    def _run_download_with_retries(
        self,
        job: JobState,
        job_id: str,
        worker_idx: int,
        staging_dir: Path,
        archive_path: Path,
        cancel_ev: threading.Event,
        on_progress: Callable[[ProgressSnapshot], None],
    ) -> DownloadManifest:
        """Execute downloader.download with bounded retry and quarantine accounting."""
        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            if cancel_ev.is_set():
                raise CancelledDownloadError("Cancelled before attempt")
            try:
                return self._downloader.download(
                    job.request,
                    staging_dir,
                    archive_path,
                    on_progress,
                    cancel_ev.is_set,
                )
            except CancelledDownloadError:
                raise
            except Exception as exc:
                if cancel_ev.is_set():
                    raise CancelledDownloadError("Cancelled during download") from exc
                err_str = str(exc) or exc.__class__.__name__
                category = classify_error(err_str)
                failed_stage, ytdlp_cmd = _infer_failed_stage_and_cmd(
                    err_str, category, job.request, job.request.url
                )
                if _is_youtube_block_error(err_str, category):
                    self._circuit_breaker.record_throttle()

                lat_state = "STALLED" if category == "STALLED_HEARTBEAT" else "ERROR"
                self._update_queue_item(
                    job_id,
                    attempts=attempt,
                    error_category=category,
                    error_detail=err_str[:500],
                    failed_stage=failed_stage,
                    ytdlp_command=ytdlp_cmd,
                    latency_state=lat_state,
                )
                if (
                    attempt < max_attempts
                    and not cancel_ev.is_set()
                    and not isinstance(exc, FatalDownloadError)
                ):
                    self._emit_retry_state(
                        job,
                        job_id,
                        worker_idx,
                        attempt,
                        max_attempts,
                        failed_stage,
                        category,
                        err_str,
                    )
                    continue
                self._record_definitive_failure(
                    job, job_id, worker_idx, attempt, failed_stage, category, ytdlp_cmd, err_str
                )
                raise
        raise FatalDownloadError("Exhausted download attempts")

    def _record_completion_telemetry(
        self,
        job_id: str,
        manifest: DownloadManifest,
        job_start_mono: float,
        last_timings: dict[str, float],
    ) -> None:
        """Update queue telemetry and quarantine records after download completion."""
        downloaded_count = len(manifest.downloaded)
        raw_total_ms = round((time.monotonic() - job_start_mono) * 1000.0, 1)
        has_block = any(
            _is_youtube_block_error(
                str(item.get("reason") or ""), classify_error(str(item.get("reason") or ""))
            )
            for item in manifest.failed
        )
        if has_block:
            self._circuit_breaker.record_throttle()
        else:
            self._circuit_breaker.record_success()
        if downloaded_count > 0:
            per_track_total_ms = round(raw_total_ms / downloaded_count, 1)
            self._update_queue_item(
                job_id,
                status="COMPLETED",
                t_extract_ms=last_timings["t_extract_ms"],
                t_download_ms=last_timings["t_download_ms"] or per_track_total_ms,
                t_ffmpeg_ms=last_timings["t_ffmpeg_ms"],
                total_ms=per_track_total_ms,
                latency_state="HEALTHY",
            )
        else:
            self._update_queue_item(
                job_id,
                status="COMPLETED",
                t_extract_ms=0.0,
                t_download_ms=0.0,
                t_ffmpeg_ms=0.0,
                total_ms=0.0,
                latency_state="HEALTHY",
            )
        with self._lock:
            job_obj = self._jobs.get(job_id)
            req_obj = job_obj.request if job_obj is not None else None
        for failed_item in manifest.failed:
            f_id = str(failed_item.get("id") or "")
            f_title = str(failed_item.get("title") or f_id or "Pista fallida")
            f_url = str(
                failed_item.get("url")
                or (f"https://www.youtube.com/watch?v={f_id}" if f_id else "")
            )
            f_reason = str(failed_item.get("reason") or "Track failed")
            f_cat = classify_error(f_reason)
            f_stage, f_cmd = _infer_failed_stage_and_cmd(f_reason, f_cat, req_obj, f_url or f_title)
            self._append_live_log(
                "error",
                f"Pista en cuarentena ({f_stage}): {f_title} — {f_reason}",
                stage=f_stage,
                track=f_title,
                job_id=job_id,
            )
            self._record_failed_track(
                job_id=job_id,
                title=f_title,
                url=f_url,
                audio_format=req_obj.audio_format if req_obj is not None else "mp3",
                dest_dir=str(req_obj.dest_dir) if req_obj is not None else "",
                error_category=f_cat,
                failed_stage=f_stage,
                error_detail=f_reason[:500],
                ytdlp_command=f_cmd,
                video_id=f_id,
            )
            if f_id:
                self._update_queue_item(
                    job_id,
                    video_id=f_id,
                    status="QUARANTINE",
                    error_category=f_cat,
                    error_detail=f_reason[:500],
                    failed_stage=f_stage,
                    ytdlp_command=f_cmd,
                    latency_state="ERROR",
                )

    def _finalize_completed_job(
        self,
        job_id: str,
        manifest: DownloadManifest,
        promoted: list[Path],
    ) -> None:
        """Persist completion state, downloaded IDs, playlist metadata, and emit SSE."""
        final_snap = ProgressSnapshot(
            job_id=job_id,
            status="completed",
            progress=100.0,
            message="Download completed",
            downloaded_count=len(manifest.downloaded),
            skipped_count=len(manifest.skipped_archive),
            failed_count=len(manifest.failed),
        )
        with self._lock:
            current = self._jobs[job_id]
            completed = current.transition(
                "completed",
                progress=final_snap,
                manifest=manifest,
                promoted_files=tuple(promoted),
            )
            self._jobs[job_id] = completed

        downloaded_ids = [
            t.track_id for t in manifest.tracks if t.status == "downloaded" and t.track_id
        ] or list(manifest.downloaded)
        if self._store is not None and downloaded_ids:
            with self._store_lock:
                try:
                    self._store.record_downloaded_ids(
                        downloaded_ids, audio_format=completed.request.audio_format
                    )
                except TypeError:
                    self._store.record_downloaded_ids(downloaded_ids)
        if completed.request.is_playlist and promoted:
            resolved_dest = completed.request.dest_dir.resolve()
            folders = [p.parent for p in promoted if p.parent.resolve() != resolved_dest]
            if folders:
                folder_name = folders[0].name
                expected_count = max(
                    len(completed.request.track_metadata),
                    len(manifest.tracks),
                    len(promoted),
                )
                tracks_list = (
                    [dict(t) for t in completed.request.track_metadata]
                    if completed.request.track_metadata
                    else None
                )
                self.save_playlist_meta(
                    folder_name=folder_name,
                    url=completed.request.url,
                    title=folder_name,
                    expected_count=expected_count,
                    tracks=tracks_list,
                    dest_dir=str(completed.request.dest_dir),
                )
        self._persist_job(completed)

        payload = final_snap.to_dict()
        payload["manifest"] = manifest.to_dict()
        payload["promoted_files"] = [str(p) for p in promoted]
        self._event_bus.publish(job_id, "completed", payload)

    def _record_job_failure(self, job_id: str, exc: Exception) -> None:
        """Transition job to failed, persist state, and notify subscribers."""
        err_msg = str(exc) or exc.__class__.__name__
        fail_snap = ProgressSnapshot(
            job_id=job_id,
            status="failed",
            progress=0.0,
            message=err_msg,
            error=err_msg,
        )
        failed_job: JobState | None = None
        with self._lock:
            current = self._jobs[job_id]
            if current.status not in TERMINAL_STATUSES:
                failed_job = current.transition("failed", progress=fail_snap, error=err_msg)
                self._jobs[job_id] = failed_job
        if failed_job is not None:
            self._persist_job(failed_job)
        self._event_bus.publish(job_id, "failed", fail_snap.to_dict())

    def _execute_job(self, job_id: str, worker_idx: int = 0) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            cancel_ev = self._cancel_events.get(job_id)

        if job is None or cancel_ev is None or job.status in TERMINAL_STATUSES:
            return
        if cancel_ev.is_set():
            self._mark_cancelled(job_id)
            return
        if not self._wait_for_circuit_breaker(job_id, worker_idx, cancel_ev):
            return

        staging_dir, archive_path = self._prepare_job_staging(job, job_id)
        job_start_mono = time.monotonic()
        last_timings = {"t_extract_ms": 0.0, "t_download_ms": 0.0, "t_ffmpeg_ms": 0.0}

        self._set_worker_state(
            worker_idx,
            status="downloading",
            job_id=job_id,
            phase="extracting",
            progress=0.0,
            attempt=1,
            max_attempts=3,
            latency_state="HEALTHY",
            latency_label="Normal",
            last_heartbeat_at=time.time(),
            message="Iniciando descarga",
        )
        self._update_queue_item(job_id, status="DOWNLOADING", latency_state="HEALTHY")
        self._transition_and_publish(
            job_id,
            "downloading",
            ProgressSnapshot(
                job_id=job_id,
                status="downloading",
                progress=0.0,
                message="Starting download",
                last_heartbeat_at=time.time(),
            ),
            event_type="status",
        )

        on_progress = self._make_progress_callback(job_id, worker_idx, last_timings)
        try:
            manifest = self._run_download_with_retries(
                job, job_id, worker_idx, staging_dir, archive_path, cancel_ev, on_progress
            )
            if cancel_ev.is_set():
                raise CancelledDownloadError("Cancelled after download")

            with self._archive_lock:
                promoted = self._promote_staged_audio(staging_dir, job.request.dest_dir)
                if (
                    not promoted
                    and manifest.downloaded
                    and (self._staging_root / "Sencillos").is_dir()
                ):
                    promoted = self._promote_staged_audio(self._staging_root, job.request.dest_dir)
                if promoted:
                    self._write_playlist_m3u(promoted, job.request.dest_dir)
            self._fs.cleanup_dir(staging_dir)

            self._record_completion_telemetry(job_id, manifest, job_start_mono, last_timings)
            self._finalize_completed_job(job_id, manifest, promoted)
        except CancelledDownloadError:
            self._fs.cleanup_dir(staging_dir)
            self._mark_cancelled(job_id)
        except Exception as exc:
            self._fs.cleanup_dir(staging_dir)
            self._record_job_failure(job_id, exc)
        finally:
            self._fs.cleanup_dir(staging_dir)

    def _seed_archive_from_store(
        self, archive_path: Path, *, audio_format: str | None = None
    ) -> None:
        if self._store is None:
            return
        known_ids = self.get_downloaded_ids(audio_format=audio_format)
        if not known_ids:
            return
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        existing_ids: set[str] = set()
        if archive_path.is_file():
            for line in archive_path.read_text(encoding="utf-8").splitlines():
                parts = line.strip().split()
                if parts:
                    existing_ids.add(parts[-1])
        missing_ids = sorted(vid for vid in known_ids if vid not in existing_ids)
        if not missing_ids:
            return
        existing_content = archive_path.read_text(encoding="utf-8") if archive_path.is_file() else ""
        if existing_content and not existing_content.endswith("\n"):
            existing_content += "\n"
        appended = "".join(f"youtube {vid}\n" for vid in missing_ids)
        self._atomic_write_text(archive_path, existing_content + appended)

    def _promote_staged_audio(self, staging_dir: Path, dest_dir: Path) -> list[Path]:
        promoted: list[Path] = []
        for candidate in sorted(staging_dir.rglob("*")):
            if not candidate.is_file():
                continue
            if candidate.suffix.lower() not in AUDIO_EXTENSIONS:
                continue
            if candidate.stat().st_size <= 0:
                raise ValueError(f"Refusing to promote empty audio file: {candidate.name}")
            rel = candidate.relative_to(staging_dir)
            target = self._fs.promote_file(candidate, dest_dir, relative_path=rel)
            promoted.append(target)
        return promoted

    @staticmethod
    def _write_playlist_m3u(promoted: list[Path], dest_dir: Path) -> None:
        """Write an M3U playlist file with relative track paths inside each playlist subfolder."""
        resolved_dest = dest_dir.resolve()
        by_folder: dict[Path, list[Path]] = {}
        for track_path in promoted:
            parent = track_path.parent
            if parent.resolve() == resolved_dest:
                continue
            by_folder.setdefault(parent, []).append(track_path)
        for folder, tracks in by_folder.items():
            m3u_name = f"{folder.name}.m3u"
            m3u_path = folder / m3u_name
            if folder.name == "Sencillos" and folder.is_dir():
                all_tracks = sorted(
                    (
                        p
                        for p in folder.iterdir()
                        if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS
                    ),
                    key=lambda p: p.name.lower(),
                )
                track_names = (
                    [t.name for t in all_tracks] if all_tracks else [t.name for t in tracks]
                )
            else:
                track_names = [t.name for t in tracks]
            lines = ["#EXTM3U", *track_names]
            JobManager._atomic_write_text(m3u_path, "\n".join(lines) + "\n")

    @staticmethod
    def _atomic_write_text(target: Path, content: str) -> None:
        """Write text to a temporary file in the same directory and atomically replace target."""
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=target.parent,
                prefix=f".{target.name}.",
                suffix=".tmp",
                delete=False,
            ) as fh:
                tmp_path = Path(fh.name)
                fh.write(content)
            os.replace(tmp_path, target)
        except Exception:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    def _transition_and_publish(
        self,
        job_id: str,
        target_status: str,
        snapshot: ProgressSnapshot,
        *,
        event_type: str,
    ) -> None:
        with self._lock:
            current = self._jobs[job_id]
            updated = current.transition(target_status, progress=snapshot)  # type: ignore[arg-type]
            self._jobs[job_id] = updated
        self._persist_job(updated)
        self._event_bus.publish(job_id, event_type, snapshot.to_dict())

    def _mark_cancelled(self, job_id: str) -> None:
        with self._lock:
            current = self._jobs.get(job_id)
            if current is None or current.status in TERMINAL_STATUSES:
                return
            snap = ProgressSnapshot(
                job_id=job_id,
                status="cancelled",
                progress=current.progress.progress if current.progress else 0.0,
                message="Download cancelled",
            )
            updated = current.transition("cancelled", progress=snap)
            self._jobs[job_id] = updated
        self._persist_job(updated)
        self._event_bus.publish(job_id, "cancelled", snap.to_dict())
