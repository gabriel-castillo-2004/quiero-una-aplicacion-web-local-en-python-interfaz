"""System, UI, health, and OS folder-helper Blueprint."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from flask import Blueprint, Flask, Response, jsonify, render_template, request

from yt_music_dl.adapters.ytdlp_adapter import _check_ytdlp_status
from yt_music_dl.ports import FileSystemPort, PreflightPort
from yt_music_dl.validation import ValidationError, validate_destination_dir

try:
    from tkinter import TclError as _TkTclError
except ImportError:  # pragma: no cover - headless python without tkinter

    class _TkTclError(Exception):
        """Fallback error type when tkinter is unavailable."""


logger = logging.getLogger(__name__)


def _open_folder_via_app_module(dest_path: Path) -> None:
    """Open a directory using OS primitives referenced on yt_music_dl.app."""
    app_mod = sys.modules.get("yt_music_dl.app")
    platform = app_mod.sys.platform if app_mod is not None else sys.platform
    startfile_fn = (
        app_mod.os.startfile if app_mod is not None else getattr(os, "startfile", None)
    )
    popen_fn = app_mod.subprocess.Popen if app_mod is not None else subprocess.Popen

    if platform == "win32":
        if startfile_fn is None:
            raise OSError("os.startfile is unavailable on this platform")
        startfile_fn(str(dest_path))
    elif platform == "darwin":
        popen_fn(["open", str(dest_path)])
    else:
        popen_fn(["xdg-open", str(dest_path)])


def _check_dest_writable(fs: FileSystemPort, raw_dest: str) -> tuple[str, bool, str | None]:
    """Resolve destination directory and verify write permissions."""
    resolved_dest_str = str(raw_dest)
    try:
        resolved_dest = fs.resolve_dir(str(raw_dest))
        resolved_dest_str = str(resolved_dest)
        fs.ensure_writable(resolved_dest)
        return resolved_dest_str, True, None
    except (OSError, ValueError, ValidationError) as exc:
        logger.debug("Destination directory %r is not writable: %s", raw_dest, exc)
        return resolved_dest_str, False, str(exc)


def _handle_health(fs: FileSystemPort, preflight: PreflightPort) -> tuple[Response, int]:
    """Return dependency readiness and destination writability status."""
    check = preflight.check_ffmpeg()
    ffmpeg_available = bool(check.get("available"))

    ytdlp_checker = getattr(preflight, "check_ytdlp", None)
    ytdlp_info = ytdlp_checker() if callable(ytdlp_checker) else _check_ytdlp_status()
    ytdlp_available = bool(ytdlp_info.get("available"))
    ytdlp_version = ytdlp_info.get("version")

    raw_dest = request.args.get("dest_dir") or str(fs.default_music_dir())
    resolved_dest_str, dest_writable, dest_error = _check_dest_writable(fs, str(raw_dest))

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
    soft_health = request.headers.get("X-Soft-Health") == "1"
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
        200 if (all_ok or soft_health) else 503,
    )


def _resolve_disk_probe_path(fs: FileSystemPort, raw_dest: str) -> Path:
    """Find the closest existing directory for disk usage probing."""
    disk_path = Path(raw_dest)
    try:
        disk_path = fs.resolve_dir(raw_dest)
    except (OSError, ValueError, ValidationError) as exc:
        logger.debug("Could not resolve %r for disk diagnostics: %s", raw_dest, exc)
    while not disk_path.exists() and disk_path.parent != disk_path:
        disk_path = disk_path.parent
    if not disk_path.exists():
        return Path.cwd()
    return disk_path


def _handle_health_diagnostics(
    fs: FileSystemPort, preflight: PreflightPort
) -> tuple[Response, int]:
    """Return detailed dependency versions and disk space diagnostics."""
    ffmpeg_info = preflight.check_ffmpeg()
    ytdlp_checker = getattr(preflight, "check_ytdlp", None)
    ytdlp_info = ytdlp_checker() if callable(ytdlp_checker) else _check_ytdlp_status()

    raw_dest = request.args.get("dest_dir") or str(fs.default_music_dir())
    disk_path = _resolve_disk_probe_path(fs, str(raw_dest))

    try:
        usage = shutil.disk_usage(str(disk_path))
        free_bytes, total_bytes, used_bytes = int(usage.free), int(usage.total), int(usage.used)
    except OSError as exc:
        logger.warning("Failed to read disk usage for %s: %s", disk_path, exc)
        free_bytes = total_bytes = used_bytes = 0

    return (
        jsonify(
            {
                "yt_dlp": ytdlp_info,
                "yt_dlp_version": ytdlp_info.get("version"),
                "ffmpeg": ffmpeg_info,
                "disk_free_bytes": free_bytes,
                "disk_total_bytes": total_bytes,
                "disk": {
                    "path": str(disk_path),
                    "free_bytes": free_bytes,
                    "total_bytes": total_bytes,
                    "used_bytes": used_bytes,
                },
            }
        ),
        200,
    )


def _open_native_folder_dialog(initial_dir: str, fallback_dir: str) -> str:
    """Open a native Tkinter directory picker and return the chosen path or empty string."""
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    try:
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except (tk.TclError, RuntimeError, AttributeError) as exc:
            logger.debug("Could not set -topmost on folder dialog: %s", exc)
        start_dir = initial_dir if Path(initial_dir).is_dir() else fallback_dir
        return filedialog.askdirectory(
            initialdir=start_dir,
            title="Seleccionar carpeta de destino",
        )
    finally:
        try:
            root.destroy()
        except (tk.TclError, RuntimeError) as exc:
            logger.debug("Failed to destroy Tk root window: %s", exc)


def _handle_pick_folder(fs: FileSystemPort) -> tuple[Response, int]:
    """Invoke the native OS folder picker when available."""
    payload: dict[str, Any] = request.get_json(silent=True) or {}
    fallback_dir = str(fs.default_music_dir())
    initial_dir = str(payload.get("initial_dir") or fallback_dir)

    try:
        chosen = _open_native_folder_dialog(initial_dir, fallback_dir)
    except (ImportError, OSError, RuntimeError, ValueError, _TkTclError) as exc:
        logger.info("Native folder picker unavailable: %s", exc)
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

    if not chosen:
        return jsonify({"cancelled": True}), 200
    return jsonify({"selected_dir": str(Path(chosen))}), 200


def _handle_open_folder(fs: FileSystemPort) -> tuple[Response, int]:
    """Validate destination directory and open it in the OS file manager."""
    payload: dict[str, Any] = request.get_json(silent=True) or {}
    raw_dest = payload.get("dest_dir") or str(fs.default_music_dir())
    try:
        dest_path = validate_destination_dir(str(raw_dest), fs)
    except ValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    try:
        _open_folder_via_app_module(dest_path)
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as exc:
        logger.warning("Failed to open folder %s: %s", dest_path, exc)
        return jsonify({"error": f"No se pudo abrir la carpeta: {exc}"}), 500
    return jsonify({"opened": str(dest_path)}), 200


def _handle_validate_dirs(fs: FileSystemPort) -> tuple[Response, int]:
    """Filter a list of candidate paths to existing resolved directories."""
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
            except (OSError, ValueError, RuntimeError, ValidationError) as exc:
                logger.debug("Skipping invalid directory candidate %r: %s", raw, exc)
    return jsonify({"valid": valid}), 200


def create_system_blueprint(
    *,
    app_ref: Flask,
    fs: FileSystemPort,
    preflight: PreflightPort,
    csrf_token: str,
) -> Blueprint:
    """Build the Blueprint for root UI, health diagnostics, and directory helpers."""
    bp = Blueprint("system", __name__)

    @bp.get("/")
    def index() -> str:
        return render_template("index.html", csrf_token=csrf_token)

    @bp.get("/favicon.ico")
    def favicon_ico() -> Response:
        return app_ref.send_static_file("favicon.svg")

    @bp.get("/health")
    def liveness_health() -> tuple[Response, int]:
        check = preflight.check_ffmpeg()
        return jsonify(
            {"status": "ok", "ffmpeg_available": bool(check.get("available")), "details": check}
        ), 200

    @bp.get("/api/health")
    def health() -> tuple[Response, int]:
        return _handle_health(fs, preflight)

    @bp.get("/api/health/diagnostics")
    def health_diagnostics() -> tuple[Response, int]:
        return _handle_health_diagnostics(fs, preflight)

    @bp.get("/api/default-dir")
    def default_dir() -> tuple[Response, int]:
        return jsonify({"default_dir": str(fs.default_music_dir())}), 200

    @bp.post("/api/open-folder")
    def open_folder() -> tuple[Response, int]:
        return _handle_open_folder(fs)

    @bp.post("/api/pick-folder")
    def pick_folder() -> tuple[Response, int]:
        return _handle_pick_folder(fs)

    @bp.post("/api/validate-dirs")
    def validate_dirs() -> tuple[Response, int]:
        return _handle_validate_dirs(fs)

    return bp
