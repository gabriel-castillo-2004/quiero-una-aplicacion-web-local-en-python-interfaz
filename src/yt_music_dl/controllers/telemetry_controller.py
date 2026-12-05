"""Telemetry and quarantine retry Blueprint."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from flask import Blueprint, Response, jsonify, request

from yt_music_dl.job_manager import JobManager
from yt_music_dl.models import ALLOWED_AUDIO_FORMATS, AudioFormat
from yt_music_dl.ports import FileSystemPort
from yt_music_dl.validation import ValidationError, validate_destination_dir

_DEFAULT_TELEMETRY: dict[str, Any] = {
    "avg_track_ms": 0.0,
    "avg_extract_ms": 0.0,
    "avg_download_ms": 0.0,
    "avg_ffmpeg_ms": 0.0,
    "tracks_per_min": 0.0,
    "success_rate": 100.0,
    "quarantine_count": 0,
    "completed_count": 0,
    "pending_count": 0,
    "active_downloads": 0,
    "eta_seconds": 0.0,
    "failure_causes": [],
    "failed_tracks": [],
    "live_logs": [],
    "workers": [],
    "circuit_breaker": {
        "state": "CLOSED",
        "consecutive_throttles": 0,
        "effective_concurrency": 1,
        "cooldown_seconds": 0.0,
        "cooldown_remaining_s": 0.0,
    },
    "engine_health": {
        "state": "HEALTHY",
        "label": "Saludable",
        "avg_track_s": 0.0,
        "tracks_per_min": 0.0,
        "eta_seconds": 0.0,
    },
}


def create_telemetry_blueprint(*, job_manager: JobManager, fs: FileSystemPort) -> Blueprint:
    """Build the Blueprint for telemetry metrics and quarantine recovery."""
    bp = Blueprint("telemetry", __name__)

    @bp.get("/api/telemetry")
    def get_telemetry() -> tuple[Response, int]:
        telemetry_fn = getattr(job_manager, "get_telemetry", None)
        data = telemetry_fn() if callable(telemetry_fn) else dict(_DEFAULT_TELEMETRY)
        return jsonify(data), 200

    @bp.post("/api/telemetry/workers")
    def set_workers() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        raw_workers = payload.get("workers")
        try:
            workers = int(raw_workers)
        except (TypeError, ValueError):
            return jsonify({"error": "workers debe ser un entero entre 1 y 6."}), 400
        if workers not in {1, 2, 3, 4, 5, 6}:
            return jsonify({"error": "workers debe ser un entero entre 1 y 6."}), 400
        setter = getattr(job_manager, "set_max_workers", None) or getattr(
            job_manager, "set_workers", None
        )
        updated = setter(workers) if callable(setter) else workers
        telemetry_fn = getattr(job_manager, "get_telemetry", None)
        telemetry = telemetry_fn() if callable(telemetry_fn) else dict(_DEFAULT_TELEMETRY)
        return jsonify({"workers": updated, "telemetry": telemetry}), 200

    @bp.post("/api/telemetry/retry-quarantine")
    def retry_quarantine() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        raw_dest = str(payload.get("dest_dir") or "").strip()
        dest_path: Path | None = None
        if raw_dest:
            try:
                dest_path = validate_destination_dir(raw_dest, fs)
            except ValidationError as exc:
                return jsonify({"error": str(exc)}), 400

        raw_format = str(payload.get("format", "mp3")).lower()
        if raw_format not in ALLOWED_AUDIO_FORMATS:
            raw_format = "mp3"
        raw_quality = str(payload.get("quality", "192")).lower()
        if raw_quality not in {"320", "192", "best"}:
            raw_quality = "192"
        use_brave_cookies = bool(payload.get("use_brave_cookies", False))
        cookies_file = str(payload.get("cookies_file") or "").strip() or None
        if not cookies_file and bool(payload.get("use_local_cookies", False)):
            cookies_file = r"C:\Users\Angel laptopJaz\cookies.txt"

        retry_fn = getattr(job_manager, "retry_quarantined", None)
        if not callable(retry_fn):
            return jsonify({"retried_count": 0, "job_ids": []}), 200
        result = retry_fn(
            dest_dir=dest_path,
            audio_format=cast(AudioFormat, raw_format),
            quality=raw_quality,
            use_brave_cookies=use_brave_cookies,
            cookies_file=cookies_file,
        )
        return jsonify(result), 200

    @bp.post("/api/telemetry/dismiss-failed")
    def dismiss_failed() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        job_id = str(payload.get("job_id") or "").strip() or None
        video_id = str(payload.get("video_id") or "").strip() or None
        url = str(payload.get("url") or "").strip() or None
        dismiss_fn = getattr(job_manager, "dismiss_failed_track", None)
        deleted = int(dismiss_fn(job_id=job_id, video_id=video_id, url=url)) if callable(dismiss_fn) else 0
        telemetry_fn = getattr(job_manager, "get_telemetry", None)
        telemetry = telemetry_fn() if callable(telemetry_fn) else dict(_DEFAULT_TELEMETRY)
        return jsonify({"ok": True, "deleted": deleted, "telemetry": telemetry}), 200

    return bp
