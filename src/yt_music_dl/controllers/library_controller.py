"""Music library browsing, Range audio streaming, and playlist sync Blueprint."""

from __future__ import annotations

import logging
import mimetypes
import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from flask import Blueprint, Response, jsonify, request, send_file

try:
    from yt_dlp.utils import YoutubeDLError
except ImportError:  # pragma: no cover
    YoutubeDLError = RuntimeError  # type: ignore[misc, assignment]

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.models import ALLOWED_AUDIO_FORMATS, AudioFormat, DownloadRequest
from yt_music_dl.ports import FileSystemPort
from yt_music_dl.validation import (
    ValidationError,
    clean_track_title,
    resolve_safe_library_path,
    validate_destination_dir,
    validate_youtube_url,
)

if TYPE_CHECKING:
    from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter
    from yt_music_dl.job_manager import JobManager

logger = logging.getLogger(__name__)
_SYNC_ERRORS = (
    YoutubeDLError,
    RuntimeError,
    OSError,
    ValueError,
    TypeError,
    LookupError,
)
_RANGE_HEADER_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_TRACK_INDEX_PREFIX_RE = re.compile(r"^(\d{1,3})\s*-\s*(.+)$")
_AUDIO_MIME_OVERRIDES = {
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".opus": "audio/opus",
    ".ogg": "audio/ogg", ".wav": "audio/wav", ".flac": "audio/flac", ".aac": "audio/aac",
}


