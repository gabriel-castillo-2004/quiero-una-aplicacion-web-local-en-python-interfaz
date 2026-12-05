"""Download jobs, SSE event stream, audio artifacts, and ZIP export Blueprint."""

from __future__ import annotations

import io
import logging
import os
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

logger = logging.getLogger(__name__)
_PLACEHOLDER_TITLE_RE = re.compile(r"^(?:undefined|null|none|entry-\d+|track-\d+)$", re.IGNORECASE)
_ALLOWED_QUALITIES = frozenset({"320", "192", "best"})


def _get_json_payload() -> dict[str, Any]:
    raw_payload = request.get_json(silent=True)
    if raw_payload is None:
        return {}
    if not isinstance(raw_payload, dict):
        raise ValidationError("Request body must be a JSON object.")
    return raw_payload


def _resolve_cookies_file(payload: dict[str, Any]) -> str | None:
    explicit = str(payload.get("cookies_file") or "").strip()
    if explicit:
        return explicit
    if bool(payload.get("use_local_cookies", False)):
        return os.environ.get("YT_MUSIC_DL_COOKIES_FILE") or str(Path.home() / "cookies.txt")
    return None


def _parse_selected_tracks(raw_selected: Any) -> tuple[int, ...] | None:
    if raw_selected is None:
        return None
    if not isinstance(raw_selected, list):
        raise ValidationError("selected_tracks must be a list of track indices.")
    parsed_indices: list[int] = []
    for item in raw_selected:
        if isinstance(item, bool) or not isinstance(item, int) or item < 1:
            raise ValidationError("selected_tracks must contain positive integers.")
        if item not in parsed_indices:
            parsed_indices.append(item)
    return tuple(parsed_indices) if parsed_indices else None


def _extract_track_metadata(raw_tracks: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_tracks, list):
        return []
    keys = ("index", "id", "title", "artist", "url")
    return [{k: entry.get(k) for k in keys} for entry in raw_tracks if isinstance(entry, dict)]


def _parse_download_request(payload: dict[str, Any], fs: FileSystemPort) -> DownloadRequest:
    raw_format = str(payload.get("format", "mp3")).lower()
    if raw_format not in ALLOWED_AUDIO_FORMATS:
        raise ValidationError("Unsupported audio format; use 'mp3', 'm4a', or 'original'.")

    raw_quality = str(payload.get("quality", "192" if raw_format == "mp3" else "best")).lower()
    if raw_quality not in _ALLOWED_QUALITIES:
        raise ValidationError("Unsupported quality; use '320', '192', or 'best'.")

    raw_concurrency = payload.get("concurrency", 1)
    if isinstance(raw_concurrency, bool) or not isinstance(raw_concurrency, int) or not (1 <= raw_concurrency <= 3):
        raise ValidationError("concurrency must be an integer between 1 and 3.")

    raw_dest = payload.get("dest_dir") or str(fs.default_music_dir())
    clean_url = validate_youtube_url(payload.get("url", ""))
    dest_path = validate_destination_dir(str(raw_dest), fs)
    return DownloadRequest(
        url=clean_url,
        dest_dir=dest_path,
        audio_format=cast(AudioFormat, raw_format),
        is_playlist=is_playlist_url(clean_url),
        quality=raw_quality,
        selected_tracks=_parse_selected_tracks(payload.get("selected_tracks")),
        skip_duplicates=bool(payload.get("skip_duplicates", False)),
        concurrency=raw_concurrency,
        normalize=bool(payload.get("normalize", False)),
        track_metadata=tuple(_extract_track_metadata(payload.get("tracks"))),
        use_brave_cookies=bool(payload.get("use_brave_cookies", False)),
        cookies_file=_resolve_cookies_file(payload),
    )


def _maybe_save_playlist_meta(
    job_manager: JobManager, fs: FileSystemPort, req: DownloadRequest, payload: dict[str, Any]
) -> None:
    if not (req.is_playlist and hasattr(job_manager, "save_playlist_meta")):
        return
    pl_title = str(payload.get("playlist_title") or "").strip()
    if not pl_title:
        return
    pl_thumb = payload.get("thumbnail_url")
    track_metadata = list(req.track_metadata)
    job_manager.save_playlist_meta(
        folder_name=fs.sanitize_name(pl_title),
        url=req.url,
        title=pl_title,
        thumbnail_url=str(pl_thumb) if pl_thumb else None,
        expected_count=len(track_metadata),
        tracks=track_metadata or None,
        dest_dir=str(req.dest_dir),
    )


