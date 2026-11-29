"""Music library browsing, Range audio streaming, and playlist sync Blueprint."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast
import mimetypes
import re

from flask import Blueprint, Response, jsonify, request, send_file

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.ytdlp_adapter import YtDlpAdapter
from yt_music_dl.job_manager import JobManager
from yt_music_dl.models import ALLOWED_AUDIO_FORMATS, AudioFormat, DownloadRequest
from yt_music_dl.ports import FileSystemPort
from yt_music_dl.validation import (
    ValidationError,
    clean_track_title,
    resolve_safe_library_path,
    validate_destination_dir,
    validate_youtube_url,
)

_RANGE_HEADER_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_TRACK_INDEX_PREFIX_RE = re.compile(r"^(\d{1,3})\s*-\s*(.+)$")
_AUDIO_MIME_OVERRIDES = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".opus": "audio/opus",
    ".ogg": "audio/ogg",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
}


def _guess_audio_mimetype(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    if ext in _AUDIO_MIME_OVERRIDES:
        return _AUDIO_MIME_OVERRIDES[ext]
    guessed, _ = mimetypes.guess_type(str(file_path))
    return guessed or "application/octet-stream"


def _serve_audio_with_range(file_path: Path) -> Response:
    """Serve an audio file with HTTP Range (206 Partial Content) support."""
    mime = _guess_audio_mimetype(file_path)
    file_size = file_path.stat().st_size
    range_header = request.headers.get("Range")

    if not range_header:
        resp = send_file(file_path, mimetype=mime, conditional=True)
        resp.headers.setdefault("Accept-Ranges", "bytes")
        return resp

    match = _RANGE_HEADER_RE.match(range_header.strip())
    if not match or file_size == 0:
        return Response(status=416, headers={"Content-Range": f"bytes */{file_size}"})

    start_str, end_str = match.groups()
    if not start_str and not end_str:
        return Response(status=416, headers={"Content-Range": f"bytes */{file_size}"})

    if start_str:
        start = int(start_str)
        end = int(end_str) if end_str else file_size - 1
    else:
        suffix_len = int(end_str)
        if suffix_len <= 0:
            return Response(status=416, headers={"Content-Range": f"bytes */{file_size}"})
        start = max(file_size - suffix_len, 0)
        end = file_size - 1

    if start >= file_size or end < start:
        return Response(status=416, headers={"Content-Range": f"bytes */{file_size}"})

    end = min(end, file_size - 1)
    chunk_len = end - start + 1
    with file_path.open("rb") as fh:
        fh.seek(start)
        data = fh.read(chunk_len)

    return Response(
        data,
        status=206,
        mimetype=mime,
        headers={
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(len(data)),
        },
    )


def _collect_present_tracks(pl_dir: Path) -> tuple[set[int], set[str]]:
    present_indices: set[int] = set()
    present_stems: set[str] = set()
    if not pl_dir.is_dir():
        return present_indices, present_stems
    for f in pl_dir.iterdir():
        if f.is_file():
            present_stems.add(f.stem.lower())
            m = _TRACK_INDEX_PREFIX_RE.match(f.stem)
            if m:
                present_indices.add(int(m.group(1)))
                present_stems.add(m.group(2).strip().lower())
    return present_indices, present_stems


def _find_missing_playlist_tracks(
    tracks: list[Any],
    pl_dir: Path,
    fs: FileSystemPort,
) -> tuple[list[int], list[dict[str, Any]]]:
    present_indices, present_stems = _collect_present_tracks(pl_dir)
    missing_indices: list[int] = []
    missing_tracks: list[dict[str, Any]] = []
    for idx_pos, tr in enumerate(tracks, start=1):
        if not isinstance(tr, dict):
            continue
        t_idx = int(tr.get("index") or idx_pos)
        t_title = clean_track_title(str(tr.get("title") or f"Pista {t_idx}"))
        if t_idx not in present_indices and fs.sanitize_name(t_title).lower() not in present_stems:
            missing_indices.append(t_idx)
            missing_tracks.append(tr)
    return missing_indices, missing_tracks


def _build_playlist_summary(
    folder_key: str,
    folder_tracks: list[dict[str, Any]],
    saved: dict[str, Any] | None,
    fs: FileSystemPort,
) -> dict[str, Any]:
    display_name = folder_key or "Raíz"
    present_indices: set[int] = set()
    present_stems: set[str] = set()
    for tr in folder_tracks:
        stem = Path(str(tr.get("name") or "")).stem
        present_stems.add(stem.lower())
        m = _TRACK_INDEX_PREFIX_RE.match(stem)
        if m:
            present_indices.add(int(m.group(1)))
            present_stems.add(m.group(2).strip().lower())

    missing: list[dict[str, Any]] = []
    saved_tracks = saved.get("tracks") if isinstance(saved, dict) else None
    if isinstance(saved_tracks, list) and saved_tracks:
        for idx_pos, st in enumerate(saved_tracks, start=1):
            if not isinstance(st, dict):
                continue
            t_idx = int(st.get("index") or idx_pos)
            t_title = clean_track_title(str(st.get("title") or f"Pista {t_idx}"))
            sanitized_title = fs.sanitize_name(t_title).lower()
            if t_idx not in present_indices and sanitized_title not in present_stems:
                missing.append(
                    {
                        "index": t_idx,
                        "id": st.get("id"),
                        "title": t_title,
                        "url": st.get("url"),
                    }
                )
        expected_count = max(
            len(folder_tracks),
            int(saved.get("expected_count") or 0),
            len(saved_tracks),
        )
    else:
        max_idx = max(present_indices) if present_indices else 0
        expected_count = max(
            len(folder_tracks),
            max_idx,
            int((saved or {}).get("expected_count") or 0),
        )
        if max_idx > len(folder_tracks) and folder_key and folder_key != "Sencillos":
            for i in range(1, max_idx + 1):
                if i not in present_indices:
                    missing.append({"index": i, "title": f"Pista {i}"})

    return {
        "name": display_name,
        "folder": folder_key,
        "downloaded_count": len(folder_tracks),
        "expected_count": expected_count,
        "missing": missing,
        "missing_count": len(missing),
        "url": saved.get("url") if isinstance(saved, dict) else None,
        "thumbnail_url": saved.get("thumbnail_url") if isinstance(saved, dict) else None,
        "tracks": folder_tracks,
    }


def _parse_format_and_quality(payload: dict[str, Any]) -> tuple[AudioFormat, str]:
    raw_format = str(payload.get("format", "mp3")).lower()
    if raw_format not in ALLOWED_AUDIO_FORMATS:
        raw_format = "mp3"
    raw_quality = str(payload.get("quality", "192")).lower()
    if raw_quality not in {"320", "192", "best"}:
        raw_quality = "192"
    return cast(AudioFormat, raw_format), raw_quality


def create_library_blueprint(
    *,
    job_manager: JobManager,
    fs: FileSystemPort,
    preview_adapter: YtDlpAdapter,
) -> Blueprint:
    """Build the Blueprint for library listing, audio streaming, and playlist sync."""
    bp = Blueprint("library", __name__)

    def _resolve_library_dir() -> Path:
        raw_dest = request.args.get("dest_dir")
        if raw_dest and raw_dest.strip():
            return fs.resolve_dir(raw_dest)
        return fs.default_music_dir().resolve()

    @bp.get("/api/library")
    def list_library() -> tuple[Response, int]:
        try:
            library_dir = _resolve_library_dir()
        except (OSError, ValueError) as exc:
            return jsonify({"error": f"Invalid library directory: {exc}"}), 400

        list_fn = getattr(fs, "list_audio_files", None)
        items = (
            list_fn(library_dir)
            if callable(list_fn)
            else LocalFileSystemAdapter().list_audio_files(library_dir)
        )

        query = (request.args.get("q") or "").strip().lower()
        fmt = (request.args.get("format") or "").strip().lower()
        if query:
            items = [
                it
                for it in items
                if query in str(it.get("name", "")).lower()
                or query in str(it.get("relative_path", "")).lower()
                or query in str(it.get("folder", "")).lower()
            ]
        if fmt:
            items = [it for it in items if str(it.get("format", "")).lower() == fmt]

        list_playlists_fn = getattr(job_manager, "list_saved_playlists", None)
        saved_list = list_playlists_fn() if callable(list_playlists_fn) else []
        saved_by_folder: dict[str, dict[str, Any]] = {
            str(pl.get("folder_name", "")): pl for pl in saved_list if pl.get("folder_name")
        }

        grouped: dict[str, list[dict[str, Any]]] = {}
        for it in items:
            grouped.setdefault(str(it.get("folder") or ""), []).append(it)

        if not fmt:
            lib_dir_str = str(library_dir)
            for folder_key, pl in saved_by_folder.items():
                if folder_key in grouped:
                    continue
                pl_dest = str(pl.get("dest_dir") or "").strip()
                if pl_dest:
                    try:
                        if str(fs.resolve_dir(pl_dest)) != lib_dir_str:
                            continue
                    except Exception:
                        if pl_dest != lib_dir_str:
                            continue
                pl_title = str(pl.get("title") or folder_key)
                if query and query not in folder_key.lower() and query not in pl_title.lower():
                    continue
                grouped[folder_key] = []

        playlists_out = [
            _build_playlist_summary(
                folder_key,
                folder_tracks,
                saved_by_folder.get(folder_key) or saved_by_folder.get(folder_key or "Raíz"),
                fs,
            )
            for folder_key, folder_tracks in sorted(grouped.items(), key=lambda kv: kv[0].lower())
        ]

        list_queue_fn = getattr(job_manager, "list_queue_items", None)
        queue_items = list_queue_fn(limit=200) if callable(list_queue_fn) else []

        return (
            jsonify(
                {
                    "directory": str(library_dir),
                    "tracks": items,
                    "playlists": playlists_out,
                    "queue_items": queue_items,
                }
            ),
            200,
        )

    @bp.get("/api/library/audio")
    def stream_library_audio() -> Response | tuple[Response, int]:
        raw_path = request.args.get("path", "")
        try:
            library_dir = _resolve_library_dir()
        except (OSError, ValueError) as exc:
            return jsonify({"error": f"Invalid library directory: {exc}"}), 400

        try:
            target = resolve_safe_library_path(library_dir, raw_path)
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 403

        if not target.is_file():
            return jsonify({"error": "Audio file not found"}), 404

        return _serve_audio_with_range(target)

    @bp.post("/api/library/sync-playlist")
    def sync_playlist() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        folder = str(payload.get("folder") or "").strip()
        raw_url = str(payload.get("url") or "").strip()
        raw_dest = str(payload.get("dest_dir") or fs.default_music_dir())
        audio_format, raw_quality = _parse_format_and_quality(payload)

        if not raw_url and folder and hasattr(job_manager, "get_saved_playlist"):
            saved = job_manager.get_saved_playlist(folder)
            if saved:
                raw_url = str(saved.get("url") or "")

        if not raw_url:
            return jsonify({"error": "No hay URL guardada para esta playlist."}), 400

        try:
            clean_url = validate_youtube_url(raw_url)
            dest_path = validate_destination_dir(raw_dest, fs)
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 400

        try:
            metadata = preview_adapter.preview(clean_url, refresh=True)
        except Exception as exc:
            return jsonify({"error": f"No se pudo inspeccionar la playlist: {exc}"}), 422

        tracks = metadata.get("tracks") or []
        pl_title = str(metadata.get("title") or folder or "Playlist")
        folder_name = folder or fs.sanitize_name(pl_title)
        missing_indices, missing_tracks = _find_missing_playlist_tracks(
            tracks, dest_path / folder_name, fs
        )

        if hasattr(job_manager, "save_playlist_meta"):
            job_manager.save_playlist_meta(
                folder_name=folder_name,
                url=clean_url,
                title=pl_title,
                thumbnail_url=metadata.get("thumbnail") or metadata.get("thumbnail_url"),
                expected_count=len(tracks),
                tracks=tracks,
                dest_dir=str(dest_path),
            )

        if not missing_indices:
            return jsonify({"status": "up_to_date", "missing_count": 0, "folder": folder_name}), 200

        req = DownloadRequest(
            url=clean_url,
            dest_dir=dest_path,
            audio_format=audio_format,
            is_playlist=True,
            quality=raw_quality,
            selected_tracks=tuple(missing_indices),
            skip_duplicates=True,
            track_metadata=tuple(missing_tracks),
        )
        job = job_manager.submit_job(req)
        return (
            jsonify(
                {
                    "status": "queued",
                    "job_id": job.job_id,
                    "folder": folder_name,
                    "missing_count": len(missing_indices),
                }
            ),
            201,
        )

    @bp.post("/api/library/sync-all")
    def sync_all_playlists() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        raw_dest = str(payload.get("dest_dir") or fs.default_music_dir())
        audio_format, raw_quality = _parse_format_and_quality(payload)

        try:
            dest_path = validate_destination_dir(raw_dest, fs)
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 400

        saved_list = (
            job_manager.list_saved_playlists()
            if hasattr(job_manager, "list_saved_playlists")
            else []
        )
        queued_jobs: list[dict[str, Any]] = []
        up_to_date: list[str] = []
        errors: list[dict[str, str]] = []

        for pl in saved_list:
            pl_url = str(pl.get("url") or "").strip()
            folder_name = str(pl.get("folder_name") or "").strip()
            if not pl_url or not folder_name:
                continue
            try:
                clean_url = validate_youtube_url(pl_url)
                metadata = preview_adapter.preview(clean_url, refresh=True)
            except Exception as exc:
                errors.append({"folder": folder_name, "error": str(exc)})
                continue

            tracks = metadata.get("tracks") or []
            missing_indices, missing_tracks = _find_missing_playlist_tracks(
                tracks, dest_path / folder_name, fs
            )

            if hasattr(job_manager, "save_playlist_meta"):
                job_manager.save_playlist_meta(
                    folder_name=folder_name,
                    url=clean_url,
                    title=str(metadata.get("title") or folder_name),
                    thumbnail_url=metadata.get("thumbnail") or metadata.get("thumbnail_url"),
                    expected_count=len(tracks),
                    tracks=tracks,
                    dest_dir=str(dest_path),
                )

            if not missing_indices:
                up_to_date.append(folder_name)
                continue

            req = DownloadRequest(
                url=clean_url,
                dest_dir=dest_path,
                audio_format=audio_format,
                is_playlist=True,
                quality=raw_quality,
                selected_tracks=tuple(missing_indices),
                skip_duplicates=True,
                track_metadata=tuple(missing_tracks),
            )
            job = job_manager.submit_job(req)
            queued_jobs.append(
                {
                    "job_id": job.job_id,
                    "folder": folder_name,
                    "missing_count": len(missing_indices),
                }
            )

        return (
            jsonify(
                {
                    "queued_jobs": queued_jobs,
                    "up_to_date": up_to_date,
                    "errors": errors,
                }
            ),
            200,
        )

    return bp