def _guess_audio_mimetype(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    if ext in _AUDIO_MIME_OVERRIDES:
        return _AUDIO_MIME_OVERRIDES[ext]
    return mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"


def _parse_byte_range(range_header: str, file_size: int) -> tuple[int, int] | None:
    match = _RANGE_HEADER_RE.match(range_header.strip())
    if not match or file_size == 0:
        return None
    start_str, end_str = match.groups()
    if not start_str and not end_str:
        return None
    if start_str:
        start = int(start_str)
        end = int(end_str) if end_str else file_size - 1
    else:
        suffix_len = int(end_str)
        if suffix_len <= 0:
            return None
        start, end = max(file_size - suffix_len, 0), file_size - 1
    return (start, min(end, file_size - 1)) if start < file_size and end >= start else None


def _serve_audio_with_range(file_path: Path) -> Response:
    """Serve an audio file with HTTP Range (206 Partial Content) support."""
    mime = _guess_audio_mimetype(file_path)
    file_size = file_path.stat().st_size
    range_header = request.headers.get("Range")
    if not range_header:
        resp = send_file(file_path, mimetype=mime, conditional=True)
        resp.headers.setdefault("Accept-Ranges", "bytes")
        return resp
    byte_range = _parse_byte_range(range_header, file_size)
    if byte_range is None:
        return Response(status=416, headers={"Content-Range": f"bytes */{file_size}"})
    start, end = byte_range
    with file_path.open("rb") as fh:
        fh.seek(start)
        data = fh.read(end - start + 1)
    headers = {"Content-Range": f"bytes {start}-{end}/{file_size}", "Accept-Ranges": "bytes", "Content-Length": str(len(data))}
    return Response(data, status=206, mimetype=mime, headers=headers)


def _index_stem_tokens(stems: Iterable[str]) -> tuple[set[int], set[str]]:
    present_indices: set[int] = set()
    present_stems: set[str] = set()
    for stem in stems:
        present_stems.add(stem.lower())
        match = _TRACK_INDEX_PREFIX_RE.match(stem)
        if match:
            present_indices.add(int(match.group(1)))
            present_stems.add(match.group(2).strip().lower())
    return present_indices, present_stems


def _iter_missing_tracks(
    tracks: list[Any], present_indices: set[int], present_stems: set[str], fs: FileSystemPort
) -> Iterator[tuple[int, str, dict[str, Any]]]:
    for idx_pos, tr in enumerate(tracks, start=1):
        if not isinstance(tr, dict):
            continue
        t_idx = int(tr.get("index") or idx_pos)
        t_title = clean_track_title(str(tr.get("title") or f"Pista {t_idx}"))
        if t_idx not in present_indices and fs.sanitize_name(t_title).lower() not in present_stems:
            yield t_idx, t_title, tr


def _find_missing_playlist_tracks(
    tracks: list[Any], pl_dir: Path, fs: FileSystemPort
) -> tuple[list[int], list[dict[str, Any]]]:
    stems = (f.stem for f in pl_dir.iterdir() if f.is_file()) if pl_dir.is_dir() else ()
    present_indices, present_stems = _index_stem_tokens(stems)
    missing_indices: list[int] = []
    missing_tracks: list[dict[str, Any]] = []
    for t_idx, _title, tr in _iter_missing_tracks(tracks, present_indices, present_stems, fs):
        missing_indices.append(t_idx)
        missing_tracks.append(tr)
    return missing_indices, missing_tracks


def _build_playlist_summary(
    folder_key: str, folder_tracks: list[dict[str, Any]], saved: dict[str, Any] | None, fs: FileSystemPort
) -> dict[str, Any]:
    present_indices, present_stems = _index_stem_tokens(Path(str(tr.get("name") or "")).stem for tr in folder_tracks)
    saved_dict = saved if isinstance(saved, dict) else {}
    saved_tracks = saved_dict.get("tracks")
    saved_expected = int(saved_dict.get("expected_count") or 0)
    if isinstance(saved_tracks, list) and saved_tracks:
        missing = [
            {"index": t_idx, "id": tr.get("id"), "title": t_title, "url": tr.get("url")}
            for t_idx, t_title, tr in _iter_missing_tracks(saved_tracks, present_indices, present_stems, fs)
        ]
        expected_count = max(len(folder_tracks), saved_expected, len(saved_tracks))
    else:
        max_idx = max(present_indices, default=0)
        expected_count = max(len(folder_tracks), max_idx, saved_expected)
        missing = (
            [{"index": i, "title": f"Pista {i}"} for i in range(1, max_idx + 1) if i not in present_indices]
            if max_idx > len(folder_tracks) and folder_key and folder_key != "Sencillos"
            else []
        )
    return {
        "name": folder_key or "Raíz", "folder": folder_key, "downloaded_count": len(folder_tracks),
        "expected_count": expected_count, "missing": missing, "missing_count": len(missing),
        "url": saved_dict.get("url"), "thumbnail_url": saved_dict.get("thumbnail_url"), "tracks": folder_tracks,
    }


def _parse_format_and_quality(payload: dict[str, Any]) -> tuple[AudioFormat, str]:
    raw_format = str(payload.get("format", "mp3")).lower()
    raw_quality = str(payload.get("quality", "192")).lower()
    return (
        cast(AudioFormat, raw_format if raw_format in ALLOWED_AUDIO_FORMATS else "mp3"),
        raw_quality if raw_quality in {"320", "192", "best"} else "192",
    )


def _resolve_library_dir_from_request(fs: FileSystemPort) -> Path:
    raw_dest = request.args.get("dest_dir")
    return fs.resolve_dir(raw_dest) if raw_dest and raw_dest.strip() else fs.default_music_dir().resolve()


def _filter_library_items(items: list[dict[str, Any]], query: str, fmt: str) -> list[dict[str, Any]]:
    if query:
        items = [
            it for it in items
            if query in str(it.get("name", "")).lower()
            or query in str(it.get("relative_path", "")).lower()
            or query in str(it.get("folder", "")).lower()
        ]
    return [it for it in items if str(it.get("format", "")).lower() == fmt] if fmt else items


def _include_empty_saved_playlists(
    grouped: dict[str, list[dict[str, Any]]],
    saved_by_folder: dict[str, dict[str, Any]],
    library_dir: Path,
    fs: FileSystemPort,
    query: str,
) -> None:
    lib_dir_str = str(library_dir)
    for folder_key, pl in saved_by_folder.items():
        if folder_key in grouped:
            continue
        pl_dest = str(pl.get("dest_dir") or "").strip()
        if pl_dest:
            try:
                resolved_dest = str(fs.resolve_dir(pl_dest))
            except (OSError, ValueError):
                resolved_dest = pl_dest
            if resolved_dest != lib_dir_str:
                continue
        pl_title = str(pl.get("title") or folder_key)
        if not query or query in folder_key.lower() or query in pl_title.lower():
            grouped[folder_key] = []


def _handle_list_library(job_manager: JobManager, fs: FileSystemPort) -> tuple[Response, int]:
    try:
        library_dir = _resolve_library_dir_from_request(fs)
    except (OSError, ValueError) as exc:
        logger.warning("Invalid library directory requested: %s", exc)
        return jsonify({"error": f"Invalid library directory: {exc}"}), 400

    list_fn = getattr(fs, "list_audio_files", None)
    raw_items = list_fn(library_dir) if callable(list_fn) else LocalFileSystemAdapter().list_audio_files(library_dir)
    query, fmt = (request.args.get("q") or "").strip().lower(), (request.args.get("format") or "").strip().lower()
    items = _filter_library_items(raw_items, query, fmt)

    list_playlists_fn = getattr(job_manager, "list_saved_playlists", None)
    saved_list = list_playlists_fn() if callable(list_playlists_fn) else []
    saved_by_folder = {str(pl.get("folder_name", "")): pl for pl in saved_list if pl.get("folder_name")}
    grouped: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        grouped.setdefault(str(it.get("folder") or ""), []).append(it)
    if not fmt:
        _include_empty_saved_playlists(grouped, saved_by_folder, library_dir, fs, query)

    playlists_out = [
        _build_playlist_summary(k, v, saved_by_folder.get(k) or saved_by_folder.get(k or "Raíz"), fs)
        for k, v in sorted(grouped.items(), key=lambda kv: kv[0].lower())
    ]
    list_queue_fn = getattr(job_manager, "list_queue_items", None)
    queue_items = list_queue_fn(limit=200) if callable(list_queue_fn) else []
    return jsonify({"directory": str(library_dir), "tracks": items, "playlists": playlists_out, "queue_items": queue_items}), 200


def _sync_single_playlist(
    job_manager: JobManager,
    fs: FileSystemPort,
    preview_adapter: YtDlpAdapter,
    *,
    clean_url: str,
    dest_path: Path,
    folder: str,
    audio_format: AudioFormat,
    quality: str,
) -> dict[str, Any]:
    metadata = preview_adapter.preview(clean_url, refresh=True)
    tracks = metadata.get("tracks") or []
    pl_title = str(metadata.get("title") or folder or "Playlist")
    folder_name = folder or fs.sanitize_name(pl_title)
    missing_indices, missing_tracks = _find_missing_playlist_tracks(tracks, dest_path / folder_name, fs)
    if hasattr(job_manager, "save_playlist_meta"):
        job_manager.save_playlist_meta(
            folder_name=folder_name, url=clean_url, title=pl_title,
            thumbnail_url=metadata.get("thumbnail") or metadata.get("thumbnail_url"),
            expected_count=len(tracks), tracks=tracks, dest_dir=str(dest_path),
        )
    if not missing_indices:
        return {"status": "up_to_date", "missing_count": 0, "folder": folder_name}
    req = DownloadRequest(
        url=clean_url, dest_dir=dest_path, audio_format=audio_format, is_playlist=True,
        quality=quality, selected_tracks=tuple(missing_indices), skip_duplicates=True,
        track_metadata=tuple(missing_tracks),
    )
    job = job_manager.submit_job(req)
    return {"status": "queued", "job_id": job.job_id, "folder": folder_name, "missing_count": len(missing_indices)}


def _handle_sync_playlist(
    job_manager: JobManager, fs: FileSystemPort, preview_adapter: YtDlpAdapter
) -> tuple[Response, int]:
    payload: dict[str, Any] = request.get_json(silent=True) or {}
    folder = str(payload.get("folder") or "").strip()
    raw_url = str(payload.get("url") or "").strip()
    raw_dest = str(payload.get("dest_dir") or fs.default_music_dir())
    audio_format, raw_quality = _parse_format_and_quality(payload)
    if not raw_url and folder and hasattr(job_manager, "get_saved_playlist"):
        raw_url = str((job_manager.get_saved_playlist(folder) or {}).get("url") or "")
    if not raw_url:
        return jsonify({"error": "No hay URL guardada para esta playlist."}), 400
    try:
        clean_url, dest_path = validate_youtube_url(raw_url), validate_destination_dir(raw_dest, fs)
    except ValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    try:
        result = _sync_single_playlist(
            job_manager, fs, preview_adapter, clean_url=clean_url, dest_path=dest_path,
            folder=folder, audio_format=audio_format, quality=raw_quality,
        )
    except _SYNC_ERRORS as exc:
        logger.warning("Playlist sync failed for %s: %s", folder or clean_url, exc)
        return jsonify({"error": f"No se pudo inspeccionar la playlist: {exc}"}), 422
    return jsonify(result), (201 if result["status"] == "queued" else 200)


def _handle_sync_all_playlists(
    job_manager: JobManager, fs: FileSystemPort, preview_adapter: YtDlpAdapter
) -> tuple[Response, int]:
    payload: dict[str, Any] = request.get_json(silent=True) or {}
    raw_dest = str(payload.get("dest_dir") or fs.default_music_dir())
    audio_format, raw_quality = _parse_format_and_quality(payload)
    try:
        dest_path = validate_destination_dir(raw_dest, fs)
    except ValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    saved_list = (
        job_manager.list_saved_playlists() if hasattr(job_manager, "list_saved_playlists") else []
    )
    queued_jobs: list[dict[str, Any]] = []
    up_to_date: list[str] = []
    errors: list[dict[str, str]] = []
    for pl in saved_list:
        pl_url, folder_name = str(pl.get("url") or "").strip(), str(pl.get("folder_name") or "").strip()
        if not pl_url or not folder_name:
            continue
        try:
            result = _sync_single_playlist(
                job_manager, fs, preview_adapter, clean_url=validate_youtube_url(pl_url),
                dest_path=dest_path, folder=folder_name, audio_format=audio_format, quality=raw_quality,
            )
        except _SYNC_ERRORS as exc:
            logger.warning("Sync-all failed for playlist %s: %s", folder_name, exc)
            errors.append({"folder": folder_name, "error": str(exc)})
            continue
        if result["status"] == "up_to_date":
            up_to_date.append(folder_name)
        else:
            queued_jobs.append({"job_id": result["job_id"], "folder": folder_name, "missing_count": result["missing_count"]})
    return jsonify({"queued_jobs": queued_jobs, "up_to_date": up_to_date, "errors": errors}), 200


def create_library_blueprint(
    *, job_manager: JobManager, fs: FileSystemPort, preview_adapter: YtDlpAdapter
) -> Blueprint:
    """Build the Blueprint for library listing, audio streaming, and playlist sync."""
    bp = Blueprint("library", __name__)

    @bp.get("/api/library")
    def list_library() -> tuple[Response, int]:
        return _handle_list_library(job_manager, fs)

    @bp.get("/api/library/audio")
    def stream_library_audio() -> Response | tuple[Response, int]:
        raw_path = request.args.get("path", "")
        try:
            library_dir = _resolve_library_dir_from_request(fs)
        except (OSError, ValueError) as exc:
            return jsonify({"error": f"Invalid library directory: {exc}"}), 400
        try:
            target = resolve_safe_library_path(library_dir, raw_path)
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 403
        return _serve_audio_with_range(target) if target.is_file() else (jsonify({"error": "Audio file not found"}), 404)

    @bp.post("/api/library/sync-playlist")
    def sync_playlist() -> tuple[Response, int]:
        return _handle_sync_playlist(job_manager, fs, preview_adapter)

    @bp.post("/api/library/sync-all")
    def sync_all_playlists() -> tuple[Response, int]:
        return _handle_sync_all_playlists(job_manager, fs, preview_adapter)

    return bp