def _handle_create_job(job_manager: JobManager, fs: FileSystemPort) -> tuple[Response, int]:
    try:
        payload = _get_json_payload()
        req = _parse_download_request(payload, fs)
    except (ValidationError, ValueError) as exc:
        logger.warning("Rejected job creation: %s", exc)
        return jsonify({"error": str(exc)}), 400

    try:
        _maybe_save_playlist_meta(job_manager, fs, req, payload)
        job = job_manager.submit_job(req)
    except Exception:
        logger.exception("Failed to submit download job")
        return jsonify({"error": "Failed to submit download job"}), 500

    logger.info("Submitted download job %s (format=%s, playlist=%s)", job.job_id, req.audio_format, req.is_playlist)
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
            logger.warning("Retry conflict for job %s: %s", job_id, exc)
            return jsonify({"error": str(exc)}), 409
        if retried is None:
            return jsonify({"error": "Job not found"}), 404
        logger.info("Retried download job %s -> %s", job_id, retried.job_id)
        return jsonify({"job_id": retried.job_id, "status": retried.status, "retried_from": job_id}), 201

    existing = job_manager.get_job(job_id)
    if existing is None:
        return jsonify({"error": "Job not found"}), 404
    retried = job_manager.submit_job(existing.request)
    logger.info("Retried download job %s -> %s", job_id, retried.job_id)
    return jsonify({"job_id": retried.job_id, "status": retried.status, "retried_from": job_id}), 201


def _handle_stream_job_audio(
    job_manager: JobManager, job_id: str, index: int
) -> Response | tuple[Response, int]:
    job = job_manager.get_job(job_id)
    if job is None:
        return jsonify({"error": "Job not found"}), 404
    if index < 0 or index >= len(job.promoted_files):
        return jsonify({"error": "Audio file not found"}), 404
    audio_path = job.promoted_files[index]
    try:
        resolved_dest = job.request.dest_dir.resolve()
        resolved_audio = audio_path.resolve()
    except OSError as exc:
        logger.warning("Failed to resolve audio path for job %s: %s", job_id, exc)
        return jsonify({"error": "Audio file missing on disk"}), 404
    if resolved_dest not in resolved_audio.parents and resolved_audio != resolved_dest:
        logger.warning("Blocked audio path escape attempt for job %s", job_id)
        return jsonify({"error": "Audio file path escapes destination directory"}), 403
    if not resolved_audio.is_file():
        return jsonify({"error": "Audio file missing on disk"}), 404
    if request.args.get("download") == "1":
        return send_file(audio_path, as_attachment=True, download_name=audio_path.name)
    return send_file(audio_path, conditional=True)


def _resolve_zip_arcname(file_path: Path, dest_dir: Path) -> str:
    try:
        return str(file_path.resolve().relative_to(dest_dir))
    except ValueError:
        return file_path.name


def _append_playlist_m3u_to_zip(
    zf: zipfile.ZipFile,
    files: list[Path],
    dest_dir: Path,
    added_arcnames: set[str],
) -> None:
    folders: dict[Path, list[Path]] = {}
    for file_path in files:
        folders.setdefault(file_path.parent, []).append(file_path)
    for folder, folder_files in folders.items():
        if folder.resolve() == dest_dir:
            continue
        m3u_path = folder / f"{folder.name}.m3u"
        m3u_arcname = _resolve_zip_arcname(m3u_path, dest_dir)
        if m3u_arcname.replace("\\", "/") in added_arcnames:
            continue
        if m3u_path.is_file():
            zf.write(m3u_path.resolve(), arcname=m3u_arcname)
        else:
            m3u_content = "\n".join(["#EXTM3U", *(f.name for f in folder_files)]) + "\n"
            zf.writestr(m3u_arcname, m3u_content.encode("utf-8"))


def _build_job_zip_buffer(
    job_id: str, files: list[Path], dest_dir: Path, *, is_playlist: bool, include_m3u: bool
) -> tuple[io.BytesIO, str]:
    buffer = io.BytesIO()
    added_arcnames: set[str] = set()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_STORED) as zf:
        for file_path in files:
            arcname = _resolve_zip_arcname(file_path, dest_dir)
            zf.write(file_path.resolve(), arcname=arcname)
            added_arcnames.add(arcname.replace("\\", "/"))
        if include_m3u and is_playlist:
            _append_playlist_m3u_to_zip(zf, files, dest_dir, added_arcnames)
    buffer.seek(0)
    first_parent = files[0].parent.name
    zip_stem = first_parent if files[0].parent.resolve() != dest_dir and first_parent else f"playlist-{job_id}"
    return buffer, f"{zip_stem}.zip"


def _handle_download_job_zip(job_manager: JobManager, job_id: str) -> Response | tuple[Response, int]:
    job = job_manager.get_job(job_id)
    if job is None:
        return jsonify({"error": "Job not found"}), 404
    files = [p for p in job.promoted_files if p.is_file()]
    if not files:
        return jsonify({"error": "No audio files available for ZIP"}), 404
    try:
        buffer, download_name = _build_job_zip_buffer(
            job_id,
            files,
            job.request.dest_dir.resolve(),
            is_playlist=job.request.is_playlist,
            include_m3u=request.args.get("include_m3u") == "1",
        )
    except OSError as exc:
        logger.exception("Failed to build ZIP for job %s", job_id)
        return jsonify({"error": f"Failed to build ZIP archive: {exc}"}), 500
    return send_file(buffer, mimetype="application/zip", as_attachment=True, download_name=download_name)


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


