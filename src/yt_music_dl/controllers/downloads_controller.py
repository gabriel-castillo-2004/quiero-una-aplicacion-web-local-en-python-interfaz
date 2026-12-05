"""Download jobs, SSE event stream, audio artifacts, and ZIP export Blueprint."""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from typing import Any, cast

from flask import Blueprint, Response, jsonify, request, send_file, stream_with_context

from yt_music_dl.job_manager import JobManager
from yt_music_dl.models import ALLOWED_AUDIO_FORMATS, AudioFormat, DownloadRequest
from yt_music_dl.ports import EventBusPort, FileSystemPort
from yt_music_dl.validation import (
    ValidationError,
    clean_track_title,
    is_playlist_url,
    validate_destination_dir,
    validate_youtube_url,
)

_PLACEHOLDER_TITLE_RE = re.compile(r"^(?:undefined|null|none|entry-\d+|track-\d+)$", re.IGNORECASE)


def _parse_selected_tracks(raw_selected: Any) -> tuple[int, ...] | None:
    if raw_selected is None:
        return None
    if not isinstance(raw_selected, list):
        raise ValueError("selected_tracks must be a list of track indices.")
    parsed_indices: list[int] = []
    for item in raw_selected:
        if isinstance(item, bool) or not isinstance(item, int) or item < 1:
            raise ValueError("selected_tracks must contain positive integers.")
        if item not in parsed_indices:
            parsed_indices.append(item)
    return tuple(parsed_indices) if parsed_indices else None


def _extract_track_metadata(raw_tracks: Any) -> list[dict[str, Any]]:
    track_metadata: list[dict[str, Any]] = []
    if not isinstance(raw_tracks, list):
        return track_metadata
    for entry in raw_tracks:
        if isinstance(entry, dict):
            track_metadata.append(
                {
                    "index": entry.get("index"),
                    "id": entry.get("id"),
                    "title": entry.get("title"),
                    "artist": entry.get("artist"),
                    "url": entry.get("url"),
                }
            )
    return track_metadata


