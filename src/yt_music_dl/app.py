"""Flask application factory, local security middleware, REST/SSE endpoints, and Waitress entrypoint."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast
from urllib.parse import urlparse
import io
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import zipfile

from flask import Flask, Response, jsonify, render_template, request, send_file, stream_with_context

from yt_music_dl.adapters.fs_adapter import LocalFileSystemAdapter
from yt_music_dl.adapters.sqlite_adapter import SqlitePersistenceAdapter
from yt_music_dl.adapters.ytdlp_adapter import (
    SystemPreflightAdapter,
    YtDlpAdapter,
    _check_ytdlp_status,
)
from yt_music_dl.event_bus import InMemoryEventBus
from yt_music_dl.job_manager import JobManager
from yt_music_dl.models import ALLOWED_AUDIO_FORMATS, AudioFormat, DownloadRequest
from yt_music_dl.ports import EventBusPort, FileSystemPort, PreflightPort
from yt_music_dl.validation import (
    ValidationError,
    clean_track_title,
    is_playlist_url,
    resolve_safe_library_path,
    validate_destination_dir,
    validate_youtube_url,
)

ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})
_RANGE_HEADER_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_PLACEHOLDER_TITLE_RE = re.compile(r"^(?:undefined|null|none|entry-\d+|track-\d+)$", re.IGNORECASE)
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
        return Response(
            status=416,
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    start_str, end_str = match.groups()
    if not start_str and not end_str:
        return Response(
            status=416,
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    if start_str:
        start = int(start_str)
        end = int(end_str) if end_str else file_size - 1
    else:
        suffix_len = int(end_str)
        if suffix_len <= 0:
            return Response(
                status=416,
                headers={"Content-Range": f"bytes */{file_size}"},
            )
        start = max(file_size - suffix_len, 0)
        end = file_size - 1

    if start >= file_size or end < start:
        return Response(
            status=416,
            headers={"Content-Range": f"bytes */{file_size}"},
        )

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


def _is_valid_local_host(host_header: str | None) -> bool:
    if not host_header:
        return False
    hostname = host_header.split(":", 1)[0].strip().lower()
    return hostname in ALLOWED_LOCAL_HOSTS


def _is_same_origin(origin_header: str | None, host_header: str | None) -> bool:
    if not origin_header:
        return True
    if not host_header:
        return False
    parsed = urlparse(origin_header)
    return parsed.netloc.lower() == host_header.lower()


def create_app(
    *,
    job_manager: JobManager,
    event_bus: EventBusPort,
    fs: FileSystemPort,
    preflight: PreflightPort,
    csrf_token: str | None = None,
) -> Flask:
    """Construct and configure the Flask application without global side effects."""
    app = Flask(__name__, template_folder="templates")
    token = csrf_token or secrets.token_hex(24)
    app.config["CSRF_TOKEN"] = token
    preview_adapter = YtDlpAdapter()

    def _run_startup_preflight() -> dict[str, Any]:
        ffmpeg_info = preflight.check_ffmpeg()
        ytdlp_checker = getattr(preflight, "check_ytdlp", None)
        ytdlp_info = ytdlp_checker() if callable(ytdlp_checker) else _check_ytdlp_status()
        summary = {
            "ffmpeg": bool(ffmpeg_info.get("ffmpeg", ffmpeg_info.get("available"))),
            "ffprobe": bool(ffmpeg_info.get("ffprobe", ffmpeg_info.get("available"))),
            "yt_dlp": bool(ytdlp_info.get("available")),
            "yt_dlp_in_path": bool(ytdlp_info.get("path") or shutil.which("yt-dlp")),
        }
        missing = [name for name in ("ffmpeg", "ffprobe") if not summary[name]]
        if not summary["yt_dlp"]:
            missing.append("yt-dlp")
        if missing:
            app.logger.warning(
                "Dependencias faltantes al iniciar yt-music-dl: %s",
                ", ".join(missing),
            )
        return summary

    app.config["STARTUP_PREFLIGHT"] = _run_startup_preflight()

    @app.before_request
    def _enforce_local_security() -> Response | tuple[Response, int] | None:
        host_header = request.headers.get("Host")
        if host_header and not _is_valid_local_host(host_header):
            return jsonify({"error": "Invalid Host header"}), 403

        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("Origin")
            if not _is_same_origin(origin, host_header):
                return jsonify({"error": "Cross-origin request rejected"}), 403
            if not secrets.compare_digest(
                request.headers.get("X-CSRF-Token", ""), token
            ):
                return jsonify({"error": "Invalid CSRF token"}), 403
        return None

    @app.get("/")
    def index() -> str:
        return render_template("index.html", csrf_token=token)

    @app.get("/favicon.ico")
    def favicon_ico() -> Response:
        return app.send_static_file("favicon.svg")

    @app.get("/health")
    def liveness_health() -> tuple[Response, int]:
        check = preflight.check_ffmpeg()
        available = bool(check.get("available"))
        return (
            jsonify(
                {
                    "status": "ok",
                    "ffmpeg_available": available,
                    "details": check,
                }
            ),
            200,
        )

    @app.get("/api/health")
    def health() -> tuple[Response, int]:
        check = preflight.check_ffmpeg()
        ffmpeg_available = bool(check.get("available"))

        ytdlp_checker = getattr(preflight, "check_ytdlp", None)
        ytdlp_info = ytdlp_checker() if callable(ytdlp_checker) else _check_ytdlp_status()
        ytdlp_available = bool(ytdlp_info.get("available"))
        ytdlp_version = ytdlp_info.get("version")

        raw_dest = request.args.get("dest_dir") or str(fs.default_music_dir())
        dest_writable = False
        dest_error: str | None = None
        resolved_dest_str = str(raw_dest)
        try:
            resolved_dest = fs.resolve_dir(str(raw_dest))
            resolved_dest_str = str(resolved_dest)
            fs.ensure_writable(resolved_dest)
            dest_writable = True
        except Exception as exc:
            dest_error = str(exc)

        all_ok = ffmpeg_available and ytdlp_available and dest_writable
        details = {
            **check,
            "yt_dlp": ytdlp_info,
            "download_dir": {
                "path": resolved_dest_str,
                "writable": dest_writable,
                "error": dest_error,
            },
        }
        return (
            jsonify(
                {
                    "status": "ok" if all_ok else "degraded",
                    "ffmpeg_available": ffmpeg_available,
                    "yt_dlp_available": ytdlp_available,
                    "yt_dlp_version": ytdlp_version,
                    "download_dir": resolved_dest_str,
                    "download_dir_writable": dest_writable,
                    "details": details,
                }
            ),
            200 if all_ok else 503,
        )

    @app.get("/api/telemetry")
    def get_telemetry() -> tuple[Response, int]:
        telemetry_fn = getattr(job_manager, "get_telemetry", None)
        if callable(telemetry_fn):
            data = telemetry_fn()
        else:
            data = {
                "avg_track_ms": 0.0,
                "avg_extract_ms": 0.0,
                "avg_download_ms": 0.0,
                "avg_ffmpeg_ms": 0.0,
                "tracks_per_min": 0.0,
                "success_rate": 100.0,
                "quarantine_count": 0,
                "completed_count": 0,
                "pending_count": 0,
                "eta_seconds": 0.0,
                "failure_causes": [],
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
        return jsonify(data), 200

    @app.post("/api/telemetry/retry-quarantine")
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

        retry_fn = getattr(job_manager, "retry_quarantined", None)
        if not callable(retry_fn):
            return jsonify({"retried_count": 0, "job_ids": []}), 200
        result = retry_fn(
            dest_dir=dest_path,
            audio_format=cast(AudioFormat, raw_format),
            quality=raw_quality,
            use_brave_cookies=use_brave_cookies,
        )
        return jsonify(result), 200

    @app.get("/api/health/diagnostics")
    def health_diagnostics() -> tuple[Response, int]:
        ffmpeg_info = preflight.check_ffmpeg()
        ytdlp_checker = getattr(preflight, "check_ytdlp", None)
        ytdlp_info = ytdlp_checker() if callable(ytdlp_checker) else _check_ytdlp_status()

        raw_dest = request.args.get("dest_dir") or str(fs.default_music_dir())
        disk_path = Path(raw_dest)
        try:
            disk_path = fs.resolve_dir(str(raw_dest))
        except Exception:
            pass
        while not disk_path.exists() and disk_path.parent != disk_path:
            disk_path = disk_path.parent
        if not disk_path.exists():
            disk_path = Path.cwd()

        usage = shutil.disk_usage(str(disk_path))
        return (
            jsonify(
                {
                    "yt_dlp": ytdlp_info,
                    "yt_dlp_version": ytdlp_info.get("version"),
                    "ffmpeg": ffmpeg_info,
                    "disk_free_bytes": int(usage.free),
                    "disk_total_bytes": int(usage.total),
                    "disk": {
                        "path": str(disk_path),
                        "free_bytes": int(usage.free),
                        "total_bytes": int(usage.total),
                        "used_bytes": int(usage.used),
                    },
                }
            ),
            200,
        )

    @app.get("/api/default-dir")
    def default_dir() -> tuple[Response, int]:
        return jsonify({"default_dir": str(fs.default_music_dir())}), 200

    def _resolve_library_dir() -> Path:
        raw_dest = request.args.get("dest_dir")
        if raw_dest and raw_dest.strip():
            return fs.resolve_dir(raw_dest)
        return fs.default_music_dir().resolve()

    @app.get("/api/library")
    def list_library() -> tuple[Response, int]:
        try:
            library_dir = _resolve_library_dir()
        except (OSError, ValueError) as exc:
            return jsonify({"error": f"Invalid library directory: {exc}"}), 400

        list_fn = getattr(fs, "list_audio_files", None)
        if callable(list_fn):
            items = list_fn(library_dir)
        else:
            items = LocalFileSystemAdapter().list_audio_files(library_dir)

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
            folder_key = str(it.get("folder") or "")
            grouped.setdefault(folder_key, []).append(it)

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

        playlists_out: list[dict[str, Any]] = []
        for folder_key, folder_tracks in sorted(grouped.items(), key=lambda kv: kv[0].lower()):
            display_name = folder_key or "Raíz"
            saved = saved_by_folder.get(folder_key) or saved_by_folder.get(display_name)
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

            playlists_out.append(
                {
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
            )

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

    @app.get("/api/library/audio")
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

    @app.post("/api/open-folder")
    def open_folder() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        raw_dest = payload.get("dest_dir") or str(fs.default_music_dir())
        try:
            dest_path = validate_destination_dir(str(raw_dest), fs)
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 400

        try:
            if sys.platform == "win32":
                os.startfile(str(dest_path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(dest_path)])
            else:
                subprocess.Popen(["xdg-open", str(dest_path)])
        except Exception as exc:
            return jsonify({"error": f"No se pudo abrir la carpeta: {exc}"}), 500
        return jsonify({"opened": str(dest_path)}), 200

    @app.post("/api/pick-folder")
    def pick_folder() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        initial_dir = str(payload.get("initial_dir") or fs.default_music_dir())
        try:
            import _tkinter
            tcl_error_cls: type[BaseException] = _tkinter.TclError
        except Exception:
            tcl_error_cls = Exception

        root = None
        try:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            try:
                root.attributes("-topmost", True)
            except Exception:
                pass
            chosen = filedialog.askdirectory(
                initialdir=initial_dir if Path(initial_dir).is_dir() else str(fs.default_music_dir()),
                title="Seleccionar carpeta de destino",
            )
        except (ImportError, tcl_error_cls, Exception):
            return (
                jsonify(
                    {
                        "error": (
                            "El selector nativo de carpetas no está disponible en este entorno. "
                            "Escribe la ruta de destino manualmente."
                        )
                    }
                ),
                501,
            )
        finally:
            if root is not None:
                try:
                    root.destroy()
                except Exception:
                    pass

        if not chosen:
            return jsonify({"cancelled": True}), 200
        return jsonify({"selected_dir": str(Path(chosen))}), 200

    @app.post("/api/inspect")
    @app.post("/api/preview")
    def preview_url() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        raw_url = payload.get("url", "")
        raw_format = str(payload.get("format", "mp3")).strip().lower()
        refresh = bool(payload.get("refresh", False))
        try:
            clean_url = validate_youtube_url(raw_url)
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 400

        try:
            metadata = preview_adapter.preview(clean_url, refresh=refresh)
        except Exception as exc:
            return jsonify({"error": f"No se pudo obtener la vista previa: {exc}"}), 422

        get_ids_fn = getattr(job_manager, "get_downloaded_ids", None)
        known_ids: set[str] = (
            get_ids_fn(audio_format=raw_format) if callable(get_ids_fn) else set()
        )
        tracks = metadata.get("tracks")
        if isinstance(tracks, list):
            for track in tracks:
                if isinstance(track, dict):
                    tid = track.get("id")
                    track["already_downloaded"] = bool(tid and str(tid) in known_ids)
        if metadata.get("id"):
            metadata["already_downloaded"] = str(metadata["id"]) in known_ids

        resp = jsonify(metadata)
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        return resp, 200

    @app.post("/api/jobs")
    def create_job() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        raw_url = payload.get("url", "")
        raw_format = str(payload.get("format", "mp3")).lower()
        raw_quality = str(
            payload.get("quality", "192" if raw_format == "mp3" else "best")
        ).lower()
        raw_dest = payload.get("dest_dir") or str(fs.default_music_dir())

        if raw_format not in ALLOWED_AUDIO_FORMATS:
            return jsonify({"error": "Unsupported audio format; use 'mp3', 'm4a', or 'original'."}), 400
        if raw_quality not in {"320", "192", "best"}:
            return jsonify({"error": "Unsupported quality; use '320', '192', or 'best'."}), 400

        try:
            clean_url = validate_youtube_url(raw_url)
            dest_path = validate_destination_dir(str(raw_dest), fs)
        except ValidationError as exc:
            return jsonify({"error": str(exc)}), 400

        raw_selected = payload.get("selected_tracks")
        selected_tracks: tuple[int, ...] | None = None
        if raw_selected is not None:
            if not isinstance(raw_selected, list):
                return jsonify({"error": "selected_tracks must be a list of track indices."}), 400
            parsed_indices: list[int] = []
            for item in raw_selected:
                if isinstance(item, bool) or not isinstance(item, int) or item < 1:
                    return jsonify({"error": "selected_tracks must contain positive integers."}), 400
                if item not in parsed_indices:
                    parsed_indices.append(item)
            if parsed_indices:
                selected_tracks = tuple(parsed_indices)

        skip_duplicates = bool(payload.get("skip_duplicates", False))
        normalize = bool(payload.get("normalize", False))
        use_brave_cookies = bool(payload.get("use_brave_cookies", False))
        raw_concurrency = payload.get("concurrency", 1)
        if (
            isinstance(raw_concurrency, bool)
            or not isinstance(raw_concurrency, int)
            or not (1 <= raw_concurrency <= 3)
        ):
            return jsonify({"error": "concurrency must be an integer between 1 and 3."}), 400

        raw_tracks = payload.get("tracks")
        track_metadata: list[dict[str, Any]] = []
        if isinstance(raw_tracks, list):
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

        audio_format: AudioFormat = cast(AudioFormat, raw_format)
        is_pl = is_playlist_url(clean_url)
        req = DownloadRequest(
            url=clean_url,
            dest_dir=dest_path,
            audio_format=audio_format,
            is_playlist=is_pl,
            quality=raw_quality,
            selected_tracks=selected_tracks,
            skip_duplicates=skip_duplicates,
            concurrency=raw_concurrency,
            normalize=normalize,
            track_metadata=tuple(track_metadata),
            use_brave_cookies=use_brave_cookies,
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

    @app.post("/api/validate-dirs")
    def validate_dirs() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        raw_paths = payload.get("paths") or []
        valid: list[str] = []
        if isinstance(raw_paths, list):
            for raw in raw_paths:
                if not isinstance(raw, str) or not raw.strip():
                    continue
                try:
                    resolved = fs.resolve_dir(raw)
                    if resolved.is_dir():
                        valid.append(str(resolved))
                except Exception:
                    continue
        return jsonify({"valid": valid}), 200

    @app.post("/api/library/sync-playlist")
    def sync_playlist() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        folder = str(payload.get("folder") or "").strip()
        raw_url = str(payload.get("url") or "").strip()
        raw_dest = str(payload.get("dest_dir") or fs.default_music_dir())
        raw_format = str(payload.get("format", "mp3")).lower()
        raw_quality = str(payload.get("quality", "192")).lower()

        if raw_format not in ALLOWED_AUDIO_FORMATS:
            raw_format = "mp3"
        if raw_quality not in {"320", "192", "best"}:
            raw_quality = "192"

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
        pl_dir = dest_path / folder_name
        present_indices: set[int] = set()
        present_stems: set[str] = set()
        if pl_dir.is_dir():
            for f in pl_dir.iterdir():
                if f.is_file():
                    present_stems.add(f.stem.lower())
                    m = _TRACK_INDEX_PREFIX_RE.match(f.stem)
                    if m:
                        present_indices.add(int(m.group(1)))
                        present_stems.add(m.group(2).strip().lower())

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
            audio_format=cast(AudioFormat, raw_format),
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

    @app.post("/api/library/sync-all")
    def sync_all_playlists() -> tuple[Response, int]:
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        raw_dest = str(payload.get("dest_dir") or fs.default_music_dir())
        raw_format = str(payload.get("format", "mp3")).lower()
        raw_quality = str(payload.get("quality", "192")).lower()
        if raw_format not in ALLOWED_AUDIO_FORMATS:
            raw_format = "mp3"
        if raw_quality not in {"320", "192", "best"}:
            raw_quality = "192"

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
            pl_dir = dest_path / folder_name
            present_indices: set[int] = set()
            present_stems: set[str] = set()
            if pl_dir.is_dir():
                for f in pl_dir.iterdir():
                    if f.is_file():
                        present_stems.add(f.stem.lower())
                        m = _TRACK_INDEX_PREFIX_RE.match(f.stem)
                        if m:
                            present_indices.add(int(m.group(1)))
                            present_stems.add(m.group(2).strip().lower())

            missing_indices: list[int] = []
            missing_tracks: list[dict[str, Any]] = []
            for idx_pos, tr in enumerate(tracks, start=1):
                if not isinstance(tr, dict):
                    continue
                t_idx = int(tr.get("index") or idx_pos)
                t_title = clean_track_title(str(tr.get("title") or f"Pista {t_idx}"))
                if (
                    t_idx not in present_indices
                    and fs.sanitize_name(t_title).lower() not in present_stems
                ):
                    missing_indices.append(t_idx)
                    missing_tracks.append(tr)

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
                audio_format=cast(AudioFormat, raw_format),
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

    @app.post("/api/jobs/clear-failed")
    def clear_failed_jobs() -> tuple[Response, int]:
        clear_fn = getattr(job_manager, "clear_failed_jobs", None)
        cleared = clear_fn() if callable(clear_fn) else 0
        return jsonify({"cleared": cleared}), 200

    @app.get("/api/jobs")
    def list_jobs() -> tuple[Response, int]:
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

    @app.get("/api/jobs/<job_id>")
    def get_job(job_id: str) -> tuple[Response, int]:
        job = job_manager.get_job(job_id)
        if job is None:
            return jsonify({"error": "Job not found"}), 404
        return jsonify(job.to_dict()), 200

    @app.post("/api/jobs/<job_id>/retry")
    def retry_job(job_id: str) -> tuple[Response, int]:
        retry_fn = getattr(job_manager, "retry_job", None)
        if callable(retry_fn):
            try:
                retried = retry_fn(job_id)
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 409
            if retried is None:
                return jsonify({"error": "Job not found"}), 404
            return jsonify({"job_id": retried.job_id, "status": retried.status, "retried_from": job_id}), 201

        existing = job_manager.get_job(job_id)
        if existing is None:
            return jsonify({"error": "Job not found"}), 404
        retried = job_manager.submit_job(existing.request)
        return jsonify({"job_id": retried.job_id, "status": retried.status, "retried_from": job_id}), 201

    @app.post("/api/jobs/<job_id>/cancel")
    def cancel_job(job_id: str) -> tuple[Response, int]:
        cancelled = job_manager.cancel_job(job_id)
        if not cancelled:
            return jsonify({"error": "Job not found"}), 404
        job = job_manager.get_job(job_id)
        return jsonify({"job_id": job_id, "status": job.status if job else "cancelled"}), 200

    @app.get("/api/jobs/<job_id>/audio/<int:index>")
    def stream_job_audio(job_id: str, index: int) -> Response | tuple[Response, int]:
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
        as_attachment = request.args.get("download") == "1"
        if as_attachment:
            return send_file(
                audio_path,
                as_attachment=True,
                download_name=audio_path.name,
            )
        return send_file(audio_path, conditional=True)

    @app.get("/api/jobs/<job_id>/zip")
    def download_job_zip(job_id: str) -> Response | tuple[Response, int]:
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

    @app.get("/api/jobs/<job_id>/events")
    def job_events(job_id: str) -> Response | tuple[Response, int]:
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
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    return app


def main() -> None:
    """Start the local Waitress server strictly bound to 127.0.0.1."""
    from waitress import serve

    fs = LocalFileSystemAdapter()
    preflight = SystemPreflightAdapter()
    downloader = YtDlpAdapter()
    event_bus = InMemoryEventBus()
    staging_root = Path(tempfile.gettempdir()) / "yt_music_dl_staging"
    store_path = Path(
        os.environ.get("YT_MUSIC_DL_STATE_DB", str(Path.home() / ".yt_music_dl" / "state.db"))
    )
    store = SqlitePersistenceAdapter(store_path)
    max_workers = max(1, min(int(os.environ.get("YT_MUSIC_DL_MAX_WORKERS", "3")), 3))
    job_manager = JobManager(
        downloader=downloader,
        fs=fs,
        event_bus=event_bus,
        staging_root=staging_root,
        store=store,
        max_workers=max_workers,
    )
    app = create_app(
        job_manager=job_manager,
        event_bus=event_bus,
        fs=fs,
        preflight=preflight,
    )
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8081"))
    try:
        serve(app, host=host, port=port)
    finally:
        job_manager.shutdown()


if __name__ == "__main__":
    main()