def _handle_clear_failed_jobs(job_manager: JobManager) -> tuple[Response, int]:
    clear_fn = getattr(job_manager, "clear_failed_jobs", None)
    cleared = clear_fn() if callable(clear_fn) else 0
    logger.info("Cleared failed jobs: count=%d", cleared)
    return jsonify({"cleared": cleared}), 200


def _handle_clear_queue(job_manager: JobManager) -> tuple[Response, int]:
    clear_fn = getattr(job_manager, "clear_queue", None)
    result = clear_fn() if callable(clear_fn) else {"cancelled_jobs": 0, "drained_jobs": 0, "deleted_items": 0}
    logger.info("Cleared queue: %s", result)
    return jsonify({"ok": True, **result}), 200


def _handle_pause_queue(job_manager: JobManager, paused: bool) -> tuple[Response, int]:
    fn = getattr(job_manager, "pause_queue" if paused else "resume_queue", None)
    if callable(fn):
        fn()
    return jsonify({"ok": True, "paused": paused}), 200


def _handle_prioritize_job(job_manager: JobManager, job_id: str) -> tuple[Response, int]:
    fn = getattr(job_manager, "prioritize_job", None)
    prioritized = bool(fn(job_id)) if callable(fn) else False
    return jsonify({"ok": True, "job_id": job_id, "prioritized": prioritized}), 200


def _handle_search_alternative(job_manager: JobManager) -> tuple[Response, int]:
    payload = _get_json_payload()
    title = str(payload.get("title") or "").strip()
    artist = str(payload.get("artist") or "").strip()
    raw_query = str(payload.get("query") or "").strip()
    query = f"{artist} {title}".strip() if artist and title else (title or raw_query)
    if not query:
        return jsonify({"results": []}), 200
    downloader = getattr(job_manager, "_downloader", None)
    search_fn = getattr(downloader, "search_alternatives", None)
    results = search_fn(query, limit=5) if callable(search_fn) else []
    return jsonify({"results": results}), 200


def _handle_get_job(job_manager: JobManager, job_id: str) -> tuple[Response, int]:
    job = job_manager.get_job(job_id)
    if job is None:
        return jsonify({"error": "Job not found"}), 404
    return jsonify(job.to_dict()), 200


def _handle_cancel_job(job_manager: JobManager, job_id: str) -> tuple[Response, int]:
    cancelled = job_manager.cancel_job(job_id)
    if not cancelled:
        return jsonify({"error": "Job not found"}), 404
    logger.info("Cancelled download job %s", job_id)
    job = job_manager.get_job(job_id)
    return jsonify({"job_id": job_id, "status": job.status if job else "cancelled"}), 200


def create_downloads_blueprint(
    *,
    job_manager: JobManager,
    event_bus: EventBusPort,
    fs: FileSystemPort,
) -> Blueprint:
    """Build the Blueprint for download job lifecycle, SSE, and artifact downloads."""
    bp = Blueprint("downloads", __name__)
    routes: tuple[tuple[str, str, Any, list[str]], ...] = (
        ("/api/jobs", "create_job", lambda: _handle_create_job(job_manager, fs), ["POST"]),
        ("/api/jobs/clear-failed", "clear_failed_jobs", lambda: _handle_clear_failed_jobs(job_manager), ["POST"]),
        ("/api/queue/clear", "clear_queue", lambda: _handle_clear_queue(job_manager), ["POST"]),
        ("/api/queue/pause", "pause_queue", lambda: _handle_pause_queue(job_manager, True), ["POST"]),
        ("/api/queue/resume", "resume_queue", lambda: _handle_pause_queue(job_manager, False), ["POST"]),
        ("/api/search-alternative", "search_alternative", lambda: _handle_search_alternative(job_manager), ["POST"]),
        ("/api/jobs", "list_jobs", lambda: _handle_list_jobs(job_manager), ["GET"]),
        ("/api/jobs/<job_id>", "get_job", lambda job_id: _handle_get_job(job_manager, job_id), ["GET"]),
        ("/api/jobs/<job_id>/prioritize", "prioritize_job", lambda job_id: _handle_prioritize_job(job_manager, job_id), ["POST"]),
        ("/api/jobs/<job_id>/retry", "retry_job", lambda job_id: _handle_retry_job(job_manager, job_id), ["POST"]),
        ("/api/jobs/<job_id>/cancel", "cancel_job", lambda job_id: _handle_cancel_job(job_manager, job_id), ["POST"]),
        ("/api/jobs/<job_id>/audio/<int:index>", "stream_job_audio",
         lambda job_id, index: _handle_stream_job_audio(job_manager, job_id, index), ["GET"]),
        ("/api/jobs/<job_id>/zip", "download_job_zip", lambda job_id: _handle_download_job_zip(job_manager, job_id), ["GET"]),
        ("/api/jobs/<job_id>/events", "job_events", lambda job_id: _handle_job_events(job_manager, event_bus, job_id), ["GET"]),
    )
    for rule, endpoint, view_func, methods in routes:
        bp.add_url_rule(rule, endpoint, view_func, methods=methods)
    return bp