def _handle_create_job(
    job_manager: JobManager,
    fs: FileSystemPort,
) -> tuple[Response, int]:
    payload: dict[str, Any] = request.get_json(silent=True) or {}
    raw_url = payload.get("url", "")
    raw_format = str(payload.get("format", "mp3")).lower()
    raw_quality = str(payload.get("quality", "192" if raw_format == "mp3" else "best")).lower()
    raw_dest = payload.get("dest_dir") or str(fs.default_music_dir())

    if raw_format not in ALLOWED_AUDIO_FORMATS:
        return jsonify({"error": "Unsupported audio format; use 'mp3', 'm4a', or 'original'."}), 400
    if raw_quality not in {"320", "192", "best"}:
        return jsonify({"error": "Unsupported quality; use '320', '192', or 'best'."}), 400

    try:
        clean_url = validate_youtube_url(raw_url)
        dest_path = validate_destination_dir(str(raw_dest), fs)
        selected_tracks = _parse_selected_tracks(payload.get("selected_tracks"))
    except (ValidationError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400

    raw_concurrency = payload.get("concurrency", 1)
    if (
        isinstance(raw_concurrency, bool)
        or not isinstance(raw_concurrency, int)
        or not (1 <= raw_concurrency <= 3)
    ):
        return jsonify({"error": "concurrency must be an integer between 1 and 3."}), 400

    track_metadata = _extract_track_metadata(payload.get("tracks"))
    audio_format: AudioFormat = cast(AudioFormat, raw_format)
    is_pl = is_playlist_url(clean_url)
    req = DownloadRequest(
        url=clean_url,
        dest_dir=dest_path,
        audio_format=audio_format,
        is_playlist=is_pl,
        quality=raw_quality,
        selected_tracks=selected_tracks,
        skip_duplicates=bool(payload.get("skip_duplicates", False)),
        concurrency=raw_concurrency,
        normalize=bool(payload.get("normalize", False)),
        track_metadata=tuple(track_metadata),
        use_brave_cookies=bool(payload.get("use_brave_cookies", False)),
        cookies_file=(
            str(payload.get("cookies_file") or "").strip()
            or (
                r"C:\Users\Angel laptopJaz\cookies.txt"
                if bool(payload.get("use_local_cookies", False))
                else None
            )
        ),
    )
    if is_pl and hasattr(job_manager, "save_playlist_meta"):
        pl_title = str(payload.get("playlist_title") or "").strip()
        pl_thumb = payload.get("thumbnail_url")
        if pl_title:
            job_manager.save_playlist_meta(
                folder_name=fs.sanitize_name(pl_title),
                url=clean_url,
                title=pl_title,
                thumbnail_url=str(pl_thumb) if pl_thumb else None,
                expected_count=len(track_metadata),
                tracks=track_metadata or None,
                dest_dir=str(dest_path),
            )
    job = job_manager.submit_job(req)
    return jsonify({"job_id": job.job_id, "status": job.status}), 201


def _handle_list_jobs(job_manager: JobManager) -> tuple[Response, int]:
    list_fn = getattr(job_manager, "list_jobs", None)
    jobs = list_fn() if callable(list_fn) else []
    serialized: list[dict[str, Any]] = []
    for j in jobs:
        d = j.to_dict()
        manifest = d.get("manifest")
        if isinstance(manifest, dict) and isinstance(manifest.get("tracks"), list):
            cleaned_tracks = []
            for tr in manifest["tracks"]:
                if not isinstance(tr, dict):
                    continue
                t_title = str(tr.get("title") or "").strip()
                if _PLACEHOLDER_TITLE_RE.match(t_title):
                    continue
                cleaned_tracks.append({**tr, "title": clean_track_title(t_title) or t_title})
            manifest["tracks"] = cleaned_tracks
        serialized.append(d)
    return jsonify({"jobs": serialized}), 200


def _handle_retry_job(job_manager: JobManager, job_id: str) -> tuple[Response, int]:
    retry_fn = getattr(job_manager, "retry_job", None)
    if callable(retry_fn):
        try:
            retried = retry_fn(job_id)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 409
        if retried is None:
            return jsonify({"error": "Job not found"}), 404
        return jsonify(
            {"job_id": retried.job_id, "status": retried.status, "retried_from": job_id}
        ), 201

    existing = job_manager.get_job(job_id)
    if existing is None:
        return jsonify({"error": "Job not found"}), 404
    retried = job_manager.submit_job(existing.request)
    return jsonify(
        {"job_id": retried.job_id, "status": retried.status, "retried_from": job_id}
    ), 201


def _handle_stream_job_audio(
    job_manager: JobManager, job_id: str, index: int
) -> Response | tuple[Response, int]:
    job = job_manager.get_job(job_id)
    if job is None:
        return jsonify({"error": "Job not found"}), 404
    if index < 0 or index >= len(job.promoted_files):
        return jsonify({"error": "Audio file not found"}), 404
    audio_path = job.promoted_files[index]
    resolved_dest = job.request.dest_dir.resolve()
    resolved_audio = audio_path.resolve()
    if resolved_dest not in resolved_audio.parents and resolved_audio != resolved_dest:
        return jsonify({"error": "Audio file path escapes destination directory"}), 403
    if not resolved_audio.is_file():
        return jsonify({"error": "Audio file missing on disk"}), 404
    if request.args.get("download") == "1":
        return send_file(audio_path, as_attachment=True, download_name=audio_path.name)
    return send_file(audio_path, conditional=True)


def _handle_download_job_zip(
    job_manager: JobManager, job_id: str
) -> Response | tuple[Response, int]:
    job = job_manager.get_job(job_id)
    if job is None:
        return jsonify({"error": "Job not found"}), 404

    files = [p for p in job.promoted_files if p.is_file()]
    if not files:
        return jsonify({"error": "No audio files available for ZIP"}), 404

    include_m3u = request.args.get("include_m3u") == "1"
    buffer = io.BytesIO()
    dest_dir = job.request.dest_dir.resolve()
    added_arcnames: set[str] = set()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_STORED) as zf:
        for file_path in files:
            resolved = file_path.resolve()
            try:
                arcname = str(resolved.relative_to(dest_dir))
            except ValueError:
                arcname = file_path.name
            zf.write(resolved, arcname=arcname)
            added_arcnames.add(arcname.replace("\\", "/"))

        if include_m3u and job.request.is_playlist:
            folders: dict[Path, list[Path]] = {}
            for file_path in files:
                folders.setdefault(file_path.parent, []).append(file_path)
            for folder, folder_files in folders.items():
                if folder.resolve() == dest_dir:
                    continue
                m3u_path = folder / f"{folder.name}.m3u"
                try:
                    m3u_arcname = str(m3u_path.resolve().relative_to(dest_dir))
                except ValueError:
                    m3u_arcname = m3u_path.name
                if m3u_arcname.replace("\\", "/") in added_arcnames:
                    continue
                if m3u_path.is_file():
                    zf.write(m3u_path.resolve(), arcname=m3u_arcname)
                else:
                    m3u_content = "\n".join(["#EXTM3U", *(f.name for f in folder_files)]) + "\n"
                    zf.writestr(m3u_arcname, m3u_content.encode("utf-8"))
    buffer.seek(0)

    first_parent = files[0].parent.name
    zip_stem = (
        first_parent
        if files[0].parent.resolve() != dest_dir and first_parent
        else f"playlist-{job_id}"
    )
    return send_file(
        buffer,
        mimetype="application/zip",
        as_attachment=True,
        download_name=f"{zip_stem}.zip",
    )


def _handle_job_events(
    job_manager: JobManager, event_bus: EventBusPort, job_id: str
) -> Response | tuple[Response, int]:
    job = job_manager.get_job(job_id)
    if job is None:
        return jsonify({"error": "Job not found"}), 404

    initial_snapshot = (
        job.progress.to_dict()
        if job.progress is not None
        else {"job_id": job.job_id, "status": job.status, "progress": 0.0}
    )
    stream = event_bus.stream_sse(job_id, initial_snapshot=initial_snapshot)
    return Response(
        stream_with_context(stream),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def create_downloads_blueprint(
    *,
    job_manager: JobManager,
    event_bus: EventBusPort,
    fs: FileSystemPort,
) -> Blueprint:
    """Build the Blueprint for download job lifecycle, SSE, and artifact downloads."""
    bp = Blueprint("downloads", __name__)

    @bp.post("/api/jobs")
    def create_job() -> tuple[Response, int]:
        return _handle_create_job(job_manager, fs)

    @bp.post("/api/jobs/clear-failed")
    def clear_failed_jobs() -> tuple[Response, int]:
        clear_fn = getattr(job_manager, "clear_failed_jobs", None)
        cleared = clear_fn() if callable(clear_fn) else 0
        return jsonify({"cleared": cleared}), 200

    @bp.post("/api/queue/clear")
    def clear_queue() -> tuple[Response, int]:
        clear_fn = getattr(job_manager, "clear_queue", None)
        result = (
            clear_fn()
            if callable(clear_fn)
            else {"cancelled_jobs": 0, "drained_jobs": 0, "deleted_items": 0}
        )
        return jsonify({"ok": True, **result}), 200

    @bp.get("/api/jobs")
    def list_jobs() -> tuple[Response, int]:
        return _handle_list_jobs(job_manager)

    @bp.get("/api/jobs/<job_id>")
    def get_job(job_id: str) -> tuple[Response, int]:
        job = job_manager.get_job(job_id)
        if job is None:
            return jsonify({"error": "Job not found"}), 404
        return jsonify(job.to_dict()), 200

    @bp.post("/api/jobs/<job_id>/retry")
    def retry_job(job_id: str) -> tuple[Response, int]:
        return _handle_retry_job(job_manager, job_id)

    @bp.post("/api/jobs/<job_id>/cancel")
    def cancel_job(job_id: str) -> tuple[Response, int]:
        cancelled = job_manager.cancel_job(job_id)
        if not cancelled:
            return jsonify({"error": "Job not found"}), 404
        job = job_manager.get_job(job_id)
        return jsonify({"job_id": job_id, "status": job.status if job else "cancelled"}), 200

    @bp.get("/api/jobs/<job_id>/audio/<int:index>")
    def stream_job_audio(job_id: str, index: int) -> Response | tuple[Response, int]:
        return _handle_stream_job_audio(job_manager, job_id, index)

    @bp.get("/api/jobs/<job_id>/zip")
    def download_job_zip(job_id: str) -> Response | tuple[Response, int]:
        return _handle_download_job_zip(job_manager, job_id)

    @bp.get("/api/jobs/<job_id>/events")
    def job_events(job_id: str) -> Response | tuple[Response, int]:
        return _handle_job_events(job_manager, event_bus, job_id)

    return bp
